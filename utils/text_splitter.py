"""按层级标题切分文档，生成目录段落、正文及其父级标题链。"""

import logging
import re
from operator import itemgetter

import jieba

# jieba 默认额外挂载调试输出，避免启动时重复打印词典加载进度。
jieba.setLogLevel(logging.WARNING)


def get_level_block(text: str, level_content_list: list[dict], level_content_index: int) -> str:
    """在已提取的标题列表中定位第 N 块，包括标题本身。"""
    if not 0 <= level_content_index < len(level_content_list):
        raise IndexError('标题下标超出范围')
    # 从前一标题之后继续查找，避免重复标题总是命中第一次出现的位置。
    start = 0
    for title in level_content_list[:level_content_index]:
        start = text.index(title['content'], start) + len(title['content'])
    content = level_content_list[level_content_index]['content']
    start = text.index(content, start)
    if level_content_index + 1 < len(level_content_list):
        end = text.index(level_content_list[level_content_index + 1]['content'], start + len(content))
        return text[start:end]
    return text[start:]


def to_tree_obj(content: str, state: str = 'title') -> dict:
    """生成标题节点或正文节点。"""
    return {'content': content, 'state': state}


def remove_special_symbol(str_source: str) -> str:
    """清除文件开头的字节序标记，保留标题符号、换行和缩进。"""
    return str_source.removeprefix('\ufeff')


def filter_special_symbol(content: dict) -> dict:
    """规范化节点文本并保留其他节点属性。"""
    content['content'] = remove_special_symbol(content['content'])
    return content


def to_flat_obj(parent_chain: list[dict], content: str, state: str) -> dict:
    """将层级和父节点路径写入扁平节点。"""
    return {'parent_chain': parent_chain, 'level': len(parent_chain), 'content': content, 'state': state}


def flat(tree_data_list: list[dict], parent_chain=None, result=None) -> list[dict]:
    """深度优先遍历树，并为每个分支保留独立的祖先路径。"""
    if parent_chain is None:
        parent_chain = []
    if result is None:
        result = []
    for node in tree_data_list:
        result.append(to_flat_obj(parent_chain, node['content'], node['state']))
        if node.get('children'):
            flat(node['children'], [*parent_chain, node], result)
    return result


def flat_map(array: list[list]) -> list:
    """按原来顺序将各层的段落拼成一维列表。"""
    return [item for group in array for item in group]


def group_by(list_source, key) -> dict:
    """按指定键分组，保留各组首次出现的顺序。"""
    result = {}
    for item in list_source:
        result.setdefault(key(item), []).append(item)
    return result


def get_keyword(content: str) -> list[str]:
    """用 jieba 分词，去除空白和标点，按首次出现顺序去重。"""
    return list(dict.fromkeys(word for word in jieba.lcut(content) if any(char.isalnum() for char in word)))


def to_paragraph(obj: dict) -> dict:
    """正文段落携带分词结果和完整的父级标题。"""
    content = obj['content']
    return {
        'keywords': get_keyword(content),
        'parent_chain': [parent['content'] for parent in obj['parent_chain']],
        'content': content,
    }


def titles_to_paragraph(list_title: list[dict]) -> dict | None:
    """将同一标题下的子标题拼成目录段落，沿用空字符串表示目录无关键词。"""
    if not list_title:
        return None
    return {
        'keywords': '',
        'parent_chain': [parent['content'].strip() for parent in list_title[0]['parent_chain']],
        'content': '\n'.join(title['content'].strip() for title in list_title),
    }


def parse_group_key(level_list: list[dict]) -> list[dict]:
    """同一层级先输出各父标题的目录，再输出正文。"""
    titles = (item for item in level_list if item['state'] == 'title' and item['parent_chain'])
    # 路径按元组分组，标题里的逗号不会改变层级。
    groups = group_by(titles, key=lambda item: tuple(parent['content'] for parent in item['parent_chain']))
    result = [titles_to_paragraph(group) for group in groups.values()]
    result.extend(to_paragraph(item) for item in level_list if item['state'] == 'block')
    return result


def to_block_paragraph(tree_data_list: list[dict]) -> list[list[dict]]:
    """按层级收集目录和正文段落。"""
    levels = group_by(flat(tree_data_list), key=itemgetter('level'))
    return [parse_group_key(nodes) for nodes in levels.values()]


def _titles(text: str, pattern: str):
    """同时保留标题文本和匹配区间，防止重复标题或正文同名导致错误分段。"""
    for match in re.finditer(pattern, text):
        # 单捕获组可用于只提取标题文字，区间仍覆盖完整标题行。
        title = match.group(1) if match.re.groups == 1 else match.group()
        if title and match.end() > match.start():
            yield match, filter_special_symbol(to_tree_obj(title))


def parse_level(text: str, pattern: str) -> list[dict]:
    """提取指定层级的所有标题。"""
    return [title for _, title in _titles(text, pattern)]


class SplitModel:
    """按从高到低排列的标题正则表达式拆分文档。"""

    def __init__(self, content_level_pattern):
        """记录分层规则，允许以空列表处理纯正文。"""
        self.content_level_pattern = content_level_pattern

    def parse_to_tree(self, text: str, index: int = 0) -> list[dict]:
        """按匹配位置切片构建树，叶子正文保留自己的标题行。"""
        for level in range(index, len(self.content_level_pattern)):
            titles = list(_titles(text, self.content_level_pattern[level]))
            if titles:
                break
        else:
            return []

        nodes = []
        for i, (match, node) in enumerate(titles):
            end = titles[i + 1][0].start() if i + 1 < len(titles) else len(text)
            # 仅跳过当前标题，不全局替换，以免删掉正文中再次出现的标题文字。
            children = self.parse_to_tree(text[match.end() : end], level + 1)
            node['children'] = children or [to_tree_obj(text[match.start() : end], 'block')]
            nodes.append(node)
        preamble = text[: titles[0][0].start()]
        if preamble.strip():
            nodes.append(to_tree_obj(preamble, 'block'))
        return nodes

    def parse(self, text: str) -> list[dict]:
        """输出带 content、parent_chain、keywords 的段落，未命中标题时保留全文。"""
        tree = self.parse_to_tree(text)
        if not tree and text.strip():
            tree = [to_tree_obj(text, 'block')]
        return flat_map(to_block_paragraph(tree))
