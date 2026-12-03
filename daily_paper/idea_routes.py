"""Local API for generating, inspecting and resuming daily research proposals."""
import threading
from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from . import ideas, store
from .config import settings, today

router = APIRouter(prefix='/api/ideas')
_lock = threading.Lock()
_job = {'running': False, 'day': '', 'message': '等待生成', 'error': '', 'result': None}


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    day: str = ''
    force: bool = False


def _day(value):
    value = value or today()
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value or value > today():
            raise ValueError
    except ValueError:
        raise HTTPException(422, '请选择今天或以前的有效日期，格式为 YYYY-MM-DD。')
    return value


@router.get('/status')
def status():
    with _lock:
        return dict(_job)


@router.get('')
def get_ideas(day: str = ''):
    return {'record': store.get_kv('ideas:' + _day(day)), 'job': status()}


def _update(**fields):
    with _lock:
        _job.update(fields)


def _run(day, config, sources, signature, checkpoint):
    try:
        record = ideas.generate(day, config, sources, signature, checkpoint, lambda msg: _update(message=msg))
        _update(running=False, message='想法已评审并导出 Markdown', error='',
                result={'day': day, 'count': len(record['ideas']), 'export': record['export']})
    except ideas.IdeaError as exc:
        _update(running=False, message='想法任务未完成', error=str(exc), result=None)
    except Exception:
        _update(running=False, message='想法任务未完成', error='处理或保存本地记录失败，可重试。', result=None)


@router.post('')
def start(body: GenerateRequest):
    from . import workflow
    if workflow.is_running():
        raise HTTPException(409, '完整流程正在运行，Idea 会在论文检索后自动处理。')
    day = _day(body.day)
    with _lock:
        if _job['running']:
            raise HTTPException(409, f'{_job["day"]} 的想法任务正在运行。')
        config = settings()
        try:
            sources, signature, record, checkpoint = ideas.prepare(day, config)
        except ideas.IdeaError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not body.force and not checkpoint and record and record.get('input_signature') == signature:
            _job.update(running=False, day=day, message='已读取缓存的想法', error='',
                        result={'day': day, 'count': len(record['ideas']), 'export': record.get('export')})
            return {'started': False, 'cached': True, 'day': day, 'record': record, 'job': dict(_job)}
        _job.update(running=True, day=day, message='准备继续处理已保存的进度' if checkpoint else '准备生成候选想法',
                    error='', result=None)
        try:
            threading.Thread(target=_run, args=(day, config, sources, signature, checkpoint), daemon=True).start()
        except RuntimeError as exc:
            _job.update(running=False, message='任务未启动', error='无法启动后台任务。')
            raise HTTPException(503, _job['error']) from exc
        return {'started': True, 'cached': False, 'day': day, 'record': record, 'job': dict(_job)}
