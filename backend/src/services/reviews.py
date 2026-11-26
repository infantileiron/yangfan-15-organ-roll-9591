from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.config.settings import Session
from src.constants.workflow import Decision, IssueStatus, Stage
from src.models.issuance import Issuance
from src.models.review import Review
from src.schemas.resources import issuance_view, review_view
from src.services import issuance as issuance_service
from src.services import runs
from src.services.audit import record


def lookup(db, run_id):
    return db.scalar(select(Review).where(Review.run_id == run_id))


def list_reviews():
    with Session() as db:
        return [review_view(review) for review in db.scalars(select(Review).order_by(Review.created_at.desc()))]


def sign(run_id, body, reviewer):
    with Session.begin() as db:
        run = runs.require(db, run_id)
        if run.status != Stage.SUCCEEDED.value:
            raise HTTPException(409, "计算成功后才能签审。")
        existing_review = lookup(db, run_id)
        if existing_review is not None:
            raise HTTPException(409, "此计算单已有交接决定。")
        valid = {row["sample_id"] for row in run.result["rows"]}
        samples = list(dict.fromkeys(body.samples))
        if set(samples) - valid:
            raise HTTPException(422, "签审样本不属于这次计算。")

        if body.decision == Decision.HOLD:
            if not samples:
                raise HTTPException(422, "暂缓交接也需要勾选相关结果。")
            review = Review(
                run_id=run_id, decision=body.decision.value, issue_status=None,
                samples=samples, note=body.note, reviewer=reviewer,
            )
            db.add(review)
            record(db, reviewer, "review_hold", run_id)
            try:
                db.flush()
            except IntegrityError as exc:
                raise HTTPException(409, "此计算单已有交接决定。") from exc
            return review_view(review)

        if not samples:
            raise HTTPException(422, "签发至少需要勾选一条可占卷结果。")
        review = Review(
            run_id=run_id, decision=body.decision.value,
            issue_status=IssueStatus.PENDING.value,
            samples=samples, note=body.note, reviewer=reviewer,
        )
        db.add(review)
        view, changed = issuance_service.issue(db, run, reviewer, samples, body.note)
        review.issue_status = view["status"]
        record(db, reviewer, "review_approve", run_id)
        try:
            db.flush()
        except IntegrityError as exc:
            raise HTTPException(409, "此计算单已有交接决定。") from exc
        return {"review": review_view(review), "issuance": view, "changed": changed}


def retry_issuance(run_id, reviewer):
    with Session.begin() as db:
        run = runs.require(db, run_id)
        review = lookup(db, run_id)
        if review is None or review.decision != Decision.APPROVE.value:
            raise HTTPException(409, "只有已签发决定的计算单才能重试占卷。")
        view, changed = issuance_service.retry(db, run, reviewer)
        review.issue_status = view["status"]
        db.flush()
        return {"review": review_view(review), "issuance": view, "changed": changed}


def issuance_detail(run_id):
    with Session() as db:
        issuance = db.scalar(select(Issuance).where(Issuance.run_id == run_id))
        if issuance is None:
            raise HTTPException(404, "该计算单暂无签发记录。")
        return issuance_view(issuance)
