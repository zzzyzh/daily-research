import threading
import time
import pytest
from daily_paper import workflow, store, ideas
from daily_paper.config import Settings, save_settings
from fastapi.testclient import TestClient
from daily_paper.workflow_routes import valid_day
from fastapi import HTTPException

DAY='2026-12-03'
REAL_SYNCHRONIZE = workflow.service.synchronize

@pytest.fixture(autouse=True)
def reset_workflow(monkeypatch):
    monkeypatch.setattr(workflow,'_current',{'running':False,'status':'idle','day':'','run_id':'','steps':[]})
    monkeypatch.setattr(workflow,'_wait_for_existing_work',lambda stage:None)


def completed():
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        state=workflow.status()
        if not state['running']:return state
        time.sleep(.01)
    raise AssertionError('workflow did not finish')


def setup_run(monkeypatch, cached=False, partial=False):
    events=[]
    store.ingest(DAY,[{'title':'Robot policy','url':'https://arxiv.org/abs/2612.00001','sources':['arxiv']}])
    def sync(day,on_progress):
        events.append('papers');on_progress('正在同步 arXiv')
        return {'status':'partial' if partial else 'ok','count':1,'warnings':['HF 不可用'] if partial else [],'ranking':{'method':'tfidf'},'sources':{}}
    monkeypatch.setattr(workflow.service,'synchronize',sync)
    record={'day':DAY,'ideas':[{'title':'Proposal'}],'input_signature':'same'}
    monkeypatch.setattr(ideas,'prepare',lambda *a:([], 'same',record if cached else None,{}))
    def generate(*args,**kwargs):
        assert kwargs['export_markdown'] is False
        events.append('ideas');args[5]('候选草案已保存，正在审阅')
        store.put_kv('ideas:'+DAY, record)
        return record
    monkeypatch.setattr(ideas,'generate',generate)
    monkeypatch.setattr(workflow,'export_day',lambda *a:(events.append('papers.md') or {'filename':DAY+'_papers.md','count':1}))
    monkeypatch.setattr(workflow,'export_ideas_record',lambda *a:(events.append('ideas.md') or {'filename':DAY+'_ideas.md','count':1}))
    return events


def test_stages_are_sequential_and_both_exports_persist(monkeypatch):
    events=setup_run(monkeypatch)
    assert workflow.start(DAY)['started']
    state=completed()
    assert events==['papers','ideas','papers.md','ideas.md']
    assert state['status']=='completed' and all(s['status']=='done' for s in state['steps'])
    assert set(state['exports'])=={'papers','ideas'}
    assert store.get_kv('workflow:'+DAY)['running'] is False
    assert state['usage']['request_count']==0


def test_partial_source_and_cached_ideas_remain_visible(monkeypatch):
    events=setup_run(monkeypatch,cached=True,partial=True)
    workflow.start(DAY);state=completed()
    assert events==['papers','papers.md','ideas.md']
    assert state['status']=='completed_with_warnings' and state['warnings']
    assert '复用' in state['steps'][1]['message']


def test_idea_failure_still_exports_papers_without_old_ideas(monkeypatch):
    events=setup_run(monkeypatch)
    def fail(*a,**kw):raise ideas.IdeaError('模型调用失败')
    monkeypatch.setattr(ideas,'generate',fail)
    store.put_kv('ideas:'+DAY,{'ideas':[{'title':'Old result'}]})
    workflow.start(DAY);state=completed()
    assert state['status']=='error' and state['steps'][1]['status']=='failed'
    assert set(state['exports'])=={'papers'} and events==['papers','papers.md']
    assert store.get_kv('ideas:'+DAY)['ideas'][0]['title']=='Old result'


def test_running_workflow_is_reused_without_duplicate_work(monkeypatch):
    events=setup_run(monkeypatch)
    release=threading.Event();entered=threading.Event()
    original=workflow.service.synchronize
    def blocked(*a,**kw):entered.set();release.wait(3);return original(*a,**kw)
    monkeypatch.setattr(workflow.service,'synchronize',blocked)
    first=workflow.start(DAY);assert entered.wait(2)
    try:
        second=workflow.start(DAY)
        assert second['reused'] and not second['started']
        assert second['workflow']['run_id']==first['workflow']['run_id']
    finally:release.set()
    assert completed()['status']=='completed'
    assert events.count('papers')==1


def test_failed_retrieval_does_not_export_stale_data(monkeypatch):
    setup_run(monkeypatch)
    monkeypatch.setattr(workflow.service,'synchronize',lambda *a,**k:{'status':'error','count':1,'warnings':[]})
    workflow.start(DAY);state=completed()
    assert state['status']=='error' and state['exports']=={}
    assert [s['status'] for s in state['steps']]==['failed','skipped','skipped']


def test_interruption_is_not_reported_as_completion():
    store.put_kv('workflow-latest',DAY)
    store.put_kv('workflow:'+DAY,{'day':DAY,'run_id':'interrupted','running':True,'status':'running','steps':[{'id':'ideas','status':'running'}]})
    workflow.recover();state=workflow.status()
    assert not state['running'] and state['status']=='interrupted'
    assert state['steps'][0]['status']=='failed'


def test_dates_are_validated():
    for day in ['../bad','2026-02-30','2999-01-01','20261203']:
        with pytest.raises(HTTPException):valid_day(day)


def test_repair_only_retries_failed_source_from_legacy_run(monkeypatch):
    from daily_paper.app import app
    from daily_paper.markdown_export import export_path

    save_settings(Settings(sources=['hf', 'arxiv'], auto_sync=False))
    papers = [{'title': 'Existing paper', 'sources': ['hf']}]
    store.ingest(DAY, papers)
    previous_sources = {
        'hf': {'status': 'ok', 'count': 1},
        'arxiv': {'status': 'error', 'message': "HTTP 429 for url 'https://export.arxiv.org/api/query'"},
    }
    report = {'sources': previous_sources, 'ranking': {'method': 'tfidf'}, 'count': 1}
    record = {'day': DAY, 'ideas': [{'title': 'Existing idea'}], 'input_signature': 'same'}
    store.put_kv('ideas:'+DAY, record)
    exports = {}
    for kind in ('papers', 'ideas'):
        path = export_path(DAY, kind)
        path.parent.mkdir(exist_ok=True)
        path.write_text(kind + ' original')
        exports[kind] = {'filename': path.name, 'path': str(path)}
    stamp = '2026-12-03T12:00:00+00:00'
    store.put_kv('workflow:'+DAY, {
        'day': DAY, 'run_id': DAY+':old', 'running': False, 'status': 'completed_with_warnings',
        'started_at': stamp, 'finished_at': stamp, 'paper_count': 1, 'idea_count': 1, 'exports': exports,
        'steps': [{'id': key, 'status': 'warning' if key == 'papers' else 'done'} for key in workflow.STAGES],
    })
    with store.connection() as db:
        db.execute('INSERT INTO runs(day,started,status,report) VALUES (?,?,?,?)',
                   (DAY, stamp, 'partial', store.dumps(report)))

    def no_repeat(*args, **kwargs):
        pytest.fail('repair repeated previously completed work')
    monkeypatch.setattr(workflow.service, 'fetch_hf', no_repeat)
    monkeypatch.setattr(workflow.service, 'rerank', no_repeat)
    monkeypatch.setattr(ideas, 'prepare', no_repeat)
    monkeypatch.setattr(workflow, 'export_day', no_repeat)
    monkeypatch.setattr(workflow, 'export_ideas_record', no_repeat)
    attempts = []
    def retry_arxiv(*args):
        attempts.append('arxiv')
        if len(attempts) == 1:
            raise RuntimeError('HTTP 429')
        return [], {'status': 'ok', 'count': 0}
    monkeypatch.setattr(workflow.service, 'fetch_arxiv', retry_arxiv)

    api = TestClient(app)
    before = api.get('/api/workflow', params={'day': DAY}).json()
    assert before['repair_stage'] == 'papers' and before['source_errors'] == {'arXiv': 'HTTP 429'}
    assert api.post('/api/workflow', json={'day': DAY, 'repair': True}).status_code == 200
    failed_again = completed()
    assert attempts == ['arxiv']
    assert failed_again['status'] == 'completed_with_warnings' and failed_again['repair_stage'] == 'papers'
    assert failed_again['exports'] == exports
    assert api.post('/api/workflow', json={'day': DAY, 'repair': True}).status_code == 200
    repaired = completed()
    assert attempts == ['arxiv', 'arxiv']
    assert repaired['status'] == 'completed' and repaired['repair_stage'] is None
    assert repaired['exports'] == exports and store.get_kv('ideas:'+DAY) == record
    assert all(export_path(DAY, kind).read_text() == kind + ' original' for kind in exports)
    assert api.post('/api/workflow', json={'day': DAY, 'repair': True}).status_code == 409


def test_repair_idea_failure_keeps_paper_export(monkeypatch):
    from daily_paper.markdown_export import export_path
    events = setup_run(monkeypatch)
    original_generate = ideas.generate
    def fail(*args, **kwargs):
        store.put_kv('ideas-checkpoint:'+DAY, {'draft': {'ideas': ['proposal']}})
        raise ideas.IdeaError('评审失败')
    monkeypatch.setattr(ideas, 'generate', fail)
    path = export_path(DAY, 'papers')
    path.parent.mkdir(exist_ok=True)
    def paper_export(*args):
        events.append('papers.md')
        path.write_text('Paper archive')
        return {'filename': path.name}
    monkeypatch.setattr(workflow, 'export_day', paper_export)
    workflow.start(DAY)
    assert completed()['repair_stage'] == 'ideas'
    def resume(*args, **kwargs):
        assert args[4] == {'draft': {'ideas': ['proposal']}}
        return original_generate(*args, **kwargs)
    monkeypatch.setattr(ideas, 'prepare', lambda *args: ([], 'same', None, store.get_kv('ideas-checkpoint:'+DAY)))
    monkeypatch.setattr(ideas, 'generate', resume)
    workflow.start(DAY, repair=True)
    result = completed()
    assert result['status'] == 'completed'
    assert events == ['papers', 'papers.md', 'ideas', 'ideas.md']
    assert path.read_text() == 'Paper archive'


def test_repair_export_failure_only_writes_missing_markdown(monkeypatch):
    from daily_paper.markdown_export import export_path
    events = setup_run(monkeypatch)
    path = export_path(DAY, 'papers')
    path.parent.mkdir(exist_ok=True)
    def paper_export(*args):
        events.append('papers.md')
        path.write_text('Paper archive')
        return {'filename': path.name}
    monkeypatch.setattr(workflow, 'export_day', paper_export)
    original_export = workflow.export_ideas_record
    def fail(*args):
        raise PermissionError('export directory temporarily unwritable')
    monkeypatch.setattr(workflow, 'export_ideas_record', fail)
    workflow.start(DAY)
    assert completed()['repair_stage'] == 'export'
    monkeypatch.setattr(workflow, 'export_ideas_record', original_export)
    workflow.start(DAY, repair=True)
    result = completed()
    assert result['status'] == 'completed'
    assert events == ['papers', 'ideas', 'papers.md', 'ideas.md']
    assert set(result['exports']) == {'papers','ideas'}


def test_recovered_source_refreshes_downstream_with_new_papers(monkeypatch):
    events = setup_run(monkeypatch)
    save_settings(Settings(sources=['hf', 'arxiv'], auto_sync=False))

    def no_hf_retry(*args):
        pytest.fail('a successful source should not be fetched again')

    previous = workflow.service.synchronize
    def initial_sync(day, on_progress):
        report = previous(day, on_progress)
        report.update(status='partial', sources={'hf': {'status': 'ok'}, 'arxiv': {'status': 'error'}})
        return report

    monkeypatch.setattr(workflow.service, 'synchronize', initial_sync)
    workflow.start(DAY)
    assert completed()['repair_stage'] == 'papers'
    monkeypatch.setattr(workflow.service, 'synchronize', REAL_SYNCHRONIZE)
    monkeypatch.setattr(workflow.service, 'fetch_hf', no_hf_retry)
    monkeypatch.setattr(workflow.service, 'fetch_arxiv',
                        lambda *args: ([{'title': 'Recovered paper', 'sources': ['arxiv']}], {'status': 'ok'}))
    monkeypatch.setattr(workflow.service, 'refresh_library', lambda *args: None)
    def rerank(*args):
        events.append('ranking')
        return {'method': 'tfidf'}
    monkeypatch.setattr(workflow.service, 'rerank', rerank)
    workflow.start(DAY, repair=True)
    result = completed()
    assert result['paper_count'] == 2
    assert events[-4:] == ['ranking', 'ideas', 'papers.md', 'ideas.md']
