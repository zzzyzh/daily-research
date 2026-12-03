import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from daily_paper import reminders, store
from daily_paper.app import app


DAY = '2026-12-03'
IMPORT = '/api/reminders/import'


@pytest.fixture(autouse=True)
def mock_system(monkeypatch):
    def list_only(argv, **kwargs):
        assert argv == ['/usr/bin/shortcuts', 'list']
        return subprocess.CompletedProcess(argv, 0, stdout=reminders.SHORTCUT + '\n', stderr='')

    monkeypatch.setattr(reminders, 'sys', SimpleNamespace(platform='darwin'))
    monkeypatch.setattr(reminders, 'subprocess', SimpleNamespace(run=list_only, TimeoutExpired=subprocess.TimeoutExpired))


@pytest.fixture
def api():
    with TestClient(app) as client:
        yield client


def finished(api):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        state = api.get(IMPORT).json()
        if not state['running']:
            return state
        time.sleep(.01)
    pytest.fail('Reminders job did not finish')


def statuses(job):
    return [row['status'] for row in job['results']]


def test_legacy_migration_preserves_existing_paper_state(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'DATA', tmp_path)
    with sqlite3.connect(tmp_path / 'papers.sqlite') as db:
        db.execute('CREATE TABLE papers(id TEXT PRIMARY KEY, title_key TEXT, metadata TEXT, saved INTEGER, read INTEGER)')
        db.execute('INSERT INTO papers VALUES (?, ?, ?, 1, 1)', ('legacy', 'old', '{"id":"legacy","title":"Old"}'))
    store.init_db()
    old, = store.papers_for()
    assert old['read'] and old['saved'] and not old['deep_read']
    with store.connection() as db:
        db.execute('UPDATE papers SET deep_read=1 WHERE id=?', ('legacy',))
    store.init_db()
    assert [p['id'] for p in store.papers_for(deep_read=True)] == ['legacy']


def test_deep_read_persists_across_days_and_batch_is_atomic(api):
    queue, bookmark = store.ingest(DAY, [{'title': 'To study'}, {'title': 'Bookmark'}])
    assert api.patch('/api/paper-state', params={'id': queue}, json={'deep_read': True}).status_code == 200
    assert api.patch('/api/paper-state', params={'id': bookmark}, json={'saved': True}).status_code == 200
    store.ingest('2026-12-04', [{'title': 'To study', 'sources': ['hf']}])
    queued, = api.get('/api/papers?deep_read=true').json()['papers']
    assert queued['id'] == queue and queued['sources'] == ['hf']
    assert queued['deep_read'] and not queued['saved'] and not queued['read']
    saved, = api.get('/api/papers?saved=true').json()['papers']
    assert saved['id'] == bookmark and not saved['deep_read']

    batch = '/api/paper-state/batch'
    assert api.patch(batch, json={'paper_ids': [queue, 'missing'], 'deep_read': False}).status_code == 404
    assert [p['id'] for p in store.papers_for(deep_read=True)] == [queue]
    assert api.patch(batch, json={'paper_ids': [queue, bookmark, queue], 'deep_read': True}).json() == {'updated': 2}
    assert {p['id'] for p in store.papers_for(deep_read=True)} == {queue, bookmark}
    assert api.patch(batch, json={'paper_ids': [queue, bookmark], 'deep_read': False}).status_code == 200
    assert not store.papers_for(deep_read=True)
    assert [p['id'] for p in store.papers_for()] == [bookmark]


@pytest.mark.parametrize(('output', 'expected'), [
    ('created', 'imported'), ('existing', 'existing'), ('parent-unavailable', 'failed'),
    ('unexpected output', 'uncertain'), ('timeout', 'uncertain'),
])
def test_shortcut_uses_title_only_input_and_decodes_result(monkeypatch, output, expected):
    title = '“Paper A & B” — $5; 中文'
    input_paths = []

    def run(argv, **kwargs):
        assert isinstance(argv, list) and not kwargs.get('shell')
        source, result = Path(argv[4]), Path(argv[6])
        assert argv == ['/usr/bin/shortcuts', 'run', reminders.SHORTCUT, '--input-path', str(source),
                        '--output-path', str(result), '--output-type', 'public.plain-text']
        assert source.read_bytes() == title.encode('utf-8')
        input_paths.append(source)
        if output == 'timeout':
            raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
        result.write_text(output, encoding='utf-8')
        return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')

    monkeypatch.setattr(reminders.subprocess, 'run', run)
    assert reminders.run_shortcut(title)[0] == expected
    assert len(input_paths) == 1 and not input_paths[0].exists()


def test_rejected_requests_do_not_start_native_tasks(api, monkeypatch):
    ids = store.ingest(DAY, [{'title': 'Bookmarked archive'}])
    body = {'paper_ids': ids}
    assert api.get('/api/reminders/status').json()['installed']
    called = []
    monkeypatch.setattr(reminders, 'run_shortcut', lambda title: called.append(title))
    for field in ('title', 'url', 'command'):
        assert api.post(IMPORT, json={**body, field: 'client value'}).status_code == 422
    assert api.post(IMPORT, json=body, headers={'Origin': 'https://example.org'}).status_code == 403
    assert api.post(IMPORT, json={'paper_ids': ids + ['missing']}).status_code == 404
    monkeypatch.setattr(reminders.sys, 'platform', 'linux')
    assert not api.get('/api/reminders/status').json()['available']
    assert api.post(IMPORT, json=body).status_code == 503
    assert api.get(IMPORT).json()['status'] == 'idle' and not called


def test_only_confirmed_titles_are_marked_and_retry_is_explicit(api, monkeypatch):
    answers = {'One': 'imported', 'Two': 'existing', 'Three': 'failed', 'Four': 'uncertain'}
    ids = store.ingest(DAY, [{'title': title, 'url': 'https://example.org/paper'} for title in answers])
    calls = []

    def shortcut(title):
        calls.append(title)
        return answers[title], 'test result'

    monkeypatch.setattr(reminders, 'run_shortcut', shortcut)
    assert api.post(IMPORT, json={'paper_ids': ids + ids[:1]}).status_code == 202
    state = finished(api)
    assert state['total'] == state['processed'] == 4
    assert state['status'] == 'partial' and statuses(state) == list(answers.values())
    assert calls == list(answers)
    assert {p['id'] for p in store.papers_for(deep_read=True)} == set(ids[:2])
    assert all(not p['saved'] and not p['read'] for p in store.papers_for(DAY))
    answers.update(Three='imported', Four='existing')
    assert api.post(IMPORT, json={'paper_ids': ids[2:]}).status_code == 202
    assert statuses(finished(api)) == ['imported', 'uncertain']
    assert calls[4:] == ['Three']
    assert api.post(IMPORT, json={'paper_ids': ids[3:], 'retry_uncertain': True}).status_code == 202
    assert statuses(finished(api)) == ['existing']
    assert calls[4:] == ['Three', 'Four']
    assert {p['id'] for p in store.papers_for(deep_read=True)} == set(ids)


def test_restart_distinguishes_dispatched_title_from_queued_title(api, monkeypatch):
    ids = store.ingest(DAY, [{'title': 'Awaiting response'}, {'title': 'Queued'}])
    entered, release = threading.Event(), threading.Event()
    sent = []

    def dispatch(title):
        sent.append(title)
        entered.set()
        assert release.wait(5)
        return 'imported', 'created'

    monkeypatch.setattr(reminders, 'run_shortcut', dispatch)
    assert api.post(IMPORT, json={'paper_ids': ids}).status_code == 202
    try:
        assert entered.wait(5)
        snapshot = api.get(IMPORT).json()
        ledger = store.get_kv(reminders.UNCERTAIN_KEY)
        assert statuses(snapshot) == ['importing', 'pending']
        assert api.post(IMPORT, json={'paper_ids': ids}).status_code == 409
        reminders.recover()
        assert api.get(IMPORT).json()['running']
    finally:
        release.set()
    assert statuses(finished(api)) == ['imported', 'imported']

    store.put_kv(reminders.JOB_KEY, snapshot)
    store.put_kv(reminders.UNCERTAIN_KEY, ledger)
    sent.clear()
    with TestClient(app) as restarted:
        state = restarted.get(IMPORT).json()
        assert state['status'] == 'interrupted' and statuses(state) == ['uncertain', 'failed']
        assert restarted.post(IMPORT, json={'paper_ids': ids}).status_code == 202
        assert statuses(finished(restarted)) == ['uncertain', 'imported']
    assert sent == ['Queued']


def test_local_write_failure_after_shortcut_keeps_result_reconcilable(api, monkeypatch):
    ids = store.ingest(DAY, [{'title': 'Confirmed by Shortcuts'}])
    sent = []

    def created(title):
        sent.append(title)
        return 'imported', 'created'

    monkeypatch.setattr(reminders, 'run_shortcut', created)
    with store.connection() as db:
        db.execute("""CREATE TRIGGER reject_deep_read BEFORE UPDATE OF deep_read ON papers BEGIN
                      SELECT RAISE(ABORT, 'test write failure'); END""")
    try:
        assert api.post(IMPORT, json={'paper_ids': ids}).status_code == 202
        incomplete = finished(api)
    finally:
        with store.connection() as db:
            db.execute('DROP TRIGGER reject_deep_read')
    assert not store.papers_for(deep_read=True)
    assert incomplete['status'] != 'completed'
    assert api.post(IMPORT, json={'paper_ids': ids}).status_code == 202
    finished(api)
    assert sent == ['Confirmed by Shortcuts']
