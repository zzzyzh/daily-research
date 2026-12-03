from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from daily_paper import config, stats, store
from daily_paper.app import app


@pytest.fixture
def today(monkeypatch):
    end = date(2026, 12, 4)
    monkeypatch.setattr(config, 'today', lambda settings: end.isoformat())
    return end


def test_empty_calendar_and_api_bounds(today):
    client = TestClient(app)
    result = client.get('/api/stats').json()
    assert result['range'] == {'mode': 'rolling', 'year': None, 'month': None, 'days': 365,
                               'start': '2025-12-05', 'end': today.isoformat(), 'timezone': 'Asia/Shanghai'}
    assert len(result['days']) == 365
    for offset, row in enumerate(result['days']):
        assert row['date'] == (today - timedelta(days=364 - offset)).isoformat()
        assert all(value == 0 for key, value in row.items() if key != 'date')
    assert not any(result['period'].values())
    assert result['totals'] == dict.fromkeys(('papers', 'library', 'read', 'saved', 'ideas'), 0)
    assert result['domains'] == []
    assert client.get('/api/stats?days=29').status_code == 422
    assert client.get('/api/stats?days=1097').status_code == 422


def test_archive_dates_unique_totals_and_latest_multilabel_domains(today):
    paper = {'title': 'Repeated paper'}
    pid = store.ingest('2026-11-15', [paper])[0]
    store.save_scores('2026-11-15', [{'id': pid, 'score': 5,
                                     'evidence': {'domains': [{'id': 'old', 'label': '旧标签'}]}}])
    other = {'title': 'A second distinct paper'}
    _, other_id = store.ingest('2026-11-25', [paper, other])
    tag = {'id': 'vla', 'label': '具身智能'}
    store.save_scores('2026-11-25', [
        {'id': pid, 'score': 8, 'evidence': {'domains': [tag, tag, {'id': 'llm', 'label': '语言模型'}]}},
        {'id': other_id, 'score': 3, 'evidence': {'domains': [tag]}},
    ])
    # Flags inherited from an earlier installation have no associated marking date.
    with store.connection() as db:
        db.execute('UPDATE papers SET saved=1, read=1 WHERE id=?', (pid,))
    store.put_kv('library', {'papers': [{'key': 'a'}, {'key': 'b'}, {'key': 'c'}]})
    store.put_kv('ideas:2026-11-15', {'generated_at': '2026-12-04T09:00:00+00:00', 'ideas': [{}]})
    store.put_kv('ideas:2026-05-01', {'ideas': [{}, {}]})
    result = stats.statistics(30)
    rows = {row['date']: row for row in result['days']}
    assert rows['2026-11-15']['papers'] == rows['2026-11-15']['ideas'] == 1
    assert rows['2026-11-25']['papers'] == 2
    assert rows[today.isoformat()]['ideas'] == 0
    assert result['totals'] == {'papers': 2, 'library': 3, 'read': 1, 'saved': 1, 'ideas': 3}
    assert result['domains'] == [{'id': 'vla', 'label': '具身智能', 'count': 2},
                                 {'id': 'llm', 'label': '语言模型', 'count': 1}]
    assert result['period']['active_days'] == result['period']['current_streak'] == 0
    assert result['period']['read'] == result['period']['bookmarks'] == 0


def test_workflows_use_local_execution_day_and_preserve_unknown_coverage(today):
    archive = '2026-11-12'
    first = archive + ':2026-12-02T15:59:59+00:00'
    second = archive + ':2026-12-02T16:00:00+00:00'
    store.put_kv('workflow_usage:' + first, {'request_count': 3, 'reported_calls': 2, 'unreported_calls': 1,
                 'estimated_calls': 1, 'input_tokens': 13, 'output_tokens': 7, 'total_tokens': 20})
    store.put_kv('workflow_usage:' + second, {'request_count': 1, 'reported_calls': 0, 'unreported_calls': 1,
                 'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0})
    store.put_kv('workflow:' + archive, {'run_id': second, 'started_at': second.partition(':')[2]})
    store.put_kv('workflow:2026-11-11', {'started_at': '2026-12-03T01:00:00+00:00'})
    result = stats.statistics(30)
    rows = {row['date']: row for row in result['days']}
    assert rows[archive]['runs'] == 0
    partial = rows['2026-12-02']
    assert (partial['tokens'], partial['runs'], partial['requests'], partial['unreported_calls']) == (20, 1, 3, 1)
    unknown = rows['2026-12-03']
    assert (unknown['tokens'], unknown['runs'], unknown['unmetered_runs'], unknown['unreported_calls']) == (0, 2, 1, 1)
    assert unknown['reported_calls'] == 0
    period = result['period']
    assert (period['input_tokens'], period['output_tokens'], period['tokens']) == (13, 7, 20)
    assert (period['requests'], period['estimated_calls'], period['unmetered_runs']) == (4, 1, 1)
    assert period['active_days'] == period['current_streak'] == 2  # Most recent activity was yesterday.


def test_patch_actions_are_transactional_and_distinct_per_local_day(today):
    pid = store.ingest('2026-12-01', [{'title': 'Marked multiple times'}])[0]
    client = TestClient(app)
    for changes in ({'read': True, 'saved': True}, {'read': True}, {'saved': False, 'read': False},
                    {'read': True}, {'read': False}, {'read': True}):
        assert client.patch('/api/paper-state', params={'id': pid}, json=changes).status_code == 200
    with store.connection() as db:
        events = list(db.execute('SELECT rowid, action, occurred_at FROM paper_activity ORDER BY rowid'))
        assert sorted(row['action'] for row in events) == ['read', 'read', 'read', 'saved']
        for row in events:
            assert datetime.fromisoformat(row['occurred_at']).utcoffset() == timedelta(0)
            # First three actions before Shanghai midnight, final read just after midnight.
            timestamp = '2026-12-03T15:59:59+00:00' if row != events[-1] else '2026-12-03T16:00:00+00:00'
            db.execute('UPDATE paper_activity SET occurred_at=? WHERE rowid=?', (timestamp, row['rowid']))
    with pytest.raises(RuntimeError):
        with store.connection() as db:
            stats.record_state_change(db, pid, {'saved': False}, {'saved': True})
            raise RuntimeError('rollback')
    result = stats.statistics(30)
    yesterday, current = result['days'][-2:]
    assert (yesterday['read'], yesterday['bookmarks']) == (1, 1)
    assert (current['read'], current['bookmarks']) == (1, 0)
    assert (result['totals']['read'], result['totals']['saved']) == (1, 0)
    assert (result['period']['active_days'], result['period']['current_streak']) == (2, 2)


def test_streak_can_start_before_displayed_range(today):
    with store.connection() as db:
        for offset in range(31):
            stamp = (today - timedelta(days=offset)).isoformat() + 'T09:00:00+00:00'
            db.execute("INSERT INTO paper_activity(paper_id,action,occurred_at) VALUES ('p','read',?)", (stamp,))
    summary = stats.statistics(30)
    assert summary['period']['active_days'] == 30
    assert summary['period']['current_streak'] == 31


def test_calendar_year_and_month_include_leap_day_and_clip_aggregates(today):
    client = TestClient(app)
    for day in ('2023-12-31', '2024-02-29', '2024-03-01', '2025-01-01'):
        store.ingest(day, [{'title': 'Reading on ' + day}])
    annual = client.get('/api/stats', params={'year': 2024}).json()
    assert annual['range'] == {'mode': 'year', 'year': 2024, 'month': None, 'days': 366,
                               'start': '2024-01-01', 'end': '2024-12-31', 'timezone': 'Asia/Shanghai'}
    assert annual['period']['papers'] == 2
    monthly = client.get('/api/stats', params={'year': 2024, 'month': 2}).json()
    assert monthly['range'] == {'mode': 'month', 'year': 2024, 'month': 2, 'days': 29,
                                'start': '2024-02-01', 'end': '2024-02-29', 'timezone': 'Asia/Shanghai'}
    assert len(monthly['days']) == 29
    assert monthly['days'][-1]['papers'] == monthly['period']['papers'] == 1
    assert annual['totals']['papers'] == monthly['totals']['papers'] == 4


def test_current_calendar_periods_use_configured_timezone_at_new_year(monkeypatch):
    class NewYearClock(datetime):
        @classmethod
        def now(cls, tz):
            return cls(2025, 12, 31, 16, 0, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(config, 'datetime', NewYearClock)
    client = TestClient(app)
    for params in ({'year': 2026}, {'year': 2026, 'month': 1}):
        period = client.get('/api/stats', params=params).json()['range']
        assert period['start'] == period['end'] == '2026-01-01'
        assert period['days'] == 1
    assert client.get('/api/stats', params={'year': 2026, 'month': 2}).status_code == 422
    config.save_settings(config.Settings(auto_sync=False, timezone='America/Los_Angeles'))
    assert client.get('/api/stats', params={'year': 2026}).status_code == 422
    december = client.get('/api/stats', params={'year': 2025, 'month': 12}).json()['range']
    assert (december['end'], december['days']) == ('2025-12-31', 31)


@pytest.mark.parametrize('params', [
    {'month': 2}, {'year': 2025, 'days': 365}, {'year': 2027},
    {'year': 2025, 'month': 0}, {'year': 2025, 'month': 13}, {'year': 0},
])
def test_calendar_rejects_invalid_parameters(today, params):
    assert TestClient(app).get('/api/stats', params=params).status_code == 422
