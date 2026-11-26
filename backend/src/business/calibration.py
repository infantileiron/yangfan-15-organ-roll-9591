"""按纸宽分组的分位数拟合与有限样本校准。

口径：
- 训练（拟合）、留出（校准）、验收（独立报告）三组实耗严格分开。
- 每个纸宽独立拟合带 L1 正则的线性分位数回归，标准化只在本组训练数据上进行。
- 留出走 CQR（分位数一致性）有限样本修正；样本不足以支撑目标覆盖率时不给有限上限。
"""
import math

import numpy as np
from sklearn.linear_model import QuantileRegressor
from sklearn.metrics import mean_pinball_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .jobs import FEATURE_NAMES, features

# 单宽训练/校准最小样本：低于阈值无法稳定拟合或无法给出有限上限。
MIN_TRAINING_PER_WIDTH = 20
MIN_CALIBRATION_PER_WIDTH = 10

STATUS_FINITE = "有限上限"
STATUS_MANUAL = "人工核料"


def ceil_to_decimeter(value):
    """0.1 米向上取整。"""
    return math.ceil(float(value) * 10.0 - 1e-9) / 10.0


def _fit_quantile(values, actual, quantile):
    model = make_pipeline(
        StandardScaler(),
        QuantileRegressor(quantile=quantile, alpha=0.015, solver="highs"),
    )
    model.fit(values, actual)
    return model


def _cqr_adjustment(low_scores, high_scores, actual, target):
    """CQR 非一致性分数的经验分位修正量。

    下标 ceil((n+1)*p)（1 基），超过 n 时说明样本量无法在目标覆盖率下给出有限上限。
    """
    nonconformity = np.maximum(low_scores - actual, actual - high_scores)
    order = np.sort(nonconformity)
    index = math.ceil((len(order) + 1) * target)
    if index > len(order):
        return None
    return float(order[index - 1])


class WidthModel:
    """单个纸宽的校准结果。"""

    def __init__(self, width, target, training, calibration):
        self.width = width
        self.target = target
        self.training_count = len(training)
        self.calibration_count = len(calibration)
        self.status = STATUS_FINITE
        self.reasons = []
        self.minimum = None
        self.maximum = None
        self.adjustment = 0.0
        self._high = None
        self._low = None
        self._validate_and_fit(training, calibration)

    def _validate_and_fit(self, training, calibration):
        values = features(training)
        self.minimum = values.min(axis=0)
        self.maximum = values.max(axis=0)
        if self.training_count < MIN_TRAINING_PER_WIDTH:
            self._manual(f"训练样本 {self.training_count} 条，少于 {MIN_TRAINING_PER_WIDTH} 条。")
            return
        if np.all(self.maximum <= self.minimum):
            self._manual("训练特征全部缺少变化，无法稳定拟合。")
            return
        if self.calibration_count < MIN_CALIBRATION_PER_WIDTH:
            self._manual(f"校准样本 {self.calibration_count} 条，少于 {MIN_CALIBRATION_PER_WIDTH} 条。")
            return
        actual = [row["actual_m"] for row in training]
        self._high = _fit_quantile(values, actual, self.target)
        self._low = _fit_quantile(values, actual, max(0.01, 1.0 - self.target))
        cal_rows = features(calibration)
        cal_actual = np.asarray([row["actual_m"] for row in calibration], dtype=float)
        high_pred = self._high.predict(cal_rows)
        low_pred = self._low.predict(cal_rows)
        adjustment = _cqr_adjustment(low_pred, high_pred, cal_actual, self.target)
        if adjustment is None:
            self._manual("校准样本不足以支撑目标覆盖率下的有限上限。")
            return
        self.adjustment = adjustment

    def _manual(self, reason):
        self.status = STATUS_MANUAL
        self.reasons.append(reason)

    @property
    def finite(self):
        return self.status == STATUS_FINITE

    def excess_features(self, feature):
        if self.minimum is None:
            return list(FEATURE_NAMES)
        return [
            name for name, value, low, high in zip(FEATURE_NAMES, feature, self.minimum, self.maximum)
            if value < low or value > high
        ]

    def raw_quantile(self, value):
        """未取整、未加理论下限的高分位预测。"""
        return float(self._high.predict(np.asarray([value]))[0])

    def upper_limit(self, row):
        """返回 (上限米数 or None, 判定说明列表)。"""
        if not self.finite:
            return None, [f"纸宽 {self.width} mm：" + "；".join(self.reasons)]
        feature = features([row])[0]
        excess = self.excess_features(feature)
        if excess:
            return None, [f"超出 {self.width} mm 训练范围：" + "、".join(excess)]
        theoretical = row["duration_s"] * row["speed_mm_s"] / 1000.0
        bound = max(theoretical, self.raw_quantile(feature) + self.adjustment)
        return ceil_to_decimeter(bound), []

    def accept(self, acceptance_rows):
        """独立验收集上的覆盖率与 Pinball Loss。"""
        if not acceptance_rows:
            return {"sample_count": 0, "coverage_pct": None, "pinball_loss": None,
                    "status": self.status, "note": "该纸宽没有验收样本。"}
        values = features(acceptance_rows)
        observed = np.asarray([row["actual_m"] for row in acceptance_rows], dtype=float)
        if not self.finite:
            return {"sample_count": len(acceptance_rows), "coverage_pct": None,
                    "pinball_loss": None, "status": self.status,
                    "note": "未建立有限上限，验收样本全部转人工核料。"}
        predicted = np.maximum(values[:, 0], self._high.predict(values) + self.adjustment)
        coverage = float(np.mean(observed <= predicted + 1e-9)) * 100.0
        loss = float(mean_pinball_loss(observed, predicted, alpha=self.target))
        return {
            "sample_count": len(acceptance_rows),
            "coverage_pct": round(coverage, 1),
            "pinball_loss": round(loss, 4),
            "status": self.status,
            "note": f"目标覆盖率 {self.target:.2f}，实测覆盖率 {coverage:.1f}%。",
        }


def group_by_width(rows):
    groups = {}
    for row in rows:
        groups.setdefault(int(row["score_width"]), []).append(row)
    return groups


def fit_widths(training, calibration, acceptance, target):
    groups_train = group_by_width(training)
    groups_cal = group_by_width(calibration)
    groups_accept = group_by_width(acceptance)
    models = {}
    reports = []
    for width in sorted(set(groups_train) | set(groups_cal) | set(groups_accept)):
        model = WidthModel(width, target, groups_train.get(width, []), groups_cal.get(width, []))
        models[width] = model
        report = {"width_mm": width, **model.accept(groups_accept.get(width, []))}
        reports.append(report)
    return models, reports
