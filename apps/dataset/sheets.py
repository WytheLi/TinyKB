"""知识库问答与普通表格的双向转换，所有文件先解析再统一写入。"""

import csv
import re
from io import BytesIO
from io import StringIO
from pathlib import Path
from zipfile import ZIP_DEFLATED
from zipfile import BadZipFile
from zipfile import ZipFile

import xlrd
from django.http import HttpResponse
from django.utils.http import content_disposition_header
from lxml.etree import XMLParser
from lxml.etree import XMLSyntaxError
from lxml.etree import fromstring
from openpyxl import Workbook
from openpyxl import load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.cell.cell import Cell
from openpyxl.packaging.relationship import get_dependents
from openpyxl.utils.exceptions import InvalidFileException
from rest_framework.exceptions import ValidationError

from core.serializers import validated

from . import archives
from .formats import decode_text
from .images import image_record
from .models import Image
from .serializers import DocumentInput

QA_HEADERS = ('分段标题（选填）', '分段内容（必填，问题答案）', '问题（选填，单元格内一行一个）')
EXCEL = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
MAX_CELLS = 2_000_000


def cell_images(archive, user, images):
    """读取 WPS 的 DISPIMG 内嵌图片索引，只查找当前工作簿的内部资源。"""
    path = 'xl/cellimages.xml'
    if path not in archive.namelist():
        return {}
    rels = get_dependents(archive, 'xl/_rels/cellimages.xml.rels')
    blobs = {rel.id: rel.target for rel in rels if rel.target.startswith('xl/media/')}
    root = fromstring(archive.read(path), parser=XMLParser(no_network=True, resolve_entities=False))
    by_name = {}
    for element in root:
        name = element.find('.//{*}cNvPr')
        link = element.find('.//{*}blip')
        if name is None or link is None:
            continue
        rel = link.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed')
        if rel in blobs and name.get('name'):
            key = blobs[rel]
            item = image_record(archive.read(key), Path(key).name, user)
            images.append(item)
            by_name[name.get('name')] = f'![](/api/image/{item.pk})'
    return by_name


def xlsx_rows(sheet, user, by_name, images):
    """展开合并单元格，并在单元格原位追加标准 Excel 锚定的插图。"""
    if sheet.max_row * sheet.max_column > MAX_CELLS:
        raise ValidationError('工作表范围过大，请删除空白行列或拆分文件')
    positioned = {}
    for drawing in sheet._images:
        anchor = getattr(drawing.anchor, '_from', None)
        if anchor:
            item = image_record(drawing._data(), Path(drawing.path).name, user)
            images.append(item)
            positioned[anchor.row + 1, anchor.col + 1] = f'![](/api/image/{item.pk})'
    merged = {}
    for area in sheet.merged_cells.ranges:
        value = sheet.cell(area.min_row, area.min_col).value
        if value is not None:
            merged.update(dict.fromkeys(area.cells, str(value)))
    for row in sheet.rows:
        values = []
        for cell in row:
            if cell.data_type == 'f':
                match = re.search(r'DISPIMG\("([^"]+)"', cell.value)
                text = by_name.get(match[1], '') if match else cell.value
            else:
                text = '' if cell.value is None else str(cell.value)
            text = merged.get((cell.row, cell.column), text)
            text += positioned.get((cell.row, cell.column), '')
            values.append(text)
        yield values


def spreadsheet_rows(upload, images, user):
    """保留工作表顺序，单份 CSV 与默认工作表沿用文件名。"""
    name = upload.name
    if name.lower().endswith('.csv'):
        yield name, csv.reader(StringIO(decode_text(upload.read()), newline=''))
        return
    if name.lower().endswith('.xls'):
        workbook = xlrd.open_workbook(file_contents=upload.read(), formatting_info=True)
        for sheet in workbook.sheets():
            if sheet.nrows * sheet.ncols > MAX_CELLS:
                raise ValidationError('工作表范围过大，请分拆文件')
            values = [sheet.row_values(index) for index in range(sheet.nrows)]
            for r0, r1, c0, c1 in sheet.merged_cells:
                for row in values[r0:r1]:
                    row[c0:c1] = [values[r0][c0]] * (c1 - c0)
            yield name if workbook.nsheets == 1 and sheet.name == 'Sheet1' else sheet.name, iter(values)
        return
    with ZipFile(upload) as archive:
        if len(archive.infolist()) > 5000 or sum(entry.file_size for entry in archive.infolist()) > 256 * 1024 * 1024:
            raise ValidationError('工作簿解压后过大，请分拆文件')
        by_name = cell_images(archive, user, images)
    upload.seek(0)
    workbook = load_workbook(upload, keep_links=False)
    try:
        for sheet in workbook:
            title = name if len(workbook.worksheets) == 1 and sheet.title == 'Sheet1' else sheet.title
            yield title, xlsx_rows(sheet, user, by_name, images)
    finally:
        workbook.close()


def qa_row(headers, row):
    """根据列名读取题目、答案与关联问题，并兼容一列正文或无命名的模板。"""
    indexes = {}
    for index, name in enumerate(headers):
        for key, prefixes in (
            ('title', ('分段标题', '标题')),
            ('answer', ('分段内容', '答案', '回答')),
            ('questions', ('问题',)),
        ):
            if name.startswith(prefixes):
                indexes[key] = index
    if not indexes:
        indexes = {'answer': 0} if len(headers) == 1 else {'title': 0, 'answer': 1, 'questions': 2}

    def value(key):
        """缺少选填列时返回空字符串。"""
        index = indexes.get(key, len(row))
        return row[index] if index < len(row) else ''

    content = value('answer')
    problems = value('questions')
    # Excel 单元格最多容纳 32767 个字符，导出时写到续列，导入时按原顺序拼接。
    for name, text in zip(headers, row):
        if name.startswith('正文续列'):
            content += text
        if name.startswith('提问续列'):
            problems += text
    if not content.strip():
        return None
    return {
        'title': value('title'),
        'content': content,
        'problem_list': [item.strip() for item in problems.splitlines() if item.strip()],
    }


def parse_uploads(uploads, user, *, qa):
    """每个工作表作为一篇文档，原始文件只保存一份。"""

    def parse(file):
        """表格解析、问题校验和图片识别共用旧版导入流程。"""
        return parse_sheets([file], user, qa=qa)

    result = []
    for upload in uploads:
        rows = archives.unpack(upload, user, parse, sheets_only=True)
        source = archives.store_source(upload, user)
        for row in rows:
            row['source_file_id'] = source
        result.extend(rows)
    return result


def parse_sheets(uploads, user, *, qa):
    """问答模板按问题列建立关联，普通表格按表头把每一行展开为独立分段。"""
    items = []
    images = []
    for upload in uploads:
        try:
            for name, rows in spreadsheet_rows(upload, images, user):
                headers = [str(value).strip() for value in next(rows, [])]
                paragraphs = []
                for values in rows:
                    row = [str(value) for value in values]
                    if not headers or not any(value.strip() for value in row):
                        continue
                    if qa:
                        item = qa_row(headers, row)
                    else:
                        item = {'content': '; '.join(f'{key}: {value}' for key, value in zip(headers, row))}
                    if item:
                        paragraphs.append(item)
                if paragraphs:
                    items.append({'name': name[:150], 'paragraphs': paragraphs})
        except (
            BadZipFile,
            InvalidFileException,
            XMLSyntaxError,
            xlrd.XLRDError,
            ValueError,
            TypeError,
            KeyError,
            OSError,
            csv.Error,
            IndexError,
            RuntimeError,
            EOFError,
            AttributeError,
        ) as exc:
            raise ValidationError(f'无法读取表格 {upload.name}，请检查文件格式') from exc
    if not items:
        raise ValidationError('没有可导入的数据行，请检查表头和分段内容')
    result = validated(DocumentInput, items, many=True)
    Image.objects.bulk_create(images, batch_size=20)
    return result


def attachment(payload, name, media):
    """文件名按标准转义，保留中文。"""
    response = HttpResponse(payload, content_type=media)
    response['Content-Disposition'] = content_disposition_header(True, name)
    return response


def append_row(sheet, values):
    """保持所有文本为普通单元格，问题或正文以等号开头时也不会转成公式。"""
    cells = []
    for value in values:
        cell = Cell(sheet, value=ILLEGAL_CHARACTERS_RE.sub('', value))
        cell.data_type = 's'
        cells.append(cell)
    sheet.append(cells)


def as_excel(workbook, name):
    """将工作簿编码为浏览器可下载的二进制响应。"""
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    return attachment(output.getvalue(), name + '.xlsx', EXCEL)


def template(qa, format_type):
    """动态生成 CSV 和 Excel 两种模板，示例内容可直接导入。"""
    rows = (
        [QA_HEADERS, ('使用指南', '点击右上角的帮助按钮。', '如何查看帮助？\n帮助在哪？')]
        if qa
        else [('部门', '岗位', '职责'), ('研发部', '测试工程师', '验证产品功能')]
    )
    name = '问答模板' if qa else '表格模板'
    if format_type == 'csv':
        output = StringIO(newline='')
        csv.writer(output).writerows(rows)
        return attachment(output.getvalue().encode('utf-8-sig'), name + '.csv', 'text/csv; charset=utf-8')
    workbook = Workbook()
    for values in rows:
        append_row(workbook.active, values)
    return as_excel(workbook, name)


def export_documents(documents, name, *, zipped=False):
    """一篇文档对应一个工作表，预加载问题避免逐段查询，重复文档名由 Excel 自动编号。"""
    workbook = Workbook()
    workbook.remove(workbook.active)
    image_ids = set()
    for document in documents.prefetch_related('paragraphs__problems').iterator(chunk_size=50):
        title = re.sub(r'[\\/*?:\[\]]', '_', document.name).strip('\' ')[:27] or '文档'
        sheet = workbook.create_sheet(title)
        entries = [
            (item.title, item.content, '\n'.join(p.content for p in item.problems.all()))
            for item in document.paragraphs.all()
        ]
        # 留有足够空间容纳 UTF-16 中使用代理对的字符。
        width = 16000
        count = max((len(content) for _, content, _ in entries), default=0) // width
        extra = max((len(questions) for _, _, questions in entries), default=0) // width
        append_row(
            sheet,
            [*QA_HEADERS, *[f'正文续列{i + 1}' for i in range(count)], *[f'提问续列{i + 1}' for i in range(extra)]],
        )
        for heading, content, questions in entries:
            if zipped:
                image_ids.update(archives.LOCAL_IMAGE.findall(content))
            append_row(
                sheet,
                [
                    heading,
                    content[:width],
                    questions[:width],
                    *[content[i * width : (i + 1) * width] for i in range(1, count + 1)],
                    *[questions[i * width : (i + 1) * width] for i in range(1, extra + 1)],
                ],
            )
    if not workbook.worksheets:
        append_row(workbook.create_sheet('空知识库'), QA_HEADERS)
    if not zipped:
        return as_excel(workbook, name)
    # 与问答 ZIP 导入使用同一路径。只打包正文引用的公开插图，不包含上传原件或外部链接。
    output = BytesIO()
    with ZipFile(output, 'w', compression=ZIP_DEFLATED) as archive:
        archive.writestr('knowledge.xlsx', as_excel(workbook, name).content)
        for item in Image.objects.filter(pk__in=image_ids).only('image').iterator(chunk_size=10):
            archive.writestr(f'api/file/{item.pk}', bytes(item.image))
    return attachment(output.getvalue(), name + '.zip', 'application/zip')
