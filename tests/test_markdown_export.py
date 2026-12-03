from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from daily_paper import config, store
from daily_paper.export_routes import router
from daily_paper.markdown_export import export_ideas_record


DAY = '2026-12-03'
ENDPOINT = '/api/export/markdown'


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA', tmp_path)
    monkeypatch.setattr(config, 'today', lambda: DAY)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        yield client


def test_paper_export_saves_entire_day_and_downloads_snapshot(client, tmp_path):
    abstract = 'Complete abstract. ' * 220 + 'Last sentence.'
    reason = '逐项说明与收藏文献的关系。' * 100 + '最后一项依据。'
    included = {
        'title': 'Relevant <script>alert(1)</script>',
        'abstract': abstract,
        'authors': ['A Researcher', 'B Researcher'],
        'sources': ['arxiv'],
        'url': 'https://example.org/abs/a(b)',
        'pdf': 'https://example.org/pdf',
        'code': 'javascript:bad()',
        'links': {'arxiv': 'https://arxiv.org/abs/2612.00001'},
        'analysis': {'summary_zh': '中文概括。', 'relevance_reason': reason, 'relevance_score': 0,
                     'api_key': 'secret-analysis'},
        'settings': {'api_key': 'secret-settings'},
    }
    ids = store.ingest(DAY, [{'title': 'Below threshold'}, included])
    store.save_scores(DAY, [
        {'id': ids[1], 'score': 61.5, 'evidence': {
            'domains': [{'label': '多模态理解'}], 'terms': ['visual grounding'],
            'matches': [{'title': 'My reference', 'similarity': 35, 'url': 'https://example.org/ref'}],
            'raw_log': 'secret-log'}},
    ])
    store.ingest('2026-12-02', [{'title': 'From an earlier day'}])
    store.put_kv('library', {'private': 'secret-library'})
    assert client.get(ENDPOINT, params={'kind': 'papers'}).status_code == 404
    response = client.post(ENDPOINT, params={'kind': 'papers'})
    assert response.status_code == 200
    result = response.json()
    path = tmp_path / 'exports' / f'{DAY}_papers.md'
    assert result == {'path': str(path), 'filename': path.name, 'count': 2,
                      'download_url': ENDPOINT + '?day=' + DAY + '&kind=papers'}
    output = path.read_text(encoding='utf-8')
    assert output.index('1. Relevant') < output.index('2. Below threshold')
    for value in (abstract, reason, '中文概括。', '多模态理解', 'visual grounding',
                  'A Researcher、B Researcher', '61.5', '[My reference](https://example.org/ref)',
                  'https://example.org/abs/a%28b%29', 'https://example.org/pdf', '&lt;script&gt;'):
        assert value in output
    for unwanted in ('From an earlier day', 'secret-', '<script>', 'javascript:'):
        assert unwanted not in output
    store.ingest(DAY, [{'title': 'New arrival'}])
    download = client.get(result['download_url'])
    assert download.content == path.read_bytes()
    assert 'New arrival' not in download.text
    assert path.name in download.headers['content-disposition']
    assert download.headers['content-type'].startswith('text/markdown')
    assert client.post(ENDPOINT, params={'kind': 'papers', 'day': DAY}).json()['count'] == 3
    assert 'New arrival' in path.read_text(encoding='utf-8')


def test_idea_export_with_citations_and_review(client, tmp_path):
    record = {
        'day': DAY, 'generated_at': '2026-12-03T03:00:00Z', 'model': 'test-model',
        'read_level': 'abstract', 'overview': '研究方向概览。',
        'papers': [
            {'id': 'P01', 'title': 'Study A', 'url': 'https://example.org/a',
             'domains': ['视觉感知'], 'read_level': 'abstract'},
            {'id': 'P02', 'title': 'Study B', 'url': 'https://example.org/b',
             'domains': [], 'read_level': 'metadata'},
        ],
        'ideas': [{
            'title': '方向甲', 'id': 'idea-1', 'domain': '视觉感知', 'question': '研究问题甲',
            'hypothesis': '研究假设甲', 'method': '方法甲', 'priority': 4,
            'source_evidence': [{'paper_id': 'P01', 'observation': '论文 A 的观察。'},
                                {'paper_id': 'P02', 'observation': '论文 B 的题名线索。'}],
            'experiment': {'setup': '实验设置甲', 'baselines': ['基线一'], 'metrics': ['指标一'],
                           'success_criterion': '判断成功', 'refutation_criterion': '判断失败',
                           'resource_plan': '一台工作站'},
            'risks': ['风险甲'], 'novelty_check': '需查同类工作', 'review_notes': ['评语甲'],
        }], 'review_summary': ['优先验证假设甲。'], 'provider_settings': 'secret-provider',
    }
    result = export_ideas_record(record)
    path = tmp_path / 'exports' / f'{DAY}_ideas.md'
    assert result['path'] == str(path)
    contents = path.read_text(encoding='utf-8')
    for value in ('方向甲', '研究问题甲', '研究假设甲', '方法甲', '[P01](https://example.org/a)',
                  '论文 A 的观察。', '[P02](https://example.org/b)', '实验设置甲', '基线一',
                  '指标一', '判断成功', '判断失败', '一台工作站', '风险甲', '需查同类工作',
                  '评语甲', '优先验证假设甲。', '[Study A](https://example.org/a) · 摘要',
                  '[Study B](https://example.org/b) · 仅题录', '研究方向概览。', 'test-model'):
        assert value in contents
    assert 'secret-provider' not in contents
    store.put_kv('ideas:' + DAY, record)
    manual = client.post(ENDPOINT, params={'day': DAY, 'kind': 'ideas'})
    assert manual.status_code == 200 and manual.json() == result
    assert client.get(result['download_url']).text == contents


@pytest.mark.parametrize('day', ['../settings.json', '20261203', '2026-02-30', '', '2026-W49-4'])
def test_strict_dates_for_writes_and_downloads(client, tmp_path, day):
    for request in (client.post, client.get):
        assert request(ENDPOINT, params={'day': day, 'kind': 'ideas'}).status_code == 422
    with pytest.raises(ValueError):
        export_ideas_record({'day': day, 'ideas': []})
    assert not (tmp_path / 'exports').exists()


def test_missing_data_and_invalid_kind_are_rejected(client, tmp_path):
    for kind in ('papers', 'ideas'):
        assert client.post(ENDPOINT, params={'kind': kind, 'day': DAY}).status_code == 404
    for request in (client.post, client.get):
        assert request(ENDPOINT, params={'kind': '../../secrets.json', 'day': DAY}).status_code == 422
    assert not (tmp_path / 'exports').exists()


def test_failed_replacement_preserves_snapshot(client, tmp_path, monkeypatch):
    store.ingest(DAY, [{'title': 'Original paper'}])
    result = client.post(ENDPOINT, params={'kind': 'papers'}).json()
    path = Path(result['path'])
    previous = path.read_bytes()
    store.ingest(DAY, [{'title': 'Additional paper'}])

    def failed_replace(self, target):
        raise OSError('simulated write failure')

    monkeypatch.setattr(Path, 'replace', failed_replace)
    assert client.post(ENDPOINT, params={'kind': 'papers'}).status_code == 500
    assert path.read_bytes() == previous
    assert list((tmp_path / 'exports').iterdir()) == [path]
