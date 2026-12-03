#!/usr/bin/env python3
"""Start the local model gateway, web reader and today's complete workflow with one command."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get('DAILY_PAPER_DATA', ROOT / 'data')).expanduser().resolve()
PYTHON = ROOT / '.venv/bin/python'
URL = 'http://localhost:8787'
LOCAL_API = 'http://127.0.0.1:8787'
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def say(message):
    print(message, flush=True)


def http_json(path, method='GET', body=None, timeout=5):
    payload = None if body is None else json.dumps(body).encode('utf-8')
    request = urllib.request.Request(LOCAL_API + path, data=payload, method=method,
                                     headers={'Content-Type': 'application/json'})
    with OPENER.open(request, timeout=timeout) as response:
        return json.load(response)


def get_status():
    try:
        result = http_json('/api/status')
    except urllib.error.HTTPError as error:
        raise RuntimeError('8787 端口已有其他服务，无法读取 Daily Research 状态。') from error
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return None
    if not isinstance(result, dict) or not {'today', 'job', 'settings', 'profile'}.issubset(result):
        raise RuntimeError('8787 端口的服务不是 Daily Research。')
    return result


def ensure_environment():
    if not PYTHON.exists():
        say('首次运行：正在创建 Python 环境…')
        subprocess.run([sys.executable, '-m', 'venv', str(ROOT / '.venv')], check=True)
        subprocess.run([str(PYTHON), '-m', 'pip', 'install', '--upgrade', 'pip'], check=True)
    ready = subprocess.run([str(PYTHON), '-c', 'import fastapi, uvicorn, httpx, sklearn, bs4, bibtexparser'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    if not ready:
        say('正在安装项目依赖…')
        subprocess.run([str(PYTHON), '-m', 'pip', 'install', '-r', str(ROOT / 'requirements.txt')], check=True)


def ensure_gateway(config):
    if config.get('llm_base_url', 'http://127.0.0.1:8003/v1').rstrip('/') != 'http://127.0.0.1:8003/v1':
        say('使用设置中已配置的 OpenAI 兼容接口。')
        return
    say('正在检查 cli2api · GPT-6.2 high…')
    log_path = DATA / 'launcher.log'
    with log_path.open('ab') as log:
        log_path.chmod(0o600)
        result = subprocess.run([str(ROOT / 'scripts/start-cli2api.sh')], cwd=ROOT,
                                stdout=log, stderr=log)
    if result.returncode:
        say('模型网关未就绪，详情见 data/launcher.log；页面和本地排序仍会启动。')
    else:
        say('模型网关已就绪。')


def ensure_server(*, page_only=False):
    current = get_status()
    if current is not None:
        say('阅读网站已在运行，复用现有服务。')
        return current
    say('正在启动阅读网站…')
    environment = dict(os.environ)
    environment['PYTHONPYCACHEPREFIX'] = str(DATA / 'pycache')
    if page_only:
        environment['DAILY_RESEARCH_DISABLE_SCHEDULER'] = '1'
    with (DATA / 'server.log').open('ab') as log:
        process = subprocess.Popen([str(PYTHON), '-m', 'daily_paper', 'serve'], cwd=ROOT,
                                   env=environment, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=log, start_new_session=True)
    (DATA / 'server.pid').write_text(str(process.pid))
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError('网站服务启动失败，请查看 data/server.log。')
        current = get_status()
        if current is not None:
            return current
        time.sleep(.5)
    raise RuntimeError('网站尚未就绪，请查看 data/server.log 后重试。')


def workflow_today(status):
    if status.get('workflow', {}).get('running'):
        say('完整流程已在运行，将继续检索、提炼 Idea 并导出 Markdown。')
        return
    try:
        result = http_json('/api/workflow', method='POST', body={'day': status['today']})
        say(('已复用' if result.get('reused') else '已启动') + ' ' + status['today'] + ' 的完整流程：论文检索 → Idea 提取与审阅 → Markdown 导出。')
        say('网页会显示每个阶段的进度和本次 token 用量。')
    except urllib.error.HTTPError as error:
        if error.code == 409:
            say('已有完整流程正在运行，请在网页查看进度。')
        elif error.code == 404:
            raise RuntimeError('当前网站仍运行旧版本，请重启网站服务以加载完整流程。') from error
        else:
            raise RuntimeError('启动完整流程失败，HTTP ' + str(error.code)) from error


def main(argv=None):
    parser = argparse.ArgumentParser(description='一键完成当天论文检索、Idea 提取和 Markdown 导出')
    parser.add_argument('--no-open', action='store_true', help='启动后不自动打开浏览器')
    parser.add_argument('--page-only', action='store_true', help='只打开本机阅读网站')
    args = parser.parse_args(argv)
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / 'launcher.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ensure_environment()
        if args.page_only:
            ensure_server(page_only=True)
        else:
            path = DATA / 'settings.json'
            config = json.loads(path.read_text()) if path.exists() else {}
            ensure_gateway(config)
            status = ensure_server()
            workflow_today(status)
        say('\n阅读网站：' + URL)
        say('可以收藏这个地址。服务已在后台运行，可以关闭此终端窗口。')
        if not args.no_open:
            webbrowser.open(URL)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        say('启动失败：' + str(error))
        if sys.stdin.isatty():
            input('按回车关闭…')
        raise SystemExit(1)
