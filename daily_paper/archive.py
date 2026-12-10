"""Archived days: search them by date and delete everything recorded before a date."""
import fcntl
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta

from . import store
from .config import DATA, settings, today

# kv records owned by one archive day; usage keys continue with ':<started_at>'.
DAY_KEYS = ('workflow:', 'ideas:', 'ideas-checkpoint:', 'workflow_usage:')
DAY = re.compile(r'\d{4}-\d{2}-\d{2}')
EXPORT = re.compile(r'(\d{4}-\d{2}-\d{2})_(?:papers|ideas)\.md')
SEARCH_LIMIT = 2000


class Busy(RuntimeError):
    pass


def storage():
    files = [DATA / 'papers.sqlite', DATA / 'papers.sqlite-wal']
    return {'path': str(files[0]), 'bytes': sum(p.stat().st_size for p in files if p.exists())}


def _exports(before):
    folder = DATA / 'exports'
    if not folder.is_dir():
        return []
    matches = ((p, EXPORT.fullmatch(p.name)) for p in folder.iterdir())
    return sorted(p for p, m in matches if m and m[1] < before)


def _plan(db, before):
    keys = []
    query = 'SELECT key FROM kv WHERE ' + ' OR '.join('key GLOB ?' for _ in DAY_KEYS)
    for row in db.execute(query, [prefix + '*' for prefix in DAY_KEYS]):
        day = row[0].split(':', 2)[1]
        if DAY.fullmatch(day) and day < before:
            keys.append((row[0], day))
    files = _exports(before)
    days = {r[0] for r in db.execute('SELECT day FROM daily WHERE day<? UNION SELECT day FROM runs WHERE day<?', (before, before))}
    days.update(day for _, day in keys)
    days.update(EXPORT.fullmatch(p.name)[1] for p in files)
    # Papers on the reading list or the deep-reading list stay; they only lose the deleted days.
    removed, kept = db.execute("""
        SELECT COALESCE(SUM(saved=0 AND deep_read=0), 0),
               COALESCE(SUM((saved=1 OR deep_read=1) AND EXISTS (SELECT 1 FROM daily d WHERE d.paper_id=p.id AND d.day<?)), 0)
        FROM papers p WHERE NOT EXISTS (SELECT 1 FROM daily d WHERE d.paper_id=p.id AND d.day>=?)""", (before, before)).fetchone()
    plan = {'before': before, 'days': sorted(days),
            'daily': db.execute('SELECT COUNT(*) FROM daily WHERE day<?', (before,)).fetchone()[0],
            'papers': removed, 'kept': kept,
            'runs': db.execute('SELECT COUNT(*) FROM runs WHERE day<?', (before,)).fetchone()[0],
            'records': len(keys), 'exports': len(files)}
    return plan, [key for key, _ in keys], files


def preview(before):
    with store.connection() as db:
        return _plan(db, before)[0]


@contextmanager
def _exclusive():
    from . import idea_routes, reminders, service, workflow, zotero
    if workflow.is_running() or service.job['running'] or idea_routes.status()['running']:
        raise Busy('每日流程、同步或 Idea 任务正在运行，请完成后再清理')
    if zotero.job_status()['running'] or reminders.job_status()['running']:
        raise Busy('Zotero 或提醒事项导入正在进行，请完成后再清理')
    if not service.lock.acquire(blocking=False):
        raise Busy('文献库正在更新，请稍后再清理')
    guard = open(DATA / 'sync.lock', 'a')
    try:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Busy('另一个进程正在同步，请稍后再清理') from None
        yield
    finally:
        guard.close()
        service.lock.release()


def _compact():
    db = sqlite3.connect(DATA / 'papers.sqlite', timeout=30, isolation_level=None)
    try:
        db.execute('VACUUM')
        db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    except sqlite3.OperationalError:
        pass  # Another reader held the file; SQLite reuses the freed pages for later days.
    finally:
        db.close()


def cleanup(before):
    from . import workflow
    with _exclusive():
        with store.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            plan, keys, files = _plan(db, before)
            db.execute('DELETE FROM daily WHERE day<?', (before,))
            db.execute('DELETE FROM runs WHERE day<?', (before,))
            db.executemany('DELETE FROM kv WHERE key=?', [(key,) for key in keys])
            db.execute('DELETE FROM papers WHERE saved=0 AND deep_read=0 AND NOT EXISTS (SELECT 1 FROM daily d WHERE d.paper_id=papers.id)')
            db.execute("DELETE FROM kv WHERE key='workflow-latest' AND json_extract(value, '$')<?", (before,))
        for path in files:
            path.unlink(missing_ok=True)
        if plan['days']:
            _compact()
        workflow.recover()
    return {**plan, 'storage': storage()}


def retention_cutoff(s):
    """Keep the last ``retention_days`` archive days, today included."""
    return (date.fromisoformat(today(s)) - timedelta(days=s.retention_days - 1)).isoformat()


def apply_retention():
    s = settings()
    if not s.retention_days:
        return None
    cutoff = retention_cutoff(s)
    # Recording the cutoff, not the day, lets a shorter window take effect on the day it is saved.
    if store.get_kv('retention-cutoff') == cutoff:
        return None
    try:
        result = cleanup(cutoff)
    except Busy:
        return None
    store.put_kv('retention-cutoff', cutoff)
    return result


def _text(paper):
    analysis = paper.get('analysis') or {}
    parts = [paper.get('title'), paper.get('abstract'), paper.get('id'), analysis.get('summary_zh'),
             *(paper.get('authors') or []), *(paper.get('tags') or [])]
    return ' '.join(str(part) for part in parts if part).casefold()


def search(query='', start='', end=''):
    """Papers archived between ``start`` and ``end`` whose text contains every query term."""
    terms = query.casefold().split()
    clauses, params = [], []
    if start:
        clauses.append('d.day>=?'); params.append(start)
    if end:
        clauses.append('d.day<=?'); params.append(end)
    for term in terms:
        # LIKE ignores ASCII case; other terms are matched in Python only.
        if term.isascii() and '"' not in term and '\\' not in term:
            clauses.append("p.metadata LIKE ? ESCAPE '\\'")
            params.append('%' + re.sub(r'([%_])', r'\\\1', term) + '%')
    sql = ('SELECT p.*,d.day,d.score,d.evidence,d.sources AS day_sources FROM daily d JOIN papers p ON p.id=d.paper_id'
           + (' WHERE ' + ' AND '.join(clauses) if clauses else '') + ' ORDER BY d.day DESC,d.score DESC,p.id')
    found, skipped, truncated = {}, set(), False
    with store.connection() as db:
        for row in db.execute(sql, params):
            pid = row['id']
            if pid in found:
                found[pid]['days'].append(row['day'])
                continue
            if pid in skipped:
                continue
            paper = store.paper_row(row)
            if not all(term in _text(paper) for term in terms):
                skipped.add(pid)
                continue
            if len(found) == SEARCH_LIMIT:
                truncated = True
                break
            # The latest matching day supplies the score, evidence and sources shown on the card.
            found[pid] = {**paper, 'days': [row['day']]}
    return {'papers': list(found.values()), 'truncated': truncated}
