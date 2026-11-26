import logging

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import func, select

from src.business.profile import PROFILE
from src.config.settings import Session, redis
from src.constants.workflow import IssueStatus, Stage
from src.models.issuance import Issuance, RollLedgerEntry
from src.models.review import Review
from src.models.run import Run
from src.schemas.resources import run_view
from src.services import datasets
from src.services.audit import record

WAKE_KEY = "workbench:wake"
logger = logging.getLogger(__name__)


def require(db, run_id):
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "计算单不存在。")
    return run


def list_runs():
    with Session() as db:
        return [run_view(run) for run in db.scalars(select(Run).order_by(Run.created_at.desc(), Run.id.desc()))]


def submit(body, actor):
    control = PROFILE["parameter"]
    if not control["min"] <= body.parameter <= control["max"]:
        raise HTTPException(422, f"「{control['label']}」超出允许范围。")
    with Session.begin() as db:
        datasets.require(db, body.dataset_id)
        run = Run(dataset_id=body.dataset_id, label=body.label, parameter=body.parameter, actor=actor)
        db.add(run)
        db.flush()
        record(db, actor, "run_queued", run.id)
        response = run_view(run)
    _wake(response["id"])
    return response


def recalculate(run_id, actor, dataset_id=None):
    """补录实耗后的重算入口：已签发占卷的单不允许重算，占卷米数照旧。"""
    with Session.begin() as db:
        run = require(db, run_id)
        issuance = db.scalar(select(Issuance).where(Issuance.run_id == run_id))
        if issuance is not None and issuance.status == IssueStatus.ISSUED.value:
            raise HTTPException(409, "该计算单已签发并占卷，米数照旧，不能按新数据重算。")
        # 待确认/暂缓单没有实际扣料：清理旧签审与空签发记录，使重算结果可重新签审。
        ledger_count = db.scalar(
            select(func.count()).select_from(RollLedgerEntry).where(RollLedgerEntry.run_id == run_id))
        if ledger_count:
            raise HTTPException(409, "该计算单已有占卷流水，不能重算。")
        old_review = db.scalar(select(Review).where(Review.run_id == run_id))
        if old_review is not None:
            db.delete(old_review)
        if issuance is not None:
            db.delete(issuance)
        if dataset_id is not None:
            datasets.require(db, dataset_id)
            run.dataset_id = dataset_id
        run.status = Stage.QUEUED.value
        run.result = None
        run.artifact = None
        run.error = None
        run.lease = None
        run.attempts = 0
        run.started_at = None
        run.finished_at = None
        record(db, actor, "run_recalculated", run.id)
        response = run_view(run)
    _wake(response["id"])
    return response


def _wake(run_id):
    try:
        with redis.pipeline() as commands:
            commands.lpush(WAKE_KEY, run_id)
            commands.ltrim(WAKE_KEY, 0, 99)
            commands.execute()
    except RedisError:
        logger.warning("Redis wake signal failed for %s. Worker will poll the database.", run_id)
