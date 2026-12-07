"""Download public preprints and attach files through the Zotero Connector."""
import json
import tempfile
from contextlib import contextmanager

import httpx

from .config import system_proxy

MAX_PDF_BYTES = 100 * 1024 * 1024


class PDFUnavailable(Exception):
    pass


@contextmanager
def _download(url, config):
    proxy = system_proxy() if config.proxy == 'system' else (config.proxy or None)
    with tempfile.TemporaryFile() as file:
        with httpx.Client(proxy=proxy, timeout=30, follow_redirects=True) as client:
            with client.stream('GET', url, headers={'Accept': 'application/pdf'}) as response:
                response.raise_for_status()
                size = 0
                for chunk in response.iter_bytes(64 * 1024):
                    size += len(chunk)
                    if size > MAX_PDF_BYTES:
                        raise PDFUnavailable('PDF 超过 100 MB。')
                    if file.tell() == 0 and not chunk.startswith(b'%PDF-'):
                        raise PDFUnavailable('论文来源返回的内容不是 PDF。')
                    file.write(chunk)
        if not size:
            raise PDFUnavailable('论文来源返回了空文件。')
        file.seek(0)
        yield file, size


def save_pdf(client, session_id, item_id, arxiv_id, config):
    if arxiv_id:
        url = 'https://arxiv.org/pdf/' + arxiv_id
        try:
            with _download(url, config) as (file, size):
                metadata = json.dumps({'sessionID': session_id, 'parentItemID': item_id,
                                       'title': 'Full Text PDF', 'url': url}, ensure_ascii=True)
                try:
                    response = client.post('/connector/saveAttachment', headers={
                        'X-Metadata': metadata, 'Content-Type': 'application/pdf',
                        'Content-Length': str(size),
                    }, content=iter(lambda: file.read(64 * 1024), b''))
                except httpx.RequestError:
                    return 'uncertain', 'Zotero 未确认附件保存结果，请在条目下检查 PDF。'
                if response.status_code == 201:
                    return 'attached', '已下载并保存 PDF 附件。'
                if response.status_code >= 500:
                    return 'uncertain', 'Zotero 未确认附件保存结果，请在条目下检查 PDF。'
                # The destination may have been changed to a library without file access.
                return 'failed', f'Zotero 未接受 PDF 附件（HTTP {response.status_code}）。'
        except (httpx.HTTPError, PDFUnavailable):
            pass  # Try the same fallback Zotero Connector uses for available PDFs.

    payload = {'sessionID': session_id, 'itemID': item_id}
    try:
        available = client.post('/connector/hasAttachmentResolvers', json=payload)
        if available.status_code != 200 or available.json() is not True:
            return 'unavailable', '未找到可自动获取的 PDF，可打开原文使用 Chrome 的 Zotero Connector。'
        response = client.post('/connector/saveAttachmentFromResolver', json=payload, timeout=90)
    except (httpx.RequestError, ValueError):
        return 'uncertain', 'PDF 查找或保存未获确认，请在 Zotero 中核对附件。'
    if response.status_code == 201:
        return 'attached', '已找到并保存 PDF 附件。'
    return 'unavailable', 'Zotero 未能取得 PDF，可打开原文使用 Chrome 的 Zotero Connector。'
