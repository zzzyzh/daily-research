"""A persistent, sequential daily retrieval → ideas → Markdown workflow."""
import copy
import fcntl
import threading
from datetime import datetime, timezone

from . import service, ideas, store, usage
from .config import DATA, settings
from .markdown_export import export_day, export_ideas_record

_lock = threading.RLock()
_current = {'running': False, 'status': 'idle', 'day': '', 'steps': [], 'run_id': ''}


class WorkflowBusy(RuntimeError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def _save_locked():
    _current['updated_at'] = now()
    store.put_kv('workflow:' + _current['day'], _current)
    store.put_kv('workflow-latest', _current['day'])


def _update(**values):
    with _lock:
        _current.update(values)
        _save_locked()


def _step(stage, status, message):
    with _lock:
        for item in _current['steps']:
            if item['id'] == stage:
                item.update(status=status, message=message)
        _current.update(stage_id=stage, message=message)
        _save_locked()


def is_running():
    with _lock:
        return bool(_current.get('running'))


def status(day=None):
    with _lock:
        if not day or day == _current.get('day'):
            result = copy.deepcopy(_current)
        else:
            result = store.get_kv('workflow:' + day) or {'day': day, 'running': False, 'status': 'idle', 'steps': [], 'run_id': ''}
    result['usage'] = usage.snapshot(result.get('run_id', ''))
    return result


def recover():
    """A restarted service reports interrupted work; it never invents a completion."""
    global _current
    day = store.get_kv('workflow-latest')
    if not day:
        with _lock:
            _current = {'running': False, 'status': 'idle', 'day': '', 'steps': [], 'run_id': ''}
        return
    with _lock:
        _current = store.get_kv('workflow:' + day) or {'running': False, 'status': 'idle', 'day': day, 'steps': [], 'run_id': ''}
        if _current.get('running'):
            _current.update(running=False, status='interrupted', message='服务已重启，上次流程未完成。可重新运行并复用有效的 Idea 检查点。', error='上次流程被中断')
            for item in _current['steps']:
                if item['status'] == 'running':
                    item.update(status='failed', message='服务重启，阶段未完成')
            _save_locked()


def _wait_for_existing_work():
    # Finish existing manual work before taking a fresh, consistent daily snapshot.
    from .idea_routes import status as idea_status
    while service.job.get('running') or service.lock.locked() or idea_status().get('running'):
        _step('papers', 'running', '等待当前检索或 Idea 任务结束，然后继续完整流程')
        threading.Event().wait(1)


def _source_warnings(report):
    warnings = list(report.get('warnings', []))
    for source, value in report.get('sources', {}).items():
        if value.get('status') == 'error':
            warnings.append(source + ' 来源未成功，本次继续使用其余成功来源。')
        if value.get('truncated'):
            warnings.append(source + ' 达到抓取上限，请在设置中调整范围或上限。')
    return warnings


def _execute(day, guard):
    errors = []
    exports = {}
    record = None
    try:
        with usage.track(_current['run_id']):
            usage.set_stage('papers')
            _wait_for_existing_work()
            _step('papers', 'running', '正在检索论文并计算研究相关性')
            report = service.synchronize(day, on_progress=lambda message: _step('papers', 'running', message))
            if report is None:
                raise RuntimeError('另一个进程正在同步，请结束后重新运行完整流程。')
            warnings = _source_warnings(report)
            _update(warnings=warnings, paper_count=report.get('count', 0))
            if report.get('status') == 'error' or report.get('ranking', {}).get('method') == 'failed':
                raise RuntimeError('论文检索或排序未成功。请查看每日归档中的来源详情后重试。')
            count = len(store.papers_for(day))
            _update(paper_count=count)
            _step('papers', 'warning' if warnings else 'done', f'已整理 {count} 篇论文' + ('，部分来源有提示' if warnings else ''))
            if not count:
                _step('ideas', 'skipped', '当天没有论文，无需生成 Idea')
                _step('export', 'skipped', '没有可导出的论文或 Idea')
                _update(status='completed_with_warnings', warnings=warnings + ['当天没有可用论文'], message='流程结束，当天没有可用论文。')
                return

            usage.set_stage('ideas')
            _step('ideas', 'running', '正在为重点研究方向准备 Idea 材料')
            try:
                config = settings()
                sources, signature, previous, checkpoint = ideas.prepare(day, config)
                if not checkpoint and previous and previous.get('input_signature') == signature:
                    record = previous
                    _step('ideas', 'done', f'复用 {len(record["ideas"])} 个已完成的 Idea，本阶段未调用模型')
                else:
                    record = ideas.generate(day, config, sources, signature, checkpoint,
                                            lambda message: _step('ideas', 'running', message), export_markdown=False)
                    _step('ideas', 'done', f'已生成并审阅 {len(record["ideas"])} 个 Idea')
                _update(idea_count=len(record['ideas']))
            except ideas.IdeaError as error:
                errors.append(str(error))
                _step('ideas', 'failed', str(error))
            except Exception:
                errors.append('Idea 处理失败，可重试并复用已保存的检查点。')
                _step('ideas', 'failed', errors[-1])

            usage.set_stage('export')
            _step('export', 'running', '正在导出论文 Markdown')
            try:
                exports['papers'] = export_day(day, 'papers')
            except Exception:
                errors.append('论文 Markdown 写入失败，请检查导出目录。')
            if record is not None:
                _step('export', 'running', '正在导出 Idea Markdown')
                try:
                    exports['ideas'] = export_ideas_record(record)
                    record['export'] = exports['ideas']
                    store.put_kv('ideas:' + day, record)
                except Exception:
                    errors.append('Idea Markdown 写入失败，已生成的 Idea 仍可在网页读取。')
            _update(exports=exports)
            if len(exports) == 2:
                _step('export', 'done', '论文与 Idea 两份 Markdown 已保存')
            elif exports:
                _step('export', 'warning', '已保存论文 Markdown；Idea 或其导出尚未完成')
            else:
                _step('export', 'failed', '未能完成 Markdown 导出')
            if errors:
                _update(status='error', error='；'.join(errors), message='流程未全部完成，已保存成功阶段的结果。')
            else:
                _update(status='completed_with_warnings' if warnings else 'completed',
                        message='论文检索、Idea 提取和 Markdown 导出已全部完成。')
    except Exception as error:
        message = str(error) if isinstance(error, RuntimeError) else '流程执行失败，请重试。'
        with _lock:
            stage = _current.get('stage_id', 'papers')
        _step(stage, 'failed', message)
        _update(status='error', error=message, message='流程未完成，已保存当前进度。')
    finally:
        with _lock:
            for item in _current['steps']:
                if item['status'] == 'pending':
                    item.update(status='skipped', message='前序阶段未完成')
            _current.update(running=False, finished_at=now())
            _save_locked()
        guard.close()


def start(day):
    global _current
    with _lock:
        if _current.get('running'):
            if _current.get('day') != day:
                raise WorkflowBusy('另一个日期的完整流程正在运行，请等待完成。')
            return {'started': False, 'reused': True, 'workflow': status()}
        guard = open(DATA / 'workflow.lock', 'a')
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            guard.close()
            raise WorkflowBusy('另一个进程正在运行完整流程，请等待完成。')
        stamp = now()
        _current = {'run_id': day + ':' + stamp, 'day': day, 'running': True, 'status': 'running',
                    'stage_id': 'papers', 'message': '准备运行当天完整流程', 'error': '', 'warnings': [],
                    'started_at': stamp, 'finished_at': None, 'exports': {}, 'paper_count': 0, 'idea_count': 0,
                    'steps': [{'id': key, 'label': label, 'status': 'pending', 'message': ''} for key, label in
                              [('papers', '论文检索与推荐'), ('ideas', 'Idea 提取与审阅'), ('export', 'Markdown 导出')]]}
        try:
            _save_locked()
            threading.Thread(target=_execute, args=(day, guard), daemon=True).start()
        except Exception:
            guard.close()
            _current.update(running=False, status='error', error='后台流程未能启动')
            _save_locked()
            raise
        return {'started': True, 'reused': False, 'workflow': status()}
