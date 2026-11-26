from datetime import datetime

from sqlalchemy import CheckConstraint, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, new_id, utcnow


class Roll(Base):
    """共享卷芯台账：同一 roll_id 全工坊唯一，余长仅由签发流水变动。"""

    __tablename__ = "rolls"
    __table_args__ = (
        UniqueConstraint("roll_id", name="uq_rolls_roll_id"),
        CheckConstraint("remaining_m >= 0", name="ck_rolls_remaining_non_negative"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    roll_id: Mapped[str] = mapped_column(String(120), index=True)
    width_mm: Mapped[int]
    starting_m: Mapped[float]
    remaining_m: Mapped[float]
    registered_at: Mapped[datetime] = mapped_column(default=utcnow)
