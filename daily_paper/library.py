"""Read metadata only. Zotero's source database is never opened for writing."""
import json
import re
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path
import bibtexparser


def plain(value):
    from bs4 import BeautifulSoup
    value=str(value or '')
    return ' '.join((BeautifulSoup(value, 'html.parser').get_text(' ') if '<' in value else value).split())


def read_local(path):
    source = Path(path).expanduser()
    if not source.is_file(): raise ValueError('找不到 Zotero 数据库，请在设置中指定 zotero.sqlite 或导入文献文件。')
    # Zotero uses exclusive locking. Copy main + WAL only when neither changed
    # during the copy; let SQLite recover the copied WAL in our private snapshot.
    def stamps():
        return [(p.stat().st_mtime_ns, p.stat().st_size) if p.exists() else None
                for p in (source, Path(str(source) + '-wal'))]
    with tempfile.TemporaryDirectory(prefix='daily-research-zotero-') as d:
        dest = Path(d) / 'zotero.sqlite'
        for attempt in range(5):
            before = stamps()
            shutil.copyfile(source, dest)
            wal = Path(str(source) + '-wal')
            target_wal = Path(str(dest) + '-wal')
            if wal.exists(): shutil.copyfile(wal, target_wal)
            elif target_wal.exists(): target_wal.unlink()
            if before == stamps(): break
            time.sleep(.15)
        else: raise ValueError('Zotero 正在大量写入，请稍后重试。')
        with sqlite3.connect(dest) as db:
            db.row_factory = sqlite3.Row
            if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('Zotero 快照校验失败，请稍后重试。')
            collections = [dict(r) for r in db.execute('SELECT collectionID AS id, collectionName AS name, parentCollectionID AS parent FROM collections')]
            by_id = {c['id']: c for c in collections}
            def full_name(cid, seen=None):
                seen = set() if seen is None else seen
                if cid in seen or cid not in by_id: return ''
                seen.add(cid)
                c = by_id[cid]
                return ((full_name(c['parent'], seen) + '/') if c['parent'] in by_id else '') + c['name']
            for c in collections: c['path'] = full_name(c['id'])
            items = {r['itemID']: {'key': r['key'], 'library_id': r['libraryID'], 'title': '', 'abstract': '', 'added': r['dateAdded'],
                      'authors': [], 'tags': [], 'collections': [], 'url': '', 'doi': ''}
                     for r in db.execute("SELECT i.* FROM items i JOIN itemTypes t USING(itemTypeID) WHERE t.typeName NOT IN ('attachment','note','annotation') AND i.itemID NOT IN (SELECT itemID FROM deletedItems)")}
            fields = {'title':'title','abstractNote':'abstract','url':'url','DOI':'doi','date':'published','archiveID':'arxiv_id'}
            for r in db.execute('SELECT d.itemID, f.fieldName, v.value FROM itemData d JOIN fields f USING(fieldID) JOIN itemDataValues v USING(valueID)'):
                if r['itemID'] in items and r['fieldName'] in fields:
                    items[r['itemID']][fields[r['fieldName']]] = plain(r['value'])
            for r in db.execute('SELECT itemID, collectionID FROM collectionItems'):
                if r['itemID'] in items: items[r['itemID']]['collections'].append(r['collectionID'])
            for r in db.execute('SELECT ic.itemID, c.firstName, c.lastName FROM itemCreators ic JOIN creators c USING(creatorID) ORDER BY ic.orderIndex'):
                if r['itemID'] in items: items[r['itemID']]['authors'].append((r['firstName']+' '+r['lastName']).strip())
            for r in db.execute('SELECT it.itemID,t.name FROM itemTags it JOIN tags t USING(tagID)'):
                if r['itemID'] in items: items[r['itemID']]['tags'].append(r['name'])
    papers = [x for x in items.values() if x['title']]
    for c in collections: c['count'] = len(select_corpus(papers, collections, [c['id']]))
    return papers, collections


def parse_library(data, filename):
    text = data.decode('utf-8-sig')
    if filename.lower().endswith('.bib'):
        rows = bibtexparser.loads(text).entries
        out = [{'key': r.get('ID', str(i)), 'title': plain(r.get('title')), 'abstract': plain(r.get('abstract')),
                'authors': r.get('author','').split(' and '), 'doi':r.get('doi',''), 'url':r.get('url',''),
                'published':r.get('year',''), 'added':'', 'tags':[], 'collections':[]}
               for i,r in enumerate(rows)]
    else:
        obj = json.loads(text)
        rows = obj if isinstance(obj,list) else obj.get('items',[])
        if not isinstance(rows,list): raise ValueError('JSON 应为文献数组或含 items 数组的对象。')
        out=[]
        for i,item in enumerate(rows):
            r=item.get('data',item)
            if r.get('itemType') in ('attachment','note','annotation'): continue
            authors = r.get('creators',r.get('author',[]))
            if isinstance(authors,str): authors=[authors]
            out.append({'key':str(r.get('key',r.get('id',i))), 'title':plain(r.get('title')),
                        'abstract':plain(r.get('abstractNote',r.get('abstract',''))),
                        'authors':[a if isinstance(a,str) else ' '.join(filter(None,[a.get('firstName',a.get('given','')),a.get('lastName',a.get('family',a.get('name','')))])) for a in authors],
                        'doi':r.get('DOI',r.get('doi','')), 'url':r.get('url',r.get('URL','')),
                        'published':str(r.get('date','')), 'added':r.get('dateAdded',''),
                        'tags':[t if isinstance(t,str) else t.get('tag','') for t in r.get('tags',[])], 'collections':[]})
    out=[r for r in out if r['title']]
    if not out: raise ValueError('文件中未找到有效文献。支持 Zotero JSON、CSL JSON、Better BibTeX JSON 和 BibTeX。')
    return out, []


def select_corpus(papers, collections, selected):
    if not selected: return papers
    ids=set(selected)
    changed=True
    while changed:
        previous=len(ids)
        ids.update(c['id'] for c in collections if c.get('parent') in ids)
        changed=len(ids)>previous
    return [p for p in papers if ids.intersection(p.get('collections',[]))]
