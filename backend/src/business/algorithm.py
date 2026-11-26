from .allocation import USE, allocate
from .estimate import PaperEstimate
from .jobs import split_jobs


def analyze(rows, parameter):
    training, holdout, candidates = split_jobs(rows)
    estimate = PaperEstimate(training, parameter)
    allocated = allocate(candidates, estimate)
    used = sum(row["decision"] == USE for row in allocated)
    return {
        "summary": f"{len(allocated)} 条待排曲谱，{used} 条可以使用指定余卷。",
        "metrics": estimate.validate(holdout),
        "rows": allocated,
        "notes": [
            "按待排工单在文件中的先后顺序扣减卷芯余量。",
            "超训练范围的曲目保留预算供人工参考，并不占用当前卷芯。",
        ],
    }
