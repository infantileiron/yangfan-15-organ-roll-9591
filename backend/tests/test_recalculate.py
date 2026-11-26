"""补录实耗后的重算规则：未签发按新数据重算，已签发米数照旧。"""
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

_DB_FD, _DB_PATH = tempfile.mkstemp(suffix=".db")
os.close(_DB_FD)
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_DB_PATH}")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET", "test-secret-test-secret-test-secret-0001")
os.environ.setdefault("JWT_ISSUER", "test-issuer")
os.environ.setdefault("ARTIFACTS_DIR", tempfile.mkdtemp())

from src.config import settings  # noqa: E402
from migrations.bootstrap import migrate  # noqa: E402
from src.business.algorithm import analyze  # noqa: E402
from src.business.demo import demo_rows  # noqa: E402
from src.constants.workflow import Decision, IssueStatus, Stage  # noqa: E402
from src.models.base import Base  # noqa: E402
from src.models.dataset import Dataset  # noqa: E402
from src.models.issuance import RollLedgerEntry  # noqa: E402
from src.models.run import Run  # noqa: E402
from src.schemas.requests import ReviewRequest  # noqa: E402
from src.services import reviews, runs  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

Session = settings.Session


class RecalculateTests(unittest.TestCase):
    def setUp(self):
        migrate(settings.engine)
        with settings.engine.begin() as connection:
            for table in reversed(Base.metadata.sorted_tables):
                connection.execute(table.delete())
        self.rows = demo_rows()

    def _run_from_rows(self, rows):
        result = analyze(rows, 0.9)
        with Session.begin() as db:
            dataset = Dataset(name="批次", checksum=f"c-{uuid.uuid4().hex}", rows=rows, author="analyst")
            db.add(dataset)
            db.flush()
            run = Run(dataset_id=dataset.id, label="单", parameter=0.9, actor="analyst",
                      status=Stage.SUCCEEDED.value, result=result)
            db.add(run)
            db.flush()
            return run.id, dataset.id, result

    def test_unsigned_run_recalculates_on_new_actuals(self):
        run_id, dataset_id, first = self._run_from_rows(self.rows)
        first_limit = next(row["need_m"] for row in first["rows"] if row["sample_id"] == "HY-P01")

        # 补录：把一条留出行实耗抬高，重算后校准修正量应变化（上限不低于原值）。
        new_rows = [dict(row) for row in self.rows]
        for row in new_rows:
            if row["split"] == "留出":
                row["actual_m"] = round(row["actual_m"] + 2.0, 3)
        with Session.begin() as db:
            dataset = Dataset(name="补录批次", checksum="c-supplemented", rows=new_rows, author="analyst")
            db.add(dataset)
            db.flush()
            new_dataset_id = dataset.id

        queued = runs.recalculate(run_id, "analyst@demo.local", new_dataset_id)
        self.assertEqual(queued["status"], Stage.QUEUED.value)

        # 模拟 worker 重新执行。
        from src.services.executor import claim, execute
        job = claim()
        self.assertEqual(job[0], run_id)
        execute(job)
        with Session() as db:
            run = db.get(Run, run_id)
            self.assertEqual(run.status, Stage.SUCCEEDED.value)
            self.assertEqual(run.dataset_id, new_dataset_id)
            limit_after = next(row["need_m"] for row in run.result["rows"]
                               if row["sample_id"] == "HY-P01")
        self.assertGreaterEqual(limit_after, first_limit)

    def test_pending_run_recalculate_clears_review_for_resign(self):
        run_id, _, result = self._run_from_rows(self.rows)
        samples = [row["sample_id"] for row in result["rows"] if row["decision"] == "使用现卷"]
        from src.services import inventory
        with Session.begin() as db:
            inventory.register_rolls(db, [row for row in self.rows if row["split"] == "待排"])
            # 耗尽 R-04 让整单待确认（零扣减）。
            from src.models.roll import Roll
            from sqlalchemy import select as _select
            roll = db.scalar(_select(Roll).where(Roll.roll_id == "R-04"))
            roll.remaining_m = 0.0
        pending = reviews.sign(run_id, ReviewRequest(
            decision=Decision.APPROVE, samples=samples, note="待确认。"), "reviewer@demo.local")
        self.assertEqual(pending["issuance"]["status"], IssueStatus.PENDING.value)

        runs.recalculate(run_id, "analyst@demo.local")
        with Session() as db:
            self.assertIsNone(reviews.lookup(db, run_id))
            from src.models.issuance import Issuance
            from sqlalchemy import select as _select
            self.assertIsNone(db.scalar(_select(Issuance).where(Issuance.run_id == run_id)))

    def test_signed_run_keeps_occupied_meters(self):
        run_id, _, result = self._run_from_rows(self.rows)
        samples = [row["sample_id"] for row in result["rows"] if row["decision"] == "使用现卷"]
        # 先登记卷芯再签发。
        from src.services import inventory
        with Session.begin() as db:
            inventory.register_rolls(db, [row for row in self.rows if row["split"] == "待排"])
        reviews.sign(run_id, ReviewRequest(
            decision=Decision.APPROVE, samples=samples, note="签发占卷。"), "reviewer@demo.local")
        with Session() as db:
            ledger_before = db.scalar(select(func.count()).select_from(RollLedgerEntry))

        # 即便补录了实耗，已签发单拒绝重算，流水不变。
        with self.assertRaises(Exception) as ctx:
            runs.recalculate(run_id, "analyst@demo.local")
        self.assertEqual(ctx.exception.status_code, 409)
        with Session() as db:
            ledger_after = db.scalar(select(func.count()).select_from(RollLedgerEntry))
            review = reviews.lookup(db, run_id)
        self.assertEqual(ledger_before, ledger_after)
        self.assertEqual(review.issue_status, IssueStatus.ISSUED.value)


if __name__ == "__main__":
    unittest.main()
