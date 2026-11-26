"""签发扣料、并发抢卷、幂等重试与重算规则的数据库级测试（SQLite 临时文件库）。"""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix=".db")
os.close(_DB_FD)
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_DB_PATH}")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET", "test-secret-test-secret-test-secret-0001")
os.environ.setdefault("JWT_ISSUER", "test-issuer")
os.environ.setdefault("ARTIFACTS_DIR", "/tmp/organ-roll-artifacts")

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

from src.config import settings  # noqa: E402
from migrations.bootstrap import migrate  # noqa: E402
from src.business.algorithm import analyze  # noqa: E402
from src.business.demo import demo_rows  # noqa: E402
from src.constants.workflow import Decision, IssueStatus, Stage  # noqa: E402
from src.models.base import Base  # noqa: E402
from src.models.issuance import RollLedgerEntry  # noqa: E402
from src.models.review import Review  # noqa: E402
from src.models.roll import Roll  # noqa: E402
from src.models.run import Run  # noqa: E402
from src.schemas.requests import ReviewRequest  # noqa: E402
from src.services import inventory, reviews  # noqa: E402

Session = settings.Session


def make_run(rows, parameter=0.9):
    result = analyze(rows, parameter)
    with Session.begin() as db:
        run = Run(dataset_id="dataset-test", label="测试单", parameter=parameter,
                  actor="analyst@demo.local", status=Stage.SUCCEEDED.value, result=result)
        db.add(run)
        db.flush()
        return run.id, result


class InventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate(settings.engine)

    def setUp(self):
        # 每个用例从空库开始，避免卷芯余长与流水在方法间累积。
        with settings.engine.begin() as connection:
            for table in reversed(Base.metadata.sorted_tables):
                connection.execute(table.delete())
        self.rows = demo_rows()
        self.run_id, self.result = make_run(self.rows)
        with Session.begin() as db:
            inventory.register_rolls(db, [row for row in self.rows if row["split"] == "待排"])

    def test_rolls_registered_by_width(self):
        with Session() as db:
            rolls = {roll.roll_id: roll for roll in db.scalars(select(Roll))}
        self.assertEqual(rolls["R-01"].width_mm, 128)
        self.assertEqual(rolls["R-05"].width_mm, 220)
        self.assertAlmostEqual(rolls["R-01"].remaining_m, 15.0)

    def test_width_conflict_rejected(self):
        bad = [dict(row) for row in self.rows if row["split"] == "待排"][:1]
        bad[0]["roll_id"] = "R-01"
        bad[0]["roll_width"] = 148
        with Session.begin() as db, self.assertRaises(HTTPException) as ctx:
            inventory.register_rolls(db, bad)
        self.assertEqual(ctx.exception.status_code, 422)

    def test_full_issue_deducts_and_idempotent(self):
        run_id, result = make_run(self.rows)
        samples = [row["sample_id"] for row in result["rows"] if row["decision"] == "使用现卷"]
        body = ReviewRequest(decision=Decision.APPROVE, samples=samples, note="整单签发核对。")
        first = reviews.sign(run_id, body, "reviewer@demo.local")
        self.assertEqual(first["issuance"]["status"], IssueStatus.ISSUED.value)
        self.assertTrue(first["changed"])

        with Session() as db:
            entries = db.scalars(select(RollLedgerEntry).where(RollLedgerEntry.run_id == run_id)).all()
            self.assertEqual(len(entries), len(samples))
            r01 = db.scalar(select(Roll).where(Roll.roll_id == "R-01"))
            self.assertLess(r01.remaining_m, r01.starting_m)

        # 对同一已签发单再次调用 review 接口应被拒绝；重试只能走专用 retry 接口。
        with self.assertRaises(HTTPException) as ctx:
            reviews.sign(run_id, body, "reviewer@demo.local")
        self.assertEqual(ctx.exception.status_code, 409)
        retry_view = reviews.retry_issuance(run_id, "reviewer@demo.local")
        self.assertFalse(retry_view["changed"])
        with Session() as db:
            count = db.scalar(
                select(func.count()).select_from(RollLedgerEntry).where(RollLedgerEntry.run_id == run_id))
            self.assertEqual(count, len(samples))

    def test_concurrent_contention_makes_whole_order_pending(self):
        # 两个 run 抢同一卷 R-04（31.5m）。第一个占后，第二个整单待确认，一卷不扣。
        run_a, _ = make_run(self.rows)
        run_b, result_b = make_run(self.rows)
        r04_samples = [
            row["sample_id"] for row in result_b["rows"]
            if row["roll_id"] == "R-04" and row["decision"] == "使用现卷"
        ]
        reviews.sign(run_a, ReviewRequest(
            decision=Decision.APPROVE, samples=r04_samples, note="A 单先占 R-04。"),
            "reviewer@demo.local")
        outcome_b = reviews.sign(run_b, ReviewRequest(
            decision=Decision.APPROVE, samples=r04_samples, note="B 单竞争 R-04。"),
            "reviewer@demo.local")
        self.assertEqual(outcome_b["issuance"]["status"], IssueStatus.PENDING.value)
        self.assertTrue(outcome_b["issuance"]["shortages"])
        with Session() as db:
            b_entries = db.scalars(select(RollLedgerEntry).where(RollLedgerEntry.run_id == run_b)).all()
            self.assertEqual(b_entries, [])
            review = db.scalar(select(Review).where(Review.run_id == run_b))
            self.assertEqual(review.issue_status, IssueStatus.PENDING.value)

    def test_retry_pending_then_succeed_without_double_deduction(self):
        run_id, result = make_run(self.rows)
        r04_samples = [
            row["sample_id"] for row in result["rows"]
            if row["roll_id"] == "R-04" and row["decision"] == "使用现卷"
        ]
        # 先把 R-04 余长耗尽，制造待确认。
        blocker, _ = make_run(self.rows)
        reviews.sign(blocker, ReviewRequest(
            decision=Decision.APPROVE, samples=r04_samples, note="耗尽 R-04。"),
            "reviewer@demo.local")
        pending = reviews.sign(run_id, ReviewRequest(
            decision=Decision.APPROVE, samples=r04_samples, note="待确认单。"),
            "reviewer@demo.local")
        self.assertEqual(pending["issuance"]["status"], IssueStatus.PENDING.value)

        # 人工补卷后重试成功（直接改台账模拟补卷）。
        with Session.begin() as db:
            roll = db.scalar(select(Roll).where(Roll.roll_id == "R-04").with_for_update())
            roll.remaining_m = roll.starting_m
        retried = reviews.retry_issuance(run_id, "reviewer@demo.local")
        self.assertEqual(retried["issuance"]["status"], IssueStatus.ISSUED.value)
        eligible = [row["sample_id"] for row in result["rows"] if row["decision"] == "使用现卷"]
        with Session() as db:
            entries = db.scalars(select(RollLedgerEntry).where(RollLedgerEntry.run_id == run_id)).all()
            self.assertEqual({entry.sample_id for entry in entries}, set(eligible))
        # 再重试保持幂等。
        again = reviews.retry_issuance(run_id, "reviewer@demo.local")
        self.assertFalse(again["changed"])

    def test_manual_never_occupies_roll(self):
        run_id, _ = make_run(self.rows)
        with Session() as db:
            before = db.scalar(select(Roll).where(Roll.roll_id == "R-05")).remaining_m
        # 勾选人工核料曲目会被拒绝。
        body = ReviewRequest(decision=Decision.APPROVE, samples=["HY-P09"], note="试图签发人工核料。")
        with self.assertRaises(HTTPException) as ctx:
            reviews.sign(run_id, body, "reviewer@demo.local")
        self.assertEqual(ctx.exception.status_code, 422)
        with Session() as db:
            after = db.scalar(select(Roll).where(Roll.roll_id == "R-05")).remaining_m
            self.assertEqual(after, before)

    def test_parallel_signatures_serialize_without_double_deduction(self):
        # 两个线程同时为两个 run 签发相同的 R-04 曲目：
        # 一个 issued，另一个 pending，台账不会被扣成负数，流水互不重复。
        run_a, _ = make_run(self.rows)
        run_b, result = make_run(self.rows)
        samples = [row["sample_id"] for row in result["rows"]
                   if row["roll_id"] == "R-04" and row["decision"] == "使用现卷"]
        barrier = threading.Barrier(2)
        outcomes = {}

        def worker(run_id, key):
            barrier.wait()
            try:
                outcomes[key] = reviews.sign(
                    run_id,
                    ReviewRequest(decision=Decision.APPROVE, samples=samples, note=f"并发 {key}。"),
                    "reviewer@demo.local")
            except Exception as exc:  # noqa: BLE001 - 测试需要捕获线程内异常
                outcomes[key] = exc

        thread_a = threading.Thread(target=worker, args=(run_a, "A"))
        thread_b = threading.Thread(target=worker, args=(run_b, "B"))
        thread_a.start()
        thread_b.start()
        thread_a.join()
        thread_b.join()

        statuses = []
        for value in outcomes.values():
            self.assertNotIsInstance(value, Exception, value)
            statuses.append(value["issuance"]["status"])
        self.assertIn(IssueStatus.ISSUED.value, statuses)
        self.assertIn(IssueStatus.PENDING.value, statuses)

        with Session() as db:
            roll = db.scalar(select(Roll).where(Roll.roll_id == "R-04"))
            self.assertGreaterEqual(roll.remaining_m, 0)
            entries = db.scalars(select(RollLedgerEntry).where(RollLedgerEntry.roll_id == "R-04")).all()
            self.assertEqual(len(entries), len(samples))
            self.assertEqual(len({entry.run_id for entry in entries}), 1)

    def test_issued_run_cannot_recalculate(self):
        run_id, result = make_run(self.rows)
        samples = [row["sample_id"] for row in result["rows"] if row["decision"] == "使用现卷"]
        reviews.sign(run_id, ReviewRequest(
            decision=Decision.APPROVE, samples=samples, note="已签发。"), "reviewer@demo.local")
        from src.services.runs import recalculate
        with self.assertRaises(HTTPException) as ctx:
            recalculate(run_id, "analyst@demo.local")
        self.assertEqual(ctx.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
