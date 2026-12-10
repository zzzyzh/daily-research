"""Local API for searching archived days and deleting records before a date."""
from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from . import archive
from .config import today

router = APIRouter(prefix='/api/archive')


def _date(value, label):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise HTTPException(422, label + '格式必须为 YYYY-MM-DD')


def _before(value):
    value = _date(value, '清理日期')
    if value > today():
        raise HTTPException(422, '清理日期不能晚于今天')
    return value


@router.get('/search')
def search(q: str = '', start: str = '', end: str = ''):
    q = q.strip()
    start = start and _date(start, '开始日期')
    end = end and _date(end, '结束日期')
    if start and end and start > end:
        raise HTTPException(422, '开始日期不能晚于结束日期')
    return {**archive.search(q, start, end), 'q': q, 'start': start, 'end': end}


@router.get('/cleanup')
def preview(before: str):
    return archive.preview(_before(before))


class CleanupRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    before: str


@router.post('/cleanup')
def cleanup(body: CleanupRequest):
    before = _before(body.before)
    try:
        return archive.cleanup(before)
    except archive.Busy as exc:
        raise HTTPException(409, str(exc)) from exc
