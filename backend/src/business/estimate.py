"""按纸宽校准的用纸上限估算。"""
from .calibration import STATUS_FINITE, fit_widths
from .jobs import features, split_jobs


class WidthCalibratedEstimate:
    """每个纸宽一个独立校准模型；无有限上限的宽幅走人工核料且不占卷。"""

    def __init__(self, rows, target):
        training, calibration, acceptance, _ = split_jobs(rows)
        self.target = target
        self.models, self.acceptance = fit_widths(training, calibration, acceptance, target)

    def width_model(self, row):
        return self.models.get(int(row["score_width"]))

    def upper_limit(self, row):
        """返回 (上限米数 or None, 说明)。"""
        model = self.width_model(row)
        if model is None:
            return None, [f"纸宽 {int(row['score_width'])} mm 没有任何训练样本，转人工核料。"]
        return model.upper_limit(row)

    def validation_metrics(self):
        finite = [model for model in self.models.values() if model.finite]
        return [
            {"label": "校准纸宽数", "value": len(self.models)},
            {"label": "具备有限上限纸宽数", "value": len(finite)},
            {"label": "人工核料纸宽数", "value": len(self.models) - len(finite)},
            {"label": "目标覆盖率（%）", "value": round(self.target * 100, 1)},
        ]

    def feature_values(self, rows):
        return features(rows)
