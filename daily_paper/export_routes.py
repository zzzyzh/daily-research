from typing import Literal, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from . import config
from .markdown_export import NoExportData, export_day, export_path


router = APIRouter()
ExportKind = Literal['papers', 'ideas']


@router.post('/api/export/markdown')
def save_markdown(kind: ExportKind, day: Optional[str] = None):
    try:
        return export_day(config.today() if day is None else day, kind)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except NoExportData as exc:
        raise HTTPException(404, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(500, '未能写入 Markdown 文件，请检查导出目录是否可写') from exc


@router.get('/api/export/markdown')
def download_markdown(kind: ExportKind, day: Optional[str] = None):
    try:
        path = export_path(config.today() if day is None else day, kind)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if path.is_symlink() or not path.is_file():
        raise HTTPException(404, '所选日期的 Markdown 文件尚未导出')
    return FileResponse(path, media_type='text/markdown; charset=utf-8', filename=path.name)
