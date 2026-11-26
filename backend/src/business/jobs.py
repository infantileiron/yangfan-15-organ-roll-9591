import numpy as np

FEATURE_NAMES = ("理论走纸米数", "接带数", "孔道数")
SPLITS = ("训练", "留出", "验收", "待排")
HISTORICAL_SPLITS = ("训练", "留出", "验收")


def features(rows):
    return np.asarray([
        [row["duration_s"] * row["speed_mm_s"] / 1000, row["splice_count"], row["track_count"]]
        for row in rows], dtype=float)


def split_jobs(rows):
    grouped = {split: [row for row in rows if row["split"] == split] for split in SPLITS}
    training, calibration, acceptance, candidates = (grouped[split] for split in SPLITS)
    if len(training) < 30 or len(calibration) < 12 or not candidates:
        raise ValueError("至少需要 30 个训练、12 个留出行和 1 个待排工单。")
    unknown = sorted({row["split"] for row in rows} - set(SPLITS))
    if unknown:
        raise ValueError(f"未知工单分组：{'、'.join(unknown)}。")
    for row in rows:
        if any(not float(row[field]).is_integer() for field in ("splice_count", "track_count", "score_width")):
            raise ValueError(f"工单 {row['sample_id']} 的接带数、孔道数和目标宽幅必须为整数。")
    for row in training + calibration + acceptance:
        minimum = row["duration_s"] * row["speed_mm_s"] / 1000
        if row["actual_m"] is None or row["actual_m"] < minimum - 1e-6:
            raise ValueError(f"工单 {row['sample_id']} 的实耗须大于或等于理论走纸长度。")
    for row in candidates:
        if any(row[field] is None for field in ("roll_id", "roll_width", "remaining_m")):
            raise ValueError(f"待排工单 {row['sample_id']} 缺少卷芯、宽幅或开工余长。")
        if not float(row["roll_width"]).is_integer():
            raise ValueError(f"工单 {row['sample_id']} 的实测卷宽必须为整数。")
    return training, calibration, acceptance, candidates
