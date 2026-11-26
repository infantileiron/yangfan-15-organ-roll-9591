from .allocation import USE, allocate
from .estimate import WidthCalibratedEstimate


def analyze(rows, parameter):
    estimate = WidthCalibratedEstimate(rows, parameter)
    allocated = allocate(
        [row for row in rows if row["split"] == "待排"], estimate
    )
    used = sum(row["decision"] == USE for row in allocated)
    manual = sum(row["decision"] == "人工核料" for row in allocated)
    return {
        "summary": (
            f"{len(allocated)} 条待排曲谱，{used} 条可按校准上限占用同宽余卷，"
            f"{manual} 条因样本不足或超范围转人工核料（不占卷）。"
        ),
        "metrics": estimate.validation_metrics(),
        "acceptance": estimate.acceptance,
        "rows": allocated,
        "notes": [
            "用纸上限按纸宽分别校准；训练、留出、验收使用各自独立实耗。",
            "纸宽样本不足以给出目标覆盖率下的有限上限时，该宽幅曲目转人工核料，不占用卷芯。",
            "分析结果仅为顺序模拟；真实余长在复核员签发时按行锁原子扣减，并发抢卷按各自上限判定。",
            "签发时任一曲目分不到同宽余长，整单转待确认，不扣任何一卷。",
        ],
    }
