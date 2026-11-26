"""待排曲目处置：按各自校准上限核对同宽余卷，顺序模拟扣减。"""
from .inventory import RollLedger

USE = "使用现卷"
SHORT = "余长不足"
WIDTH = "换同宽纸卷"
MANUAL = "人工核料"

# 可进入签发占卷的唯一处置；其余处置一律不占卷。
OCCUPY_DECISIONS = {USE}


def allocate(candidates, estimate):
    """返回每条待排曲目的处置与上限明细。

    estimate 为 WidthCalibratedEstimate；上限缺失（样本不足/超范围）转人工核料且不占卷。
    """
    ledger = RollLedger.from_candidates(candidates)
    output = []
    for row in candidates:
        width = int(row["score_width"])
        need, limit_notes = estimate.upper_limit(row)
        roll = ledger.get(row["roll_id"])
        roll_width = roll.width_mm if roll else int(row["roll_width"])
        before = roll.remaining_m if roll else float(row["remaining_m"])

        if need is None:
            decision, reason = MANUAL, "；".join(limit_notes)
        elif roll_width != width:
            decision, reason = WIDTH, f"曲谱规定 {width} mm，现卷 {roll_width} mm，需换同宽纸卷。"
        elif not ledger.can_take(row["roll_id"], width, need):
            gap = round(need - before, 4)
            decision, reason = SHORT, f"同宽余卷距离本曲目上限缺少 {gap:.1f} 米，整单签发时将转待确认。"
        else:
            decision, reason = USE, "同宽且剩余长度覆盖校准上限。"

        committed = need if decision == USE else 0.0
        if decision == USE:
            before, after = ledger.take(row["roll_id"], need)
        else:
            after = before
        output.append({
            "sample_id": row["sample_id"],
            "score": row["score"],
            "score_width_mm": width,
            "roll_id": row["roll_id"],
            "roll_width_mm": roll_width,
            "need_m": need if need is not None else None,
            "before_m": round(float(before), 4),
            "allocated_m": float(committed),
            "after_m": round(float(after), 4),
            "decision": decision,
            "reason": reason,
        })
    return output


def roll_manifest(rows):
    """按卷芯汇总分析期模拟分配，供工位核对；真实余长以 DB 台账为准。"""
    rolls = {}
    exceptions = []
    for row in rows:
        roll = rolls.setdefault(row["roll_id"], {
            "roll_id": row["roll_id"],
            "roll_width_mm": row["roll_width_mm"],
            "starting_m": row["before_m"],
            "remaining_m": row["before_m"],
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
