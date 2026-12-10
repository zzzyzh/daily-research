import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from .config import DATA


def dumps(x): return json.dumps(x,ensure_ascii=False)
def normalized_title(title): return re.sub(r'[^\w]', '', title.casefold())
def arxiv_id(value):
    value = (value or '').strip()
    link = re.fullmatch(
        r'(?:https?://)?(?:(?:[a-z0-9-]+\.)*arxiv\.org/(abs|pdf)|(?:www\.)?huggingface\.co/papers)'
        r'/([^?#]+?)/?(?:[?#].*)?', value, re.I)
    if link:
        value = link[2]
        if (link[1] or '').lower() == 'pdf' and value.lower().endswith('.pdf'):
            value = value[:-4]
    else:
        value = re.sub(r'^arxiv:\s*', '', value, flags=re.I)
    # Both styles begin their numerical part with the submission year and month.
    match = re.fullmatch(
        r'((?:[0-9]{2}(?:0[1-9]|1[0-2])\.[0-9]{4,5}|'
        r'[a-z-]+(?:\.[a-z]{2})?/[0-9]{2}(?:0[1-9]|1[0-2])[0-9]{3}))(?:v[0-9]+)?',
        value, re.I)
    return match[1] if match else ''

def identity(p):
    aid=p.get('arxiv_id') or arxiv_id(p.get('url',''))
    if aid: return 'arxiv:'+aid
    if p.get('doi'): return 'doi:'+p['doi'].lower().removeprefix('https://doi.org/')
    return 'title:'+hashlib.sha256(normalized_title(p['title']).encode()).hexdigest()[:24]

@contextmanager
def connection():
    db=sqlite3.connect(DATA/'papers.sqlite',timeout=30)
    db.row_factory=sqlite3.Row
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback(); raise
    finally: db.close()

def init_db():
    with connection() as db:
        db.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS papers(id TEXT PRIMARY KEY,title_key TEXT, metadata TEXT, saved INTEGER DEFAULT 0, read INTEGER DEFAULT 0);
        CREATE INDEX IF NOT EXISTS paper_title ON papers(title_key);
        CREATE TABLE IF NOT EXISTS daily(day TEXT, paper_id TEXT, score REAL DEFAULT 0, evidence TEXT DEFAULT '{}', sources TEXT DEFAULT '[]', PRIMARY KEY(day,paper_id));
        CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE IF NOT EXISTS paper_activity(
            paper_id TEXT NOT NULL, action TEXT NOT NULL CHECK(action IN ('read', 'saved')),
            occurred_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY,day TEXT,started TEXT,finished TEXT,status TEXT,report TEXT);
        ''')
        if 'deep_read' not in [r[1] for r in db.execute('PRAGMA table_info(papers)')]:
            db.execute('ALTER TABLE papers ADD COLUMN deep_read INTEGER NOT NULL DEFAULT 0')
        if 'sources' not in [r[1] for r in db.execute('PRAGMA table_info(daily)')]:
            db.execute("ALTER TABLE daily ADD COLUMN sources TEXT DEFAULT '[]'")

def put_kv(key,value):
    with connection() as db: db.execute('INSERT OR REPLACE INTO kv VALUES (?,?)',(key,dumps(value)))

def get_kv(key,default=None):
    with connection() as db: r=db.execute('SELECT value FROM kv WHERE key=?',(key,)).fetchone()
    return json.loads(r[0]) if r else default

def ingest(day, papers):
    ids=[]
    with connection() as db:
        for p in papers:
            incoming_sources=p.get('sources',[])
            pid=identity(p); title_key=normalized_title(p['title'])
            r=db.execute('SELECT id,metadata FROM papers WHERE id=? OR title_key=? ORDER BY id=? DESC LIMIT 1',(pid,title_key,pid)).fetchone()
            if r:
                pid=r['id']; old=json.loads(r['metadata'])
                merged={**old,**{k:v for k,v in p.items() if v not in ('',None,[])}}
                merged['sources']=sorted(set(old.get('sources',[])+p.get('sources',[])))
                merged['links']={**old.get('links',{}),**p.get('links',{})}
                merged['tags']=sorted(set(old.get('tags',[])+p.get('tags',[])))
                p=merged
            p['id']=pid
            db.execute('INSERT INTO papers(id,title_key,metadata) VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET metadata=excluded.metadata,title_key=excluded.title_key',(pid,title_key,dumps(p)))
            day_row=db.execute('SELECT sources FROM daily WHERE day=? AND paper_id=?',(day,pid)).fetchone()
            day_sources=sorted(set((json.loads(day_row['sources']) if day_row else [])+incoming_sources))
            db.execute('INSERT INTO daily(day,paper_id,sources) VALUES (?,?,?) ON CONFLICT(day,paper_id) DO UPDATE SET sources=excluded.sources',(day,pid,dumps(day_sources)))
            ids.append(pid)
    return list(dict.fromkeys(ids))

def paper_row(r):
    return {**json.loads(r['metadata']),'saved':bool(r['saved']),'read':bool(r['read']),'deep_read':bool(r['deep_read']),'score':r['score'],'evidence':json.loads(r['evidence']),'sources':json.loads(r['day_sources'])}

def papers_for(day=None, deep_read=False):
    with connection() as db:
        if day:
            rows=db.execute('SELECT p.*,d.score,d.evidence,d.sources AS day_sources FROM papers p JOIN daily d ON d.paper_id=p.id WHERE d.day=? ORDER BY d.score DESC,p.id',(day,)).fetchall()
        else: rows=db.execute("""SELECT p.*,COALESCE(d.score,0) AS score,COALESCE(d.evidence,'{}') AS evidence,COALESCE(d.sources,'[]') AS day_sources
            FROM papers p LEFT JOIN daily d ON d.paper_id=p.id AND d.day=(SELECT MAX(d2.day) FROM daily d2 WHERE d2.paper_id=p.id)
            WHERE (?=1 AND p.deep_read=1) OR (?=0 AND p.saved=1) ORDER BY d.day DESC,d.score DESC""", (int(deep_read), int(deep_read))).fetchall()
    return [paper_row(r) for r in rows]

def save_scores(day,ranked):
    with connection() as db:
        for p in ranked: db.execute('UPDATE daily SET score=?,evidence=? WHERE day=? AND paper_id=?',(p['score'],dumps(p['evidence']),day,p['id']))

def history():
    with connection() as db:
        days=[dict(r) for r in db.execute('SELECT day,COUNT(*) AS count FROM daily GROUP BY day ORDER BY day DESC')]
        runs=[dict(r) for r in db.execute('SELECT * FROM runs ORDER BY id DESC LIMIT 40')]
    for r in runs: r['report']=json.loads(r['report'] or '{}')
    return {'days':days,'runs':runs}
