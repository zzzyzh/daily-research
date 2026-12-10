import json
import fcntl
import threading
import traceback

import httpx
from datetime import datetime, timezone
from pathlib import Path
from . import store
from .config import DATA, settings, today
from .library import read_local, select_corpus
from .ranking import rank
from .sources import fetch_arxiv, fetch_hf, parse_scholar

lock=threading.Lock()
job={'running':False,'message':'等待同步','result':None}

def now(): return datetime.now(timezone.utc).isoformat()

def refresh_library(s=None):
    s=s or settings()
    if s.library_mode=='local':
        papers,collections=read_local(s.zotero_path)
        store.put_kv('library',{'papers':papers,'collections':collections,'synced_at':now(),'mode':'local'})
    data=store.get_kv('library',{'papers':[],'collections':[]})
    return data

def profile():
    data=store.get_kv('library',{'papers':[],'collections':[]})
    selected=select_corpus(data['papers'],data['collections'],settings().collection_ids)
    return {'count':len(data['papers']),'selected_count':len(selected), 'abstract_count':sum(bool(p.get('abstract')) for p in selected),
            'collections':data['collections'],'synced_at':data.get('synced_at'), 'mode':data.get('mode'),
            'recent':[{k:p.get(k) for k in ('key','title','added')} for p in sorted(selected,key=lambda x:x.get('added',''),reverse=True)[:8]]}

def rerank(day,s=None):
    s=s or settings(); data=store.get_kv('library',{'papers':[],'collections':[]})
    corpus=select_corpus(data['papers'],data['collections'],s.collection_ids)
    paths={c['id']:c.get('path',c['name']) for c in data['collections']}
    corpus=[{**p,'collection_paths':[paths[c] for c in p.get('collections',[]) if c in paths]} for p in corpus]
    papers=store.papers_for(day)
    ranked,method=rank(papers,corpus,s)
    store.save_scores(day,ranked)
    return {'method':method,'library_count':len(corpus),'paper_count':len(ranked)}

def _source_error(error):
    if isinstance(error, httpx.HTTPStatusError):
        code = error.response.status_code
        if code == 429:
            return 'HTTP 429：请求过多，等一段时间后再修复。'
        return f'HTTP {code}：来源拒绝或无法处理本次请求。'
    if isinstance(error, httpx.TransportError):
        return '网络连接失败，请检查网络或代理设置。'
    return str(error)


def synchronize(day=None, on_progress=None, *, retry_report=None):
    if not lock.acquire(blocking=False): return None
    process_lock=open(DATA/'sync.lock','a')
    try: fcntl.flock(process_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        process_lock.close(); lock.release()
        job.update(running=False,message='另一个进程正在同步，请稍后查看记录')
        return None
    s=settings(); day=day or today(s); job.update(running=True,message='正在读取 Zotero 文献库',result=None)
    def progress(message):
        job['message']=message
        if on_progress: on_progress(message)
    progress('正在读取 Zotero 文献库')
    retrying = retry_report is not None
    previous = retry_report or {}
    previous_sources = previous.get('sources', {})
    report = {'sources': {
        name: result for name, result in previous_sources.items()
        if name in s.sources and result.get('status') in ('ok', 'import')
    }, 'warnings': []}
    retry_sources = [name for name in s.sources if name not in report['sources']]
    previous_ranking = previous.get('ranking', {})
    # Compare actual archive data so a failed or empty retry can keep downstream results.
    rid = None
    try:
        before = store.papers_for(day) if retrying else None
        with store.connection() as db:
            rid=db.execute('INSERT INTO runs(day,started,status,report) VALUES (?,?,?,?)',(day,now(),'running','{}')).lastrowid
        if not retrying:
            try: refresh_library(s)
            except Exception as e: report['warnings'].append('Zotero: '+str(e))
        for source in retry_sources:
            progress('正在同步 '+{'hf':'Hugging Face','arxiv':'arXiv','scholar':'Google Scholar 提醒文件夹'}[source])
            try:
                if source=='scholar':
                    inbox=DATA/'scholar-inbox'; inbox.mkdir(exist_ok=True)
                    count=0; errors=[]
                    for p in sorted(inbox.iterdir()):
                        if p.suffix.lower() not in ('.eml','.html','.bib','.json'): continue
                        try:
                            papers=parse_scholar(p.read_bytes(),p.name,day); store.ingest(day,papers)
                            archive=inbox/'processed'; archive.mkdir(exist_ok=True)
                            dest=archive/p.name
                            if dest.exists(): dest=archive/(datetime.now().strftime('%Y%m%d%H%M%S')+'-'+p.name)
                            p.rename(dest); count+=len(papers)
                        except Exception as e: errors.append(p.name+': '+str(e))
                    report['sources'][source]={'status':'error' if errors else 'import','count':count,'errors':errors,
                                               'message':'自动导入 data/scholar-inbox；也可在页面导入提醒邮件'}
                else:
                    papers,status=(fetch_arxiv if source=='arxiv' else fetch_hf)(day,s)
                    store.ingest(day,papers); report['sources'][source]=status
            except Exception as e:
                report['sources'][source]={'status':'error','message':_source_error(e),'count':0}
        rows = store.papers_for(day)
        reuse_ranking = retrying and previous_ranking.get('method') not in (None, 'failed') and rows == before
        if reuse_ranking:
            report['ranking'] = previous_ranking
            report['warnings'].extend(previous.get('warnings', []))
            if 'llm' in previous:
                report['llm'] = previous['llm']
        else:
            if retrying:
                try: refresh_library(s)
                except Exception as e: report['warnings'].append('Zotero: '+str(e))
            progress('正在计算与 Zotero 文献库的相关性')
            try: report['ranking']=rerank(day,s)
            except Exception as e:
                report['warnings'].append('排序失败: '+str(e)); report['ranking']={'method':'failed'}
            if s.llm_enabled and report.get('ranking',{}).get('method') not in ('failed','none'):
                try:
                    from .llm import analyze
                    report['llm']=analyze(day,s,progress)
                except Exception as e: report['warnings'].append('AI 解读: '+str(e))
        successful = any(x['status'] == 'ok' or (x['status'] == 'import' and x.get('count'))
                         for x in report['sources'].values())
        errors=any(x['status']=='error' for x in report['sources'].values())
        status='partial' if (errors or report['warnings']) else 'ok'
        if errors and not successful: status='error'
        report['count'] = len(rows)
        if retrying:
            report['papers_changed'] = not reuse_ranking
        with store.connection() as db:
            db.execute('UPDATE runs SET finished=?,status=?,report=? WHERE id=?',(now(),status,store.dumps(report),rid))
        job.update(message='同步完成' if status=='ok' else '同步结束，部分来源需要检查',result={'day':day,'status':status,**report})
        return job['result']
    except Exception as e:
        report['warnings'].append(str(e))
        if rid is not None:
            with store.connection() as db: db.execute('UPDATE runs SET finished=?,status=?,report=? WHERE id=?',(now(),'error',store.dumps(report),rid))
        job.update(message='同步失败：'+str(e),result={'day':day,'status':'error',**report})
        return job['result']
    finally:
        job['running']=False; process_lock.close(); lock.release()

def scheduler(stop):
    from zoneinfo import ZoneInfo
    from . import archive
    while not stop.wait(30):
        try: archive.apply_retention()
        except Exception: traceback.print_exc()
        s=settings(); current=datetime.now(ZoneInfo(s.timezone)); day=current.date().isoformat()
        if not s.auto_sync or current.hour<s.sync_hour or job['running']: continue
        from . import workflow
        if not workflow.is_running() and store.get_kv('workflow:'+day) is None:
            try: workflow.start(day)
            except workflow.WorkflowBusy: pass
