"""分析期的卷芯台账（内存快照）。

真实扣料只发生在签发事务（services/inventory.py）；分析阶段用快照模拟顺序分配，
给出处置建议，不产生任何持久化占用。
"""
from dataclasses import dataclass


@dataclass
class RollState:
    roll_id: str
    width_mm: int
    starting_m: float
    remaining_m: float


class RollLedger:
    def __init__(self, rolls):
        self._rolls = {roll.roll_id: roll for roll in rolls}

    @classmethod
    def from_candidates(cls, candidates):
        rolls = {}
        for row in candidates:
            roll_id = row["roll_id"]
            width = int(row["roll_width"])
            remaining = float(row["remaining_m"])
            current = rolls.get(roll_id)
            if current is None:
                rolls[roll_id] = RollState(roll_id, width, remaining, remaining)
            elif (current.width_mm, current.starting_m) != (width, remaining):
                raise ValueError(f"卷芯 {roll_id} 在数据中登记了不同的宽幅或开工余量。")
        return cls(list(rolls.values()))

    def get(self, roll_id):
        return self._rolls.get(roll_id)

    def all(self):
        return list(self._rolls.values())

    def can_take(self, roll_id, width_mm, need):
        roll = self.get(roll_id)
        return roll is not None and roll.width_mm == width_mm and roll.remaining_m + 1e-9 >= need

    def take(self, roll_id, need):
        roll = self._rolls[roll_id]
        before = roll.remaining_m
        roll.remaining_m = round(before - need, 4)
        return before, roll.remaining_m
