import email
import email.policy
import json
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlparse, unquote
import xml.etree.ElementTree as ET
import httpx
from bs4 import BeautifulSoup
from .config import system_proxy
from .library import plain, parse_library
from .store import arxiv_id


def client(settings):
    proxy=system_proxy() if settings.proxy=='system' else (settings.proxy or None)
    return httpx.Client(proxy=proxy,timeout=45,follow_redirects=True,
                        headers={'User-Agent':'DailyPaper/0.1 (+https://github.com/TideDra/zotero-arxiv-daily)'})


def fetch_hf(day,s):
    with client(s) as c:
        response=c.get('https://huggingface.co/api/daily_papers',params={'date':day})
        response.raise_for_status(); rows=response.json()
    if not isinstance(rows,list): raise ValueError('HF 返回了未知格式')
    papers=[]
    for row in rows:
        p=row.get('paper',row); aid=p.get('id','')
        if not p.get('title') or p.get('withdrawnAt'): continue
        papers.append({'title':p['title'],'abstract':p.get('summary',''),
                       'authors':[a['name'] for a in p.get('authors',[])], 'arxiv_id':aid,
                       'url':f'https://arxiv.org/abs/{aid}', 'pdf':f'https://arxiv.org/pdf/{aid}',
                       'published':p.get('publishedAt','')[:10], 'sources':['hf'],
                       'links':{'hf':f'https://huggingface.co/papers/{aid}', 'arxiv':f'https://arxiv.org/abs/{aid}'},
                       'tags':p.get('ai_keywords',[])[:8], 'votes':p.get('upvotes',0),
                       'code':p.get('githubRepo',''), 'hf_summary':p.get('ai_summary','')})
    return papers,{'count':len(papers),'status':'ok','date':day}


def parse_arxiv(xml):
    root=ET.fromstring(xml)
    ns={'a':'http://www.w3.org/2005/Atom','o':'http://a9.com/-/spec/opensearch/1.1/','x':'http://arxiv.org/schemas/atom'}
    total=int(root.findtext('o:totalResults','0',ns))
    papers=[]
    for e in root.findall('a:entry',ns):
        raw=e.findtext('a:id','',ns)
        if '/api/errors' in raw: raise ValueError(e.findtext('a:summary','arXiv 查询失败',ns))
        aid=arxiv_id(raw)
        if not aid: continue
        papers.append({'title':plain(e.findtext('a:title','',ns)), 'abstract':plain(e.findtext('a:summary','',ns)),
                       'arxiv_id':aid,'url':f'https://arxiv.org/abs/{aid}','pdf':f'https://arxiv.org/pdf/{aid}',
                       'doi':e.findtext('x:doi','',ns), 'published':e.findtext('a:published','',ns)[:10],
                       'authors':[a.findtext('a:name','',ns) for a in e.findall('a:author',ns)],
                       'tags':[x.get('term') for x in e.findall('a:category',ns)],
                       'sources':['arxiv'], 'links':{'arxiv':f'https://arxiv.org/abs/{aid}'}})
    return papers,total


def fetch_arxiv(day,s):
    # Submission dates are UTC; the archive day is the user's local digest day.
    end=date.fromisoformat(day)
    start=end-timedelta(days=s.lookback_days)
    query='('+' OR '.join('cat:'+x for x in s.categories)+f') AND submittedDate:[{start:%Y%m%d}0000 TO {end:%Y%m%d}2359]'
    papers=[]; total=0
    with client(s) as c:
        for offset in range(0,s.arxiv_limit,100):
            if offset: time.sleep(3.1)
            response=c.get('https://export.arxiv.org/api/query',params={
                'search_query':query,'start':offset,'max_results':min(100,s.arxiv_limit-offset),
                'sortBy':'submittedDate','sortOrder':'descending'})
            response.raise_for_status()
            batch,total=parse_arxiv(response.content)
            papers.extend(batch)
            if not batch or len(papers)>=total: break
    return papers,{'count':len(papers),'available':total,'truncated':len(papers)<total,'status':'ok',
                   'window':f'{start.isoformat()} ~ {day} UTC'}


def clean_scholar_url(url):
    parts=urlparse(url)
    if parts.hostname and (parts.hostname.endswith('google.com') or parts.hostname.endswith('google.com.hk')):
        query=parse_qs(parts.query)
        url=(query.get('url') or query.get('q') or [url])[0]
    return url if urlparse(url).scheme in ('https','http') else ''


def parse_scholar(data,filename,day):
    name=filename.lower(); text=data.decode('utf-8-sig',errors='replace')
    if name.endswith(('.json','.bib')):
        papers,_=parse_library(data,filename)
    else:
        if name.endswith('.eml'):
            message=email.message_from_bytes(data,policy=email.policy.default)
            body=message.get_body(preferencelist=('html',))
            if body is None: raise ValueError('邮件没有 HTML 正文，请导出完整的 Google Scholar 提醒邮件。')
            text=body.get_content()
        soup=BeautifulSoup(text,'html.parser')
        headings=soup.select('h3, .gse_alrt_title, .gs_rt')
        papers=[]; seen=set()
        for heading in headings:
            anchor=heading if heading.name=='a' else heading.find('a',href=True)
            if not anchor or not anchor.get('href'): continue
            title=plain(anchor.get_text(' ')); url=clean_scholar_url(anchor['href'])
            if not title or not url or (title,url) in seen: continue
            seen.add((title,url))
            container=heading.parent
            snippet=container.select_one('.gse_alrt_sni, .gs_rs')
            if snippet is None:
                sibling=heading.find_next_sibling()
                pieces=[]
                for _ in range(3):
                    if sibling is None or sibling.name in ('h3','h2'): break
                    if sibling.name not in ('a',): pieces.append(plain(sibling.get_text(' ')))
                    sibling=sibling.find_next_sibling()
                abstract=' '.join(pieces)[:4000]
            else: abstract=plain(snippet.get_text(' '))
            papers.append({'title':title,'url':url,'abstract':abstract,'authors':[]})
    if not papers: raise ValueError('未识别到 Scholar 文献。请导入原始提醒邮件 .eml、提醒 HTML、BibTeX 或 JSON。')
    for p in papers:
        p['sources']=['scholar']; p['links']={'scholar':p.get('url','')}; p['arxiv_id']=arxiv_id(p.get('url',''))
        p['published']=p.get('published',''); p['imported_on']=day
        p.setdefault('tags',[])
    return papers
