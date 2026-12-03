from fastapi.testclient import TestClient
from daily_paper.app import app
from daily_paper import store


def test_read_and_saved_activity_persists_through_api():
    pid=store.ingest('2026-12-03',[{'title':'Local statistics example','sources':['arxiv'],'url':'https://arxiv.org/abs/2612.09999'}])[0]
    with TestClient(app) as client:
        for _ in range(2):
            assert client.patch('/api/paper-state',params={'id':pid},json={'read':True,'saved':True}).status_code==200
        assert client.patch('/api/paper-state',params={'id':pid},json={'read':False,'saved':False}).status_code==200
        result=client.get('/api/stats?days=365').json()
    assert sum(day['read'] for day in result['days'])==1
    assert sum(day['bookmarks'] for day in result['days'])==1
    assert result['totals']['read']==0 and result['totals']['saved']==0
