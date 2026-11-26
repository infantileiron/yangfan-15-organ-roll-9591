from datetime import datetime

from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, new_id, utcnow


class RollLedgerEntry(Base):
    """卷芯扣减流水。(run_id, sample_id) 唯一是“不重复扣料”的硬约束。"""

    __tablename__ = "roll_ledger"
    __table_args__ = (
        UniqueConstraint("run_id", "sample_id", name="uq_ledger_run_sample"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    sample_id: Mapped[str] = mapped_column(String(120))
    roll_id: Mapped[str] = mapped_column(String(120), index=True)
    width_mm: Mapped[int]
    upper_limit_m: Mapped[float]
    before_m: Mapped[float]
    after_m: Mapped[float]
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Issuance(Base):
    """每个计算单至多一条签发记录；pending_confirmation 可重试，issued 幂等返回。"""

    __tablename__ = "issuances"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_issuances_run"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    status: Mapped[str] = mapped_column(String(30), index=True)
    reviewer: Mapped[str] = mapped_column(String(160))
    snapshot: Mapped[list] = mapped_column(JSON)
    note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
