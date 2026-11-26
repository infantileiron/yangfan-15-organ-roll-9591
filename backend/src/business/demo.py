from random import Random

ROLL_SIZES = (128, 148, 185)
TRACK_COUNTS = (20, 26, 32)

# 每个纸宽：训练 28、留出 12、验收 16，保证留出足以支撑 0.9 覆盖率的有限上限，
# 并让验收覆盖率在独立抽样下保持稳定（单条波动仅 6.25 个百分点）。
PER_WIDTH_TRAINING = 28
PER_WIDTH_CALIBRATION = 12
PER_WIDTH_ACCEPTANCE = 16


def paper_job(job_id, split, score, duration, speed, splices, tracks, width,
              roll=None, roll_width=None, remaining=None, actual=None):
    return {
        "sample_id": job_id, "split": split, "score": score, "duration_s": duration,
        "speed_mm_s": speed, "splice_count": splices, "track_count": tracks, "score_width": width,
        "roll_id": roll, "roll_width": roll_width, "remaining_m": remaining, "actual_m": actual,
    }


def _historical_rows(rng):
    rows = []
    serial = 1
    plan = (
        ("训练", PER_WIDTH_TRAINING),
        ("留出", PER_WIDTH_CALIBRATION),
        ("验收", PER_WIDTH_ACCEPTANCE),
    )
    for split, per_width in plan:
        for size, width in enumerate(ROLL_SIZES):
            tracks = TRACK_COUNTS[size]
            for _ in range(per_width):
                duration = rng.randint(90, 400)
                speed = rng.choice((32, 43, 54))
                splices = rng.randrange(9)
                actual = duration * speed / 1000 + 0.55 + splices * 0.24 + tracks * 0.025
                actual += rng.uniform(0, 1.45)
                rows.append(paper_job(
                    f"HY-{split[0]}{serial:03}", split, f"{split}曲-{serial:03}",
                    duration, speed, splices, tracks, width, actual=round(actual, 3),
                ))
                serial += 1
    return rows


def demo_rows():
    rng = Random(1514)
    rows = _historical_rows(rng)
    # 场景：
    # P01/P02 抢同一卷 R-01，P01 占后 P02 余长不足；
    # P03 宽幅不符（148 曲目分到 185 卷）；
    # P04/P07/P08 共用 R-03，验证顺序扣减；
    # P09 使用没有任何训练样本的 220mm 宽幅，整曲转人工核料且不占卷。
    pending = [
        ("街心圆舞", 150, 32, 2, 20, 128, "R-01", 128, 15.0),
        ("桥畔晨曲", 230, 43, 4, 20, 128, "R-01", 128, 15.0),
        ("纸马游行", 190, 43, 2, 26, 148, "R-02", 185, 30.0),
        ("河岸长奏", 300, 54, 5, 32, 185, "R-03", 185, 80.0),
        ("小巷行板", 220, 54, 4, 26, 148, "R-04", 148, 20.0),
        ("丝带序曲", 115, 32, 1, 26, 148, "R-04", 148, 20.0),
        ("赶集节奏", 252, 43, 5, 32, 185, "R-03", 185, 80.0),
        ("南门回响", 292, 54, 8, 32, 185, "R-03", 185, 80.0),
        ("窄巷新谱", 180, 43, 3, 28, 220, "R-05", 220, 40.0),
    ]
    rows.extend(paper_job(f"HY-P{index:02}", "待排", *values)
                for index, values in enumerate(pending, start=1))
    return rows
