import numpy as np
from sklearn.linear_model import QuantileRegressor
from sklearn.metrics import mean_pinball_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .jobs import FEATURE_NAMES, features


class PaperEstimate:
    def __init__(self, training, quantile):
        values = features(training)
        self.minimum = values.min(axis=0)
        self.maximum = values.max(axis=0)
        if np.any(self.maximum <= self.minimum):
            raise ValueError("训练曲谱的走纸长度、接带数和孔道数各需至少两个不同取值。")
        self.quantile = quantile
        self.model = make_pipeline(StandardScaler(), QuantileRegressor(
            quantile=quantile, alpha=0.015, solver="highs"
        ))
        self.model.fit(values, [row["actual_m"] for row in training])

    def predict(self, values):
        return np.maximum(values[:, 0], self.model.predict(values))

    def validate(self, holdout):
        observed = np.asarray([row["actual_m"] for row in holdout])
        predicted = self.predict(features(holdout))
        return [
            {"label": "留出工单数", "value": len(holdout)},
            {"label": "留出 Pinball Loss（米）",
             "value": round(float(mean_pinball_loss(observed, predicted, alpha=self.quantile)), 4)},
            {"label": "留出覆盖率（%）", "value": round(float(np.mean(observed <= predicted)) * 100, 1)},
        ]

    def excess_features(self, values):
        return [name for name, value, low, high in zip(FEATURE_NAMES, values, self.minimum, self.maximum)
                if value < low or value > high]
