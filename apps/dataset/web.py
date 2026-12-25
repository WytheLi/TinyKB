"""站点采集和同步。先完成下载及分段，再在事务中更新原文和索引。"""

import ipaddress
import socket
import ssl
from collections import deque
from http.client import HTTPConnection
from http.client import HTTPException
from time import monotonic
from urllib.parse import quote
from urllib.parse import urljoin
from urllib.parse import urlsplit

import chardet
from bs4 import BeautifulSoup
from django.conf import settings
from django.db import transaction
from html2text import HTML2Text
from rest_framework.exceptions import ValidationError
from soupsieve import SelectorSyntaxError

from .models import Dataset
from .models import Type

MAX_BYTES = 2 * 1024 * 1024
SKIP_FILES = (
    '.png',
    '.jpg',
    '.jpeg',
    '.webp',
    '.gif',
    '.svg',
    '.pdf',
    '.zip',
    '.gz',
    '.docx',
    '.xlsx',
    '.mp4',
    '.mp3',
)


def site_url(value):
    """仅接受无内嵌认证信息的 HTTP(S) 地址，去除页内锚点。"""
    try:
        if not value or len(value) > 2048 or any(ord(c) < 32 for c in value):
            raise ValueError
        parts = urlsplit(value.strip())
        if (
            parts.scheme not in ('https', 'http')
            or not parts.hostname
            or parts.username is not None
            or parts.port == 0
            or '%' in parts.hostname
            or '\\' in parts.netloc
        ):
            raise ValueError
        # 空路径与根路径对应同一次 HTTP 请求，去重时使用相同的地址。
        return parts._replace(path=parts.path or '/', fragment='').geturl()
    except (UnicodeError, ValueError, TypeError, AttributeError):
        raise ValidationError('请填写有效的公开站点地址') from None


def request_page(url, timeout):
    """先核验所有解析结果，连接固定地址并用原始主机名验证 TLS 证书。"""
    parts = urlsplit(url)
    host = parts.hostname.encode('idna').decode()
    port = parts.port or (443 if parts.scheme == 'https' else 80)
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for _, _, _, _, address in addresses:
        ip = ipaddress.ip_address(address[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ValidationError('仅允许同步公开站点')
    if not addresses:
        raise ValidationError('站点地址无法解析')
    connection = HTTPConnection(host, port, timeout=timeout)
    try:
        connection.sock = socket.create_connection((addresses[0][4][0], port), timeout=timeout)
        if parts.scheme == 'https':
            connection.sock = ssl.create_default_context().wrap_socket(connection.sock, server_hostname=host)
        path = quote(parts.path or '/', safe='/%:@!$&()*+,;=-._~')
        if parts.query:
            path += '?' + quote(parts.query, safe='=%&/:?+,;@')
        connection.request(
            'GET',
            path,
            headers={
                'User-Agent': 'TinyKB/1.0',
                'Accept': 'text/html,application/xhtml+xml',
                'Host': parts.netloc.encode('idna').decode(),
            },
        )
        response = connection.getresponse()
        if response.status in (301, 302, 303, 307, 308):
            return response.getheader('Location'), None
        if response.status != 200 or response.headers.get_content_type() not in (
            'text/html',
            'application/xhtml+xml',
            'text/plain',
        ):
            raise ValidationError('网页无法访问或不是可导入的文本')
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValidationError('单个网页大小不能超过 2 MiB')
        encoding = response.headers.get_content_charset() or chardet.detect(raw[:65536])['encoding'] or 'utf-8'
        try:
            return None, raw.decode(encoding, errors='replace')
        except LookupError:
            return None, raw.decode('utf-8', errors='replace')
    finally:
        connection.close()


def download(url, deadline):
    """限制重定向次数，每一跳重新检查站点地址和剩余时间。"""
    try:
        for _ in range(5):
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise ValidationError('站点下载超时，请缩小同步范围')
            location, html = request_page(url, min(7, remaining))
            if html is not None:
                return url, html
            target = site_url(urljoin(url, location or ''))
            if urlsplit(target).hostname != urlsplit(url).hostname:
                raise ValidationError('站点跳转到其他域名，请填写最终地址')
            url = target
    except (HTTPException, OSError, ValueError, UnicodeError):
        raise ValidationError('站点下载失败，请检查地址和网络连接') from None
    raise ValidationError('站点重定向次数过多')


def parse_page(html, url, selector):
    """提取正文及同站链接，使用页面实际地址补全相对链接和图片。"""
    soup = BeautifulSoup(html, 'html.parser')
    for item in soup(['script', 'style', 'noscript', 'iframe', 'template']):
        item.decompose()
    title = soup.title.get_text(' ', strip=True) if soup.title else ''
    links = {}
    for tag in soup.find_all(['a', 'img']):
        attr = 'src' if tag.name == 'img' else 'href'
        raw = tag.get(attr, '').strip()
        if not raw or raw.startswith('#'):
            continue
        try:
            absolute = site_url(urljoin(url, raw))
        except (ValidationError, ValueError):
            tag.attrs.pop(attr, None)
            continue
        tag[attr] = absolute
        parts = urlsplit(absolute)
        if attr == 'href' and parts.netloc == urlsplit(url).netloc and not parts.path.lower().endswith(SKIP_FILES):
            links.setdefault(absolute, tag.get_text(' ', strip=True))
    try:
        sections = soup.select(selector) if selector else [soup.body or soup]
    except (SelectorSyntaxError, NotImplementedError, ValueError, RecursionError):
        raise ValidationError('正文选择器无效，请输入有效的 CSS 选择器') from None
    converter = HTML2Text()
    converter.body_width = 0
    converter.unicode_snob = True
    return title, converter.handle('\n'.join(str(item) for item in sections)).strip(), links


def collect(meta, *, single=False, deadline=None):
    """按链接层级去重，正文选择器不限制从导航栏发现的站内链接。"""
    from .splitting import split_text

    root = site_url(meta.get('source_url'))
    selector = (meta.get('selector') or '').strip()
    if len(selector) > 256:
        raise ValidationError('正文选择器过长')
    queue = deque([(root, '', 0)])
    visited = {root}
    pages = {}
    deadline = deadline or monotonic() + 40
    while queue and len(pages) < settings.WEB_SYNC_MAX_PAGES:
        url, caption, depth = queue.popleft()
        final, html = download(url, deadline)
        if final in pages:
            continue
        visited.add(final)
        title, content, links = parse_page(html, final, selector)
        # 仅有标题的页面分段后可能没有正文，不能用它覆盖已有文档和索引。
        paragraphs = split_text(content, 'page.md') if content else []
        if paragraphs:
            pages[final] = {
                'name': (caption or title or final)[:150],
                'type': Type.WEB,
                'meta': {'source_url': final, 'selector': selector},
                'paragraphs': paragraphs,
            }
        if not single and depth < 2:
            for link, text in links.items():
                if len(visited) >= settings.WEB_SYNC_MAX_PAGES:
                    break
                if link not in visited:
                    visited.add(link)
                    queue.append((link, text, depth + 1))
    if not pages:
        raise ValidationError('未提取到有效正文，请检查网址及选择器')
    return pages


def store_pages(dataset, pages, user, *, complete=False):
    """完整同步在事务内重建，替换同步按当前数据集的 URL 更新并保留未抓取的文档。"""
    from .services import create_documents

    existing = {}
    if complete:
        dataset.documents.all().delete()
    else:
        documents = dataset.documents.select_for_update().filter(type=Type.WEB)
        # 旧文档的入口可能没有末尾斜杠，按同一规则匹配并保留原文档标识。
        existing = {site_url(doc.meta['source_url']): doc for doc in documents if doc.meta.get('source_url')}
    return create_documents(dataset, pages.values(), user, existing=existing)


def create_web(data, user):
    """同步首批站点文档成功后才提交数据集。"""
    from .services import checked_model
    from .services import dataset_options

    model = checked_model(user, data.get('embedding_mode_id'))
    meta = {'source_url': site_url(data.get('url')), 'selector': data.get('selector') or ''}
    pages = collect(meta)
    with transaction.atomic():
        dataset = Dataset.objects.create(
            user=user,
            name=data['name'],
            desc=data.get('desc', ''),
            type=Type.WEB,
            embedding_mode=model,
            **dataset_options(data, user),
            meta=meta,
            created_by=user,
            updated_by=user,
        )
        store_pages(dataset, pages, user)
    return dataset


def sync_web(dataset, sync_type, user):
    """只允许替换或完整同步；抓取失败不会提前清空旧文档。"""
    if dataset.type != Type.WEB or sync_type not in ('replace', 'complete'):
        raise ValidationError('请为 Web 数据集选择替换同步或完整同步')
    pages = collect(dataset.meta)
    with transaction.atomic():
        current = Dataset.objects.select_for_update().filter(pk=dataset.pk).first()
        if current is None or current.meta != dataset.meta:
            raise ValidationError('同步配置已变更，请重新执行同步')
        store_pages(current, pages, user, complete=sync_type == 'complete')
    return True


def refresh_web(document, user):
    """单篇刷新仅替换当前文档的段落和索引，保留文档标识。"""
    from .services import replace_paragraphs

    pages = collect(document.meta, single=True)
    replace_paragraphs(document, next(iter(pages.values()))['paragraphs'], user)
    return True


def import_urls(dataset, data, user):
    """仅访问用户列出的链接，共用整批超时上限，重定向至同一地址时去重。"""
    pages = {}
    deadline = monotonic() + 40
    for url in data['source_url_list']:
        meta = {'source_url': url, 'selector': data.get('selector') or ''}
        pages.update(collect(meta, single=True, deadline=deadline))
    with transaction.atomic():
        current = Dataset.objects.select_for_update().get(pk=dataset.pk)
        return store_pages(current, pages, user)


def refresh_many(dataset, ids, user, *, task_id=None):
    """先完成所有网络请求，再检查文档归属和选择器并批量替换，避免部分刷新。"""
    from apps.embedding.services import reindex

    from .batch import selected
    from .services import create_documents

    documents = selected(dataset.documents.all(), ids, lock=False)
    pages = {}
    existing = {}
    deadline = monotonic() + 40
    for document in documents:
        if document.type == Type.WEB:
            url = site_url(document.meta.get('source_url'))
            if len(pages) >= settings.WEB_SYNC_MAX_PAGES:
                raise ValidationError('本次同步的网页数量过多，请分批操作')
            if url in pages:
                raise ValidationError('多个文档使用了相同的来源地址，请分别同步')
            page = next(iter(collect(document.meta, single=True, deadline=deadline).values()))
            page['meta'] = document.meta
            pages[url] = page
            existing[url] = document
    with transaction.atomic():
        current = selected(dataset.documents.all(), ids)
        if any(a.meta != b.meta or a.type != b.type for a, b in zip(documents, current, strict=True)):
            raise ValidationError('同步配置已变更，请重试')
        if task_id:
            active = {row.pk for row in current if str(row.task_id) == str(task_id)}
            pages = {url: page for url, page in pages.items() if existing[url].pk in active}
            current = [row for row in current if row.pk in active]
        if pages:
            create_documents(dataset, pages.values(), user, existing=existing)
        files = [item.pk for item in current if item.type == Type.BASE]
        if files:
            reindex(dataset.paragraphs.filter(document_id__in=files).select_for_update().order_by('pk'))
    return True
