"""文档层级解析和关键词回归测试。"""

from unittest import TestCase

from utils.text_splitter import SplitModel
from utils.text_splitter import get_level_block
from utils.text_splitter import parse_level


class SplitModelTests(TestCase):
    """验证段落结构、父级路径和边界处理。"""

    def test_parent_chain_and_catalog(self):
        """同级标题生成目录，正文中同名文本和开头的引言均保留。"""
        model = SplitModel([r'(?m)^# (.+)$', r'(?m)^## (.+)$'])
        result = model.parse('引言\n# 章节\n## 简介\n章节简介\n## 示例\n示例说明')
        self.assertEqual(result[0]['content'], '引言\n')
        self.assertEqual(result[1], {'content': '简介\n示例', 'parent_chain': ['章节'], 'keywords': ''})
        self.assertEqual(result[2]['parent_chain'], ['章节', '简介'])
        self.assertEqual(result[2]['content'], '## 简介\n章节简介\n')
        self.assertEqual(result[3]['parent_chain'], ['章节', '示例'])

    def test_repeated_titles(self):
        """相同标题使用不同起止位置。"""
        text = '# 重复\n甲\n# 重复\n乙'
        pattern = r'(?m)^# .+$'
        titles = parse_level(text, pattern)
        expected = ['# 重复\n甲\n', '# 重复\n乙']
        self.assertEqual([get_level_block(text, titles, i) for i in range(2)], expected)
        self.assertEqual([part['content'] for part in SplitModel([pattern]).parse(text)], expected)
        with self.assertRaises(IndexError):
            get_level_block(text, titles, len(titles))

    def test_plain_text_keywords(self):
        """全文没有标题仍可分词，过滤空白标点并按首次出现顺序去重。"""
        text = 'TinyKB！ TinyKB 文档'
        model = SplitModel([r'^# .+'])
        self.assertEqual(model.parse(text), [{'content': text, 'keywords': ['TinyKB', '文档'], 'parent_chain': []}])
        self.assertEqual(model.parse(''), [])
        self.assertEqual(SplitModel([]).parse(text), model.parse(text))
