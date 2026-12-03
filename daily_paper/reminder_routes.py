from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import reminders

router = APIRouter(prefix='/api/reminders')


class ReminderRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    paper_ids: list[str] = Field(min_length=1, max_length=500)
    retry_uncertain: bool = False


@router.get('/status')
def status():
    return reminders.connection_status()


@router.get('/import')
def import_status():
    return reminders.job_status()


@router.post('/import', status_code=202)
def start_import(body: ReminderRequest):
    try:
        return reminders.start(body.paper_ids, body.retry_uncertain)
    except reminders.ReminderError as exc:
        raise HTTPException(exc.code, str(exc)) from exc
