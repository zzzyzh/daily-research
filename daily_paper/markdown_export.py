"""Markdown snapshots of a day's papers and reviewed research ideas."""
import html
import re
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote, urlencode, urlsplit

from . import config, store


SOURCES = {'arxiv': 'arXiv', 'hf': 'Hugging Face', 'scholar': 'Google Scholar'}


class NoExportData(Exception):
    pass


def export_path(day, kind):
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError('日期格式必须为有效的 YYYY-MM-DD') from None
    if kind not in ('papers', 'ideas'):
        raise ValueError('请选择论文或研究想法')
    return config.DATA / 'exports' / f'{day}_{kind}.md'


def _text(value):
    if not isinstance(value, (str, int, float)):
        return ''
    text = html.escape(' '.join(str(value).split()), quote=False)
    text = re.sub(r'([\\`*_\[\]~|])', r'\\\1', text)
    # Text can also occur at the start of a Markdown paragraph.
    if text.startswith(('#', '-', '+', '=')):
        return '\\' + text
    return re.sub(r'^(\d{1,9})([.)])(?=\s)', r'\1\\\2', text)


def _prose(value):
    if not isinstance(value, str):
        return ''
    return '\n\n'.join(_text(p) for p in re.split(r'\n\s*\n', value.strip()) if p.strip())


def _url(value):
    if not isinstance(value, str) or '\\' in value or re.search(r'[\x00-\x1f\x7f]', value):
        return ''
    value = value.strip()
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None
                or re.search(r'[\s<>"`]', parsed.netloc)):
            return ''
        parsed.port  # Reject invalid or out-of-range ports.
    except ValueError:
        return ''
    return html.escape(quote(value, safe=":/?#[]@!$&*+,;=%~"), quote=False)


def _reference(label, value):
    label = _text(label)
    url = _url(value)
    return f'[{label}]({url})' if url else label


def _joined(values):
    return '、'.join(_text(value) for value in (values or []) if value)


def _field(lines, label, value):
    if value:
        lines.append(f'- **{label}**　{value}')


def _section(lines, label, value):
    if value:
        lines.extend(['', f'### {label}', '', _prose(value)])


def _list_section(lines, label, values):
    if values:
        lines.extend(['', f'### {label}', ''])
        lines.extend(f'- {_text(value)}' for value in values if value)


def _render_papers(day, papers):
    lines = [f'# {day} 每日论文', '', f'共 {len(papers)} 篇，按本地相关分降序排列。']
    for n, paper in enumerate(papers, start=1):
        evidence = paper.get('evidence') or {}
        analysis = paper.get('analysis') or {}
        lines.extend(['', f'## {n}. {_text(paper["title"])}', ''])
        _field(lines, '作者', _joined(paper.get('authors')))
        _field(lines, '发表日期', _text(paper.get('published')))
        _field(lines, '来源', _joined([SOURCES.get(s, s) for s in paper.get('sources', [])]))
        _field(lines, '领域', _joined([d['label'] for d in evidence.get('domains', [])]) or '待分类')
        _field(lines, '标签', _joined(paper.get('tags')))
        _field(lines, '本地相关分', _text(paper.get('score')))
        urls = [('原文', paper.get('url')), ('PDF', paper.get('pdf')), ('代码', paper.get('code'))]
        links = paper.get('links') or {}
        urls.extend((label, links.get(key)) for key, label in SOURCES.items())
        _field(lines, '链接', ' · '.join(f'[{label}]({url})' for label, value in urls if (url := _url(value))))
        _section(lines, '论文摘要', paper.get('abstract') or '暂无摘要。')
        _section(lines, 'Hugging Face 摘要', paper.get('hf_summary'))
        _section(lines, 'AI 中文摘要', analysis.get('summary_zh'))
        _section(lines, 'AI 相关性解读', analysis.get('relevance_reason'))
        if analysis:
            lines.append('')
            _field(lines, 'AI 相关分', _text(analysis.get('relevance_score')))
            _field(lines, '解读模型', _text(analysis.get('model')))
            _field(lines, '待原文核实', _text(analysis.get('caveat')))
        if evidence:
            lines.extend(['', '### 本地匹配依据', ''])
            _field(lines, '排序方法', _text(evidence.get('method')))
            _field(lines, '参考文献数', _text(evidence.get('corpus_size')))
            _field(lines, '共同术语', _joined(evidence.get('terms')))
            _field(lines, '命中关键词', _joined(evidence.get('keywords')))
            _field(lines, '排除关键词', _joined(evidence.get('excluded')))
            _field(lines, '说明', _text(evidence.get('reason')))
            for match in evidence.get('matches', []):
                ref = _reference(match.get('title'), match.get('url'))
                similarity = _text(match.get('similarity'))
                lines.append(f'- {ref}' + (f'（相似度 {similarity}）' if similarity else ''))
    return '\n'.join(lines).rstrip() + '\n'


def _render_ideas(record):
    sources = {p['id']: p for p in record.get('papers', [])}
    abstracts = sum(p.get('read_level', record.get('read_level', 'abstract')) == 'abstract'
                    for p in sources.values())
    lines = [f'# {record["day"]} 研究想法', '',
             f'共 {len(record["ideas"])} 个想法。来源论文中有 {abstracts} 篇提供摘要，'
             f'{len(sources) - abstracts} 篇仅提供题录。', '']
    _field(lines, '生成时间', _text(record.get('generated_at')))
    _field(lines, '模型', _text(record.get('model')))
    if record.get('overview'):
        lines.extend(['', _prose(record['overview'])])
    for n, idea in enumerate(record['ideas'], start=1):
        lines.extend(['', f'## {n}. {_text(idea["title"])}', ''])
        _field(lines, '领域', _text(idea.get('domain')))
        _field(lines, '优先级', _text(idea.get('priority')))
        _section(lines, '研究问题', idea.get('question'))
        _section(lines, '假设', idea.get('hypothesis'))
        _section(lines, '方法', idea.get('method'))
        if idea.get('source_evidence'):
            lines.extend(['', '### 论文依据', ''])
            for evidence in idea['source_evidence']:
                source_id = evidence['paper_id']
                source = sources.get(source_id, {})
                ref = _reference(source_id, source.get('url'))
                lines.append(f'- {ref}　{_text(evidence.get("observation"))}')
        experiment = idea.get('experiment') or {}
        if experiment:
            lines.extend(['', '### 实验方案', ''])
            _field(lines, '设置', _text(experiment.get('setup')))
            _field(lines, '对照基线', _joined(experiment.get('baselines')))
            _field(lines, '评估指标', _joined(experiment.get('metrics')))
            _field(lines, '成功标准', _text(experiment.get('success_criterion')))
            _field(lines, '证伪条件', _text(experiment.get('refutation_criterion')))
            _field(lines, '资源计划', _text(experiment.get('resource_plan')))
        _list_section(lines, '风险', idea.get('risks'))
        _section(lines, '新颖性核查', idea.get('novelty_check'))
        _list_section(lines, '评审意见', idea.get('review_notes'))
    if record.get('review_summary'):
        lines.extend(['', '## 评审总结', ''])
        lines.extend(f'- {_text(note)}' for note in record['review_summary'])
    if sources:
        lines.extend(['', '## 来源论文', ''])
        for source_id, paper in sources.items():
            ref = _reference(paper.get('title'), paper.get('url'))
            domains = _joined(paper.get('domains'))
            level = paper.get('read_level', record.get('read_level', 'abstract'))
            material = '摘要' if level == 'abstract' else '仅题录'
            lines.append(f'- **{_text(source_id)}**　{ref} · {material}' + (f' · {domains}' if domains else ''))
    return '\n'.join(lines).rstrip() + '\n'


def _save(path, content, day, kind, count):
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(dir=path.parent, encoding='utf-8', mode='w', delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(content)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    query = urlencode({'day': day, 'kind': kind})
    return {'path': str(path), 'filename': path.name, 'count': count,
            'download_url': f'/api/export/markdown?{query}'}


def export_ideas_record(record):
    day = record.get('day')
    path = export_path(day, 'ideas')
    if not record.get('ideas'):
        raise NoExportData('所选日期尚未生成研究想法')
    return _save(path, _render_ideas(record), day, 'ideas', len(record['ideas']))


def export_day(day, kind):
    path = export_path(day, kind)
    if kind == 'ideas':
        record = store.get_kv('ideas:' + day)
        if not record or record.get('day') != day:
            raise NoExportData('所选日期尚未生成研究想法')
        return export_ideas_record(record)
    papers = store.papers_for(day)
    if not papers:
        raise NoExportData('所选日期没有论文')
    return _save(path, _render_papers(day, papers), day, kind, len(papers))
