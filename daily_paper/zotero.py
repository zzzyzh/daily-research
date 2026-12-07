"""Save selected papers through Zotero's local Connector, never by writing its DB."""
import fcntl
import json
import re
import threading
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx

from . import store
from .config import DATA, settings
from .library import read_local
from .zotero_pdf import save_pdf

BASE_URL = 'http://127.0.0.1:23119'
JOB_KEY = 'zotero:import'
UNCERTAIN_KEY = 'zotero:uncertain'
_lock = threading.Lock()


class ZoteroError(Exception):
    def __init__(self, message, code=400, uncertain=False):
        super().__init__(message)
        self.code = code
        self.uncertain = uncertain


def _client():
    return httpx.Client(base_url=BASE_URL, trust_env=False, timeout=httpx.Timeout(30, connect=3),
                        headers={'User-Agent': 'DailyResearch/0.1', 'X-Zotero-Connector-API-Version': '3'})


def _request(client, endpoint, payload):
    saving = endpoint == '/connector/saveItems'
    try:
        response = client.post(endpoint, json=payload)
    except httpx.ConnectError as exc:
        raise ZoteroError('无法连接本机 Zotero，请先打开 Zotero 桌面端。', 503) from exc
    except httpx.RequestError as exc:
        message = ('Zotero 未确认保存结果，请先在 Zotero 中核对该论文。' if saving
                   else '读取 Zotero 状态超时，请确认桌面端已就绪后重新检测。')
        raise ZoteroError(message, 503, uncertain=saving) from exc
    if saving and response.status_code == 201:
        return {}
    if not saving and response.status_code == 200:
        try:
            return response.json()
        except ValueError as exc:
            raise ZoteroError('Zotero 返回了无法识别的状态，请重新检测。', 502) from exc
    uncertain = saving and (response.status_code >= 500 or response.status_code == 409)
    message = (f'Zotero 未确认保存结果（HTTP {response.status_code}），请在 Zotero 中核对该论文。'
               if uncertain else f'Zotero 请求失败（HTTP {response.status_code}），请检查桌面端是否允许本机连接。')
    raise ZoteroError(message, 503, uncertain)


def _targets(client):
    data = _request(client, '/connector/getSelectedCollection', {})
    if not isinstance(data, dict) or not isinstance(data.get('libraryID'), int):
        raise ZoteroError('无法读取 Zotero 的目标文献库。', 502)
    library_id = data['libraryID']
    target_id = 'C' + str(data['id']) if data.get('id') else 'L' + str(library_id)
    editable = bool(data.get('libraryEditable') and data.get('editable', True))
    active = {'id': target_id, 'name': data.get('name') or data.get('libraryName') or 'Zotero',
              'library_id': library_id, 'editable': editable}
    targets = {}
    path = []
    entry_library = None
    for entry in data.get('targets', []):
        entry_id = entry.get('id', '')
        level = entry.get('level', 0)
        if re.fullmatch(r'L[1-9][0-9]*', entry_id):
            entry_library = int(entry_id[1:])
            path = []
        elif entry_library is None or not re.fullmatch(r'C[1-9][0-9]*', entry_id):
            continue
        path = path[:level] + [entry.get('name', '')]
        targets[entry_id] = {'id': entry_id, 'name': ' / '.join(path), 'library_id': entry_library,
                             'editable': True, 'files_editable': entry.get('filesEditable', True)}
    if target_id in targets:
        active['name'] = targets[target_id]['name']
    return active, targets


def connection_status():
    try:
        with _client() as client:
            active, targets = _targets(client)
        # The Connector initially saves in the desktop's active library.
        available = [target for target in targets.values() if target['library_id'] == active['library_id']]
        default = targets.get(active['id']) or (available[0] if available else None)
        return {'connected': True, 'editable': bool(available), 'target': default, 'targets': available,
                'message': '已连接本机 Zotero' if available else '请在 Zotero 中打开可写文献库，再刷新集合。'}
    except ZoteroError as exc:
        return {'connected': False, 'editable': False, 'target': None, 'targets': [], 'message': str(exc)}


def job_status():
    return store.get_kv(JOB_KEY, {'running': False, 'status': 'idle', 'total': 0, 'processed': 0,
                                 'counts': {s: 0 for s in ('imported', 'existing', 'failed', 'uncertain')},
                                 'results': [], 'message': '', 'error': ''})


def _save(job, uncertain=None):
    job['counts'] = {s: sum(r['status'] == s for r in job['results'])
                     for s in ('imported', 'existing', 'failed', 'uncertain')}
    job['processed'] = sum(job['counts'].values()) - sum(r.get('pdf_status') == 'pending' for r in job['results'])
    with store.connection() as db:
        db.execute('INSERT OR REPLACE INTO kv VALUES (?,?)', (JOB_KEY, store.dumps(job)))
        if uncertain is not None:
            db.execute('INSERT OR REPLACE INTO kv VALUES (?,?)', (UNCERTAIN_KEY, store.dumps(uncertain)))


def recover():
    with open(DATA / 'zotero-import.lock', 'a') as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        job = job_status()
        if not job['running']:
            return
        for row in job['results']:
            if row.get('pdf_status') == 'pending':
                row.update(pdf_status='uncertain', pdf_message='服务重启，PDF 保存未获确认，请在 Zotero 核对。')
            if row['status'] == 'importing':
                row.update(status='uncertain', message='服务重启，保存结果未确认，请先在 Zotero 中核对。')
            elif row['status'] == 'pending':
                row.update(status='failed', message='服务重启，这篇论文尚未导入，可重试。')
        job.update(running=False, status='interrupted', message='上次导入已中断', error='')
        _save(job)


def _doi(value):
    return re.sub(r'^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)', '', str(value or '').strip(), flags=re.I).lower()


def _paper_doi(paper):
    doi = _doi(paper.get('doi'))
    if doi:
        return doi
    url = urlparse(paper.get('url') or '')
    if url.hostname in ('doi.org', 'dx.doi.org') and re.fullmatch(r'10\.\d{4,9}/\S+', url.path.lstrip('/')):
        return url.path.lstrip('/').lower()
    return ''


def _arxiv_id(paper):
    links = paper.get('links', {})
    for url in (links.get('arxiv'), links.get('hf'), paper.get('url'), paper.get('pdf')):
        aid = store.arxiv_id(url)
        if aid:
            return aid
    # Older Scholar records guessed this field from arbitrary publisher URLs.
    if set(paper.get('sources', [])) == {'scholar'}:
        return ''
    return store.arxiv_id(paper.get('arxiv_id'))


def _identifiers(paper):
    result = set()
    aid = _arxiv_id(paper)
    doi = _paper_doi(paper)
    title = store.normalized_title(paper.get('title', ''))
    if aid:
        result.add(('arxiv', aid.casefold()))
    if doi:
        result.add(('doi', doi))
    if title:
        result.add(('title', title))
    return result


def _http_url(value):
    value = str(value or '')
    parsed = urlparse(value)
    return value if parsed.scheme in ('http', 'https') and parsed.netloc else ''


def to_item(paper):
    aid = _arxiv_id(paper)
    url = _http_url(paper.get('url'))
    if aid and (not url or store.arxiv_id(url)):
        url = 'https://arxiv.org/abs/' + aid
    creators = []
    for author in paper.get('authors', []):
        if isinstance(author, str) and author.strip():
            # Preserve the supplied name rather than guessing family-name boundaries.
            creators.append({'creatorType': 'author', 'lastName': author.strip(), 'fieldMode': 1})
    tags = list(dict.fromkeys(['Daily Research'] + [str(t) for t in paper.get('tags', []) if t]))
    item = {'id': paper['id'], 'itemType': 'preprint' if aid else 'journalArticle',
            'title': paper['title'], 'abstractNote': paper.get('abstract', ''), 'creators': creators,
            'date': paper.get('published', ''), 'url': url, 'DOI': _paper_doi(paper),
            'tags': [{'tag': tag} for tag in tags], 'attachments': []}
    extra = ['Imported from Daily Research']
    if aid:
        item.update(repository='arXiv', archiveID=aid)
    pdf = _http_url(paper.get('pdf'))
    if pdf:
        extra.append('PDF: ' + pdf)
    item['extra'] = '\n'.join(extra)
    return item


def _papers(ids):
    ids = list(dict.fromkeys(ids))
    with store.connection() as db:
        rows = db.execute('SELECT id,metadata FROM papers WHERE id IN (' + ','.join('?' for _ in ids) + ')', ids).fetchall()
    found = {row['id']: {**json.loads(row['metadata']), 'id': row['id']} for row in rows}
    if any(pid not in found for pid in ids):
        raise ZoteroError('部分所选论文已不存在，请刷新列表后重新选择。', 404)
    return [found[pid] for pid in ids]


def start(ids, target_id, retry_uncertain=False):
    if not _lock.acquire(blocking=False):
        raise ZoteroError('已有 Zotero 导入任务正在运行，请等待完成。', 409)
    guard = None
    try:
        guard = open(DATA / 'zotero-import.lock', 'a')
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ZoteroError('已有 Zotero 导入任务正在运行，请等待完成。', 409) from exc
        papers = _papers(ids)
        with _client() as client:
            active, targets = _targets(client)
        target = targets.get(target_id)
        if target is None:
            raise ZoteroError('所选集合已删除或不可写，请刷新集合后再试。', 409)
        if target['library_id'] != active['library_id']:
            raise ZoteroError('请在 Zotero 中打开所选集合所在的文献库，再刷新集合。', 409)
        config = settings()
        try:
            library, _ = read_local(config.zotero_path)
        except Exception as exc:
            raise ZoteroError('无法读取本机 Zotero 文献库以检查重复。请检查设置中的 zotero.sqlite 路径。') from exc
        existing = set()
        at_target = set()
        for paper in library:
            if paper.get('library_id') == target['library_id']:
                existing.update(_identifiers(paper))
                if target['id'].startswith('L') or int(target['id'][1:]) in paper.get('collections', []):
                    at_target.update(_identifiers(paper))
        job = {'id': uuid.uuid4().hex, 'running': True, 'status': 'running', 'target': target,
               'total': len(papers), 'started': datetime.now(timezone.utc).isoformat(),
               'message': '准备导入所选论文', 'error': '',
               'results': [{'id': p['id'], 'title': p['title'], 'status': 'pending', 'message': '',
                            'source_url': _http_url(p.get('url'))} for p in papers]}
        _save(job)
        response = json.loads(json.dumps(job))
        thread = threading.Thread(target=_run, args=(job, papers, existing, at_target, config, retry_uncertain, guard), daemon=True)
        try:
            thread.start()
        except RuntimeError as exc:
            for row in job['results']:
                row.update(status='failed', message='导入任务未启动，可重试。')
            job.update(running=False, status='partial', error='无法启动导入任务。')
            _save(job)
            raise ZoteroError(job['error'], 503) from exc
        return response
    except Exception:
        if guard:
            guard.close()
        _lock.release()
        raise


def _run(job, papers, existing, at_target, config, retry_uncertain, guard):
    uncertain = None
    try:
        uncertain = store.get_kv(UNCERTAIN_KEY, {})
        with _client() as client:
            for paper, row in zip(papers, job['results']):
                identity = str(job['target']['library_id']) + ':' + paper['id']
                identifiers = _identifiers(paper)
                if identifiers & existing and uncertain.get(identity, {}).get('target_unconfirmed') and not identifiers & at_target:
                    row.update(status='uncertain', message='论文已在文献库中，但目标集合未确认。请在 Zotero 将它放入所选集合后重试，不会重复创建。')
                    _save(job)
                    continue
                if identifiers & existing:
                    message = ('所选位置已有此论文。' if identifiers & at_target
                               else '此论文已在同一文献库的其他位置。可在 Zotero 将现有条目添加到所选集合。')
                    row.update(status='existing', message=message)
                    uncertain.pop(identity, None)
                    _save(job, uncertain)
                    continue
                if identity in uncertain and not retry_uncertain:
                    row.update(status='uncertain', message='上次保存结果未确认，请在 Zotero 核对后勾选允许重试。')
                    _save(job)
                    continue
                active, targets = _targets(client)
                target = targets.get(job['target']['id'])
                if not target or active['library_id'] != target['library_id']:
                    raise ZoteroError('所选集合不可用，或 Zotero 已切换文献库。请刷新集合。', 409)
                if not active['editable']:
                    raise ZoteroError('请在 Zotero 中选择该文献库内任意可写位置，再重新导入。', 409)
                row.update(status='importing', message='正在保存到 Zotero')
                job['message'] = f"正在导入 {job['processed'] + 1}/{job['total']}：{paper['title']}"
                session_id = uuid.uuid4().hex
                uncertain[identity] = {'job_id': job['id'], 'title': paper['title'], 'target_unconfirmed': True}
                _save(job, uncertain)
                try:
                    _request(client, '/connector/saveItems', {'sessionID': session_id,
                             'uri': _http_url(paper.get('url')), 'items': [to_item(paper)]})
                    try:
                        confirmation = _request(client, '/connector/updateSession', {'sessionID': session_id, 'target': job['target']['id']})
                        if confirmation != {}:
                            raise ZoteroError('Zotero 返回了无法确认的目标位置回执。', 502, True)
                    except ZoteroError as exc:
                        raise ZoteroError('论文可能已保存，但 Zotero 未确认目标集合。请在 Zotero 核对位置后重试。', 503, True) from exc
                except ZoteroError as exc:
                    row.update(status='uncertain' if exc.uncertain else 'failed', message=str(exc))
                    if not exc.uncertain:
                        uncertain.pop(identity, None)
                else:
                    row.update(status='imported', message='已保存到 Zotero')
                    uncertain.pop(identity, None)
                    existing.update(identifiers)
                    at_target.update(identifiers)
                    row['pdf_status'] = 'pending'
                    job['message'] = f"正在获取 PDF：{paper['title']}"
                    _save(job, uncertain)
                    if target['files_editable']:
                        row['pdf_status'], row['pdf_message'] = save_pdf(
                            client, session_id, paper['id'], _arxiv_id(paper), config)
                    else:
                        row.update(pdf_status='unavailable', pdf_message='该文献库未开放附件写入权限。')
                _save(job, uncertain)
    except Exception as exc:
        job['error'] = str(exc) if isinstance(exc, ZoteroError) else '导入中断，请查看逐篇结果后重试。'
        for row in job['results']:
            if row.get('pdf_status') == 'pending':
                row.update(pdf_status='uncertain', pdf_message='PDF 保存未获确认，请在 Zotero 中核对。')
            if row['status'] == 'importing':
                row.update(status='uncertain', message='保存结果未确认，请先在 Zotero 中核对。')
            elif row['status'] == 'pending':
                row.update(status='failed', message=job['error'])
    finally:
        try:
            imported = [r['id'] for r in job['results'] if r['status'] in ('imported', 'existing')]
            if imported:
                with store.connection() as db:
                    db.executemany("UPDATE daily SET evidence=json_set(evidence,'$.in_library',json('true')) WHERE paper_id=?", [(pid,) for pid in imported])
                from . import service
                if config.library_mode == 'local' and service.lock.acquire(blocking=False):
                    try:
                        current = settings()
                        if current.library_mode == 'local' and current.zotero_path == config.zotero_path:
                            service.refresh_library(current)
                    except Exception:
                        job['error'] = '论文导入结果已保存，研究画像暂未刷新，可在文献库页面重新读取。'
                    finally:
                        service.lock.release()
        except Exception:
            job['error'] = 'Zotero 导入结果已保留，页面文献状态更新失败，请重新读取文献库。'
        job.update(running=False, finished=datetime.now(timezone.utc).isoformat())
        job['status'] = 'partial' if any(r['status'] in ('failed', 'uncertain') for r in job['results']) else 'completed'
        if job['status'] == 'partial':
            job['message'] = '部分论文未完成导入，请查看结果'
        elif any(r.get('pdf_status') not in (None, 'attached') for r in job['results']):
            job['message'] = '条目已处理，部分 PDF 未保存'
        else:
            job['message'] = '导入完成'
        try:
            _save(job, uncertain)
        finally:
            guard.close()
            _lock.release()
