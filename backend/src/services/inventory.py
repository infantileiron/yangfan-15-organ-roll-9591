"""共享卷芯台账：导入登记、签发行锁扣减与流水查询。"""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.models.issuance import RollLedgerEntry
from src.models.roll import Roll


def register_rolls(db, candidates):
    """从待排工单幂等登记卷芯。

    只增不改：已登记卷芯的宽幅冲突直接拒绝；开工余量以首次登记为准，
    已占米数只能通过签发流水变动。
    """
    declared = {}
    for row in candidates:
        key = row["roll_id"]
        position = (int(row["roll_width"]), float(row["remaining_m"]))
        if key in declared and declared[key] != position:
            raise HTTPException(422, f"卷芯 {key} 在本批数据中登记了不同的宽幅或开工余量。")
        declared[key] = position

    for roll_id, (width, remaining) in declared.items():
        existing = db.scalar(select(Roll).where(Roll.roll_id == roll_id).with_for_update())
        if existing is None:
            db.add(Roll(roll_id=roll_id, width_mm=width, starting_m=remaining, remaining_m=remaining))
        elif existing.width_mm != width:
            raise HTTPException(
                422,
                f"卷芯 {roll_id} 已登记宽幅 {existing.width_mm} mm，与本次 {width} mm 冲突。",
            )


def list_rolls(db):
    return [
        {
            "roll_id": roll.roll_id,
            "width_mm": roll.width_mm,
            "starting_m": roll.starting_m,
            "remaining_m": roll.remaining_m,
        }
        for roll in db.scalars(select(Roll).order_by(Roll.width_mm, Roll.roll_id))
    ]


def list_ledger(db, run_id=None):
    statement = select(RollLedgerEntry).order_by(RollLedgerEntry.created_at, RollLedgerEntry.id)
    if run_id:
        statement = statement.where(RollLedgerEntry.run_id == run_id)
    return [
        {
            "run_id": entry.run_id,
            "sample_id": entry.sample_id,
            "roll_id": entry.roll_id,
            "width_mm": entry.width_mm,
            "upper_limit_m": entry.upper_limit_m,
            "before_m": entry.before_m,
            "after_m": entry.after_m,
            "idempotency_key": entry.idempotency_key,
        }
        for entry in db.scalars(statement)
    ]


def deduct(db, run_id, selected_rows):
    """在一个事务内按上限原子扣减同宽余长。

    全部可满足才扣；任一分不到由调用方判定为整单待确认（本函数不做部分扣减）。
    依赖 (run_id, sample_id) 唯一约束保证中断重试不重复扣料。
    """
    roll_ids = sorted({row["roll_id"] for row in selected_rows})
    locked = {
        roll.roll_id: roll
        for roll in db.scalars(select(Roll).where(Roll.roll_id.in_(roll_ids)).with_for_update())
    }
    missing = sorted(set(roll_ids) - set(locked))
    if missing:
        raise HTTPException(409, f"卷芯未登记：{'、'.join(missing)}。")

    plan = []
    shortages = []
    for row in selected_rows:
        roll = locked[row["roll_id"]]
        need = float(row["need_m"])
        if roll.width_mm != int(row["score_width_mm"]):
            shortages.append(
                f"{row['sample_id']} 宽幅不符：曲谱 {row['score_width_mm']} mm，卷芯 {roll.width_mm} mm。"
            )
        elif roll.remaining_m + 1e-9 < need:
            shortages.append(
                f"{row['sample_id']} 需要 {need:.1f} 米，卷芯 {roll.roll_id} 仅余 {roll.remaining_m:.1f} 米。"
            )
        else:
            plan.append((roll, row, need))

    if shortages:
        return None, shortages

    snapshot = []
    for roll, row, need in plan:
        before = roll.remaining_m
        roll.remaining_m = round(before - need, 4)
        entry = RollLedgerEntry(
            run_id=run_id,
            sample_id=row["sample_id"],
            roll_id=roll.roll_id,
            width_mm=roll.width_mm,
            upper_limit_m=need,
            before_m=before,
            after_m=roll.remaining_m,
            idempotency_key=f"{run_id}:{row['sample_id']}",
        )
        db.add(entry)
        snapshot.append({
            "sample_id": row["sample_id"],
            "score": row["score"],
            "score_width_mm": row["score_width_mm"],
            "roll_id": roll.roll_id,
            "roll_width_mm": roll.width_mm,
            "need_m": need,
            "before_m": before,
            "allocated_m": need,
            "after_m": roll.remaining_m,
        })
    try:
        db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "该计算单已产生扣料流水，请勿重复签发。") from exc
    return snapshot, []
