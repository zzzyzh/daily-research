import threading
import time
import pytest
from daily_paper import workflow, store, ideas, usage
from daily_paper.workflow_routes import valid_day
from fastapi import HTTPException

DAY='2026-12-03'

@pytest.fixture(autouse=True)
def reset_workflow(monkeypatch):
    monkeypatch.setattr(workflow,'_current',{'running':False,'status':'idle','day':'','run_id':'','steps':[]})
    monkeypatch.setattr(workflow,'_wait_for_existing_work',lambda:None)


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
