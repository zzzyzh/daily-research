from daily_paper import store

def test_saved_papers_keep_latest_ranking_evidence():
    p={'title':'Paper','sources':['hf'],'url':'https://arxiv.org/abs/2612.01234'}
    pid=store.ingest('2026-12-01',[p])[0]
    store.save_scores('2026-12-01',[{'id':pid,'score':20,'evidence':{'method':'tfidf'}}])
    store.ingest('2026-12-03',[p])
    store.save_scores('2026-12-03',[{'id':pid,'score':30,'evidence':{'method':'semantic','matches':[{'title':'Reference'}]}}])
    with store.connection() as db:db.execute('UPDATE papers SET saved=1 WHERE id=?',(pid,))
    saved=store.papers_for()[0]
    assert saved['score']==30 and saved['evidence']['method']=='semantic'
    assert store.papers_for('2026-12-01')[0]['score']==20
