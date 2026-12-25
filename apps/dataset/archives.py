"""在内存中处理知识库 ZIP 和插图，压缩包中的路径仅作为索引，永不落盘。"""

import posixpath
import re
from pathlib import PurePosixPath
from urllib.parse import unquote
from zipfile import BadZipFile
from zipfile import ZipFile

from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.exceptions import ValidationError

from .images import image_record
from .models import DocumentSource
from .models import Image

SHEETS = ('.csv', '.xlsx', '.xls')
TEXT = ('.md', '.txt', '.markdown', '.log', '.html', '.htm', '.docx', '.pdf')
PICTURE = re.compile(r'(!\[[^\]\n]*\]\()([^\n) ]+)')
LOCAL_IMAGE = re.compile(r'/api/image/([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})')


def store_source(upload, user):
    """同一份上传只写入一次，预览保存时再校验上传人和原件大小。"""
    upload.seek(0)
    item = DocumentSource.objects.create(
        file_name=upload.name[:256], size=upload.size, content=upload.read(), created_by=user, updated_by=user
    )
    return item.pk


def unpack(upload, user, parse, *, sheets_only=False):
    """逐项解析，拒绝嵌套压缩包、可疑路径与超出解压上限的文件。"""
    if not upload.name.lower().endswith('.zip'):
        return parse(upload)
    result = []
    try:
        with ZipFile(upload) as archive:
            entries = archive.infolist()
            if len(entries) > 5000 or sum(x.file_size for x in entries) > 256 * 1024 * 1024:
                raise ValidationError('ZIP 解压后过大，请分拆文件')
            names = set()
            for entry in entries:
                path = PurePosixPath(entry.filename)
                if path.is_absolute() or '..' in path.parts or '\\' in entry.filename or entry.filename in names:
                    raise ValidationError('ZIP 文件路径无效或重复')
                if entry.flag_bits & 1 or entry.filename.lower().endswith('.zip'):
                    raise ValidationError('不支持加密或嵌套 ZIP')
                names.add(entry.filename)
            images = {}
            extensions = SHEETS if sheets_only else SHEETS + TEXT
            for name in sorted(names):
                if name.startswith('__MACOSX/') or not name.lower().endswith(extensions):
                    continue
                items = parse(SimpleUploadedFile(PurePosixPath(name).name, archive.read(name)))
                for item in items:
                    for row in item.get('paragraphs', item.get('content', [])):
                        row['content'] = restore_images(row['content'], archive, name, names, images, user)
                result.extend(items)
            Image.objects.bulk_create(images.values(), batch_size=20)
    except (BadZipFile, KeyError, RuntimeError, ValueError, OSError) as exc:
        raise ValidationError('ZIP 文件损坏或格式不受支持') from exc
    if not result:
        raise ValidationError('压缩包中没有可导入的文档')
    return result


def restore_images(text, archive, name, names, images, user):
    """仅解析包内相对引用。每张图片分配新编号，不覆盖现有数据。"""

    def replace(match):
        """匹配导出格式和 Markdown 相对路径，保留外部链接。"""
        link = unquote(match[2])
        if '://' in link or link.startswith('//'):
            return match[0]
        path = posixpath.normpath(posixpath.join(posixpath.dirname(name), link.lstrip('/')))
        if path.startswith(('api/image/', 'oss/file/')) and path not in names:
            path = 'api/file/' + posixpath.basename(path)
        if path not in names:
            return match[0]
        if path not in images:
            images[path] = image_record(archive.read(path), posixpath.basename(path), user)
        return f'{match[1]}/api/image/{images[path].pk}'

    return PICTURE.sub(replace, text)
