import json
import os
import subprocess
from pathlib import Path
from zoneinfo import ZoneInfo
from datetime import datetime
from pydantic import BaseModel, Field, field_validator
from .domains import FIELDS

ROOT = Path(__file__).resolve().parent.parent
if not (ROOT / 'pyproject.toml').exists(): ROOT = Path.cwd()
DATA = Path(os.environ.get('DAILY_PAPER_DATA', ROOT / 'data')).resolve()
DATA.mkdir(parents=True, exist_ok=True)

class Settings(BaseModel):
    zotero_path: str = str(Path.home() / 'Zotero/zotero.sqlite')
    library_mode: str = 'local'
    collection_ids: list[int] = []
    categories: list[str] = ['cs.AI', 'cs.CV', 'cs.LG', 'cs.CL', 'cs.RO']
    keywords: list[str] = []
    excluded_keywords: list[str] = []
    focus_domains: list[str] = ['multimodal', 'vla', 'world_model']
    focus_notes: str = Field(default='', max_length=2000)
    ranking: str = 'tfidf'
    semantic_model: str = 'sentence-transformers/all-MiniLM-L6-v2'
    min_score: float = Field(default=10, ge=0, le=100)
    top_k: int = Field(default=30, ge=1, le=500)
    lookback_days: int = Field(default=2, ge=1, le=14)
    arxiv_limit: int = Field(default=1500, ge=10, le=5000)
    sources: list[str] = ['arxiv', 'hf', 'scholar']
    auto_sync: bool = True
    sync_hour: int = Field(default=9, ge=0, le=23)
    timezone: str = 'Asia/Shanghai'
    proxy: str = 'system'
    llm_enabled: bool = False
    llm_base_url: str = 'http://127.0.0.1:8003/v1'
    llm_model: str = 'gpt-6.2-sol-high'
    llm_reasoning_effort: str = 'high'
    llm_limit: int = Field(default=5, ge=1, le=50)
    retention_days: int = Field(default=0, ge=0, le=3650)

    @field_validator('library_mode')
    @classmethod
    def mode_valid(cls, v):
        if v not in ('local', 'import'): raise ValueError('library_mode 必须为 local 或 import')
        return v

    @field_validator('ranking')
    @classmethod
    def rank_valid(cls, v):
        if v not in ('tfidf', 'semantic'): raise ValueError('ranking 必须为 tfidf 或 semantic')
        return v

    @field_validator('timezone')
    @classmethod
    def tz_valid(cls, v):
        ZoneInfo(v)
        return v

    @field_validator('categories')
    @classmethod
    def categories_valid(cls, v):
        import re
        if not v or any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9.-]*', x) for x in v):
            raise ValueError('请输入有效的 arXiv 分类，如 cs.AI')
        return list(dict.fromkeys(v))

    @field_validator('focus_domains')
    @classmethod
    def focus_domains_valid(cls, v):
        if any(key not in FIELDS for key in v):
            raise ValueError('未知研究方向')
        return list(dict.fromkeys(v))

    @field_validator('sources')
    @classmethod
    def sources_valid(cls, v):
        if any(x not in ('arxiv','hf','scholar') for x in v): raise ValueError('未知来源')
        return list(dict.fromkeys(v))

def settings():
    p = DATA / 'settings.json'
    return Settings(**json.loads(p.read_text())) if p.exists() else Settings()

def save_settings(s):
    p = DATA / 'settings.json.tmp'
    p.write_text(s.model_dump_json(indent=2), encoding='utf-8')
    p.replace(DATA / 'settings.json')

def today(s=None):
    return datetime.now(ZoneInfo((s or settings()).timezone)).date().isoformat()

def system_proxy():
    import re
    try:
        text = subprocess.check_output(['scutil', '--proxy'], text=True, timeout=3)
        enabled = re.search(r'HTTPS?Enable\s*:\s*1', text)
        host = re.search(r'HTTPSProxy\s*:\s*(\S+)', text)
        port = re.search(r'HTTPSPort\s*:\s*(\d+)', text)
        if enabled and host and port: return f'http://{host[1]}:{port[1]}'
    except (OSError, subprocess.SubprocessError): pass
    return None
