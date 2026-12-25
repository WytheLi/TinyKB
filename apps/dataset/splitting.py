"""上传预览和网页导入共用的分段器。"""

import re
from time import monotonic

import regex
from rest_framework.exceptions import ValidationError

from .formats import read_file
from .models import Image

PATTERNS = [
    {'key': '#', 'value': '^# .*'},
    {'key': '##', 'value': '(?<!#)## (?!#).*'},
    {'key': '###', 'value': '(?<!#)### (?!#).*'},
    {'key': '####', 'value': '(?<!#)####(?!#).*'},
    {'key': '#####', 'value': '(?<!#)#####(?!#).*'},
    {'key': '######', 'value': '(?<!#)######(?!#).*'},
    {'key': '-', 'value': '(?<! )- .*'},
    {'key': '空格', 'value': r'(?<!\s)\s(?!\s)'},
    {'key': '分号', 'value': '(?<!；)；(?!；)'},
    {'key': '逗号', 'value': '(?<!，)，(?!，)'},
    {'key': '句号', 'value': '(?<!。)。(?!。)'},
    {'key': '回车', 'value': r'(?<!\n)\n(?!\n)'},
    {'key': '空行', 'value': r'(?<!\n)\n\n(?!\n)'},
]


def blocks(content, limit):
    """优先在行尾切分，单行超过上限时继续按字符截断。"""
    start = 0
    while start < len(content):
        end = start + limit
        if end < len(content):
            newline = content.rfind('\n', start, end)
            if newline > start:
                end = newline + 1
        part = content[start:end].strip()
        if part:
            yield part
        start = end


def compile_patterns(patterns):
    """校验自定义正则，已经编译的规则可在多个文件间复用。"""
    try:
        return [
            regex.compile(pattern, regex.MULTILINE) if isinstance(pattern, str) else pattern for pattern in patterns
        ]
    except (regex.error, OverflowError, RecursionError) as exc:
        raise ValidationError('分段正则表达式无效') from exc


def split_text(text, filename='page.md', patterns=None, with_filter=True, limit=4096):
    """按用户指定的标题层级切分，按匹配位置处理重名标题并保留前言。"""
    text = text.removeprefix('\ufeff').replace('\r\n', '\n').replace('\r', '\n')
    limit = min(100000, max(50, limit or 4096))
    if not patterns:
        if filename.lower().endswith(('.md', '.markdown', '.html', '.htm', '.docx', '.doc', '.pdf', '.txt')):
            patterns = ['^' + '#' * level + r'[ \t]+.*' for level in range(1, 7)]
            if filename.lower().endswith(('.txt', '.pdf')):
                patterns.append(r'\n{2,}')
        else:
            patterns = [r'\n{2,}']
    result = []
    deadline = monotonic() + 3

    def append(body, parents):
        """按内容长度分块，过滤开关仅影响正文格式。"""
        title = ' '.join(parents).strip()
        if len(title) > 256:
            body = title[256:] + '\n' + body
            title = title[:256]
        # 标题后的分隔换行不占正文长度，避免长行首段少一个字。
        for part in blocks(body.strip(), limit):
            if with_filter:
                part = re.sub(r'\s+', ' ', part.replace('#', '')).strip()
            if part:
                result.append({'title': title, 'content': part})
            if len(result) > 20000:
                raise ValidationError('分段过多，请调整分段规则或拆分文件')

    def walk(body, level, parents):
        """递归处理每级匹配，正文内相同字符串不会导致游标错位。"""
        if not body.strip():
            return
        if level == len(rules):
            append(body, parents)
            return
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError
        cursor = 0
        current = parents
        for match in rules[level].finditer(body, timeout=remaining):
            if match.end() == match.start():
                continue
            walk(body[cursor : match.start()], level + 1, current)
            label = match.group().strip().lstrip('#').strip()
            current = [*parents, label] if label else parents
            cursor = match.end()
        walk(body[cursor:], level + 1, current)

    try:
        rules = compile_patterns(patterns)
        walk(text, 0, [])
    except (regex.error, OverflowError, RecursionError) as exc:
        raise ValidationError('分段正则表达式无效') from exc
    except TimeoutError as exc:
        raise ValidationError('分段规则处理超时，请简化规则') from exc
    return result


def split_file(upload, user=None, **options):
    """各种格式共享分段规则，成功生成预览后批量保存 Word 引用的图片。"""
    images = {}
    content = read_file(upload, images, user)
    parts = split_text(content, upload.name, **options) if content and '\x00' not in content else []
    if parts and images:
        Image.objects.bulk_create(images.values(), batch_size=20)
    return {'name': upload.name, 'content': parts}
