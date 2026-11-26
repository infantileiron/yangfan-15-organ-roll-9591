"""复核签发：整单原子扣料、待确认与中断重试幂等。"""
from fastapi import HTTPException
from sqlalchemy import select

from src.business.allocation import USE
from src.constants.workflow import IssueStatus
from src.models.issuance import Issuance
from src.models.base import utcnow
from src.schemas.resources import issuance_view
from src.services import inventory
from src.services.audit import record


def _eligible_rows(run, samples):
    by_id = {row["sample_id"]: row for row in run.result["rows"]}
    unknown = sorted(set(samples) - set(by_id))
    if unknown:
        raise HTTPException(422, f"签审样本不属于这次计算：{'、'.join(unknown)}。")
    chosen = [by_id[sample_id] for sample_id in dict.fromkeys(samples)]
    blocked = [f"{row['sample_id']}（{row['decision']}）" for row in chosen if row["decision"] != USE]
    if blocked:
        raise HTTPException(422, "以下曲目不能占卷签发：" + "、".join(blocked) + "。")
    return chosen


def get_or_none(db, run_id):
    return db.scalar(select(Issuance).where(Issuance.run_id == run_id))


def issue(db, run, reviewer, samples, note):
    """approve 的占卷环节。调用方已持有 Review 唯一约束保护。"""
    existing = get_or_none(db, run.id)
    if existing is not None and existing.status == IssueStatus.ISSUED.value:
        # 中断重试：首次事务已完整提交，幂等返回，不重复扣料。
        return issuance_view(existing), False
    rows = _eligible_rows(run, samples)
    snapshot, shortages = inventory.deduct(db, run.id, rows)
    if shortages:
        issuance = existing or Issuance(run_id=run.id, reviewer=reviewer, snapshot=[], note=note)
        issuance.status = IssueStatus.PENDING.value
        issuance.reviewer = reviewer
        issuance.note = note
        issuance.updated_at = utcnow()
        if existing is None:
            db.add(issuance)
        record(db, reviewer, "issuance_pending", run.id)
        return issuance_view(issuance) | {"shortages": shortages}, True
    issuance = existing or Issuance(run_id=run.id, reviewer=reviewer, note=note)
    issuance.status = IssueStatus.ISSUED.value
    issuance.reviewer = reviewer
    issuance.note = note
    issuance.snapshot = snapshot
    issuance.updated_at = utcnow()
    if existing is None:
        db.add(issuance)
    record(db, reviewer, "issuance_issued", run.id)
    return issuance_view(issuance), True


def retry(db, run, reviewer):
    existing = get_or_none(db, run.id)
    if existing is None:
        raise HTTPException(409, "该计算单尚未提交签发，无法重试。")
    if existing.status == IssueStatus.ISSUED.value:
        return issuance_view(existing), False
    # 待确认重试：以最近一次计算结果中仍可占卷的曲目重新尝试。
    review_samples = [
        row["sample_id"] for row in run.result["rows"] if row["decision"] == USE
    ]
    rows = _eligible_rows(run, review_samples)
    snapshot, shortages = inventory.deduct(db, run.id, rows)
    if shortages:
        existing.updated_at = utcnow()
        record(db, reviewer, "issuance_retry_pending", run.id)
        return issuance_view(existing) | {"shortages": shortages}, True
    existing.status = IssueStatus.ISSUED.value
    existing.snapshot = snapshot
    existing.updated_at = utcnow()
    record(db, reviewer, "issuance_retry_issued", run.id)
    return issuance_view(existing), True
