import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from daily_paper import llm, store, usage
from daily_paper.config import Settings


def mock_gateway(monkeypatch, handler):
    client = httpx.Client
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(llm.httpx, 'Client', lambda **options: client(transport=transport, **options))
    monkeypatch.setenv('DAILY_PAPER_API_KEY', 'private-test-key')


def complete():
    return llm.complete(Settings(), [{'role': 'user', 'content': 'private-test-prompt'}])


def result(fields=None):
    body = {'choices': [{'message': {'content': 'OK'}}]}
    if fields is not None:
        body['usage'] = fields
    return httpx.Response(200, json=body)


def test_workflow_usage_by_stage_and_no_request_data(monkeypatch):
    answers = iter([
        result({'prompt_tokens': 12, 'completion_tokens': 4, 'total_tokens': 16,
                'prompt_tokens_details': {'cached_tokens': 8},
                'completion_tokens_details': {'reasoning_tokens': 2}}),
        result({'input_tokens': 10, 'output_tokens': 3, 'estimated': True,
                'input_tokens_details': {'cached_tokens': 3}, 'output_tokens_details': {'reasoning_tokens': 1}}),
        result(),
    ])
    mock_gateway(monkeypatch, lambda req: next(answers))
    with usage.track('daily'):
        assert complete() == 'OK'
        usage.set_stage('ideas')
        assert complete() == 'OK'
        assert complete() == 'OK'
        usage.set_stage('export')

    counts = usage.snapshot('daily')
    assert {key: value for key, value in counts.items() if key != 'stages'} == {
        'request_count': 3, 'reported_calls': 2, 'unreported_calls': 1, 'estimated_calls': 1,
        'input_tokens': 22, 'output_tokens': 7, 'total_tokens': 29, 'cached_input_tokens': 11,
        'reasoning_tokens': 3,
    }
    assert counts['stages']['papers']['total_tokens'] == 16
    assert counts['stages']['ideas']['total_tokens'] == 13
    assert counts['stages']['ideas']['unreported_calls'] == 1
    assert counts['stages']['export']['request_count'] == 0
    with store.connection() as db:
        value = db.execute('SELECT value FROM kv WHERE key=?', ('workflow_usage:daily',)).fetchone()[0]
    assert json.loads(value) == counts
    assert 'private-test' not in value


def test_failed_requests_are_counted_and_safe_errors_preserved(monkeypatch):
    answers = iter([
        httpx.Response(502, text='private-test-key'),
        httpx.Response(429, json={'error': 'private-test-key', 'usage': {'prompt_tokens': 4, 'total_tokens': 4}}),
        httpx.Response(200, json={'usage': {'prompt_tokens': 3, 'completion_tokens': 1}}),
    ])

    def dispatch(request):
        if usage.snapshot('failed')['request_count'] == 4:
            raise httpx.ReadTimeout('timeout', request=request)
        return next(answers)

    mock_gateway(monkeypatch, dispatch)
    with usage.track('failed'):
        for error in ('HTTP 502', 'HTTP 429', '缺少 choices'):
            with pytest.raises(ValueError, match=error) as caught:
                complete()
            assert 'private-test-key' not in str(caught.value)
        with pytest.raises(httpx.ReadTimeout):
            complete()
    counts = usage.snapshot('failed')
    assert (counts['request_count'], counts['reported_calls'], counts['unreported_calls']) == (4, 2, 2)
    assert (counts['input_tokens'], counts['output_tokens'], counts['total_tokens']) == (7, 1, 8)


def test_nested_and_independent_workers_are_isolated(monkeypatch):
    mock_gateway(monkeypatch, lambda req: result({'input_tokens': 2, 'output_tokens': 1}))
    with usage.track('outer'):
        usage.set_stage('ideas')
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(complete).result() == 'OK'
        with usage.track('inner'):
            complete()
        complete()
    complete()
    with usage.track('outer'):
        # Opening an existing run preserves prior measurements.
        assert usage.snapshot('outer')['stages']['ideas']['request_count'] == 1
    assert usage.snapshot('inner')['stages']['papers']['request_count'] == 1
    assert usage.snapshot('outer')['request_count'] == 1


def test_invalid_usage_is_unknown_and_a_reported_zero_is_known(monkeypatch):
    answers = iter([
        result({'prompt_tokens': -1, 'completion_tokens': True}),
        result({'input_tokens': 3}),
        result({'input_tokens': 0, 'output_tokens': 0}),
    ])
    mock_gateway(monkeypatch, lambda req: next(answers))
    with usage.track('zero'):
        for _ in range(3):
            complete()
    counts = usage.snapshot('zero')
    assert (counts['request_count'], counts['reported_calls'], counts['unreported_calls']) == (3, 1, 2)
    assert counts['total_tokens'] == 0
    assert usage.snapshot('absent')['request_count'] == 0


def test_metering_failure_preserves_gateway_error(monkeypatch):
    mock_gateway(monkeypatch, lambda req: httpx.Response(503, text='private-test-key'))

    def unavailable():
        raise OSError('database unavailable')

    with usage.track('unavailable'):
        monkeypatch.setattr(store, 'connection', unavailable)
        with pytest.raises(ValueError, match='HTTP 503'):
            complete()
