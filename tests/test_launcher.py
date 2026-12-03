import importlib.util
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shlex
from threading import Event
from types import SimpleNamespace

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


def test_page_only_starts_quiet_server_and_opens_browser(monkeypatch, tmp_path):
    status = {'today': '2026-12-03', 'job': {}, 'settings': {}, 'profile': {}}
    calls = []

    def http_json(path, **kwargs):
        assert path == '/api/status' and kwargs.get('method', 'GET') == 'GET'
        if 'start server' not in calls:
            raise launcher.urllib.error.URLError('offline')
        return status

    def spawn(command, **kwargs):
        assert command == [str(launcher.PYTHON), '-m', 'daily_paper', 'serve']
        assert kwargs['env']['DAILY_RESEARCH_DISABLE_SCHEDULER'] == '1'
        calls.append('start server')
        return SimpleNamespace(pid=123, poll=lambda: None)

    monkeypatch.setattr(launcher, 'DATA', tmp_path)
    monkeypatch.setattr(launcher, 'http_json', http_json)
    monkeypatch.setattr(launcher, 'ensure_environment', lambda: calls.append('environment'))
    monkeypatch.setattr(launcher, 'ensure_gateway', lambda config: calls.append('gateway'))
    monkeypatch.setattr(launcher.subprocess, 'Popen', spawn)
    monkeypatch.setattr(launcher.webbrowser, 'open', calls.append)
    assert launcher.main(['--page-only']) == 0
    assert calls == ['environment', 'start server', 'http://localhost:8787']


def test_page_shortcut_quotes_checkout_path(tmp_path):
    script = path.with_name('build_page_shortcut.py')
    spec = importlib.util.spec_from_file_location('page_shortcut', script)
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    checkout = tmp_path / "User's research $(date)"
    shortcut = builder.build_shortcut(checkout)
    assert shortcut['WFWorkflowName'] == 'Daily Research - Open Page'
    action, = shortcut['WFWorkflowActions']
    assert action['WFWorkflowActionIdentifier'] == 'is.workflow.actions.runshellscript'
    assert shlex.split(action['WFWorkflowActionParameters']['Script']) == [
        'exec', '/usr/bin/python3', str(checkout.resolve() / 'scripts/launch.py'), '--page-only',
    ]


def test_full_launch_waits_for_page_only_then_submits_workflow(monkeypatch, tmp_path):
    page_has_lock = Event()
    full_at_lock = Event()
    lock_modes = []
    submissions = []
    real_flock = launcher.fcntl.flock

    def observe_lock(file, mode):
        if page_has_lock.is_set():
            lock_modes.append(mode)
            full_at_lock.set()
        real_flock(file, mode)

    def server(*, page_only=False):
        if page_only:
            page_has_lock.set()
            assert full_at_lock.wait(5)
        return {'today': '2026-12-03'}

    def http_json(path, **request):
        submissions.append((path, request))
        return {'started': True}

    monkeypatch.setattr(launcher, 'DATA', tmp_path)
    monkeypatch.setattr(launcher.fcntl, 'flock', observe_lock)
    monkeypatch.setattr(launcher, 'ensure_environment', lambda: None)
    monkeypatch.setattr(launcher, 'ensure_gateway', lambda config: None)
    monkeypatch.setattr(launcher, 'ensure_server', server)
    monkeypatch.setattr(launcher, 'http_json', http_json)
    with ThreadPoolExecutor(max_workers=1) as pool:
        page = pool.submit(launcher.main, ['--page-only', '--no-open'])
        assert page_has_lock.wait(5)
        assert launcher.main(['--no-open']) == 0
        assert page.result(timeout=5) == 0
    assert lock_modes == [launcher.fcntl.LOCK_EX]
    assert submissions == [('/api/workflow', {'method': 'POST', 'body': {'day': '2026-12-03'}})]
