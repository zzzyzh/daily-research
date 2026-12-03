import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from daily_paper import idea_routes, ideas, llm, markdown_export, store
from daily_paper.config import Settings


DAY = '2025-06-01'


def paper(n, domain='A', **extra_evidence):
    return {
        'id': f'key-{n:02d}', 'title': f'Paper {n}', 'abstract': f'Abstract {n}',
        'url': f'https://example.org/{n}', 'score': 90 - n,
        'evidence': {'domains': [{'label': domain}], 'matches': [{'title': 'Zotero title', 'key': 'private-key'}],
                     **extra_evidence},
    }


def seed():
    p = paper(1)
    pid = store.ingest(DAY, [p])[0]
    store.save_scores(DAY, [dict(p, id=pid)])
    return pid


def proposed(n):
    return {
        'title': f'研究提案 {n}', 'domain': '视觉', 'question': '噪声会如何影响误差？',
        'hypothesis': '噪声越大，测量误差越大。', 'method': '控制噪声幅度。',
        'source_evidence': [{'paper_id': 'P01', 'observation': '摘要描述了噪声控制。'}],
        'experiment': {'setup': '给同一批样本加噪。', 'baselines': ['等预算均匀采样'],
                       'metrics': ['平均误差'], 'success_criterion': '误差随强度增加。',
                       'refutation_criterion': '误差随强度下降。', 'resource_plan': '100 个样本，2 小时。'},
        'risks': ['样本可能重复。'], 'novelty_check': '检索同任务噪声消融实验。', 'priority': 4,
    }


def model(calls, review_error=None):
    def complete(settings, messages):
        data = json.loads(messages[1]['content'])
        calls.append(data)
        if 'draft' not in data:
            return json.dumps({'overview': '候选想法', 'ideas': [proposed(n) for n in range(3)]})
        if review_error:
            raise RuntimeError(review_error)
        return json.dumps({
            'overview': '经独立评审修订的想法',
            'ideas': [dict(item, review_notes=['补充噪声对照。']) for item in data['draft']['ideas']],
            'review_summary': ['逐条检查了基线与材料依据。'],
        })
    return complete


def run(config):
    sources, sig, record, checkpoint = ideas.prepare(DAY, config)
    return ideas.generate(DAY, config, sources, sig, checkpoint, lambda _: None)


def test_ranked_source_pool_is_diverse_stable_and_scoped():
    rows = [paper(n) for n in range(1, 21)] + [paper(21, 'B'), paper(22, 'C'), paper(23, 'D')]
    rows.extend([paper(0, 'excluded', excluded=['ignore']), paper(-1, 'in library', in_library=True)])
    rows[21]['abstract'] = ''
    config = Settings(top_k=22)
    sources = ideas.select_sources(rows[::-1], config)
    assert len(sources) == 16
    assert [p['id'] for p in sources] == [f'P{n:02d}' for n in range(1, 17)]
    assert [p['paper_id'] for p in sources] == [f'key-{n:02d}' for n in [*range(1, 15), 21, 22]]
    assert sources[-1]['read_level'] == 'metadata'
    assert sources[0]['read_level'] == 'abstract'
    assert sources[0]['zotero_reference_titles'] == ['Zotero title']
    assert sources == ideas.select_sources(rows, config)


@pytest.mark.parametrize('where', ['structured', 'inline'])
def test_rejects_unknown_citations_before_draft_checkpoint(monkeypatch, where):
    seed()
    proposals = [proposed(n) for n in range(3)]
    if where == 'structured':
        proposals[0]['source_evidence'][0]['paper_id'] = 'P02'
    else:
        proposals[0]['method'] += '依据 [P99]。'
    monkeypatch.setattr(llm, 'complete', lambda *_: json.dumps({'overview': '草案', 'ideas': proposals}))
    with pytest.raises(ideas.IdeaError, match='清单以外'):
        run(Settings())
    assert store.get_kv('ideas-checkpoint:' + DAY) is None
    assert store.get_kv('ideas:' + DAY) is None


def test_failed_forced_review_preserves_old_record_and_resumes_before_cache(monkeypatch):
    seed()
    calls = []
    config = Settings()
    monkeypatch.setattr(llm, 'complete', model(calls))
    previous = run(config)
    first, second = calls
    assert 'draft' not in first and 'draft' in second
    assert set(first['papers'][0]) == {'id', 'title', 'domains', 'abstract', 'read_level', 'zotero_reference_titles'}
    assert 'private-key' not in json.dumps(first)
    assert previous['ideas'][0]['review_notes'] and Path(previous['export']['path']).is_file()
    monkeypatch.setattr(llm, 'complete', model(calls, review_error='credential-must-not-appear'))
    with pytest.raises(ideas.IdeaError, match='模型调用失败') as error:
        run(config)
    assert 'credential' not in str(error.value)
    assert store.get_kv('ideas:' + DAY) == previous
    checkpoint = ideas.prepare(DAY, config)[3]
    assert checkpoint['draft'] and checkpoint['draft_id'] != previous['draft_id']
    monkeypatch.setattr(llm, 'complete', model(calls))
    current = run(config)
    assert ['draft' in call for call in calls] == [False, True, False, True, True]
    assert current['draft_id'] == checkpoint['draft_id']
    cached = idea_routes.start(idea_routes.GenerateRequest(day=DAY))
    assert cached['cached'] and cached['record'] == current and not cached['started']
    assert len(calls) == 5
    assert ideas.prepare(DAY, Settings(llm_model='another-model'))[1] != current['input_signature']
    p = paper(1)
    store.ingest(DAY, [dict(p, abstract='Updated abstract.')])
    assert ideas.prepare(DAY, config)[1] != current['input_signature']


def test_export_failure_resumes_reviewed_record_without_model_calls(monkeypatch):
    seed()
    calls = []
    monkeypatch.setattr(llm, 'complete', model(calls))
    with monkeypatch.context() as m:
        def fail_export(record):
            raise OSError('disk full')
        m.setattr(markdown_export, 'export_ideas_record', fail_export)
        with pytest.raises(ideas.IdeaError, match='Markdown 导出失败'):
            run(Settings())
    assert store.get_kv('ideas:' + DAY) is None
    record = run(Settings())
    assert len(calls) == 2
    assert Path(record['export']['path']).is_file()


def test_job_reserves_slot_before_worker_starts_and_validates_dates(monkeypatch):
    app = FastAPI()
    app.include_router(idea_routes.router)
    with TestClient(app) as client:
        assert client.get('/api/ideas', params={'day': '2025-02-30'}).status_code == 422
        assert client.post('/api/ideas', json={'day': '2999-12-12'}).status_code == 422
        assert client.get('/api/ideas', params={'day': DAY}).json()['record'] is None
        assert client.post('/api/ideas', json={'day': DAY}).status_code == 400

    seed()
    queued = []

    class DelayedThread:
        def __init__(self, target, args, daemon):
            self.run = lambda: target(*args)

        def start(self):
            queued.append(self.run)

    monkeypatch.setattr(idea_routes, 'threading', SimpleNamespace(Thread=DelayedThread))
    calls = []
    monkeypatch.setattr(llm, 'complete', model(calls))
    request = idea_routes.GenerateRequest(day=DAY)
    start = idea_routes.start(request)
    assert start['started'] and start['job']['running']
    try:
        with pytest.raises(HTTPException) as error:
            idea_routes.start(request)
        assert error.value.status_code == 409 and len(queued) == 1 and not calls
    finally:
        queued[0]()
    status = idea_routes.status()
    assert status['result']['count'] == 3 and not status['running'] and not status['error']
    assert idea_routes.get_ideas(DAY)['record']['day'] == DAY
