"""Interpretable multi-label research fields from paper text and Zotero collections."""
import re

FIELDS = {
    'llm': ('大语言模型', ['large language','language model','llm','post-training','policy optimization','on-policy distillation','off-policy','coding agent','deep research']),
    'multimodal': ('多模态理解', ['vision-language','vision language','vlm','mllm','multimodal','multi-modal','visual question','audio-visual','image-text']),
    'vla': ('具身智能 · VLA', ['vision-language-action','vision language action','vla','robot','robotic','manipulation','visuomotor','robot-use']),
    'world_model': ('具身智能 · 世界模型', ['world action','world-action','world model','world-model','wam','physical intelligence']),
    'image': ('图像生成与编辑', ['image generation','text-to-image','image editing','image synthesis','image diffusion','image-to-image','image restoration']),
    'video': ('视频生成与鉴伪', ['video generation','text-to-video','video editing','video synthesis','video diffusion','deepfake','video forgery']),
    'vision': ('视觉感知', ['segmentation','object detection','out-of-distribution','visual grounding','object tracking','image classification','scene understanding']),
    'medical': ('医学影像', ['medical','clinical','radiology','pathology','tumor','oncology','chest x-ray','computed tomography','mri']),
}
ROOT_FIELDS={'LLM':'llm','MLLM':'multimodal','Embod-VLA':'vla','Embod-WAM':'world_model','Gen-Image':'image','Gen-Video':'video'}


def classify(paper,references=()):
    title=paper['title'].lower(); abstract=paper.get('abstract','').lower()
    scores={k:0.0 for k in FIELDS}; reasons={k:[] for k in FIELDS}
    for key,(_,terms) in FIELDS.items():
        title_hits=[]; abstract_hits=[]
        for term in terms:
            pattern=r'(?<![a-z])'+re.escape(term)+r'(?:s)?(?![a-z])'
            if re.search(pattern,title): title_hits.append(term)
            elif re.search(pattern,abstract): abstract_hits.append(term)
        scores[key]=min(len(title_hits),3)*4+min(len(abstract_hits),2)
        reasons[key].extend(title_hits[:2] or abstract_hits[:2])
    for ref,similarity in references:
        if similarity<.08: continue
        for path in set(ref.get('collection_paths',[])):
            root=path.split('/')[0]; key=ROOT_FIELDS.get(root)
            if key:
                scores[key]+=min(similarity*5,1.5)
                reasons[key].append('Zotero: '+root)
    # A VLA title has a more precise field than the generic VLM it is built on.
    if scores['vla']>=4 and scores['multimodal']<8: scores['multimodal']*=.45
    if scores['world_model']>=4 and scores['vla']<8: scores['vla']*=.65
    ordered=sorted(scores,key=scores.get,reverse=True)
    maximum=scores[ordered[0]]
    selected=[k for k in ordered if scores[k]>=max(2.5,maximum*.48)][:2]
    if not selected:
        return [{'id':'general','label':'机器学习与交叉研究','basis':'未匹配到明确的专门领域'}]
    return [{'id':k,'label':FIELDS[k][0],'basis':'、'.join(dict.fromkeys(reasons[k]))} for k in selected]
