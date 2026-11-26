from fastapi import APIRouter, HTTPException

from src.config.settings import Session
from src.constants.workflow import Stage
from src.services import inventory
from src.services.runs import require

from .allocation import roll_manifest

router = APIRouter(prefix="/domain", tags=["卷纸备料"])


@router.get("/roll-allocation/{run_id}")
def roll_allocation(run_id: str):
    with Session() as db:
        run = require(db, run_id)
        if run.status != Stage.SUCCEEDED.value:
            raise HTTPException(409, "备料估算完成后才能生成卷芯分配单。")
        return {"run_id": run_id, **roll_manifest(run.result["rows"]),
                "acceptance": run.result.get("acceptance", [])}


@router.get("/rolls")
def rolls():
    with Session() as db:
        return {"rolls": inventory.list_rolls(db)}


@router.get("/roll-ledger")
def roll_ledger(run_id: str | None = None):
    with Session() as db:
        return {"entries": inventory.list_ledger(db, run_id)}
