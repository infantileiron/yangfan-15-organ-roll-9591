"""按宽校准、CQR 有限上限与人工核料的单元测试（不依赖数据库）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.business.algorithm import analyze  # noqa: E402
from src.business.calibration import (  # noqa: E402
    MIN_CALIBRATION_PER_WIDTH,
    MIN_TRAINING_PER_WIDTH,
    STATUS_FINITE,
    STATUS_MANUAL,
)
from src.business.demo import demo_rows  # noqa: E402


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.rows = demo_rows()

    def test_independent_splits_have_separate_actuals(self):
        counts = {split: sum(1 for row in self.rows if row["split"] == split)
                  for split in ("训练", "留出", "验收", "待排")}
        # 三个实耗分组各自独立存在。
        self.assertGreaterEqual(counts["训练"], 30)
        self.assertGreaterEqual(counts["留出"], 12)
        self.assertGreater(counts["验收"], 0)
        for row in self.rows:
            if row["split"] == "待排":
                self.assertIsNone(row["actual_m"])

    def test_known_widths_get_finite_limits_unknown_width_manual(self):
        result = analyze(self.rows, 0.9)
        by_id = {row["sample_id"]: row for row in result["rows"]}
        for sample_id in ("HY-P01", "HY-P02", "HY-P04"):
            row = by_id[sample_id]
            self.assertIsNotNone(row["need_m"], f"{sample_id} 应有有限上限")
            self.assertGreaterEqual(row["need_m"], 0)
        # 220mm 没有任何训练样本：人工核料，无上限，不占卷。
        manual = by_id["HY-P09"]
        self.assertEqual(manual["decision"], "人工核料")
        self.assertIsNone(manual["need_m"])
        self.assertEqual(manual["allocated_m"], 0.0)

    def test_width_model_statuses(self):
        from src.business.estimate import WidthCalibratedEstimate
        estimate = WidthCalibratedEstimate(self.rows, 0.9)
        self.assertEqual(estimate.models[128].status, STATUS_FINITE)
        # 220mm 只在待排出现、没有历史样本，估算器不建模型，上限查询直接转人工。
        self.assertNotIn(220, estimate.models)
        self.assertGreaterEqual(estimate.models[128].training_count, MIN_TRAINING_PER_WIDTH)
        self.assertGreaterEqual(estimate.models[128].calibration_count, MIN_CALIBRATION_PER_WIDTH)

    def test_acceptance_report_is_separate_and_covered(self):
        result = analyze(self.rows, 0.9)
        reports = {item["width_mm"]: item for item in result["acceptance"]}
        for width in (128, 148, 185):
            report = reports[width]
            self.assertEqual(report["status"], STATUS_FINITE)
            self.assertGreaterEqual(report["coverage_pct"], 75.0)
            self.assertIsNotNone(report["pinball_loss"])
        # 验收报告只覆盖历史分组中出现的纸宽。
        self.assertNotIn(220, reports)

    def test_insufficient_calibration_forces_manual(self):
        # 把 128mm 留出行删到阈值以下，该宽幅应失去有限上限。
        rows = [row for row in self.rows if not (
            row["split"] == "留出" and row["score_width"] == 128
        )]
        kept = [row for row in self.rows if row["split"] == "留出" and row["score_width"] == 128][:3]
        rows.extend(kept)
        result = analyze(rows, 0.9)
        p01 = next(row for row in result["rows"] if row["sample_id"] == "HY-P01")
        self.assertEqual(p01["decision"], "人工核料")
        self.assertIsNone(p01["need_m"])


if __name__ == "__main__":
    unittest.main()
