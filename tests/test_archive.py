from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from daily_paper import archive, config, service, store, workflow
from daily_paper.app import app
from daily_paper.config import Settings, save_settings


def paper(n, **extra):
    return {'title': f'Paper {n}', 'url': f'https://arxiv.org/abs/2612.{n:05d}', 'sources': ['arxiv'], **extra}


def keys():
    with store.connection() as db:
        return {row[0] for row in db.execute('SELECT key FROM kv')}


@pytest.fixture(autouse=True)
def idle_workflow(monkeypatch):
    monkeypatch.setattr(workflow, '_current', {'running': False, 'status': 'idle', 'day': '', 'steps': [], 'run_id': ''})


def test_cleanup_deletes_every_record_before_the_date_and_keeps_bookmarks():
    only_old = store.ingest('2026-12-01', [paper(1)])[0]
    both = store.ingest('2026-12-01', [paper(2)])[0]
    store.ingest('2026-12-03', [paper(2), paper(5)])
    saved = store.ingest('2026-12-01', [paper(3)])[0]
    deep = store.ingest('2026-12-02', [paper(4)])[0]
    with store.connection() as db:
        db.execute('UPDATE papers SET saved=1 WHERE id=?', (saved,))
        db.execute('UPDATE papers SET deep_read=1 WHERE id=?', (deep,))
        db.executemany('INSERT INTO runs(day,started,status,report) VALUES (?,?,?,?)',
                       [('2026-12-01', 's', 'ok', '{}'), ('2026-12-03', 's', 'ok', '{}')])
    old_run = {'run_id': '2026-12-01:stamp', 'day': '2026-12-01', 'running': False, 'status': 'completed', 'steps': []}
    for key, value in [('workflow:2026-12-01', old_run), ('ideas:2026-12-01', {}), ('ideas-checkpoint:2026-12-01', {}),
                       ('workflow_usage:2026-12-01:stamp', {}), ('workflow:2026-12-03', {}), ('workflow-latest', '2026-12-01'),
                       ('library', {'papers': [], 'collections': []})]:
        store.put_kv(key, value)
    exports = config.DATA / 'exports'
    exports.mkdir(exist_ok=True)
    for name in ('2026-12-01_papers.md', '2026-12-03_papers.md', 'notes.md'):
        (exports / name).write_text('x')
    workflow.recover()
    assert workflow.status()['day'] == '2026-12-01'

    expected = {'before': '2026-12-03', 'days': ['2026-12-01', '2026-12-02'], 'daily': 4, 'papers': 1, 'kept': 2,
                'runs': 1, 'records': 4, 'exports': 1}
    with TestClient(app) as client:
        assert client.get('/api/archive/cleanup', params={'before': '2026-12-03'}).json() == expected
        result = client.post('/api/archive/cleanup', json={'before': '2026-12-03'}).json()
        assert {k: v for k, v in result.items() if k != 'storage'} == expected
        assert client.get('/api/history').json()['days'] == [{'day': '2026-12-03', 'count': 2}]

    with store.connection() as db:
        remaining = {row[0] for row in db.execute('SELECT id FROM papers')}
        runs = [row[0] for row in db.execute('SELECT day FROM runs')]
    assert remaining == {both, saved, deep, store.identity(paper(5))} and only_old not in remaining
    assert runs == ['2026-12-03']
    assert keys() == {'workflow:2026-12-03', 'library'}
    assert sorted(p.name for p in exports.iterdir()) == ['2026-12-03_papers.md', 'notes.md']
    assert {p['id'] for p in store.papers_for()} == {saved}
    assert {p['id'] for p in store.papers_for(deep_read=True)} == {deep}
    assert workflow.status()['day'] == ''


def test_cleanup_rejects_future_dates_and_running_jobs(monkeypatch):
    tomorrow = (date.fromisoformat(config.today()) + timedelta(days=1)).isoformat()
    with TestClient(app) as client:
        assert client.post('/api/archive/cleanup', json={'before': tomorrow}).status_code == 422
        assert client.get('/api/archive/cleanup', params={'before': '2026-12-3'}).status_code == 422
        monkeypatch.setitem(service.job, 'running', True)
        response = client.post('/api/archive/cleanup', json={'before': '2026-12-03'})
    assert response.status_code == 409


def test_search_filters_by_archive_date_and_every_keyword():
    robot = store.ingest('2026-12-01', [paper(1, abstract='A VLA policy for robots', authors=['Ada Lovelace'],
                                               analysis={'summary_zh': '机器人策略'})])[0]
    store.ingest('2026-12-03', [paper(1)])
    store.save_scores('2026-12-03', [{'id': robot, 'score': 42, 'evidence': {'method': 'tfidf'}}])
    store.ingest('2026-12-02', [paper(2, title='Reaching 50% success'), paper(3, title='Reaching 5 goals')])

    found = archive.search(start='2026-12-02', end='2026-12-02')['papers']
    assert {p['title'] for p in found} == {'Reaching 50% success', 'Reaching 5 goals'}
    hit, = archive.search('vla LOVELACE')['papers']
    assert hit['days'] == ['2026-12-03', '2026-12-01'] and hit['score'] == 42
    assert [p['id'] for p in archive.search('机器人', end='2026-12-01')['papers']] == [robot]
    assert archive.search('vla', start='2026-12-02', end='2026-12-02')['papers'] == []
    assert [p['title'] for p in archive.search('50%')['papers']] == ['Reaching 50% success']

    with TestClient(app) as client:
        assert client.get('/api/archive/search', params={'start': '2026-12-03', 'end': '2026-12-01'}).status_code == 422
        assert client.get('/api/archive/search', params={'start': 'yesterday'}).status_code == 422
        body = client.get('/api/archive/search', params={'q': ' reaching ', 'start': '2026-12-02'}).json()
    assert body['q'] == 'reaching' and len(body['papers']) == 2 and not body['truncated']


def test_search_reports_truncation(monkeypatch):
    store.ingest('2026-12-02', [paper(2), paper(3)])
    monkeypatch.setattr(archive, 'SEARCH_LIMIT', 1)
    result = archive.search(start='2026-12-02')
    assert len(result['papers']) == 1 and result['truncated']


def test_retention_runs_once_per_cutoff(monkeypatch):
    monkeypatch.setattr(archive, 'today', lambda s=None: '2026-12-03')
    for n, day in enumerate(['2026-12-01', '2026-12-02', '2026-12-03'], start=1):
        store.ingest(day, [paper(n)])
    assert archive.apply_retention() is None

    save_settings(Settings(auto_sync=False, retention_days=2))
    assert archive.apply_retention()['days'] == ['2026-12-01']
    assert archive.apply_retention() is None

    save_settings(Settings(auto_sync=False, retention_days=1))
    assert archive.apply_retention()['days'] == ['2026-12-02']
    assert [d['day'] for d in store.history()['days']] == ['2026-12-03']
