"""依赖感知的工作流运行器，每轮只使用当前调用者有权访问的资源。"""

import json
import operator
import re
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
from time import time

from django.db import connections
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.embedding.services import search
from apps.function_lib import runner
from apps.setting import providers

from . import media
from .graph import ATTACHMENTS
from .graph import Plan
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


class Answer(str):
    """并行模型合并为一个分片时保留供应商返回的独立推理字段。"""

    reasoning_content = ''


def as_text(value):
    """字符串按原样传递，复杂变量使用标准 JSON 表示。"""
    if value is None:
        return ''
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


def compare(value, op, target):
    """保留空值、集合包含、长度、数值和文本比较的语义。"""
    if op in ('is_true', 'is_not_true'):
        return value is (op == 'is_true')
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


def submitted_values(fields, data):
    """只接收声明的表单项，保留开关的 False 及空字符串等合法默认值。"""
    values = {}
    for field in fields:
        key = field['field']
        value = data.get(key, field.get('default_value'))
        if field['required'] and value in (None, '', []):
            raise ValidationError(f'缺少必填变量 {key}')
        validate_form_value(field, value)
        values[key] = value
    return values


def pending_form(plan, memo, data):
    """只允许继续同一版本、同一对话实际停留的节点，拒绝伪造及重复提交。"""
    pending = memo.get('pending')
    if data.get('node_id') or data.get('node_data') is not None:
        if not pending or memo.get('revision') != plan.revision or pending['node_id'] != data.get('node_id'):
            raise ValidationError('表单已失效，请重新提问')
        submitted_values(pending['form_field_list'], data.get('node_data') or {})
        return pending
    return None


def form_values(plan, fields, api, *, state=None, data=None):
    """公开表单不能写入仅供服务端 API 指定的参数，续填时使用暂停前的值。"""
    memo = (state or {}).get('flow_state', {})
    if pending_form(plan, memo, data or {}):
        return memo['values']['global']
    inputs = [
        field
        for group, field in plan.variables.values()
        if group == 'user_input_field_list' or api and group == 'api_input_field_list'
    ]
    defaults = {
        key: f.get('default_value') for key, (group, f) in plan.variables.items() if group == 'input_field_list'
    }
    return {**defaults, **submitted_values(inputs, fields)}


class Workflow:
    """单次运行中共享上游结果；各分支只读上一层已完成的上下文。"""

    def __init__(
        self, plan, chat_id, history, question, form, excluded, details, *, data=None, state=None, budget=None
    ):
        """执行上下文只包含已声明的输入和系统提供的会话变量。"""
        self.plan = plan
        self.chat_id = chat_id
        self.data = data if data is not None else {}
        state = state if state is not None else {}
        self.memo = state.setdefault('flow_state', {})
        self.pending = None
        self.budget = budget if budget is not None else {'applications': 20}
        self.resume = pending_form(plan, self.memo, self.data)
        if self.memo.get('revision') != plan.revision:
            self.memo.clear()
            self.memo['revision'] = plan.revision
        participant = state.get('participant', '')
        identity, _, user_id = participant.partition(':')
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
                'start_time': time(),
                'chat_user_type': identity,
                'chat_user_id': user_id if identity != 'key' else '',
                'chat_user': {'type': identity, 'id': user_id if identity != 'key' else ''},
            }
        }
        self.hits = {}
        files = self.data
        if self.resume:
            self.values = self.memo['values']
            self.question = self.values[plan.start]['question']
            self.hits = self.memo['hits']
            files = self.memo['files']
            if any(files.values()):
                from ..attachments import load_workflow_files

                files = load_workflow_files(chat_id, files)
        self.files = {str(item['id']): item for typ in ATTACHMENTS for item in files.get(typ + '_list', [])}
        if self.resume:
            # 供应商返回的临时图片地址没有数据库记录，只信任已完成的图片生成节点。
            for key, value in self.values.items():
                if key != 'global' and self.plan.nodes[key]['kind'] == 'image-generate-node':
                    self.files.update({item['id']: item for item in value['image_list'] if 'type' not in item})
        self.memo.pop('pending', None)

    def resolve(self, path):
        """按节点编号或显示名称读取字段，禁止把变量当作代码执行。"""
        if not isinstance(path, list) or not path:
            return None
        name = path[0]
        key = 'global' if name == '全局变量' else name if name in self.plan.nodes else self.plan.names.get(name, name)
        value = self.values.get(key)
        if (
            len(path) > 1
            and key in self.plan.nodes
            and self.plan.nodes[key]['kind'] == 'form-node'
            and value
            and path[1] in value.get('form_data', {})
        ):
            value = value['form_data']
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
        result = runner.run_tool(script, params) if script else runner.run(data['code'], declared, params)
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

    def assign(self, data):
        """赋值按声明顺序执行，后续规则能取到先前更新的变量。"""
        variables = self.values['global']
        results = []
        for item in data['variable_list']:
            field = item['fields'][1]
            value = item.get('value')
            if item['source'] == 'reference':
                value = self.resolve(item['reference'])
            elif item['type'] == 'string':
                value = self.render(value)
            results.append({'name': field, 'input_value': variables.get(field), 'output_value': value})
            variables[field] = value
        return {'result_list': results}

    def mcp(self, data):
        """递归替换对象参数的引用，普通数组和常量保持原类型。"""
        from apps.function_lib.mcp import call_tool

        def expand(value):
            """只有已知变量开头的路径才按引用处理。"""
            if isinstance(value, dict):
                return {key: expand(item) for key, item in value.items()}
            if isinstance(value, list):
                if len(value) > 1 and all(isinstance(v, str) for v in value):
                    if value[0] in self.values or value[0] in self.plan.names:
                        return self.resolve(value)
                return [expand(item) for item in value]
            return self.render(value) if isinstance(value, str) else value

        args = expand(data['tool_params'])
        result = call_tool(data['mcp_servers'], data['mcp_tool'], args)
        return {'result': result, 'mcp_tool': data['mcp_tool'], 'tool_params': args}

    def form(self, key, data):
        """首次到达表单仅发出控件描述，提交后从当前节点继续。"""
        fields = data['form_field_list']
        if self.resume and self.resume['node_id'] == key:
            values = submitted_values(fields, self.data.get('node_data') or {})
            self.resume = None
            return {'form_data': values, 'result': values, 'is_submit': True}
        prompt = self.render(data['form_content_format']).strip()
        self.pending = {
            'node_id': key,
            'form_content_format': prompt,
            'form_field_list': fields,
            'form_data': {field['field']: field.get('default_value') for field in fields},
        }
        return {'result': prompt, 'answer': prompt, 'is_submit': False}

    def sub_application(self, key, data):
        """只在授权后调用已发布子应用，复用简易问答和工作流执行逻辑。"""
        from ..chat import answer_chunks
        from ..chat import optimize
        from ..chat import reasoning_chunks
        from ..chat import references
        from ..chat import simple_sources

        self.budget['applications'] -= 1
        if self.budget['applications'] < 0:
            raise ValidationError('子应用调用次数超出限制')
        app = self.plan.apps[data['application_id']]
        question = as_text(self.resolve(data['question_reference_address']))
        state = self.memo.setdefault('children', {}).setdefault(key, {})
        history = state.setdefault('history', [])
        if app.type == 'WORK_FLOW':
            plan = Plan(app.published_flow, app.user, application_id=app.pk, parents=self.plan.path)
            inputs = {
                item['field']: self.resolve(item['value'])
                for group in ('user_input_field_list', 'api_input_field_list')
                for item in data[group]
                if item['value']
            }
            files = {
                field: list(media.files_for(self, data[field]))
                for field in ('audio_list', 'image_list', 'document_list')
                if data[field]
            }
            if self.resume and state.get('flow_state', {}).get('pending'):
                files.update(node_id=self.resume['node_id'], node_data=self.data.get('node_data'))
                self.resume = None
            form = form_values(plan, inputs, True, state=state, data=files)
            child = Workflow(
                plan, self.chat_id, history, question, form, [], {}, data=files, state=state, budget=self.budget
            )
            answer = ''.join(child.generate())
            self.pending = child.pending
            self.data.setdefault('generated_files', []).extend(files.get('generated_files', []))
        else:
            model, datasets, config = simple_sources(app)
            recent = history[-config['rounds'] :] if config['rounds'] else []
            details = {'chat_step': {}}
            query = question
            if config['problem_optimization'] and model:
                query = optimize(model, recent, question, details, config.get('problem_optimization_prompt'))
            hits, direct = references(datasets, query, config['dataset_setting'], [])
            chunks, final = answer_chunks(model, recent, config, query, hits, direct, details)
            # 简易子应用与主应用使用相同的分片解析，避免将思考过程写进回答或历史。
            answer = ''.join(text for text, _ in reasoning_chunks(chunks, config['model_setting'])) + final
        if not self.pending:
            history.append({'question': question, 'answer': answer})
            del history[:-100]
        return {'question': question, 'answer': answer, 'result': answer}

    def model_response(self, key, node, stream):
        """按节点或完整会话保留历史，对话、视觉、问题优化共用流式处理。"""
        from ..chat import build_messages
        from ..chat import estimate_tokens
        from ..chat import reasoning_chunks

        data = node['data']
        model = self.plan.models[data['model_id']]
        rounds = data['dialogue_number']
        history = self.history
        if data['dialogue_type'] == 'NODE':
            history = self.memo.setdefault('history', {}).setdefault(key, [])
        recent = history[-rounds:] if rounds else []
        if node['kind'] == 'image-generate-node':
            return media.create_images(self, model, data, recent)
        prompt = self.render(data['prompt'])
        messages = build_messages(recent, prompt)
        if data.get('system'):
            messages.insert(0, {'role': 'system', 'content': self.render(data['system'])})
        count = sum(estimate_tokens(m['content']) for m in messages)
        if node['kind'] == 'image-understand-node':
            media.image_messages(self, messages, data['image_list'])
        chunks = []
        reasoning = []
        kwargs = {'mcp_servers': data['mcp_servers']} if data['mcp_enable'] else {}
        parts = providers.chat(model, messages, data.get('model_params_setting'), **kwargs)
        for piece, thought in reasoning_chunks(parts, data['model_setting']):
            if thought:
                reasoning.append(thought)
            chunks.append(piece)
            if stream:
                answer = Answer(piece)
                answer.reasoning_content = thought
                yield answer
        answer = ''.join(chunks)
        return {
            'answer': answer,
            'result': answer,
            'question': prompt,
            'reasoning_content': ''.join(reasoning),
            'message_tokens': count,
            'answer_tokens': estimate_tokens(answer),
        }

    def step(self, key, stream=False):
        """单节点返回变量和统计。末端模型可直接逐段返回输出。"""
        node = self.plan.nodes[key]
        data = node['data']
        kind = node['kind']
        start = perf_counter()
        if kind == 'start-node':
            # 续聊只回填用户表单。系统变量、整段历史和 API 参数不进入表单快照。
            visible_inputs = {
                name: self.values['global'].get(name)
                for name, (group, field) in self.plan.variables.items()
                if group == 'user_input_field_list' and field['input_type'] != 'PasswordInput'
            }
            result = {'question': self.question, 'form_data': visible_inputs}
            for field in ATTACHMENTS:
                result[field] = media.file_metadata(self.data.get(field + '_list', []))
        elif kind == 'form-node':
            result = self.form(key, data)
        elif kind == 'variable-assign-node':
            result = self.assign(data)
        elif kind == 'application-node':
            result = self.sub_application(key, data)
        elif kind == 'mcp-node':
            result = self.mcp(data)
        elif kind == 'document-extract-node':
            result = media.document_text(self, data)
        elif kind == 'speech-to-text-node':
            result = media.transcribe(self, data)
        elif kind == 'text-to-speech-node':
            result = media.synthesize(self, data)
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
            result = yield from self.model_response(key, node, stream)
        return {
            **result,
            'type': node['type'],
            'name': node['name'],
            'status': 200,
            'run_time': perf_counter() - start,
        }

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
        """多个前置节点按 AND/OR 合并，同一判断器的多条边视为同一个前置节点。"""
        if key == self.plan.start:
            return True
        parents = set()
        available = set()
        for edge in self.plan.incoming[key]:
            parent = edge['sourceNodeId']
            parents.add(parent)
            if parent not in self.values:
                continue
            branch = self.values[parent].get('branch_id')
            if not branch or edge['sourceAnchorId'] == parent + '_' + branch + '_right':
                available.add(parent)
        return parents == available if self.plan.nodes[key]['join'] == 'AND' else bool(available)

    def groups(self):
        """写入共享状态或可暂停的节点按固定顺序执行，避免并行写和重复触发。"""
        ordered = {
            'form-node',
            'variable-assign-node',
            'application-node',
            'image-generate-node',
            'text-to-speech-node',
        }
        for layer in self.plan.layers:
            keys = [key for key in layer if key not in self.values and self.active(key)]
            if any(self.plan.nodes[key]['kind'] in ordered for key in keys):
                for key in keys:
                    yield [key]
            elif keys:
                yield keys

    def record(self, key, result):
        """已完成的节点才会进入恢复快照，历史按节点的窗口长度裁剪。"""
        self.values[key] = result
        data = self.plan.nodes[key]['data']
        if data.get('dialogue_type') == 'NODE' and data['dialogue_number']:
            rows = self.memo['history'][key]
            rows.append({'question': result['question'], 'answer': result['answer']})
            del rows[: -data['dialogue_number']]
        if data.get('show_knowledge'):
            rows = result.get('paragraph_list', [])
            if 'result_list' in result:
                # 重排输入也可以是工具输出。只把本轮检索实际返回的分段计为引用。
                trusted = {
                    row['paragraph_id']: row
                    for step, values in self.values.items()
                    if step != 'global' and self.plan.nodes[step]['kind'] == 'search-dataset-node'
                    for row in values['paragraph_list']
                }
                ids = [item['metadata'].get('paragraph_id') for item in result['result_list']]
                rows = [trusted[pk] for pk in ids if isinstance(pk, str) and pk in trusted]
            for row in rows:
                if row.get('paragraph_id'):
                    self.hits[row['paragraph_id']] = row

    def save_progress(self):
        """暂停仅保留上游输出和文件引用。继续时必须重新经过资源授权。"""
        refs = {}
        for item in self.files.values():
            if item.get('type') in ATTACHMENTS:
                refs.setdefault(item['type'] + '_list', []).append({'id': item['id']})
        self.memo.update(pending=self.pending, values=self.values, files=refs, hits=self.hits)

    def generate(self):
        """同一层的独立分支可并行执行，按画布顺序合并答案和记录。"""
        for keys in self.groups():
            streamed = False
            try:
                if len(keys) == 1:
                    key = keys[0]
                    node = self.plan.nodes[key]
                    streamed = node['output'] and node['kind'] in (
                        'ai-chat-node',
                        'question-node',
                        'image-understand-node',
                    )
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
                self.details[key] = {**result, 'index': len(self.details)}
                if self.plan.nodes[key]['kind'] == 'form-node' and result.get('is_submit'):
                    # 密码可供后续节点使用，但不持久化在表单执行日志中。
                    fields = self.plan.nodes[key]['data']['form_field_list']
                    safe = {
                        f['field']: result['form_data'][f['field']]
                        for f in fields
                        if f['input_type'] != 'PasswordInput'
                    }
                    self.details[key].update(form_data=safe, result=safe)
                if self.pending:
                    self.save_progress()
                    self.details['search_step'] = {'paragraph_list': [], 'run_time': 0}
                    yield result.get('answer') or '请填写表单'
                    return
                self.record(key, result)
                if self.plan.nodes[key]['output'] and not streamed and result['type'] != 'form-node':
                    answer = Answer(as_text(result.get('answer', result.get('result', result.get('data', '')))))
                    answer.reasoning_content = result.get('reasoning_content', '')
                    yield answer
        for key in ('values', 'hits', 'files'):
            self.memo.pop(key, None)
        self.details['search_step'] = {'paragraph_list': list(self.hits.values()), 'run_time': 0}
