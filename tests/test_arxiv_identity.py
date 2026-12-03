import json

import pytest

from daily_paper import store, zotero
from daily_paper.sources import parse_scholar


@pytest.mark.parametrize(('value', 'expected'), [
    ('2312.01234v1', '2312.01234'),
    ('arXiv: 0704.0001v2', '0704.0001'),
    ('https://export.arxiv.org/pdf/hep-th/9901001v2.pdf?download=1', 'hep-th/9901001'),
    ('https://arxiv.org/abs/math.GT/0309136v1#abstract', 'math.GT/0309136'),
    ('https://huggingface.co/papers/2312.01234', '2312.01234'),
    ('https://doi.org/10.1016/j.patcog.2024.110345', ''),
    ('https://example.org/2312.01234', ''),
    ('https://arxiv.org.example.org/abs/2312.01234', ''),
    ('https://arxiv.org/abs/2312.012345', ''),
    ('https://arxiv.org/other/2312.01234', ''),
    ('text 2312.01234', ''),
])
def test_arxiv_identifier_recognizes_only_complete_ids_and_paper_links(value, expected):
    assert store.arxiv_id(value) == expected


def test_scholar_journal_link_keeps_original_url_and_cannot_match_a_preprint():
    url = 'https://doi.org/10.1016/j.example.2312.01234'
    paper, = parse_scholar(json.dumps([{'title': 'Journal example', 'URL': url}]).encode(),
                           'example.json', '2026-12-03')
    assert paper['arxiv_id'] == ''
    assert store.identity(paper).startswith('title:')
    # This is the stored metadata produced by older releases for the same link.
    paper.update(id='arxiv:2312.01234', arxiv_id='2312.01234')
    item = zotero.to_item(paper)
    assert item['itemType'] == 'journalArticle'
    assert item['url'] == url and 'archiveID' not in item
    assert zotero._identifiers(paper).isdisjoint(zotero._identifiers({
        'title': 'Different preprint', 'url': 'https://arxiv.org/abs/2312.01234'}))


def test_zotero_prefers_verified_arxiv_link_and_preserves_publisher_url():
    paper = {'id': 'example', 'title': 'Published preprint', 'sources': ['scholar', 'arxiv'],
             'url': 'https://publisher.example/article', 'arxiv_id': '2312.01234',
             'links': {'arxiv': 'https://arxiv.org/abs/hep-th/9901001'}}
    item = zotero.to_item(paper)
    assert item['archiveID'] == 'hep-th/9901001' and item['url'] == paper['url']
    assert ('arxiv', 'hep-th/9901001') in zotero._identifiers(paper)
