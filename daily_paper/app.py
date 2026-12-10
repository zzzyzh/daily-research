import threading
import os
from typing import Optional
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from fastapi import FastAPI, HTTPException, UploadFile, File, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from .config import ROOT, DATA, Settings, settings, save_settings, today
from . import archive, service, store, workflow, stats, zotero, reminders
from .library import parse_library
from .sources import parse_scholar


@asynccontextmanager
async def lifespan(app):
    store.init_db()
    import fcntl
    with open(DATA/'sync.lock','a') as guard:
        try:
            fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with store.connection() as db:
                db.execute("UPDATE runs SET status='interrupted',finished=started WHERE status='running'")
        except BlockingIOError: pass
    workflow.recover()
    zotero.recover()
    reminders.recover()
    stop=threading.Event()
    if os.environ.get('DAILY_RESEARCH_DISABLE_SCHEDULER') != '1':
        threading.Thread(target=service.scheduler,args=(stop,),daemon=True).start()
    yield
    stop.set()

app=FastAPI(title='Daily Research',version='0.1.0',lifespan=lifespan)

@app.middleware('http')
async def local_guard(request:Request,call_next):
    from urllib.parse import urlparse
    host=request.headers.get('host','').split(':')[0]
    if host not in ('127.0.0.1','localhost','[','testserver'):
        from fastapi.responses import JSONResponse
        return JSONResponse({'detail':'请通过 localhost 或 127.0.0.1 访问'},status_code=403)
    origin=request.headers.get('origin')
    if request.method not in ('GET','HEAD','OPTIONS') and origin and urlparse(origin).netloc!=request.headers.get('host'):
        from fastapi.responses import JSONResponse
        return JSONResponse({'detail':'请求来源不匹配'},status_code=403)
    return await call_next(request)

@app.get('/')
def home(): return FileResponse(Path(__file__).parent/'static/index.html')
app.mount('/static',StaticFiles(directory=Path(__file__).parent/'static'),name='static')

@app.get('/api/status')
def status():
    return {'today':today(),'job':service.job,'profile':service.profile(),'settings':settings().model_dump(),'workflow':workflow.status()}

@app.get('/api/history')
def history(): return {**store.history(),'storage':archive.storage()}

@app.get('/api/papers')
def papers(day:str='',saved:bool=False,deep_read:bool=False):
    if day:
        try: date.fromisoformat(day)
        except ValueError: raise HTTPException(422,'日期格式必须为 YYYY-MM-DD')
    rows=store.papers_for(None if saved or deep_read else (day or today()), deep_read=deep_read)
    return {'papers':rows,'day':day or today()}

@app.put('/api/settings')
def update_settings(body:Settings):
    if service.job['running'] or workflow.is_running(): raise HTTPException(409,'完整流程或同步正在运行，请完成后修改设置')
    if not service.lock.acquire(blocking=False): raise HTTPException(409,'文献库正在更新，请稍后保存设置')
    try:
        save_settings(body)
        return body.model_dump()
    finally: service.lock.release()

@app.post('/api/library/sync')
def sync_library():
    if workflow.is_running(): raise HTTPException(409,'完整流程正在运行，请完成后更新文献库')
    if not service.lock.acquire(blocking=False): raise HTTPException(409,'另一个任务正在运行')
    try:
        service.refresh_library()
        return service.profile()
    except Exception as e: raise HTTPException(400,str(e))
    finally: service.lock.release()

@app.post('/api/library/import')
async def import_library(file:UploadFile=File(...)):
    content=await file.read(20*1024*1024+1)
    if len(content)>20*1024*1024: raise HTTPException(413,'文件不能超过 20 MB')
    if service.job['running'] or workflow.is_running(): raise HTTPException(409,'完整流程或同步正在运行，请稍后导入')
    if not service.lock.acquire(blocking=False): raise HTTPException(409,'文献库正在更新，请稍后导入')
    try:
        papers,collections=parse_library(content,file.filename or 'library.json')
        store.put_kv('library',{'papers':papers,'collections':collections,'synced_at':service.now(),'mode':'import'})
        s=settings(); s.library_mode='import'; s.collection_ids=[]; save_settings(s)
        return service.profile()
    except Exception as e: raise HTTPException(400,str(e))
    finally: service.lock.release()

@app.post('/api/scholar/import')
async def import_scholar(day:str='',file:UploadFile=File(...)):
    if workflow.is_running(): raise HTTPException(409,'完整流程正在运行，请完成后导入')
    day=day or today()
    try: date.fromisoformat(day)
    except ValueError: raise HTTPException(422,'日期格式必须为 YYYY-MM-DD')
    content=await file.read(20*1024*1024+1)
    if len(content)>20*1024*1024: raise HTTPException(413,'文件不能超过 20 MB')
    if not service.lock.acquire(blocking=False): raise HTTPException(409,'另一个任务正在运行')
    try:
        papers=parse_scholar(content,file.filename or 'scholar.html',day)
        ids=store.ingest(day,papers); service.rerank(day)
        return {'count':len(ids),'day':day}
    except Exception as e: raise HTTPException(400,str(e))
    finally: service.lock.release()

class SyncRequest(BaseModel):
    day: str = ''

@app.post('/api/sync')
def sync(body:SyncRequest):
    day=body.day or today()
    try:
        selected=date.fromisoformat(day)
        if selected>date.fromisoformat(today()): raise ValueError()
    except ValueError: raise HTTPException(422,'请选择今天或以前的有效日期')
    if service.job['running'] or service.lock.locked() or workflow.is_running(): raise HTTPException(409,'同步或完整流程正在进行中')
    service.job.update(running=True,message='准备同步',result=None)
    threading.Thread(target=service.synchronize,args=(day,),daemon=True).start()
    return {'started':True,'day':day}

class PaperState(BaseModel):
    saved: Optional[bool] = None
    read: Optional[bool] = None
    deep_read: Optional[bool] = None

@app.patch('/api/paper-state')
def paper_state(id:str,body:PaperState):
    with store.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        previous=db.execute('SELECT id,saved,read,deep_read FROM papers WHERE id=?',(id,)).fetchone()
        if previous is None: raise HTTPException(404,'论文不存在')
        changes=body.model_dump(exclude_none=True)
        for key,value in changes.items():
            db.execute(f'UPDATE papers SET {key}=? WHERE id=?',(int(value),id))
        stats.record_state_change(db,id,previous,changes)
    return {'ok':True}

class BatchPaperState(BaseModel):
    paper_ids: list[str] = Field(min_length=1, max_length=500)
    deep_read: bool

@app.patch('/api/paper-state/batch')
def batch_paper_state(body:BatchPaperState):
    ids=list(dict.fromkeys(body.paper_ids))
    with store.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        found=db.execute('SELECT id FROM papers WHERE id IN ('+','.join('?' for _ in ids)+')',ids).fetchall()
        if len(found)!=len(ids): raise HTTPException(404,'部分所选论文已不存在，请刷新后重试')
        db.executemany('UPDATE papers SET deep_read=? WHERE id=?',[(int(body.deep_read),pid) for pid in ids])
    return {'updated':len(ids)}

@app.get('/api/export')
def export(day:str=''):
    return {'day':day or today(),'papers':store.papers_for(day or today())}

class ApiKeyRequest(BaseModel):
    api_key: str

@app.put('/api/llm/key')
def set_api_key(body:ApiKeyRequest):
    from .llm import save_key
    save_key(body.api_key)
    return {'ok':True}

@app.post('/api/llm/test')
def test_llm():
    from .llm import test
    try: return test(settings())
    except Exception as e: raise HTTPException(400,str(e))


# Feature routers share the same local-origin guard and SQLite state.
from .export_routes import router as export_router
from .idea_routes import router as idea_router
app.include_router(export_router)
app.include_router(idea_router)

from .workflow_routes import router as workflow_router
app.include_router(workflow_router)

from .stats_routes import router as stats_router
app.include_router(stats_router)

from .zotero_routes import router as zotero_router
app.include_router(zotero_router)

from .reminder_routes import router as reminder_router
app.include_router(reminder_router)

from .archive_routes import router as archive_router
app.include_router(archive_router)
