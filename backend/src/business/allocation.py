from decimal import Decimal, ROUND_CEILING

from .jobs import features

USE = "使用现卷"
SHORT = "余长不足"
WIDTH = "换同宽纸卷"
MANUAL = "人工核料"


def registered_rolls(rows):
    rolls = {}
    for row in rows:
        position = (int(row["roll_width"]), Decimal(str(row["remaining_m"])))
        previous = rolls.setdefault(row["roll_id"], position)
        if previous != position:
            raise ValueError(f"卷芯 {row['roll_id']} 有不同的开工余量或宽幅。")
    return rolls


def allocate(candidates, model):
    rolls = registered_rolls(candidates)
    values = features(candidates)
    output = []
    for row, feature, predicted in zip(candidates, values, model.predict(values)):
        width, available = rolls[row["roll_id"]]
        need = Decimal(str(float(predicted))).quantize(Decimal("0.1"), rounding=ROUND_CEILING)
        excess = model.excess_features(feature)
        if excess:
            decision, reason = MANUAL, "超出训练范围：" + "、".join(excess)
        elif width != row["score_width"]:
            decision, reason = WIDTH, f"曲谱规定 {int(row['score_width'])} mm，现卷 {width} mm。"
        elif available < need:
            decision, reason = SHORT, f"现卷距离本曲目预算缺少 {need - available:f} 米。"
        else:
            decision, reason = USE, "同宽且剩余长度覆盖预算。"
        committed = need if decision == USE else Decimal(0)
        after = available - committed
        rolls[row["roll_id"]] = (width, after)
        output.append({
            "sample_id": row["sample_id"], "score": row["score"], "roll_id": row["roll_id"],
            "need_m": float(need), "before_m": float(available), "allocated_m": float(committed),
            "after_m": float(after), "decision": decision, "reason": reason,
        })
    return output


def roll_manifest(rows):
    rolls = {}
    exceptions = []
    for row in rows:
        roll = rolls.setdefault(row["roll_id"], {
            "roll_id": row["roll_id"], "starting_m": row["before_m"], "remaining_m": row["before_m"],
            "assigned": [],
        })
        if row["decision"] == USE:
            roll["assigned"].append({
                "sample_id": row["sample_id"], "score": row["score"], "allocated_m": row["allocated_m"],
            })
            roll["remaining_m"] = row["after_m"]
        else:
            exceptions.append({
                "sample_id": row["sample_id"], "roll_id": row["roll_id"], "decision": row["decision"],
                "reason": row["reason"],
            })
    return {"rolls": list(rolls.values()), "exceptions": exceptions}
