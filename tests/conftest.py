import os
import tempfile
os.environ['DAILY_PAPER_DATA']=tempfile.mkdtemp(prefix='daily-research-test-')
import pytest
from daily_paper import store
from daily_paper.config import Settings,save_settings

@pytest.fixture(autouse=True)
def clean_store():
    store.init_db()
    with store.connection() as db:
        for table in ('papers','daily','runs','kv','paper_activity'): db.execute('DELETE FROM '+table)
    save_settings(Settings(auto_sync=False))
