"""Adapted recency weighting from TideDra/zotero-arxiv-daily, AGPL-3.0.
Adds nearest-paper evidence and blends focused matches with the library profile.
"""
import re
from functools import lru_cache
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from .config import DATA
from .domains import classify
from .store import arxiv_id, normalized_title


def text(p):
    return (p['title']+' '+p['title']+' '+p.get('abstract','')+' '+' '.join(p.get('tags',[]))).strip()

@lru_cache(maxsize=1)
def model(name):
    try: from sentence_transformers import SentenceTransformer
    except ImportError as e: raise ValueError('语义模型依赖未安装。运行 .venv/bin/python -m pip install -r requirements-semantic.txt') from e
    return SentenceTransformer(name,cache_folder=str(DATA/'models'),trust_remote_code=False)


def _focus_score(base_score, domains, focus_domains, in_library=False):
    """The recommendation threshold applies to the final score, including the focus boost."""
    matched = [d['id'] for d in domains if d['id'] in focus_domains]
    score = min(100, base_score * 1.5) if matched and not in_library else base_score
    score = round(score, 1)
    base_score = round(base_score, 1)
    return score, {'base_score': base_score, 'focus_boost': round(score - base_score, 1), 'matched_focus': matched}


def rank(papers,corpus,s):
    if not papers: return [],s.ranking
    corpus=sorted(corpus,key=lambda p:p.get('added',''),reverse=True)
    if not corpus:
        ranked = []
        for p in papers:
            domains = classify(p)
            score, focus = _focus_score(0, domains, s.focus_domains)
            lower = text(p).lower()
            excluded = [w for w in s.excluded_keywords if w.lower() in lower]
            ranked.append({**p, 'score': score, 'evidence': {
                'method': 'none', 'matches': [], 'reason': '请先连接 Zotero 文献库',
                'domains': domains, 'excluded': excluded, **focus,
            }})
        return ranked, 'none'
    docs=[text(p) for p in corpus]; candidates=[text(p) for p in papers]
    vectorizer=TfidfVectorizer(stop_words='english',ngram_range=(1,2),sublinear_tf=True,max_features=60000)
    all_features=vectorizer.fit_transform(docs+candidates)
    lexical=(all_features[len(corpus):] @ all_features[:len(corpus)].T).toarray()
    method=s.ranking
    if method=='semantic':
        # Encoder runs locally; Zotero text is not sent to any API.
        encoder=model(s.semantic_model)
        vectors=encoder.encode(docs+candidates,batch_size=32,normalize_embeddings=True,show_progress_bar=False)
        semantic=np.maximum(vectors[len(corpus):] @ vectors[:len(corpus)].T,0)
        similarity=.8*semantic+.2*lexical
    else: similarity=lexical
    # Original upstream formula: rank by recency rather than publication age.
    weights=1/(1+np.log10(np.arange(len(corpus))+1)); weights=weights/weights.sum()
    global_scores=(similarity*weights).sum(axis=1)
    k=min(5,len(corpus)); nearest=np.sort(similarity,axis=1)[:,-k:]
    scores=(.55*similarity.max(axis=1)+.30*nearest.mean(axis=1)+.15*global_scores)*100
    corpus_ids={arxiv_id(c.get('url','')) for c in corpus}-{''}
    titles={normalized_title(c['title']) for c in corpus}
    corpus_dois={c.get('doi','').lower() for c in corpus if c.get('doi')}
    features=vectorizer.get_feature_names_out(); ranked=[]
    for idx,p in enumerate(papers):
        matched=np.argsort(similarity[idx])[::-1][:3]
        best=int(matched[0])
        shared=all_features[len(corpus)+idx].multiply(all_features[best]).tocoo()
        terms=[features[j] for _,j in sorted(zip(shared.data,shared.col),reverse=True)[:6]]
        lower=text(p).lower(); hits=[w for w in s.keywords if w.lower() in lower]
        excluded=[w for w in s.excluded_keywords if w.lower() in lower]
        in_library=normalized_title(p['title']) in titles or p.get('arxiv_id','') in corpus_ids or bool(p.get('doi') and p['doi'].lower() in corpus_dois)
        base_score=0 if excluded else min(100,float(scores[idx])+min(len(hits)*2,8))
        domains=classify(p,[(corpus[j],float(similarity[idx,j])) for j in matched])
        score,focus=_focus_score(base_score,domains,s.focus_domains,in_library)
        evidence={'method':method,'matches':[{'title':corpus[j]['title'],'key':corpus[j]['key'],
                   'similarity':round(float(similarity[idx,j])*100,1),'url':corpus[j].get('url','')} for j in matched],
                  'terms':terms,'keywords':hits,'excluded':excluded,'in_library':in_library,
                  'domains':domains,**focus,
                  'corpus_size':len(corpus),'reason':'已在 Zotero 文献库' if in_library else ''}
        ranked.append({**p,'score':score,'evidence':evidence})
    return sorted(ranked,key=lambda x:x['score'],reverse=True),method
