import json
import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from daily_paper import store, zotero, zotero_pdf
from daily_paper.app import app
from daily_paper.config import Settings, save_settings


DAY = '2026-12-03'
IMPORT = '/api/zotero/import'


@pytest.fixture
def library(tmp_path):
    # The import uses the production snapshot reader against a separate, synthetic database.
    path = tmp_path / 'zotero.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE collections(collectionID, collectionName, parentCollectionID);
            CREATE TABLE items(itemID, itemTypeID, libraryID, key, dateAdded);
            CREATE TABLE itemTypes(itemTypeID, typeName);
            CREATE TABLE deletedItems(itemID);
            CREATE TABLE fields(fieldID, fieldName);
            CREATE TABLE itemData(itemID, fieldID, valueID);
            CREATE TABLE itemDataValues(valueID INTEGER PRIMARY KEY, value);
            CREATE TABLE collectionItems(itemID, collectionID);
            CREATE TABLE itemCreators(itemID, creatorID, orderIndex);
            CREATE TABLE creators(creatorID, firstName, lastName);
            CREATE TABLE itemTags(itemID, tagID);
            CREATE TABLE tags(tagID, name);
            INSERT INTO itemTypes VALUES (1, 'preprint');
            INSERT INTO fields VALUES (1,'title'), (2,'DOI'), (3,'archiveID'), (4,'repository');
        """)
        rows = [
            (1, {1: 'An earlier title', 2: 'https://doi.org/10.1234/AbC'}),
            (1, {1: 'An earlier preprint', 3: '2612.10018v1', 4: 'arXiv'}),
            (1, {1: 'SOFT-robots: a survey'}),
            (2, {1: 'Group library paper'}),
        ]
        for item_id, (library_id, fields) in enumerate(rows, start=1):
            db.execute('INSERT INTO items VALUES (?,1,?,?,?)', (item_id, library_id, str(item_id), DAY))
            for field_id, value in fields.items():
                value_id = db.execute('INSERT INTO itemDataValues(value) VALUES (?)', (value,)).lastrowid
                db.execute('INSERT INTO itemData VALUES (?,?,?)', (item_id, field_id, value_id))
    save_settings(Settings(zotero_path=str(path), auto_sync=False))
    return path


class Connector:
    def __init__(self):
        self.target = {'libraryID': 1, 'libraryName': 'Papers', 'libraryEditable': True, 'editable': True,
                       'id': 7, 'name': 'Methods', 'targets': [
                           {'id': 'L1', 'name': 'Papers', 'level': 0},
                           {'id': 'C7', 'name': 'Methods', 'level': 1},
                           {'id': 'C8', 'name': 'Reading', 'level': 2},
                           {'id': 'L2', 'name': 'Group', 'level': 0},
                           {'id': 'C22', 'name': 'Archive', 'level': 1}]}
        self.saves = []
        self.updates = []
        self.attachments = []
        self.resolver_available = False
        self.resolver_requests = []
        self.attachment_code = 201
        self.on_update = lambda request: httpx.Response(200, json={})
        self.on_save = lambda request: httpx.Response(201)
        self.online = True

    def handle(self, request):
        assert request.method == 'POST'
        assert (request.url.scheme, request.url.host, request.url.port) == ('http', '127.0.0.1', 23119)
        if not self.online:
            raise httpx.ConnectError('Zotero closed', request=request)
        if request.url.path == '/connector/getSelectedCollection':
            return httpx.Response(200, json=self.target)
        if request.url.path == '/connector/saveAttachment':
            self.attachments.append((request.headers, request.content))
            return httpx.Response(self.attachment_code)
        if request.url.path == '/connector/hasAttachmentResolvers':
            return httpx.Response(200, json=self.resolver_available)
        if request.url.path == '/connector/saveAttachmentFromResolver':
            self.resolver_requests.append(json.loads(request.content))
            return httpx.Response(201)
        if request.url.path == '/connector/updateSession':
            self.updates.append(json.loads(request.content))
            return self.on_update(request)
        assert request.url.path == '/connector/saveItems'
        self.saves.append(json.loads(request.content))
        return self.on_save(request)


@pytest.fixture
def connector(monkeypatch, library):
    mock = Connector()
    transport = httpx.MockTransport(mock.handle)
    monkeypatch.setattr(zotero, '_client', lambda: httpx.Client(base_url=zotero.BASE_URL, transport=transport))

    @contextmanager
    def download(url, config):
        assert url.startswith('https://arxiv.org/pdf/')
        data = b'%PDF-1.7\nfixture bytes'
        yield BytesIO(data), len(data)

    monkeypatch.setattr(zotero_pdf, '_download', download)
    return mock


@pytest.fixture
def api(connector):
    with TestClient(app) as client:
        yield client


def submit(api, ids, **kwargs):
    return api.post(IMPORT, json={'paper_ids': ids, 'target_id': 'C7', **kwargs})


def finished(api):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        state = api.get(IMPORT).json()
        if not state['running']:
            return state
        time.sleep(.01)
    pytest.fail('The import did not finish')


def result_states(job):
    return [row['status'] for row in job['results']]


def test_metadata_and_per_library_deduplication(api, connector, library):
    before = library.read_bytes()
    target = api.get('/api/zotero/status').json()['target']
    assert target == {'id': 'C7', 'library_id': 1, 'name': 'Papers / Methods',
                      'editable': True, 'files_editable': True}
    paper = {'title': 'Group library paper', 'authors': ['Ada Lovelace', '机器人实验室'],
             'abstract': 'Policy evaluation', 'published': '2026-11-30', 'tags': ['cs.RO'],
             'url': 'https://arxiv.org/abs/2612.00042v2', 'pdf': 'https://arxiv.org/pdf/2612.00042',
             'doi': 'doi:10.9999/ExAmPle'}
    ids = store.ingest(DAY, [
        {'title': 'A published title', 'doi': '10.1234/abc'},
        {'title': 'Revised preprint', 'url': 'https://arxiv.org/abs/2612.10018v4'},
        {'title': 'Soft Robots A Survey'}, paper])
    assert submit(api, ids + [ids[-1]]).status_code == 202
    job = finished(api)
    assert job['total'] == job['processed'] == 4
    assert result_states(job) == ['existing', 'existing', 'existing', 'imported']
    payload, = connector.saves
    item, = payload['items']
    assert item['itemType'] == 'preprint' and item['title'] == paper['title']
    assert item['abstractNote'] == paper['abstract'] and item['date'] == paper['published']
    assert [author['lastName'] for author in item['creators']] == paper['authors']
    assert item['DOI'] == '10.9999/example'
    assert (item['repository'], item['archiveID']) == ('arXiv', '2612.00042')
    assert item['url'] == 'https://arxiv.org/abs/2612.00042'
    assert {tag['tag'] for tag in item['tags']} >= {'cs.RO', 'Daily Research'}
    assert item['attachments'] == [] and paper['pdf'] in item['extra']
    assert all(p['evidence']['in_library'] for p in store.papers_for(DAY))
    assert library.read_bytes() == before
    assert list(library.parent.iterdir()) == [library]


def test_invalid_batch_origin_and_unavailable_target_never_save(api, connector):
    ids = store.ingest(DAY, [{'title': 'New paper'}])
    assert submit(api, ids + ['missing']).status_code == 404
    assert submit(api, ids, url='https://example.org/').status_code == 422
    assert api.post(IMPORT, json={'paper_ids': ids, 'target_id': 'C7'},
                    headers={'Origin': 'https://example.org'}).status_code == 403
    assert submit(api, ids, target_id='C999').status_code == 409
    assert submit(api, ids, target_id='C22').status_code == 409
    old_targets = connector.target['targets']
    connector.target['targets'] = []
    assert not api.get('/api/zotero/status').json()['editable']
    assert submit(api, ids).status_code == 409
    connector.target['targets'] = old_targets
    connector.online = False
    assert not api.get('/api/zotero/status').json()['connected']
    assert submit(api, ids).status_code == 503
    assert api.get(IMPORT).json()['status'] == 'idle'
    assert not connector.saves


@pytest.mark.parametrize('uncertain_response', ['timeout', 'server-error'])
def test_partial_import_and_explicit_retry(api, connector, uncertain_response):
    ids = store.ingest(DAY, [{'title': title} for title in ['Invalid item', 'Unconfirmed item', 'Last item']])

    def save(request):
        title = json.loads(request.content)['items'][0]['title']
        if title == 'Invalid item':
            return httpx.Response(400)
        if title == 'Unconfirmed item':
            if uncertain_response == 'timeout':
                raise httpx.ReadTimeout('Confirmation did not arrive', request=request)
            return httpx.Response(500)
        return httpx.Response(201)

    connector.on_save = save
    assert submit(api, ids).status_code == 202
    job = finished(api)
    assert job['status'] == 'partial' and result_states(job) == ['failed', 'uncertain', 'imported']
    assert [item['items'][0]['title'] for item in connector.saves] == ['Invalid item', 'Unconfirmed item', 'Last item']
    connector.on_save = lambda request: httpx.Response(201)
    assert submit(api, ids[:2]).status_code == 202
    assert result_states(finished(api)) == ['imported', 'uncertain']
    assert len(connector.saves) == 4
    assert submit(api, [ids[1]], retry_uncertain=True).status_code == 202
    assert result_states(finished(api)) == ['imported']
    assert len(connector.saves) == 5


def test_library_change_preserves_completed_items(api, connector):
    ids = store.ingest(DAY, [{'title': 'First'}, {'title': 'Second'}, {'title': 'Third'}])

    def switch_target(request):
        connector.target.update(libraryID=2, id=22, name='Archive')
        return httpx.Response(201)

    connector.on_save = switch_target
    assert submit(api, ids).status_code == 202
    job = finished(api)
    assert job['status'] == 'partial' and result_states(job) == ['imported', 'failed', 'failed']
    payload, = connector.saves
    assert payload['sessionID']
    assert connector.updates == [{'sessionID': payload['sessionID'], 'target': 'C7'}]
    assert [p['id'] for p in store.papers_for(DAY) if p['evidence'].get('in_library')] == ids[:1]


def test_running_job_and_restart_at_save_boundary(api, connector):
    ids = store.ingest(DAY, [{'title': 'In flight'}, {'title': 'Still queued'}])
    entered, release = threading.Event(), threading.Event()

    def hold_response(request):
        entered.set()
        if not release.wait(5):
            raise RuntimeError('Test did not release connector')
        return httpx.Response(201)

    connector.on_save = hold_response
    assert submit(api, ids).status_code == 202
    try:
        assert entered.wait(5)
        # Capture the exact durable state while the Connector has the request.
        snapshot = api.get(IMPORT).json()
        ledger = store.get_kv(zotero.UNCERTAIN_KEY)
        assert result_states(snapshot) == ['importing', 'pending']
        assert submit(api, ids).status_code == 409
        zotero.recover()
        assert api.get(IMPORT).json()['running']
    finally:
        release.set()
    assert result_states(finished(api)) == ['imported', 'imported']

    store.put_kv(zotero.JOB_KEY, snapshot)
    store.put_kv(zotero.UNCERTAIN_KEY, ledger)
    connector.saves.clear()
    with TestClient(app) as restarted:
        recovered = restarted.get(IMPORT).json()
        assert recovered['status'] == 'interrupted'
        assert result_states(recovered) == ['uncertain', 'failed']
        assert submit(restarted, ids).status_code == 202
        assert result_states(finished(restarted)) == ['uncertain', 'imported']
    assert [save['items'][0]['title'] for save in connector.saves] == ['Still queued']


def test_worker_start_failure_releases_import_lock(api, connector, monkeypatch):
    ids = store.ingest(DAY, [{'title': 'Start again'}])

    class UnavailableThread(threading.Thread):
        def start(self):
            raise RuntimeError('Cannot start a new thread')

    with monkeypatch.context() as patch:
        patch.setattr(zotero, 'threading', SimpleNamespace(Thread=UnavailableThread))
        assert submit(api, ids).status_code == 503
    assert result_states(finished(api)) == ['failed']
    assert not connector.saves
    assert submit(api, ids).status_code == 202
    assert result_states(finished(api)) == ['imported']


def test_unavailable_ledger_preserves_earlier_uncertain_saves(api, connector, monkeypatch):
    ids = store.ingest(DAY, [{'title': 'Unconfirmed'}, {'title': 'Next batch'}])
    connector.on_save = lambda request: httpx.Response(500)
    assert submit(api, ids[:1]).status_code == 202
    assert result_states(finished(api)) == ['uncertain']
    get_kv = store.get_kv

    def unavailable(key, default=None):
        if key == zotero.UNCERTAIN_KEY:
            raise sqlite3.OperationalError('Temporarily unavailable')
        return get_kv(key, default)

    with monkeypatch.context() as patch:
        patch.setattr(store, 'get_kv', unavailable)
        assert submit(api, ids[1:]).status_code == 202
        assert result_states(finished(api)) == ['failed']
    assert submit(api, ids[:1]).status_code == 202
    assert result_states(finished(api)) == ['uncertain']
    assert len(connector.saves) == 1


@pytest.mark.parametrize('response', [httpx.Response(400, json={'error': 'COLLECTION_NOT_FOUND'}),
                                      httpx.Response(200, json={'error': 'unexpected'})])
def test_unconfirmed_destination_does_not_mark_import_or_resend(api, connector, response):
    ids = store.ingest(DAY, [{'title': 'Unconfirmed destination'}])
    connector.on_update = lambda request: response
    assert submit(api, ids).status_code == 202
    job = finished(api)
    assert job['status'] == 'partial' and result_states(job) == ['uncertain']
    assert not store.papers_for(DAY)[0]['evidence'].get('in_library')
    save, = connector.saves
    assert connector.updates == [{'sessionID': save['sessionID'], 'target': 'C7'}]
    assert submit(api, ids).status_code == 202
    assert result_states(finished(api)) == ['uncertain']
    assert len(connector.saves) == len(connector.updates) == 1


@pytest.mark.parametrize('switch_to', ['uploaded-library', 'new-local-path'])
def test_finishing_import_preserves_current_library_profile(api, connector, library, switch_to):
    ids = store.ingest(DAY, [{'title': 'Finish after profile switch'}])
    entered, release = threading.Event(), threading.Event()

    def hold_save(request):
        entered.set()
        assert release.wait(5)
        return httpx.Response(201)

    connector.on_save = hold_save
    assert submit(api, ids).status_code == 202
    try:
        assert entered.wait(5)
        if switch_to == 'uploaded-library':
            payload = json.dumps([{'title': 'My uploaded paper', 'itemType': 'journalArticle'}])
            result = api.post('/api/library/import', files={'file': ('new.json', payload, 'application/json')})
            assert result.status_code == 200 and result.json()['mode'] == 'import'
        else:
            new_path = library.with_name('other.sqlite')
            shutil.copyfile(library, new_path)
            with sqlite3.connect(new_path) as db:
                db.execute("UPDATE itemDataValues SET value='A different local profile' WHERE value='An earlier title'")
            config = api.get('/api/status').json()['settings']
            assert api.put('/api/settings', json={**config, 'zotero_path': str(new_path)}).status_code == 200
            assert api.post('/api/library/sync').status_code == 200
        selected = store.get_kv('library')
    finally:
        release.set()
    assert result_states(finished(api)) == ['imported']
    assert store.get_kv('library') == selected


def test_wrong_collection_cannot_resolve_unconfirmed_destination(api, connector, library):
    title = 'Check collection membership'
    ids = store.ingest(DAY, [{'title': title}])
    connector.on_update = lambda request: httpx.Response(400, json={'error': 'COLLECTION_NOT_FOUND'})
    assert submit(api, ids).status_code == 202
    assert result_states(finished(api)) == ['uncertain']

    # Model the desktop client having stored the item in another collection of the same library.
    with sqlite3.connect(library) as db:
        db.executemany('INSERT INTO collections VALUES (?,?,NULL)', [(7, 'Methods'), (9, 'Other')])
        db.execute('INSERT INTO items VALUES (5,1,1,?,?)', ('WRONGCOL', DAY))
        value_id = db.execute('INSERT INTO itemDataValues(value) VALUES (?)', (title,)).lastrowid
        db.execute('INSERT INTO itemData VALUES (5,1,?)', (value_id,))
        db.execute('INSERT INTO collectionItems VALUES (5,9)')
    assert submit(api, ids, retry_uncertain=True).status_code == 202
    assert result_states(finished(api)) == ['uncertain']
    assert len(connector.saves) == len(connector.updates) == 1

    with sqlite3.connect(library) as db:
        db.execute('INSERT INTO collectionItems VALUES (5,7)')
    assert submit(api, ids).status_code == 202
    assert result_states(finished(api)) == ['existing']
    assert len(connector.saves) == len(connector.updates) == 1
    assert not store.get_kv(zotero.UNCERTAIN_KEY)


def test_select_nested_collection_from_root_and_attach_pdf(api, connector):
    connector.target.update(id=None, name='Papers')
    status = api.get('/api/zotero/status').json()
    assert status['target']['id'] == 'L1'
    assert [(target['id'], target['name']) for target in status['targets']] == [
        ('L1', 'Papers'), ('C7', 'Papers / Methods'), ('C8', 'Papers / Methods / Reading')]
    ids = store.ingest(DAY, [{'title': 'Nested collection PDF', 'url': 'https://arxiv.org/abs/2612.00042'}])
    assert submit(api, ids, target_id='C8').status_code == 202
    job = finished(api)
    assert job['target']['id'] == 'C8'
    assert job['results'][0]['status'] == 'imported'
    assert job['results'][0]['pdf_status'] == 'attached'
    save, = connector.saves
    assert connector.updates == [{'sessionID': save['sessionID'], 'target': 'C8'}]
    (headers, pdf), = connector.attachments
    assert headers['content-type'] == 'application/pdf'
    assert int(headers['content-length']) == len(pdf)
    assert pdf.startswith(b'%PDF-')
    assert json.loads(headers['X-Metadata']) == {
        'sessionID': save['sessionID'], 'parentItemID': ids[0],
        'title': 'Full Text PDF', 'url': 'https://arxiv.org/pdf/2612.00042'}


def test_missing_pdf_preserves_item_and_falls_back_to_resolver(api, connector):
    connector.attachment_code = 200  # The Connector responds 200 for a non-writable file target.
    ids = store.ingest(DAY, [{'title': 'PDF refused', 'url': 'https://arxiv.org/abs/2612.00045'}])
    assert submit(api, ids).status_code == 202
    row = finished(api)['results'][0]
    assert row['status'] == 'imported' and row['pdf_status'] == 'failed'
    assert store.papers_for(DAY)[0]['evidence']['in_library']
    assert not connector.resolver_requests

    connector.resolver_available = True
    ids = store.ingest(DAY, [{'title': 'Publisher paper', 'url': 'https://doi.org/10.9999/example'}])
    assert submit(api, ids).status_code == 202
    assert finished(api)['results'][0]['pdf_status'] == 'attached'
    assert connector.saves[-1]['items'][0]['DOI'] == '10.9999/example'
    assert connector.resolver_requests[-1]['itemID'] == ids[0]
