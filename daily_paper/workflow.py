"""A persistent, sequential daily retrieval → ideas → Markdown workflow."""
import copy
import fcntl
import json
import threading
from datetime import datetime, timezone

from . import service, ideas, store, usage
from .config import DATA, settings
from .markdown_export import export_day, export_ideas_record, export_path

STAGES = {'papers': '论文检索与推荐', 'ideas': 'Idea 提取与审阅', 'export': 'Markdown 导出'}
SOURCE_NAMES = {'arxiv': 'arXiv', 'hf': 'Hugging Face', 'scholar': 'Google Scholar'}

_lock = threading.RLock()
_current = {'running': False, 'status': 'idle', 'day': '', 'steps': [], 'run_id': ''}


class WorkflowBusy(RuntimeError):
    pass


class NothingToRepair(RuntimeError):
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
    report = _paper_report(result)
    result['repair_stage'] = _repair_stage(result, report)
    result['source_errors'] = _source_errors(report)
    result.pop('paper_report', None)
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
            _current.update(running=False, status='interrupted', message='服务已重启，上次流程未完成。可修复流程并复用已完成的阶段。', error='上次流程被中断')
            for item in _current['steps']:
                if item['status'] == 'running':
                    item.update(status='failed', message='服务重启，阶段未完成')
            _save_locked()


def _wait_for_existing_work(stage):
    # Finish existing manual work before taking a fresh, consistent daily snapshot.
    from .idea_routes import status as idea_status
    while service.job.get('running') or service.lock.locked() or idea_status().get('running'):
        _step(stage, 'running', '等待当前检索或 Idea 任务结束')
        threading.Event().wait(1)


def _paper_report(run):
    if 'paper_report' in run:
        return run['paper_report']
    if not run.get('started_at'):
        return {}
    # Older records kept the source details only in the sync history.
    with store.connection() as db:
        row = db.execute(
            """SELECT report FROM runs WHERE day=? AND started>=? AND started<=?
               AND status NOT IN ('running','interrupted') ORDER BY id DESC LIMIT 1""",
            (run['day'], run['started_at'], run.get('finished_at') or run.get('updated_at') or now()),
        ).fetchone()
    return json.loads(row['report']) if row else {}


def _has_source_errors(report):
    return any(value.get('status') == 'error' for value in report.get('sources', {}).values())


def _source_errors(report):
    errors = {}
    for source, value in report.get('sources', {}).items():
        if value.get('status') == 'error':
            message = value.get('message') or '部分文件未能导入。'
            # Old records include the request URL and a generic help link.
            message = message.split(' for url ')[0].splitlines()[0]
            errors[SOURCE_NAMES.get(source, source)] = message
    return errors


def _source_warnings(report):
    warnings = list(report.get('warnings', []))
    for name, value in report.get('sources', {}).items():
        if value.get('truncated'):
            warnings.append(SOURCE_NAMES.get(name, name) + ' 达到抓取上限，请在设置中调整范围或上限。')
    return warnings


def _step_status(run, stage):
    return next((item['status'] for item in run.get('steps', []) if item['id'] == stage), 'pending')


def _saved_export(run, kind):
    saved = run.get('exports', {}).get(kind)
    if saved and export_path(run['day'], kind).is_file():
        return saved
    return None


def _repair_stage(run, report=None):
    if run.get('running') or run.get('status') not in (
        'error', 'interrupted', 'completed', 'completed_with_warnings'
    ):
        return None
    if _has_source_errors(_paper_report(run) if report is None else report):
        return 'papers'
    if run['status'] in ('error', 'interrupted'):
        if _step_status(run, 'papers') not in ('done', 'warning'):
            return 'papers'
        if _step_status(run, 'ideas') != 'done':
            return 'ideas'
        return 'export'
    if run.get('paper_count') and any(not _saved_export(run, kind) for kind in ('papers', 'ideas')):
        return 'export'
    return None


def _generate_ideas(day):
    _step('ideas', 'running', '正在为重点研究方向准备 Idea 材料')
    config = settings()
    sources, signature, previous, checkpoint = ideas.prepare(day, config)
    if not checkpoint and previous and previous.get('input_signature') == signature:
        _step('ideas', 'done', f'复用 {len(previous["ideas"])} 个已完成的 Idea，本阶段未调用模型')
        return previous, False
    record = ideas.generate(day, config, sources, signature, checkpoint,
                            lambda message: _step('ideas', 'running', message), export_markdown=False)
    _step('ideas', 'done', f'已生成并审阅 {len(record["ideas"])} 个 Idea')
    return record, True


def _execute(day, guard, previous=None, stage='papers'):
    errors = []
    previous = previous or {}
    try:
        with usage.track(_current['run_id']):
            _wait_for_existing_work(stage)
            papers_changed = False
            warnings = list(previous.get('warnings', []))
            if stage == 'papers':
                usage.set_stage('papers')
                progress = lambda message: _step('papers', 'running', message)
                progress('正在检索论文并计算研究相关性')
                if previous:
                    report = service.synchronize(day, on_progress=progress, retry_report=_paper_report(previous))
                else:
                    report = service.synchronize(day, on_progress=progress)
                if report is None:
                    raise RuntimeError('另一个进程正在同步，请结束后再修复流程。')
                warnings = _source_warnings(report)
                failed = report.get('status') == 'error' or report.get('ranking', {}).get('method') == 'failed'
                papers_changed = report.get('papers_changed', True)
                with _lock:
                    if previous and papers_changed and not failed:
                        for item in _current['steps']:
                            if item['id'] in ('ideas', 'export'):
                                item.update(status='pending', message='')
                        _current.update(idea_count=0, exports={})
                    _update(paper_report=report, warnings=warnings, paper_count=report.get('count', 0))
                if failed:
                    raise RuntimeError('论文检索或排序未成功。请查看下方详情，再点击「修复流程」。')
            count = len(store.papers_for(day))
            _update(paper_count=count)
            if stage == 'papers':
                notice = bool(warnings or _has_source_errors(report))
                _step('papers', 'warning' if notice else 'done',
                      f'已整理 {count} 篇论文' + ('，部分来源有提示' if notice else ''))
            if not count:
                _step('ideas', 'skipped', '当天没有论文，无需生成 Idea')
                _step('export', 'skipped', '没有可导出的论文或 Idea')
                _update(status='completed_with_warnings', warnings=warnings + ['当天没有可用论文'],
                        message='流程结束，当天没有可用论文。')
                return

            record = store.get_kv('ideas:' + day) if previous and _step_status(previous, 'ideas') == 'done' else None
            idea_changed = False
            if not record or papers_changed or stage == 'ideas':
                usage.set_stage('ideas')
                try:
                    record, idea_changed = _generate_ideas(day)
                    _update(idea_count=len(record['ideas']))
                except Exception as error:
                    record = None
                    errors.append(str(error) if isinstance(error, ideas.IdeaError)
                                  else 'Idea 处理失败，可修复并复用已保存的检查点。')
                    _step('ideas', 'failed', errors[-1])

            usage.set_stage('export')
            exports = {}
            for kind, label, changed in (('papers', '论文', papers_changed),
                                          ('ideas', 'Idea', idea_changed)):
                if kind == 'ideas' and record is None:
                    continue
                if not changed and not papers_changed and (saved := _saved_export(previous, kind)):
                    exports[kind] = saved
                    continue
                _step('export', 'running', f'正在导出{label} Markdown')
                try:
                    result = export_day(day, 'papers') if kind == 'papers' else export_ideas_record(record)
                    if kind == 'ideas':
                        record['export'] = result
                        store.put_kv('ideas:' + day, record)
                    exports[kind] = result
                    _update(exports=exports.copy())
                except Exception:
                    errors.append(f'{label} Markdown 写入失败，请检查导出目录。')
            _update(exports=exports)
            if len(exports) == 2:
                _step('export', 'done', '论文与 Idea 两份 Markdown 已保存')
            elif exports:
                _step('export', 'warning', '已保存部分 Markdown')
            else:
                _step('export', 'failed', '未能完成 Markdown 导出')
            if errors:
                _update(status='error', error='；'.join(errors),
                        message='流程未全部完成，已保存成功阶段的结果。')
            else:
                notice = bool(warnings or _has_source_errors(_paper_report(_current)))
                _update(status='completed_with_warnings' if notice else 'completed',
                        message='论文、Idea 和 Markdown 已就绪，部分来源仍有警告。' if notice else
                                '论文检索、Idea 提取和 Markdown 导出已全部完成。')
    except Exception as error:
        message = str(error) if isinstance(error, RuntimeError) else '流程执行失败，请修复流程。'
        _step(_current.get('stage_id', stage), 'failed', message)
        _update(status='error', error=message, message='流程未完成，已保存当前进度。')
    finally:
        try:
            with _lock:
                for item in _current['steps']:
                    if item['status'] == 'pending':
                        item.update(status='skipped', message='前序阶段未完成')
                _current.update(running=False, finished_at=now())
                _save_locked()
        finally:
            guard.close()


def start(day, *, repair=False):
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
        try:
            previous = (store.get_kv('workflow:' + day) or {}) if repair else {}
            stage = _repair_stage(previous) if repair else 'papers'
            if not stage:
                raise NothingToRepair('该日期没有待修复的阶段。')
            stamp = now()
            steps = {item['id']: item for item in previous.get('steps', [])}
            _current = {'run_id': day + ':' + stamp, 'day': day, 'running': True, 'status': 'running',
                        'stage_id': stage, 'message': '准备修复流程' if repair else '准备运行当天完整流程',
                        'error': '', 'warnings': previous.get('warnings', []),
                        'started_at': stamp, 'finished_at': None, 'exports': previous.get('exports', {}),
                        'paper_count': previous.get('paper_count', 0), 'idea_count': previous.get('idea_count', 0),
                        'paper_report': _paper_report(previous),
                        'steps': [dict(steps.get(key) or {'id': key, 'label': label, 'status': 'pending', 'message': ''})
                                  for key, label in STAGES.items()]}
            _save_locked()
            try:
                threading.Thread(target=_execute, args=(day, guard, previous, stage), daemon=True).start()
            except Exception:
                _current.update(running=False, status='error', error='后台流程未能启动')
                _save_locked()
                raise
        except Exception:
            guard.close()
            raise
        return {'started': True, 'reused': False, 'workflow': status()}
