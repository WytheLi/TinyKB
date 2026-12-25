"""按文档实际格式读取文本，保留 Word 的标题层级、表格和内嵌图片。"""

import os
import re
from collections import defaultdict
from zipfile import BadZipFile
from zipfile import ZipFile

import chardet
import pymupdf
from bs4 import BeautifulSoup
from docx import Document
from docx.table import Table
from html2text import HTML2Text
from lxml.etree import XMLSyntaxError
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from rest_framework.exceptions import ValidationError

from .images import image_record


def document_markdown(stream, images, user):
    """在展开压缩包前检查容量，按原文顺序将正文和表格转成 Markdown。"""
    with ZipFile(stream) as archive:
        if len(archive.infolist()) > 5000 or sum(item.file_size for item in archive.infolist()) > 256 * 1024 * 1024:
            raise ValidationError('Word 文档解压后过大，请分拆文件')
    stream.seek(0)
    document = Document(stream)

    def paragraph_text(paragraph):
        """保留超链接中的文字，同一张图片多次出现只生成一个资源。"""
        parts = []
        for item in paragraph.iter_inner_content():
            parts.append(item.text)
            if not hasattr(item, '_r'):
                continue
            for key in item._r.xpath('.//a:blip/@r:embed'):
                if key not in images:
                    image = document.part.related_parts[key]
                    images[key] = image_record(image.blob, image.partname.filename, user)
                parts.append(f'![](/api/image/{images[key].pk})')
        return ''.join(parts)

    def cell_text(cell):
        """表格中的换行和竖线不能改变列数。"""
        value = '<br>'.join(paragraph_text(p) for p in cell.paragraphs)
        return value.replace('\n', '<br>').replace('|', r'\|')

    lines = []
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            for index, row in enumerate(block.rows):
                cells = [cell_text(cell) for cell in row.cells]
                lines.append('| ' + ' | '.join(cells) + ' |')
                if index == 0:
                    lines.append('| ' + ' | '.join(['---'] * len(cells)) + ' |')
        else:
            heading = re.fullmatch(r'Heading ([1-9])', block.style.name or '', flags=re.IGNORECASE)
            prefix = '#' * min(6, int(heading[1])) + ' ' if heading else ''
            lines.append(prefix + paragraph_text(block))
    return '\n'.join(lines)


def decode_text(raw):
    """优先 UTF-8，兼容带字节序标记的文件和常见中文编码。"""
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16')
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        encoding = chardet.detect(raw[:65536])['encoding']
        for codec in ('gb18030', encoding):
            if codec:
                try:
                    return raw.decode(codec)
                except (LookupError, UnicodeDecodeError):
                    continue
        raise


def pdf_text(upload):
    """优先采用 PDF 书签和页内链接作为分段标题，无目录时按阅读顺序提取文本。"""
    with pymupdf.open(stream=upload.read(), filetype='pdf') as pdf:
        if pdf.needs_pass:
            raise ValidationError('请先解除 PDF 密码再上传')
        if len(pdf) > 1000:
            raise ValidationError('PDF 页数超过 1000，请分拆文件')
        headings = defaultdict(list)
        for level, title, number in pdf.get_toc():
            if number > 0 and title.strip():
                headings[number - 1].append((min(level, 6), title.strip()))
        if not headings:
            # 目录页中指向后续页面的文档内链接可作为章节标题，外部地址不发起请求。
            for page in pdf:
                for link in page.get_links():
                    target = link.get('page', -1)
                    if link.get('kind') == pymupdf.LINK_GOTO and target > page.number:
                        title = page.get_textbox(link['from']).strip()
                        if title and not headings[target]:
                            headings[target].append((1, title))
        sections = []
        for page in pdf:
            body = page.get_text(sort=True).strip()
            if not body and os.environ.get('TESSDATA_PREFIX'):
                # 本机已配置语言包时才启用 OCR，解析过程不下载任何模型。
                try:
                    text_page = page.get_textpage_ocr(language='chi_sim+eng', dpi=150, full=True)
                    body = page.get_text(textpage=text_page).strip()
                except (RuntimeError, ValueError):
                    body = ''
            for level, title in headings[page.number]:
                label = re.sub(r'\s+', ' ', title)
                marker = '#' * level + ' ' + label
                if title in body:
                    body = body.replace(title, '\n' + marker + '\n', 1)
                else:
                    sections.append(marker)
            sections.append(body)
        return '\n'.join(sections)


def html_text(raw):
    """按网页声明的编码转成 Markdown，保留标题和表格，忽略脚本及页面样式。"""
    soup = BeautifulSoup(raw, 'html.parser')
    for item in soup(['script', 'style', 'noscript', 'template', 'iframe']):
        item.decompose()
    converter = HTML2Text()
    converter.body_width = 0
    converter.unicode_snob = True
    return converter.handle(str(soup.body or soup))


def read_file(upload, images, user):
    """单份空文件或无法识别的文档返回空预览，保留同批其他结果。"""
    name = upload.name.lower()
    try:
        # Django 的大文件上传可能已转存磁盘，直接复用可寻址文件避免整份复制。
        upload.seek(0)
        if name.endswith(('.doc', '.docx')):
            return document_markdown(upload, images, user)
        if name.endswith(('.html', '.htm')):
            return html_text(upload.read())
        if name.endswith('.pdf'):
            try:
                body = pdf_text(upload)
                if body.strip():
                    return body
            except (RuntimeError, ValueError, pymupdf.FileDataError):
                pass
            upload.seek(0)
            reader = PdfReader(upload)
            if reader.is_encrypted:
                raise ValidationError('请先解除 PDF 密码再上传')
            if len(reader.pages) > 1000:
                raise ValidationError('PDF 页数超过 1000，请分拆文件')
            return '\n'.join(page.extract_text() or '' for page in reader.pages)
        return decode_text(upload.read())
    except (BadZipFile, OSError, KeyError, ValueError, IndexError, XMLSyntaxError, PyPdfError):
        return ''
