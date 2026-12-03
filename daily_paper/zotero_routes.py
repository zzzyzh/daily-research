"""Batch import of archived papers into the local Zotero desktop client."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import zotero

router = APIRouter(prefix='/api/zotero')


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    paper_ids: list[str] = Field(min_length=1, max_length=500)
    target_id: str = Field(pattern=r'^[CL][1-9][0-9]*$')
    retry_uncertain: bool = False


@router.get('/status')
def status():
    return zotero.connection_status()


@router.get('/import')
def import_status():
    return zotero.job_status()


@router.post('/import', status_code=202)
def start_import(body: ImportRequest):
    try:
        return zotero.start(body.paper_ids, body.target_id, body.retry_uncertain)
    except zotero.ZoteroError as exc:
        raise HTTPException(exc.code, str(exc)) from exc
