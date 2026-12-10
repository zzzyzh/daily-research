from datetime import date
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict
from .config import today
from . import workflow

router = APIRouter(prefix='/api/workflow')


class WorkflowRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    day: str = ''
    repair: bool = False


def valid_day(value):
    value = value or today()
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value or value > today():
            raise ValueError()
    except ValueError:
        raise HTTPException(422, '请选择今天或以前的日期，格式为 YYYY-MM-DD。')
    return value


@router.get('')
def status(day: str = ''):
    return workflow.status(valid_day(day) if day else None)


@router.post('')
def start(body: WorkflowRequest):
    try:
        return workflow.start(valid_day(body.day), repair=body.repair)
    except (workflow.WorkflowBusy, workflow.NothingToRepair) as error:
        raise HTTPException(409, str(error)) from error
