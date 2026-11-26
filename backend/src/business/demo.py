from random import Random

ROLL_SIZES = (128, 148, 185)
TRACK_COUNTS = (20, 26, 32)


def paper_job(job_id, split, score, duration, speed, splices, tracks, width,
              roll=None, roll_width=None, remaining=None, actual=None):
    return {
        "sample_id": job_id, "split": split, "score": score, "duration_s": duration,
        "speed_mm_s": speed, "splice_count": splices, "track_count": tracks, "score_width": width,
        "roll_id": roll, "roll_width": roll_width, "remaining_m": remaining, "actual_m": actual,
    }


def demo_rows():
    rng = Random(1514)
    rows = []
    for index in range(120):
        duration, speed, splices = rng.randint(90, 400), rng.choice((32, 43, 54)), rng.randrange(9)
        size = rng.randrange(3)
        tracks = TRACK_COUNTS[size]
        actual = duration * speed / 1000 + 0.55 + splices * 0.24 + tracks * 0.025
        actual += rng.uniform(0, 1.45)
        rows.append(paper_job(f"HY-H{index + 1:03}", "训练" if index < 96 else "留出",
                              f"历史重制曲-{index + 1:03}", duration, speed, splices, tracks,
                              ROLL_SIZES[size], actual=round(actual, 3)))
    pending = [
        ("街心圆舞", 150, 32, 2, 20, 128, "R-01", 128, 15.0),
        ("桥畔晨曲", 230, 43, 4, 20, 128, "R-01", 128, 15.0),
        ("纸马游行", 190, 43, 2, 26, 148, "R-02", 185, 30.0),
        ("河岸长奏", 720, 54, 5, 32, 185, "R-03", 185, 80.0),
        ("小巷行板", 220, 54, 4, 26, 148, "R-04", 148, 31.5),
        ("丝带序曲", 115, 32, 1, 26, 148, "R-04", 148, 31.5),
        ("赶集节奏", 252, 43, 5, 32, 185, "R-03", 185, 80.0),
        ("南门回响", 292, 54, 8, 32, 185, "R-03", 185, 80.0),
    ]
    rows.extend(paper_job(f"HY-P{index:02}", "待排", *values)
                for index, values in enumerate(pending, start=1))
    return rows
