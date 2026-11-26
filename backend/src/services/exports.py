from fastapi import HTTPException
from fastapi.responses import FileResponse, Response
from sqlalchemy import select

from src.business.profile import PROFILE
from src.config.settings import ARTIFACTS, Session
from src.constants.workflow import IssueStatus
from src.models.issuance import Issuance
from src.services import runs
from src.utils.csv_data import render_csv

HANDOFF_COLUMNS = [
    ("sample_id", "曲谱工单"),
    ("score", "曲目名"),
    ("score_width_mm", "曲谱宽幅 毫米"),
    ("roll_id", "卷芯编号"),
    ("roll_width_mm", "卷芯宽幅 毫米"),
    ("need_m", "签单时校准上限 米"),
    ("before_m", "扣减前余长 米"),
    ("allocated_m", "本次占卷 米"),
    ("after_m", "扣减后余长 米"),
    ("reviewer", "签发人"),
    ("issued_at", "签发时间"),
]
HANDOFF_KEYS = [key for key, _ in HANDOFF_COLUMNS]


def result_keys():
    return [column["key"] for column in PROFILE["result_columns"]]


def download(run_id):
    with Session() as db:
        run = runs.require(db, run_id)
        if not run.artifact:
            raise HTTPException(409, "计算完成后才能导出。")
        path = ARTIFACTS / run.artifact
        if not path.is_file():
            raise HTTPException(409, "找不到导出产物，请创建新的计算单。")
        return FileResponse(path, media_type="text/csv; charset=utf-8", filename=f"{run_id}-analysis.csv")


def signed_download(run_id):
    with Session() as db:
        runs.require(db, run_id)
        issuance = db.scalar(select(Issuance).where(Issuance.run_id == run_id))
        if issuance is None or issuance.status != IssueStatus.ISSUED.value:
            raise HTTPException(409, "完成签发占卷后才能下载领料单；待确认单请先重试成功。")
        issued_at = issuance.updated_at.isoformat()
        rows = [
            {**row, "reviewer": issuance.reviewer, "issued_at": issued_at}
            for row in issuance.snapshot
        ]
        contents = render_csv(
            rows, HANDOFF_KEYS, protect=True,
            headers={key: label for key, label in HANDOFF_COLUMNS},
        )
        return Response(
            "﻿" + contents,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{run_id}-handoff.csv"'},
        )
