"""依赖感知的工作流运行器，每轮只使用当前调用者有权访问的资源。"""

import json
import operator
import re
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

from django.db import connections
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.embedding.services import search
from apps.function_lib.runner import run
from apps.setting import providers

from .graph import validate_form_value

OPERATORS = {
    'eq': operator.eq,
    'ne': operator.ne,
    'not_eq': operator.ne,
    'gt': operator.gt,
    'ge': operator.ge,
    'lt': operator.lt,
    'le': operator.le,
}


def as_text(value):
    """字符串按原样传递，复杂变量使用标准 JSON 表示。"""
    if value is None:
        return ''
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


def compare(value, op, target):
    """保留空值、集合包含、长度、数值和文本比较的语义。"""
    if op in ('is_null', 'is_not_null'):
        return (value in (None, '', [], {})) == (op == 'is_null')
    if op in ('contain', 'not_contain'):
        match = target in value if isinstance(value, (list, dict)) else as_text(target) in as_text(value)
        return match == (op == 'contain')
    if op.startswith('len_'):
        value = len(value) if isinstance(value, (list, dict, str)) else 0
        op = op[4:]
    try:
        if op in ('ge', 'gt', 'le', 'lt') or isinstance(value, (int, float)) and not isinstance(value, bool):
            return OPERATORS[op](float(value), float(target))
        return OPERATORS[op](as_text(value), as_text(target))
    except (ValueError, TypeError):
        return False


def form_values(plan, data, api):
    """公开表单不能写入仅供服务端 API 指定的参数。"""
    values = {}
    for key, (group, field) in plan.variables.items():
        if group == 'api_input_field_list' and not api:
            continue
        value = data.get(key, field.get('default_value'))
        if field['required'] and value in (None, '', []):
            raise ValidationError(f'缺少必填变量 {key}')
        validate_form_value(field, value)
        values[key] = value
    return values


class Workflow:
    """单次运行中共享上游结果；各分支只读上一层已完成的上下文。"""

    def __init__(self, plan, chat_id, history, question, form, excluded, details):
        """执行上下文只包含已声明的输入和系统提供的会话变量。"""
        self.plan = plan
        self.question = question
        self.history = history
        self.excluded = excluded
        self.details = details
        self.values = {
            'global': {
                **form,
                'chat_id': str(chat_id),
                'history_context': history,
                'time': timezone.localtime().strftime('%Y-%m-%d %H:%M:%S'),
            }
        }
        self.hits = {}

    def resolve(self, path):
        """按节点编号或显示名称读取字段，禁止把变量当作代码执行。"""
        if not isinstance(path, list) or not path:
            return None
        name = path[0]
        key = 'global' if name == '全局变量' else name if name in self.plan.nodes else self.plan.names.get(name, name)
        value = self.values.get(key)
        for part in path[1:]:
            if isinstance(value, dict):
                value = value.get(part)
            elif isinstance(value, list) and str(part).isdigit() and int(part) < len(value):
                value = value[int(part)]
            else:
                return None
        return value

    def render(self, template):
        """仅替换节点路径，不递归解释插入的用户文本或知识库正文。"""
        total = 0

        def replace(match):
            """限制多次插入大文本时的提示词体积。"""
            nonlocal total
            value = as_text(self.resolve(match.group(1).strip().split('.')))
            total += len(value)
            if total > 1024000:
                raise ValidationError('节点展开后超过字符上限')
            return value

        return re.sub(r'\{\{\s*([^{}]+?)\s*\}\}', replace, template or '')

    def branch(self, data):
        """匹配首个成立的条件，未命中的分支及其下游不会执行。"""
        for branch in data['branch']:
            checks = [compare(self.resolve(c['field']), c['compare'], c.get('value')) for c in branch['conditions']]
            if not checks or (all(checks) if branch['condition'].lower() == 'and' else any(checks)):
                return {'branch_id': branch['id'], 'branch_name': branch['type']}
        raise ValidationError('没有匹配的条件分支')

    def invoke(self, data):
        """固定值和字段引用使用同一套函数类型校验。"""
        fields = data['input_field_list']
        script = self.plan.functions.get(data.get('function_lib_id'))
        declared = script.input_field_list if script else fields
        sources = {f['name']: f.get('source') for f in declared}
        params = {}
        for f in fields:
            raw = f.get('value')
            params[f['name']] = self.resolve(raw) if sources.get(f['name']) == 'reference' else raw
        result = run(script.code if script else data['code'], declared, params)
        return {'result': result, 'answer': as_text(result)}

    def retrieve(self, data):
        """按节点配置检索，分别保留结构化结果和可插入提示词的正文。"""
        question = as_text(self.resolve(data['question_reference_address']))
        cfg = data['dataset_setting']
        hits = search(
            data['dataset_id_list'],
            question,
            cfg['top_n'],
            cfg['similarity'],
            self.excluded,
            search_mode=cfg['search_mode'],
        )
        rows = []
        direct = []
        for item in hits:
            row = {k: v for k, v in item.items() if k not in ('create_time', 'update_time')}
            row['is_hit_handling_method'] = row.get('hit_handling_method') == 'directly_return' and row[
                'similarity'
            ] >= row.get('directly_return_similarity', 0.9)
            rows.append(row)
            if row['is_hit_handling_method']:
                direct.append(row)
        text = '\n'.join(((p.get('title') or '') + '\n' + p['content']).strip() for p in rows)
        return {
            'question': question,
            'paragraph_list': rows,
            'is_hit_handling_method_list': direct,
            'data': text[: cfg['max_paragraph_char_number']],
            'directly_return': '\n'.join(p['content'] for p in direct),
        }

    def rerank(self, data):
        """按分段编号合并多路召回，保留来源，应用重排模型的分数阈值。"""
        docs = {}
        for path in data['reranker_reference_list']:
            rows = self.resolve(path) or []
            for row in rows if isinstance(rows, list) else [rows]:
                if isinstance(row, dict):
                    meta = row.get('metadata', row)
                    content = (
                        row.get('page_content') or ((row.get('title') or '') + '\n' + row.get('content', '')).strip()
                    )
                else:
                    meta, content = {}, as_text(row)
                if content:
                    docs[meta.get('paragraph_id') or content] = {'page_content': content, 'metadata': meta}
        cfg = data['reranker_setting']
        query = as_text(self.resolve(data['question_reference_address']))
        model = self.plan.models[data['reranker_model_id']]
        results = providers.rerank(model, query, list(docs.values()), cfg['top_n']) if docs else []
        selected = [r for r in results if r['metadata']['relevance_score'] >= cfg['similarity']]
        text = '\n'.join(r['page_content'] for r in selected)
        return {'result_list': selected, 'result': text[: cfg['max_paragraph_char_number']]}

    def step(self, key, stream=False):
        """单节点返回变量和统计。末端模型可直接逐段返回输出。"""
        from ..chat import build_messages
        from ..chat import estimate_tokens

        node = self.plan.nodes[key]
        data = node['data']
        kind = node['type']
        start = perf_counter()
        if kind == 'start-node':
            # 续聊只回填用户表单。系统变量、整段历史和 API 参数不进入表单快照。
            visible_inputs = {
                name: self.values['global'].get(name)
                for name, (group, _) in self.plan.variables.items()
                if group == 'user_input_field_list'
            }
            result = {'question': self.question, 'form_data': visible_inputs}
        elif kind == 'condition-node':
            result = self.branch(data)
        elif kind in ('function-node', 'function-lib-node'):
            result = self.invoke(data)
        elif kind == 'search-dataset-node':
            result = self.retrieve(data)
        elif kind == 'reranker-node':
            result = self.rerank(data)
        elif kind == 'reply-node':
            answer = (
                as_text(self.resolve(data.get('fields')))
                if data['reply_type'] == 'referencing'
                else self.render(data['content'])
            )
            result = {'answer': answer}
        else:
            rounds = data['dialogue_number']
            prompt = self.render(data['prompt'])
            messages = build_messages(self.history[-rounds:] if rounds else [], prompt)
            if data.get('system'):
                messages.insert(0, {'role': 'system', 'content': self.render(data['system'])})
            pieces = []
            for piece in providers.chat(
                self.plan.models[data['model_id']], messages, data.get('model_params_setting')
            ):
                if piece:
                    pieces.append(piece)
                    if stream:
                        yield piece
            answer = ''.join(pieces)
            result = {
                'answer': answer,
                'result': answer,
                'question': prompt,
                'message_tokens': sum(estimate_tokens(m['content']) for m in messages),
                'answer_tokens': estimate_tokens(answer),
            }
        return {**result, 'type': kind, 'name': node['name'], 'status': 200, 'run_time': perf_counter() - start}

    def parallel_step(self, key):
        """并发线程不共享数据库连接，任务完成即归还连接。"""
        try:
            # 非流式模式的生成器通过返回值传递节点结果。
            next(self.step(key))
        except StopIteration as done:
            return done.value
        finally:
            connections.close_all()
        raise ValidationError('并行节点返回了意外的流式数据')

    def active(self, key):
        """汇合时只需一条有效路径，未命中的条件分支不会阻塞其他路径。"""
        if key == self.plan.start:
            return True
        for edge in self.plan.incoming[key]:
            parent = edge['sourceNodeId']
            if parent not in self.values:
                continue
            branch = self.values[parent].get('branch_id')
            if not branch or edge['sourceAnchorId'] == parent + '_' + branch + '_right':
                return True
        return False

    def generate(self):
        """同一层的独立分支可并行执行，按画布顺序合并答案和记录。"""
        for layer in self.plan.layers:
            keys = [key for key in layer if self.active(key)]
            if not keys:
                continue
            streamed = False
            try:
                if len(keys) == 1:
                    key = keys[0]
                    node = self.plan.nodes[key]
                    streamed = node['output'] and node['type'] in ('ai-chat-node', 'question-node')
                    results = [(yield from self.step(key, streamed))]
                else:
                    with ThreadPoolExecutor(max_workers=min(4, len(keys))) as pool:
                        futures = {key: pool.submit(self.parallel_step, key) for key in keys}
                        results = []
                        for key in keys:
                            results.append(futures[key].result())
            except Exception:
                self.details[key] = {
                    'name': self.plan.nodes[key]['name'],
                    'type': self.plan.nodes[key]['type'],
                    'index': len(self.details),
                    'status': 500,
                    'run_time': 0,
                    'err_message': '节点执行失败',
                }
                raise
            for key, result in zip(keys, results, strict=True):
                self.values[key] = result
                self.details[key] = {**result, 'index': len(self.details)}
                for row in result.get('paragraph_list', []):
                    self.hits[row['paragraph_id']] = row
                if self.plan.nodes[key]['output'] and not streamed:
                    yield as_text(result.get('answer', result.get('result', result.get('data', ''))))
        self.details['search_step'] = {'paragraph_list': list(self.hits.values()), 'run_time': 0}
