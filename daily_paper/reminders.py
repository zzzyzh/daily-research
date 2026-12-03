"""Send title-only reading tasks to the user's macOS Reminders shortcut."""
import fcntl
import json
import subprocess
import sys
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import store
from .config import DATA

SHORTCUT = 'Daily Research - Add Paper'
TARGET = '项目 / Paper'
JOB_KEY = 'reminders:import'
UNCERTAIN_KEY = 'reminders:uncertain'
_lock = threading.Lock()


class ReminderError(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


def connection_status():
    result = {'available': sys.platform == 'darwin', 'installed': False, 'target': TARGET, 'shortcut': SHORTCUT}
    if not result['available']:
        return {**result, 'message': '提醒事项导入需要在 macOS 本机运行；精读标记仍可正常使用。'}
    try:
        check = subprocess.run(['/usr/bin/shortcuts', 'list'], capture_output=True, text=True, timeout=15)
        result['installed'] = check.returncode == 0 and SHORTCUT in check.stdout.splitlines()
        result['message'] = '已就绪，仅创建论文名称' if result['installed'] else '请先安装 Daily Research - Add Paper 快捷指令，步骤见项目 README。'
    except (OSError, subprocess.TimeoutExpired):
        result['message'] = '暂时无法读取快捷指令，请打开 macOS 快捷指令应用后重试。'
    return result


def job_status():
    return store.get_kv(JOB_KEY, {'running': False, 'status': 'idle', 'total': 0, 'processed': 0,
                                 'counts': {s: 0 for s in ('imported', 'existing', 'failed', 'uncertain')},
                                 'results': [], 'message': '', 'error': ''})


def _save(job, uncertain=None, mark_id=None):
    job['counts'] = {s: sum(row['status'] == s for row in job['results']) for s in ('imported', 'existing', 'failed', 'uncertain')}
    job['processed'] = sum(job['counts'].values())
    with store.connection() as db:
        if mark_id is not None:
            db.execute('UPDATE papers SET deep_read=1 WHERE id=?', (mark_id,))
        db.execute('INSERT OR REPLACE INTO kv VALUES (?,?)', (JOB_KEY, store.dumps(job)))
        if uncertain is not None:
            db.execute('INSERT OR REPLACE INTO kv VALUES (?,?)', (UNCERTAIN_KEY, store.dumps(uncertain)))


def recover():
    with open(DATA / 'reminders-import.lock', 'a') as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        job = job_status()
        if not job['running']:
            return
        for row in job['results']:
            if row['status'] == 'importing':
                row.update(status='uncertain', message='服务重启，结果未确认，请先在 Paper 下核对。')
            elif row['status'] == 'pending':
                row.update(status='failed', message='服务重启，此项尚未创建，可以重试。')
        job.update(running=False, status='interrupted', message='上次添加任务已中断', error='')
        _save(job)


def run_shortcut(title):
    """Titles are passed as file data, never interpolated into shell or script code."""
    with tempfile.TemporaryDirectory(prefix='daily-research-reminder-') as folder:
        source, output = Path(folder) / 'title.txt', Path(folder) / 'result.txt'
        source.write_text(title, encoding='utf-8')
        try:
            result = subprocess.run(['/usr/bin/shortcuts', 'run', SHORTCUT, '--input-path', str(source),
                                     '--output-path', str(output), '--output-type', 'public.plain-text'],
                                    capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            return 'uncertain', '快捷指令超时，创建结果未确认；请先在提醒事项的 Paper 下核对。'
        except OSError:
            return 'failed', '无法启动系统快捷指令，请检查 macOS 环境。'
        status = output.read_text(encoding='utf-8').strip() if output.exists() else ''
        if result.returncode == 0 and status in ('created', 'existing'):
            return ('imported', '已在 Paper 下创建待读子任务') if status == 'created' else ('existing', 'Paper 下已有同名论文，已跳过')
        if result.returncode == 0 and status == 'parent-unavailable':
            return 'failed', '未找到唯一的「项目 / Paper」父提醒，请核对列表名称和 Paper 状态。'
        if result.returncode == 0 and status == 'invalid-title':
            return 'failed', '论文名称为空，未创建提醒事项。'
        return 'uncertain', '快捷指令未返回明确结果，请检查原生授权提示并在 Paper 下核对；确认后可重试。'


def start(ids, retry_uncertain=False):
    if not _lock.acquire(blocking=False):
        raise ReminderError('已有提醒事项任务正在运行，请等待完成。', 409)
    guard = None
    try:
        guard = open(DATA / 'reminders-import.lock', 'a')
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ReminderError('已有提醒事项任务正在运行，请等待完成。', 409) from exc
        ids = list(dict.fromkeys(ids))
        with store.connection() as db:
            rows = db.execute('SELECT id,metadata FROM papers WHERE id IN (' + ','.join('?' for _ in ids) + ')', ids).fetchall()
        papers = {r['id']: json.loads(r['metadata']) for r in rows}
        if len(papers) != len(ids):
            raise ReminderError('部分所选论文已不存在，请刷新后重新选择。', 404)
        status = connection_status()
        if not status['installed']:
            raise ReminderError(status['message'], 503)
        job = {'id': uuid.uuid4().hex, 'target': {'name': TARGET}, 'running': True, 'status': 'running',
               'total': len(ids), 'started': datetime.now(timezone.utc).isoformat(), 'message': '准备添加精读任务', 'error': '',
               'results': [{'id': pid, 'title': papers[pid]['title'], 'status': 'pending', 'message': ''} for pid in ids]}
        _save(job)
        response = json.loads(json.dumps(job))
        try:
            threading.Thread(target=_run, args=(job, retry_uncertain, guard), daemon=True).start()
        except RuntimeError as exc:
            for row in job['results']:
                row.update(status='failed', message='任务未启动，可重试。')
            job.update(running=False, status='partial', error='无法启动提醒事项任务。')
            _save(job)
            raise ReminderError(job['error'], 503) from exc
        return response
    except Exception:
        if guard:
            guard.close()
        _lock.release()
        raise


def _run(job, retry_uncertain, guard):
    uncertain = None
    try:
        uncertain = store.get_kv(UNCERTAIN_KEY, {})
        for row in job['results']:
            pid = row['id']
            if pid in uncertain and not retry_uncertain:
                row.update(status='uncertain', message='上次创建结果未确认，请在 Paper 下核对后勾选允许重试。')
                _save(job)
                continue
            row.update(status='importing', message='正在调用提醒事项快捷指令')
            job['message'] = f"正在添加 {job['processed'] + 1}/{job['total']}：{row['title']}"
            uncertain[pid] = {'job_id': job['id'], 'title': row['title']}
            _save(job, uncertain)
            status, message = run_shortcut(row['title'])
            next_uncertain = dict(uncertain)
            if status != 'uncertain':
                next_uncertain.pop(pid, None)
            row.update(status=status, message=message)
            try:
                _save(job, next_uncertain, mark_id=pid if status in ('imported', 'existing') else None)
            except Exception:
                row.update(status='uncertain', message='提醒事项可能已创建，本地状态保存失败，请先在 Paper 下核对。')
                raise
            uncertain = next_uncertain
    except Exception:
        job['error'] = '添加任务中断，请查看逐篇结果。'
        for row in job['results']:
            if row['status'] == 'importing':
                row.update(status='uncertain', message='创建结果未确认，请先在 Paper 下核对。')
            elif row['status'] == 'pending':
                row.update(status='failed', message='尚未创建，可重试。')
    finally:
        job.update(running=False, finished=datetime.now(timezone.utc).isoformat())
        job['status'] = 'partial' if any(r['status'] in ('failed', 'uncertain') for r in job['results']) else 'completed'
        job['message'] = '待读任务已处理' if job['status'] == 'completed' else '部分待读任务未完成，请查看结果'
        try:
            _save(job, uncertain)
        finally:
            guard.close()
            _lock.release()
