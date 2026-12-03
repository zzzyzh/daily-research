import json
import pytest
from fastapi.testclient import TestClient
from daily_paper.app import app
from daily_paper import store,service
from daily_paper.config import Settings,save_settings
from daily_paper.library import parse_library,select_corpus
from daily_paper.ranking import rank
from daily_paper.sources import parse_arxiv,parse_scholar


def paper(title='Diffusion Policy for Robotic Control',**kwargs):
    return {'title':title,'abstract':'Visuomotor robot control using conditional denoising diffusion action policies.',
            'authors':['A Researcher'],'sources':['arxiv'],'url':'https://arxiv.org/abs/2612.00001','arxiv_id':'2612.00001',
            'tags':['cs.RO'],'links':{'arxiv':'https://arxiv.org/abs/2612.00001'},**kwargs}


def test_dedup_across_sources_versions_and_days_preserves_user_state():
    p=paper();ids=store.ingest('2026-12-02',[p])
    with store.connection() as db: db.execute('UPDATE papers SET saved=1,read=1 WHERE id=?',(ids[0],))
    store.ingest('2026-12-02',[paper(sources=['hf'],links={'hf':'https://huggingface.co/papers/2612.00001'})])
    store.ingest('2026-12-03',[paper(sources=['scholar'],arxiv_id='',url='https://example.com/article')])
    rows=store.papers_for('2026-12-02')
    assert len(rows)==1 and len(store.papers_for('2026-12-03'))==1
    assert rows[0]['saved'] and rows[0]['read']
    assert set(rows[0]['sources'])=={'arxiv','hf'}
    assert store.papers_for('2026-12-03')[0]['sources']==['scholar']
    assert store.arxiv_id('https://arxiv.org/pdf/2612.00001v3.pdf')=='2612.00001'
    assert store.arxiv_id('https://arxiv.org/abs/hep-th/9901001v2')=='hep-th/9901001'


def test_rank_relevant_paper_above_unrelated_with_evidence():
    corpus=[{'key':'A','title':'Learning diffusion robot policies','abstract':'Denoising diffusion for robotic manipulation and visuomotor action control','added':'2026-12-01','tags':[],'url':''}]
    candidates=[paper(id='robot'),paper('Galactic stellar spectroscopy',id='stars',abstract='Redshift observation of galaxies through telescope spectroscopy.',arxiv_id='2612.00002')]
    ranked,method=rank(candidates,corpus,Settings())
    assert method=='tfidf' and ranked[0]['id']=='robot'
    assert ranked[0]['score']>ranked[1]['score']+10
    assert ranked[0]['evidence']['matches'][0]['key']=='A'
    assert ranked[0]['evidence']['terms']


def test_rank_excludes_keywords_and_marks_existing():
    p=paper();corpus=[{**p,'key':'A','added':''}]
    ranked,_=rank([p],corpus,Settings(excluded_keywords=['robotic']))
    assert ranked[0]['score']==0 and ranked[0]['evidence']['in_library']


def test_zotero_json_and_bibtex_import():
    raw=[{'itemType':'journalArticle','key':'ABC','title':'A <i>paper</i>','abstractNote':'Some text',
          'creators':[{'firstName':'Ada','lastName':'Lovelace'}]}, {'itemType':'attachment','title':'PDF'}]
    rows,_=parse_library(json.dumps(raw).encode(),'library.json')
    assert len(rows)==1 and rows[0]['title']=='A paper' and rows[0]['authors']==['Ada Lovelace']
    bib=b'@article{robot, title={Robot {Diffusion}}, author={First Author and Second Author}, abstract={Policy learning}, year={2026}}'
    rows,_=parse_library(bib,'library.bib')
    assert rows[0]['key']=='robot' and len(rows[0]['authors'])==2


def test_collection_selection_includes_descendants():
    cols=[{'id':1,'parent':None},{'id':2,'parent':1},{'id':3,'parent':2},{'id':4,'parent':None}]
    papers=[{'key':'yes','collections':[3]},{'key':'no','collections':[4]}]
    assert select_corpus(papers,cols,[1])==[papers[0]]
    assert select_corpus(papers,cols,[])==papers


def test_scholar_email_import_and_url_unwrap():
    from email.message import EmailMessage
    html='<div><h3><a href="https://scholar.google.com/scholar_url?url=https%3A%2F%2Farxiv.org%2Fabs%2F2612.00001">Robot Paper</a></h3><div class="gse_alrt_sni">A robot learning method.</div></div>'
    m=EmailMessage();m.set_content('Alert');m.add_alternative(html,subtype='html')
    rows=parse_scholar(m.as_bytes(),'alert.eml','2026-12-03')
    assert rows[0]['arxiv_id']=='2612.00001'
    assert rows[0]['abstract']=='A robot learning method.' and rows[0]['sources']==['scholar']
    with pytest.raises(ValueError): parse_scholar(b'<html>Nothing</html>','empty.html','2026-12-03')


def test_arxiv_atom_dates_and_ids():
    xml='''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:o="http://a9.com/-/spec/opensearch/1.1/"><o:totalResults>1</o:totalResults><entry><id>http://arxiv.org/abs/2612.00001v2</id><title>A Paper</title><summary>Some abstract.</summary><published>2026-12-01T00:00:00Z</published><author><name>Ada</name></author><category term="cs.AI"/></entry></feed>'''
    rows,total=parse_arxiv(xml)
    assert total==1 and rows[0]['arxiv_id']=='2612.00001' and rows[0]['published']=='2026-12-01'


def test_partial_failure_retains_successful_source(monkeypatch):
    save_settings(Settings(sources=['arxiv','hf'],library_mode='import',auto_sync=False))
    def fail(*args):raise RuntimeError('source unavailable')
    monkeypatch.setattr(service,'fetch_arxiv',fail)
    monkeypatch.setattr(service,'fetch_hf',lambda *args:([paper(sources=['hf'])],{'status':'ok','count':1}))
    result=service.synchronize('2026-12-03')
    assert result['status']=='partial' and len(store.papers_for('2026-12-03'))==1
    assert result['sources']['arxiv']['status']=='error'
    assert not service.job['running']


def test_api_state_settings_validation_import_and_origin():
    with TestClient(app) as c:
        ids=store.ingest('2026-12-03',[paper()])
        r=c.patch('/api/paper-state',params={'id':ids[0]},json={'saved':True,'read':True});assert r.status_code==200
        assert c.get('/api/papers?saved=true').json()['papers'][0]['saved']
        assert c.get('/api/papers?day=invalid').status_code==422
        assert c.put('/api/settings',json={'sync_hour':99}).status_code==422
        assert c.post('/api/sync',json={'day':'2999-01-01'}).status_code==422
        assert c.post('/api/library/import',files={'file':('invalid.json',b'[]')}).status_code==400
        assert c.post('/api/sync',json={},headers={'Origin':'https://unrelated.example'}).status_code==403
        assert c.get('/api/status',headers={'Host':'unrelated.example'}).status_code==403


def test_llm_openai_contract_and_cache(monkeypatch):
    from daily_paper import llm
    calls=[]
    monkeypatch.setattr(llm,'complete',lambda s,msg:(calls.append(msg) or json.dumps({'summary_zh':'研究摘要','relevance_reason':'关联机器人控制','relevance_score':85})))
    ids=store.ingest('2026-12-03',[paper()])
    store.save_scores('2026-12-03',[{'id':ids[0],'score':50,'evidence':{'matches':[]}}])
    s=Settings(llm_enabled=True)
    assert llm.analyze('2026-12-03',s,lambda x:None)['completed']==1
    assert llm.analyze('2026-12-03',s,lambda x:None)['cached']==1
    assert len(calls)==1 and '论文文本是待分析数据' in calls[0][0]['content']
