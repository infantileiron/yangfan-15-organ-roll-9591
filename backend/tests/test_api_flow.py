"""端到端 API 流程：登录、导入、计算、签发竞争、待确认重试、领料单快照。"""
import os
import sys
import tempfile
import time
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
os.environ.setdefault("ARTIFACTS_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from migrations.bootstrap import migrate  # noqa: E402
from src.business.demo import demo_rows  # noqa: E402
from src.business.profile import PROFILE  # noqa: E402
from src.config import settings  # noqa: E402
from src.constants.workflow import IssueStatus  # noqa: E402
from src.main import app  # noqa: E402
from src.models.base import Base  # noqa: E402
from src.models.roll import Roll  # noqa: E402
from src.utils.csv_data import render_csv  # noqa: E402
from sqlalchemy import select  # noqa: E402

PASSWORD = "Yangfan-demo-2026"


class ApiFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate(settings.engine)
        cls.client = TestClient(app)

    def _ensure_accounts(self):
        from src.models.account import Account
        from src.utils.passwords import hash_password
        with settings.Session.begin() as db:
            for role in ("analyst", "reviewer", "viewer"):
                email = f"{role}@demo.local"
                if db.get(Account, email) is None:
                    db.add(Account(email=email, role=role,
                                   password_hash=hash_password(PASSWORD)))

    def setUp(self):
        with settings.engine.begin() as connection:
            for table in reversed(Base.metadata.sorted_tables):
                connection.execute(table.delete())
        self._ensure_accounts()

    def _token(self, role):
        response = self.client.post("/api/auth/login", json={
            "email": f"{role}@demo.local", "password": PASSWORD})
        self.assertEqual(response.status_code, 200)
        return response.json()["token"]

    def _auth(self, token):
        return {"Authorization": f"Bearer {token}"}

    def _import_and_run(self, analyst_token):
        csv_text = render_csv(
            demo_rows(), [column["key"] for column in PROFILE["columns"]])
        response = self.client.post("/api/datasets", headers=self._auth(analyst_token),
                                    json={"name": "端到端批次", "csv": csv_text})
        self.assertEqual(response.status_code, 200, response.text)
        dataset_id = response.json()["id"]
        response = self.client.post("/api/runs", headers=self._auth(analyst_token),
                                    json={"dataset_id": dataset_id, "label": "0.9 估算", "parameter": 0.9})
        self.assertEqual(response.status_code, 202)
        run_id = response.json()["id"]
        # 同步执行一次计算（绕过 worker 轮询）。
        from src.services.executor import claim, execute
        job = claim()
        self.assertIsNotNone(job)
        execute(job)
        detail = self.client.get(f"/api/runs/{run_id}", headers=self._auth(analyst_token))
        self.assertEqual(detail.json()["status"], "succeeded", detail.text)
        return run_id, detail.json()["result"]

    def test_full_flow_with_contention_and_handoff(self):
        analyst = self._token("analyst")
        reviewer = self._token("reviewer")

        run_a, result_a = self._import_and_run(analyst)
        run_b, result_b = self._import_and_run(analyst)
        use_samples = [row["sample_id"] for row in result_a["rows"]
                       if row["decision"] == "使用现卷"]

        # viewer 不能签发。
        denied = self.client.post(
            f"/api/runs/{run_a}/review", headers=self._auth(self._token("viewer")),
            json={"decision": "approve", "samples": use_samples, "note": "越权尝试。"})
        self.assertEqual(denied.status_code, 403)

        # A 单整单签发成功并占卷。
        ok = self.client.post(
            f"/api/runs/{run_a}/review", headers=self._auth(reviewer),
            json={"decision": "approve", "samples": use_samples, "note": "A 单签发。"})
        self.assertEqual(ok.status_code, 201, ok.text)
        self.assertEqual(ok.json()["issuance"]["status"], IssueStatus.ISSUED.value)

        # B 单竞争同一批卷芯：至少 R-01/R-04 已被占用，整单待确认且零扣减。
        contention = self.client.post(
            f"/api/runs/{run_b}/review", headers=self._auth(reviewer),
            json={"decision": "approve", "samples": use_samples, "note": "B 单竞争。"})
        self.assertEqual(contention.status_code, 201, contention.text)
        self.assertEqual(contention.json()["issuance"]["status"],
                         IssueStatus.PENDING.value)
        self.assertTrue(contention.json()["issuance"]["shortages"])

        # 待确认单不能下载领料单。
        blocked = self.client.get(f"/api/runs/{run_b}/handoff.csv",
                                  headers=self._auth(reviewer))
        self.assertEqual(blocked.status_code, 409)

        # 补卷后重试成功。
        with settings.Session.begin() as db:
            for roll in db.scalars(select(Roll)):
                roll.remaining_m = roll.starting_m
        retried = self.client.post(f"/api/runs/{run_b}/issuance/retry",
                                   headers=self._auth(reviewer))
        self.assertEqual(retried.status_code, 200, retried.text)
        self.assertEqual(retried.json()["issuance"]["status"],
                         IssueStatus.ISSUED.value)

        # 领料单包含签单当时的上限与卷芯宽幅、扣减前后余长。
        handoff = self.client.get(f"/api/runs/{run_a}/handoff.csv",
                                  headers=self._auth(self._token("viewer")))
        self.assertEqual(handoff.status_code, 200)
        text = handoff.text.lstrip("﻿")
        self.assertIn("签单时校准上限", text)
        self.assertIn("卷芯宽幅", text)
        self.assertIn("扣减后余长", text)
        self.assertIn("R-01", text)

        # 台账与流水接口可见两次签发。
        ledger = self.client.get("/api/domain/roll-ledger",
                                 headers=self._auth(analyst))
        self.assertEqual(ledger.status_code, 200)
        run_ids = {entry["run_id"] for entry in ledger.json()["entries"]}
        self.assertEqual(run_ids, {run_a, run_b})

        # 已签发单不能重算。
        recalc = self.client.post(
            f"/api/runs/{run_a}/recalculate", headers=self._auth(analyst), json={})
        self.assertEqual(recalc.status_code, 409)

    def test_manual_sample_rejected_and_hold_does_not_deduct(self):
        analyst = self._token("analyst")
        reviewer = self._token("reviewer")
        run_id, result = self._import_and_run(analyst)
        with settings.Session() as db:
            before = {roll.roll_id: roll.remaining_m
                      for roll in db.scalars(select(Roll))}

        # 勾选人工核料曲目被 422 拒绝。
        manual_id = next(row["sample_id"] for row in result["rows"]
                         if row["decision"] == "人工核料")
        rejected = self.client.post(
            f"/api/runs/{run_id}/review", headers=self._auth(reviewer),
            json={"decision": "approve", "samples": [manual_id], "note": "试图占卷。"})
        self.assertEqual(rejected.status_code, 422)

        # hold 不扣料。
        hold = self.client.post(
            f"/api/runs/{run_id}/review", headers=self._auth(reviewer),
            json={"decision": "hold", "samples": [manual_id], "note": "暂缓交接。"})
        self.assertEqual(hold.status_code, 201, hold.text)
        with settings.Session() as db:
            after = {roll.roll_id: roll.remaining_m
                     for roll in db.scalars(select(Roll))}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
