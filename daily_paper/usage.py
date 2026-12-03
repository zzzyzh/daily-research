"""Per-workflow model usage, attributed to the worker's current stage."""
import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar

from . import store


STAGES = ('papers', 'ideas', 'export')
_COUNTERS = (
    'request_count', 'reported_calls', 'unreported_calls', 'estimated_calls',
    'input_tokens', 'output_tokens', 'total_tokens', 'cached_input_tokens', 'reasoning_tokens',
)
_scope = ContextVar('workflow_usage_scope', default=None)
_log = logging.getLogger(__name__)


def _empty_snapshot():
    return {
        **dict.fromkeys(_COUNTERS, 0),
        'stages': {stage: dict.fromkeys(_COUNTERS, 0) for stage in STAGES},
    }


def _key(run_id):
    return f'workflow_usage:{run_id}'


@contextmanager
def track(run_id):
    """Attribute calls in this context to a run, retaining any existing counts."""
    with store.connection() as db:
        db.execute('INSERT OR IGNORE INTO kv VALUES (?,?)',
                   (_key(run_id), store.dumps(_empty_snapshot())))
    previous = _scope.set((run_id, 'papers'))
    try:
        yield
    finally:
        _scope.reset(previous)


def set_stage(stage):
    if stage not in STAGES:
        raise ValueError(f'Unknown workflow stage: {stage}')
    scope = _scope.get()
    if scope is not None:
        _scope.set((scope[0], stage))


def snapshot(run_id):
    """Return durable counters, including zeroes for stages with no requests."""
    return store.get_kv(_key(run_id), _empty_snapshot())


def _increment(scope, changes):
    run_id, stage = scope
    try:
        with store.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT value FROM kv WHERE key=?', (_key(run_id),)).fetchone()
            totals = json.loads(row[0])
            for counts in (totals, totals['stages'][stage]):
                for name, amount in changes.items():
                    counts[name] += amount
            db.execute('UPDATE kv SET value=? WHERE key=?', (store.dumps(totals), _key(run_id)))
        return True
    except Exception:
        # A metering failure must preserve the provider's original result or error.
        _log.exception('模型请求的 Token 用量未能写入数据库')
        return False


def start_request():
    """Count an attempted HTTP request immediately, even if the worker is interrupted."""
    scope = _scope.get()
    if scope is not None and _increment(scope, {'request_count': 1, 'unreported_calls': 1}):
        return scope
    return None


def _count(fields, *names):
    if isinstance(fields, dict):
        for name in names:
            value = fields.get(name)
            if type(value) is int and value >= 0:
                return value
    return None


def report_response(scope, fields):
    """Replace the pending unknown with comparable counts when the API supplies them."""
    if scope is None or not isinstance(fields, dict):
        return
    prompt = _count(fields, 'prompt_tokens', 'input_tokens')
    completion = _count(fields, 'completion_tokens', 'output_tokens')
    total = _count(fields, 'total_tokens')
    if total is not None:
        if prompt is None and completion is not None and total >= completion:
            prompt = total - completion
        if completion is None and prompt is not None and total >= prompt:
            completion = total - prompt
    if prompt is None or completion is None:
        return

    input_details = fields.get('prompt_tokens_details') or fields.get('input_tokens_details')
    output_details = fields.get('completion_tokens_details') or fields.get('output_tokens_details')
    _increment(scope, {
        'reported_calls': 1,
        'unreported_calls': -1,
        'estimated_calls': int(fields.get('estimated') is True),
        'input_tokens': prompt,
        'output_tokens': completion,
        'total_tokens': total if total is not None else prompt + completion,
        'cached_input_tokens': _count(input_details, 'cached_tokens') or 0,
        'reasoning_tokens': _count(output_details, 'reasoning_tokens') or 0,
    })
