import importlib.util
from pathlib import Path

path=Path(__file__).resolve().parents[1]/'scripts/launch.py'
spec=importlib.util.spec_from_file_location('daily_paper_launcher',path)
launcher=importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


def test_repeated_launch_reuses_existing_server(monkeypatch):
    status={'today':'2026-12-03','job':{'running':False},'settings':{},'profile':{}}
    monkeypatch.setattr(launcher,'get_status',lambda:status)
    def unexpected(*args,**kwargs):raise AssertionError('must not spawn a second web server')
    monkeypatch.setattr(launcher.subprocess,'Popen',unexpected)
    assert launcher.ensure_server()==status


def test_running_retrieval_is_not_started_twice(monkeypatch):
    def unexpected(*args,**kwargs):raise AssertionError('must not create a second synchronization')
    monkeypatch.setattr(launcher,'http_json',unexpected)
    launcher.workflow_today({'today':'2026-12-03','job':{'running':False},'workflow':{'running':True}})


def test_launcher_queues_full_workflow_even_when_paper_sync_is_running(monkeypatch):
    calls=[]
    monkeypatch.setattr(launcher,'http_json',lambda path,**kwargs:(calls.append((path,kwargs)) or {'started':True}))
    launcher.workflow_today({'today':'2026-12-03','job':{'running':True},'workflow':{'running':False}})
    assert calls==[('/api/workflow',{'method':'POST','body':{'day':'2026-12-03'}})]
