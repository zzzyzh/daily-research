"""Statistics from the local archive, workflow measurements and paper-state changes."""
import json
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config, store


_USAGE_FIELDS = {
    'tokens': 'total_tokens', 'input_tokens': 'input_tokens', 'output_tokens': 'output_tokens',
    'requests': 'request_count', 'reported_calls': 'reported_calls',
    'unreported_calls': 'unreported_calls', 'estimated_calls': 'estimated_calls',
}
_DAILY_FIELDS = ('papers', 'read', 'bookmarks', 'ideas', 'runs', 'unmetered_runs', *_USAGE_FIELDS)


def record_state_change(db, paper_id, old_state, changes):
    """Persist positive transitions in the caller's paper update transaction."""
    timestamp = datetime.now(timezone.utc).isoformat()
    for action in ('read', 'saved'):
        if changes.get(action) and not old_state[action]:
            db.execute('INSERT INTO paper_activity(paper_id, action, occurred_at) VALUES (?, ?, ?)',
                       (paper_id, action, timestamp))


def _local_day(timestamp, zone):
    if not timestamp:
        return None
    try:
        instant = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
    except ValueError:
        return None
    if instant.tzinfo is not None:
        return instant.astimezone(zone).date()
    return None


def _workflow_rows(db):
    """Include older workflow records with a start time but no usage snapshot."""
    metered = set()
    for row in db.execute("SELECT key, value FROM kv WHERE key GLOB 'workflow_usage:*'"):
        run_id = row['key'].removeprefix('workflow_usage:')
        metered.add(run_id)
        yield run_id.partition(':')[2], json.loads(row['value'])
    records = db.execute("""
        SELECT key, json_extract(value, '$.run_id') AS run_id,
               json_extract(value, '$.started_at') AS started_at
        FROM kv WHERE key GLOB 'workflow:*'
    """)
    for row in records:
        started = row['started_at']
        run_id = row['run_id'] or (row['key'].removeprefix('workflow:') + ':' + (started or ''))
        if run_id not in metered:
            yield started or run_id.partition(':')[2], None


def _activity(db, zone, calendar, end):
    active = set()
    for timestamp, usage in _workflow_rows(db):
        day = _local_day(timestamp, zone)
        if day is None or day > end:
            continue
        active.add(day)
        if day in calendar:
            values = calendar[day]
            values['runs'] += 1
            if usage is None:
                values['unmetered_runs'] += 1
            else:
                for field, counter in _USAGE_FIELDS.items():
                    values[field] += usage.get(counter, 0)

    marked = defaultdict(set)
    for row in db.execute('SELECT paper_id, action, occurred_at FROM paper_activity'):
        day = _local_day(row['occurred_at'], zone)
        if day is None or day > end:
            continue
        active.add(day)
        if day in calendar:
            marked[day, row['action']].add(row['paper_id'])
    for (day, action), papers in marked.items():
        calendar[day]['read' if action == 'read' else 'bookmarks'] = len(papers)
    return active


def _domains(db):
    rows = db.execute("""
        WITH latest AS (SELECT paper_id, MAX(day) AS day FROM daily GROUP BY paper_id),
             labels AS (
                 SELECT latest.paper_id, json_extract(tag.value, '$.id') AS field_id,
                        json_extract(tag.value, '$.label') AS label
                 FROM latest JOIN daily USING (paper_id, day)
                 JOIN json_each(daily.evidence, '$.domains') AS tag
             )
        SELECT field_id AS id, MAX(label) AS label, COUNT(DISTINCT paper_id) AS count
        FROM labels WHERE field_id IS NOT NULL AND label IS NOT NULL
        GROUP BY field_id ORDER BY count DESC, field_id
    """)
    return [dict(row) for row in rows]


class InvalidPeriod(ValueError):
    pass


def _date_range(today, days, year, month):
    if year is None:
        if month is not None:
            raise InvalidPeriod('选择月份时请同时指定年份。')
        length = 365 if days is None else days
        return 'rolling', today - timedelta(days=length - 1), today
    if days is not None:
        raise InvalidPeriod('滚动天数与自然年月只能选择一种。')
    if month is None:
        mode, start, end = 'year', date(year, 1, 1), date(year, 12, 31)
    else:
        mode = 'month'
        start, end = date(year, month, 1), date(year, month, monthrange(year, month)[1])
    if start > today:
        raise InvalidPeriod('请选择当前或过去的年月。')
    return mode, start, min(end, today)


def statistics(days=None, *, year=None, month=None):
    settings = config.settings()
    zone = ZoneInfo(settings.timezone)
    today = date.fromisoformat(config.today(settings))
    mode, start, end = _date_range(today, days, year, month)
    days = (end - start).days + 1
    calendar = {}
    for offset in range(days):
        day = start + timedelta(days=offset)
        calendar[day] = {'date': day.isoformat(), **dict.fromkeys(_DAILY_FIELDS, 0)}

    with store.connection() as db:
        # All counts describe one snapshot, including concurrent paper-state updates.
        db.execute('BEGIN')
        totals = dict(db.execute("""
            SELECT COUNT(*) AS papers, COALESCE(SUM(read), 0) AS read,
                   COALESCE(SUM(saved), 0) AS saved FROM papers
        """).fetchone())
        library = db.execute("SELECT json_array_length(value, '$.papers') FROM kv WHERE key = 'library'").fetchone()
        totals['library'] = library[0] if library and library[0] is not None else 0
        archived = db.execute("""
            SELECT day, COUNT(*) AS count FROM daily WHERE day BETWEEN ? AND ? GROUP BY day
        """, (start.isoformat(), end.isoformat()))
        for row in archived:
            calendar[date.fromisoformat(row['day'])]['papers'] = row['count']
        totals['ideas'] = 0
        ideas = db.execute("""
            SELECT substr(key, 7) AS day, json_array_length(value, '$.ideas') AS count
            FROM kv WHERE key GLOB 'ideas:*'
        """)
        for row in ideas:
            count = row['count'] or 0
            totals['ideas'] += count
            day = date.fromisoformat(row['day'])
            if day in calendar:
                calendar[day]['ideas'] = count
        domains = _domains(db)
        active = _activity(db, zone, calendar, end)

    period = {field: sum(row[field] for row in calendar.values()) for field in _DAILY_FIELDS}
    period['active_days'] = len(active.intersection(calendar))
    day = end if end in active else end - timedelta(days=1)
    streak = 0
    while day in active:
        streak += 1
        day -= timedelta(days=1)
    period['current_streak'] = streak
    return {
        'range': {'mode': mode, 'year': year, 'month': month, 'days': days,
                  'start': start.isoformat(), 'end': end.isoformat(), 'timezone': settings.timezone},
        'days': list(calendar.values()), 'totals': totals, 'period': period, 'domains': domains,
        'notes': [
            '论文与 Idea 按归档日期统计。同一篇论文可出现在多个日期，Idea 取每个日期当前保存的版本。',
            'Token 和模型请求按完整流程在所设时区的启动日期汇总。Token 合计含网关标记为估算的用量，缺少用量的调用保留为未知。',
            '阅读与收藏按实际标记日期计数，同一天重复标记同一篇只计一次。历史标记缺少日期时只计入当前总数。',
            '活跃日包含启动完整流程、标为已读或收藏的日期。连续天数从所选时段的最后一天或其前一天向前计算。',
            '研究方向取每篇归档论文最近一次归档的标签。一篇论文可以计入多个方向。',
        ],
    }
