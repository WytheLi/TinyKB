"""问答会话使用 Redis 保存短期上下文，仅正式应用写入对话日志。"""

import json
import logging
import re
from time import perf_counter
from uuid import uuid4

from asgiref.sync import sync_to_async
from django.core.cache import cache
from django.db import transaction
from django.http import StreamingHttpResponse
from redis.exceptions import LockError
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError

from apps.embedding.services import search
from apps.setting import providers
from core.locks import redis_lock
from core.response import StandardResponse

from .attachments import file_list
from .attachments import file_settings
from .attachments import load_workflow_files
from .authentication import ApplicationAuth
from .authentication import application_for
from .authentication import participant
from .authentication import refund_question
from .authentication import reserve_question
from .flow.engine import Workflow
from .flow.engine import form_values
from .flow.graph import Plan
from .flow.graph import base_properties
from .models import Chat
from .models import ChatFile
from .models import ChatRecord
from .models import default_dataset_setting
from .models import default_model_setting
from .serializers import public_execution
from .services import available_datasets
from .services import published_application
from .services import selected_ids
from .services import selected_model
from .services import update_sources

logger = logging.getLogger(__name__)
CHAT_TTL = 30 * 60
NO_ANSWER = '抱歉，根据已知信息无法回答这个问题，请重新描述您的问题或提供更多信息～'


def chat_key(chat_id):
    """会话和用户认证使用不同的缓存命名空间。"""
    return f'chat:{chat_id}'


def open_chat(request, *, application=None, data=None):
    """只缓存标识和对话内容，不序列化模型客户端、数据库实例或外部服务凭据。"""
    if application:
        if application.type == 'WORK_FLOW' and not application.versions.exists():
            raise ValidationError('请先发布工作流')
        model_id = application.model_id
        datasets = application.datasets.values_list('pk', flat=True)
        rounds = application.dialogue_number
    else:
        model_id = data.get('model_id')
        # 团队管理员可调试应用已经绑定的模型，不能借应用编号调用其他私有模型。
        managed = application_for(request, data['id'], 'MANAGE') if data.get('id') else None
        owner = managed.user if managed and managed.model_id == model_id else request.user
        selected_model(model_id, owner)
        datasets = selected_ids(data, available_datasets(request.user, request.user))
        rounds = data.get('dialogue_number', 3 if data['multiple_rounds_dialogue'] else 0)
    chat_id = str(uuid4())
    state = {
        'participant': participant(request),
        'application_id': str(application.pk) if application else None,
        'model_id': str(model_id) if model_id else None,
        'datasets': [str(pk) for pk in datasets],
        'rounds': rounds,
        'history': [],
        'seen': {},
        'index': 0,
    }
    if not application:
        options = (base_properties(data['work_flow']).get('node_data') or {}) if data.get('work_flow') else data
        state.update(
            {
                'managed_id': str(managed.pk) if managed else None,
                'dataset_setting': data.get('dataset_setting', default_dataset_setting()),
                'model_setting': data.get('model_setting', default_model_setting()),
                'problem_optimization': data['problem_optimization'],
                'model_params_setting': data.get('model_params_setting', {}),
                'problem_optimization_prompt': data.get('problem_optimization_prompt', ''),
                'work_flow': data.get('work_flow'),
                'file_upload_enable': options.get('file_upload_enable', False),
                'file_upload_setting': options.get('file_upload_setting', {}),
            }
        )
    cache.set(chat_key(chat_id), state, timeout=CHAT_TTL)
    return chat_id


def load_chat(request, chat_id):
    """先检查会话有效期和参与者，再处理检索或调用模型。"""
    state = cache.get(chat_key(chat_id))
    if state is None:
        # 仅恢复本人持久会话。未使用的临时会话随缓存过期。
        chat = Chat.objects.filter(pk=chat_id, participant=participant(request), is_deleted=False).first()
        if not chat:
            raise NotFound('会话过期')
        app = application_for(request, chat.application_id)
        rounds = 100 if app.type == 'WORK_FLOW' else app.dialogue_number
        recent = list(
            chat.records.order_by('-index').values('index', 'problem_text', 'answer_text', 'paragraph_id')[
                : max(1, rounds)
            ]
        )
        state = {
            'participant': chat.participant,
            'application_id': str(app.pk),
            'rounds': rounds,
            'seen': {},
            'index': recent[0]['index'] + 1 if recent else 0,
            'history': [],
        }
        for row in reversed(recent):
            state['history'].append({'question': row['problem_text'], 'answer': row['answer_text']})
            if row['paragraph_id']:
                state['seen'].setdefault(row['problem_text'], []).append(str(row['paragraph_id']))
        cache.set(chat_key(chat_id), state, timeout=CHAT_TTL)
    if state['participant'] != participant(request):
        raise PermissionDenied('当前会话不属于此访问者')
    return state


def simple_sources(application):
    """子应用和直接调用采用相同的模型权限、关联知识库与生成配置。"""
    owner = application.user
    model = selected_model(application.model_id, owner)
    datasets = available_datasets(owner, owner).filter(applications=application)
    config = {
        'rounds': application.dialogue_number,
        'dataset_setting': application.dataset_setting,
        'model_setting': application.model_setting,
        'problem_optimization': application.problem_optimization,
        'problem_optimization_prompt': application.problem_optimization_prompt,
        'model_params_setting': application.model_params_setting,
    }
    config.update(
        file_upload_enable=application.file_upload_enable, file_upload_setting=application.file_upload_setting
    )
    return model, list(datasets.values_list('pk', flat=True)), config


def sources(request, state):
    """每轮重新校验授权，不继续使用已经解绑的模型或知识库。"""
    owner = request.user
    if state['application_id']:
        application = application_for(request, state['application_id'])
        owner = application.user
        if application.type == 'WORK_FLOW':
            application = published_application(application)
            return (
                None,
                [],
                {
                    'flow': Plan(application.work_flow, owner, application_id=application.pk),
                    'rounds': 100,
                    'file_upload_enable': application.file_upload_enable,
                    'file_upload_setting': application.file_upload_setting,
                },
            )
        return simple_sources(application)
    else:
        model_owner = owner
        if state.get('work_flow'):
            managed = application_for(request, state['managed_id'], 'MANAGE') if state.get('managed_id') else None
            return (
                None,
                [],
                {
                    'flow': Plan(
                        state['work_flow'],
                        managed.user if managed else owner,
                        owner,
                        application_id=managed.pk if managed else None,
                    ),
                    'rounds': 100,
                },
            )
        if state.get('managed_id'):
            managed = application_for(request, state['managed_id'], 'MANAGE')
            if str(managed.model_id) == state['model_id']:
                model_owner = managed.user
        model = selected_model(state['model_id'], model_owner)
        datasets = available_datasets(owner, owner).filter(pk__in=state['datasets'])
        config = {
            'rounds': state['rounds'],
            'dataset_setting': state.get('dataset_setting', default_dataset_setting()),
            'model_setting': state.get('model_setting', default_model_setting()),
            'problem_optimization': state.get('problem_optimization', False),
            'problem_optimization_prompt': state.get('problem_optimization_prompt', ''),
            'model_params_setting': state.get('model_params_setting', {}),
        }
    return model, list(datasets.values_list('pk', flat=True)), config


def build_messages(history, question):
    """多轮上下文只包含完成的问答，不把先前检索的整段原文反复发送。"""
    messages = []
    for turn in history:
        messages.extend(
            [
                {'role': 'user', 'content': turn['question']},
                {'role': 'assistant', 'content': turn['answer']},
            ]
        )
    return [*messages, {'role': 'user', 'content': question}]


def optimize(model, history, question, details, template=''):
    """让模型结合最近问答补全用户问题，无法解析时使用原始问题。"""
    start = perf_counter()
    prompt = f'请根据对话上下文补全问题（{question}），只输出一个完整问题，放在 <data></data> 标签中。'
    if template:
        prompt = template.replace('{question}', question)
    messages = build_messages(history[-3:], prompt)
    answer = ''.join(providers.chat(model, messages))
    match = re.search(r'<data>(.*?)</data>', answer, re.S)
    rewritten = (match.group(1).strip() if match else answer.strip() if template else '') or question
    details['problem_padding'] = {
        'padding_problem_text': rewritten,
        'message_tokens': sum(estimate_tokens(m['content']) for m in messages),
        'answer_tokens': estimate_tokens(answer),
        'run_time': perf_counter() - start,
    }
    return rewritten


def references(dataset_ids, query, setting, excluded):
    """按应用参数检索。达到文档直接回答阈值时只返回排序最靠前的直接命中。"""
    if not dataset_ids:
        return [], False
    hits = search(
        dataset_ids, query, setting['top_n'], setting['similarity'], excluded, search_mode=setting['search_mode']
    )
    # 保留当时的来源快照，排除日期对象等无关信息，防止分段更新后历史引用错位。
    fields = (
        'id',
        'paragraph_id',
        'dataset_id',
        'document_id',
        'dataset_name',
        'document_name',
        'title',
        'content',
        'source_id',
        'source_type',
        'similarity',
        'comprehensive_score',
        'hit_handling_method',
        'directly_return_similarity',
    )
    result = []
    for hit in hits:
        row = {field: hit[field] for field in fields if field in hit}
        row.setdefault('id', row['paragraph_id'])
        if hit.get('hit_handling_method') == 'directly_return' and hit.get('similarity', 0) >= hit.get(
            'directly_return_similarity', 0.9
        ):
            return [row], True
        result.append(row)
    return result, False


def render_question(question, config, hits):
    """按总字符预算截取引用，仅替换模板变量一次，保留正文和 JSON 中的花括号。"""
    setting = config['dataset_setting']
    template = (
        config['model_setting']['prompt']
        if hits
        else (config['model_setting'].get('no_references_prompt') or setting['no_references_setting']['value'])
    )
    remaining = setting['max_paragraph_char_number']
    pieces = []
    for hit in hits:
        if remaining <= 0:
            break
        title = hit.get('title')
        text = ((title + '：' if title else '') + hit['content'])[:remaining]
        pieces.append(f'<data>{text}</data>')
        remaining -= len(text)
    variables = {'{data}': '\n'.join(pieces), '{question}': question}
    return re.sub(r'\{(?:data|question)\}', lambda match: variables[match.group()], template)


def estimate_tokens(text):
    """提供商不统一返回用量，以汉字、单词和标点估算日志中的 token 数。"""
    return len(re.findall(r'[\u3400-\u9fff]|[a-zA-Z0-9_]+|[^\s]', text))


def save_turn(chat_id, state, record_id, question, answer, details, *, thought='', files=(), pending=None):
    """一轮完整回答原子落库，再更新短期历史。预览会话只更新缓存。"""
    hits = details['search_step']['paragraph_list']
    hit = hits[0] if hits else {}
    if state['application_id']:
        with transaction.atomic():
            chat, _ = Chat.objects.get_or_create(
                pk=chat_id,
                application_id=state['application_id'],
                defaults={
                    'abstract': question[:1024],
                    'participant': state['participant'],
                    'client_id': state['participant'][6:] if state['participant'].startswith('guest:') else None,
                },
            )
            if state['index']:
                chat.save(update_fields=['updated_at'])
            record = ChatRecord.objects.create(
                reasoning_content=thought,
                pending_form=pending,
                attachments=files,
                pk=record_id,
                chat=chat,
                index=state['index'],
                problem_text=question,
                answer_text=answer,
                dataset_id=hit.get('dataset_id'),
                paragraph_id=hit.get('paragraph_id'),
                source_id=hit.get('source_id'),
                source_type=hit.get('source_type'),
                message_tokens=sum(step.get('message_tokens', 0) for step in details.values()),
                answer_tokens=sum(step.get('answer_tokens', 0) for step in details.values()),
                run_time=sum(step.get('run_time', 0) for step in details.values()),
                details=details,
            )
            if files:
                # 重新生成可复用上一次引用，原文件仍随首条记录删除。
                ChatFile.objects.filter(pk__in=[f['id'] for f in files], chat_id=chat_id, record=None).update(
                    record=record
                )
            update_sources(hits, 'hit_num', 1)
    state['index'] += 1
    if state['rounds']:
        rewritten = details.get('problem_padding', {}).get('padding_problem_text', question)
        state['history'].append({'question': rewritten, 'answer': answer})
        state['history'] = state['history'][-state['rounds'] :]
    if hits:
        ids = [str(item['paragraph_id']) for item in hits]
        state['seen'][question] = list(dict.fromkeys([*state['seen'].get(question, []), *ids]))
    cache.set(chat_key(chat_id), state, timeout=CHAT_TTL)


def answer_chunks(model, history, config, question, hits, direct, details):
    """直接返回和指定答案不再发起模型请求；未配置模型时保留原文问答能力。"""
    fallback = config['dataset_setting']['no_references_setting']
    if direct:
        return (), hits[0]['content']
    if not hits and fallback['status'] == 'designated_answer':
        return (), fallback['value']
    if model is None:
        return (), hits[0]['content'] if hits else NO_ANSWER
    prompt = render_question(question, config, hits)
    documents = config.get('files', {}).get('document_list', [])
    if documents:
        text = '\n'.join('【{}】\n{}'.format(item['name'], item['text']) for item in documents)
        prompt = f'<documents>\n{text[:102400]}\n</documents>\n{prompt}'
    messages = build_messages(history, prompt)
    details['chat_step']['message_tokens'] = sum(estimate_tokens(m['content']) for m in messages)
    if config['model_setting'].get('system'):
        messages.insert(0, {'role': 'system', 'content': config['model_setting']['system']})
        details['chat_step']['message_tokens'] += estimate_tokens(messages[0]['content'])
    if images := config.get('files', {}).get('image_list', []):
        messages[-1]['content'] = [
            {'type': 'text', 'text': prompt},
            *[{'type': 'image_url', 'image_url': {'url': image['data_url']}} for image in images],
        ]
    params = config.get('model_params_setting')
    return (providers.chat(model, messages, params) if params else providers.chat(model, messages)), ''


def reasoning_chunks(parts, settings):
    """流式分离模型给出的独立思考字段与自定义分隔标记，支持标记跨分片。"""
    markers = (
        settings.get('reasoning_content_start') or '<think>',
        settings.get('reasoning_content_end') or '</think>',
    )
    enabled = settings.get('reasoning_content_enable', False)
    pending, thinking = '', False
    for piece in parts:
        if enabled and (thought := getattr(piece, 'reasoning_content', '')):
            yield '', thought
        pending += piece
        while pending:
            marker = markers[thinking]
            position = pending.find(marker)
            if position >= 0:
                text = pending[:position]
                pending = pending[position + len(marker) :]
            else:
                # 仅保留可能属于下一个分隔符的末尾字符，正文不整体缓存。
                keep = min(len(pending), len(marker) - 1)
                while keep and not marker.startswith(pending[-keep:]):
                    keep -= 1
                text, pending = pending[: len(pending) - keep], pending[len(pending) - keep :]
            if text and (not thinking or enabled):
                yield ('', text) if thinking else (text, '')
            if position < 0:
                break
            thinking = not thinking
    if pending and (not thinking or enabled):
        yield ('', pending) if thinking else (pending, '')


def events(request, chat_id, data, model, dataset_ids, config, reservation):
    """流式和阻塞回答使用同一流程，完成事件一定在保存成功并释放锁之后发送。"""
    record_id = str(uuid4())
    question = data['message']
    hits = []
    saved = False

    def event(content, end=False, error=None):
        """同一轮所有增量共用一个记录标识。"""
        payload = {'chat_id': str(chat_id), 'id': record_id, 'operate': not error, 'content': content, 'is_end': end}
        if error:
            payload['error'] = error
        return payload

    details = {}
    try:
        with redis_lock(chat_key(chat_id), timeout=300, blocking_timeout=0):
            state = load_chat(request, chat_id)
            # 流式响应可能晚于请求校验开始，取得会话锁后需再次确认仍在同一轮。
            check_form_turn(state, data)
            rounds = config['rounds']
            state['rounds'] = rounds
            history = state['history'] = state['history'][-rounds:] if rounds else []
            # 旧客户端省略 re_chat 时沿用重复问题排除逻辑，新版仅显式重新生成时排除。
            excluded = state['seen'].get(question, []) if data.get('re_chat', True) else []
            if 'flow' in config:
                flow = Workflow(
                    config['flow'],
                    chat_id,
                    history,
                    question,
                    config['form'],
                    excluded,
                    details,
                    data=data,
                    state=state,
                )
                parts, final, direct = flow.generate(), '', False
            else:
                query = (
                    optimize(model, history, question, details, config.get('problem_optimization_prompt'))
                    if config['problem_optimization'] and model
                    else question
                )
                start = perf_counter()
                hits, direct = references(dataset_ids, query, config['dataset_setting'], excluded)
                details['search_step'] = {'paragraph_list': hits, 'run_time': perf_counter() - start}
                start = perf_counter()
                details['chat_step'] = {}
                parts, final = answer_chunks(model, history, config, query, hits, direct, details)
            chunks, thoughts = [], []
            # 流程中的模型节点已按各自配置拆分思考内容，固定回复中的文本标记应原样保留。
            if 'flow' in config:
                output = ((str(part), getattr(part, 'reasoning_content', '')) for part in parts)
            else:
                output = reasoning_chunks(parts, config['model_setting'])
            for piece, thought in output:
                chunks.append(piece)
                frame = event(piece)
                if thought:
                    thoughts.append(thought)
                    frame['reasoning_content'] = thought
                yield frame
            answer = ''.join(chunks) + final
            if 'flow' in config:
                hits = details['search_step']['paragraph_list']
            else:
                details['chat_step'].update(
                    run_time=perf_counter() - start, answer_tokens=estimate_tokens(answer) if chunks else 0
                )
            pending = flow.pending if 'flow' in config else None
            if pending:
                # 同一节点可能在多轮对话中重复出现，每次暂停都分配独立的运行标识。
                pending['runtime_node_id'] = record_id
            files = [{k: v for k, v in item.items() if k not in ('text', 'data_url')} for item in file_list(data)]
            files.extend({**item, 'generated': True} for item in data.get('generated_files', []))
            save_turn(
                chat_id,
                state,
                record_id,
                question,
                answer,
                details,
                thought=''.join(thoughts),
                files=files,
                pending=pending,
            )
            saved = True
        # 兼容旧客户端在结束帧读取无模型原文；新策略的直接回答和指定答案也按增量发送。
        if final and (direct or config['dataset_setting']['no_references_setting']['status'] == 'designated_answer'):
            yield event(final)
            final = ''
        end = event(final, end=True)
        end['has_sources'] = bool(hits)
        if pending:
            end['form'] = pending
        if files:
            end['attachments'] = files
        if not isinstance(request.auth, ApplicationAuth):
            end['execution_details'] = details
        elif request.auth.public and request.auth.link.show_exec:
            end['execution_details'] = public_execution(details)
        if not state['application_id']:
            # 调试不会写入日志，只在已授权的临时会话响应中展示引文。
            end['paragraph_list'] = hits
            end['padding_problem_text'] = details.get('problem_padding', {}).get('padding_problem_text')
        yield end
    except LockError:
        yield event('', end=True, error='当前会话正在生成回答，请稍后重试')
    except Exception as exc:
        logger.error('对话处理失败 chat_id=%s type=%s', chat_id, type(exc).__name__)
        failed = event('', end=True, error='回答生成失败，请稍后重试')
        if 'flow' in config and not isinstance(request.auth, ApplicationAuth):
            failed['execution_details'] = details
        yield failed
    finally:
        if not saved:
            refund_question(reservation)


def encode_events(iterator):
    """以双换行分隔事件，客户端取消请求时及时清理模型迭代器和会话锁。"""
    try:
        for payload in iterator:
            yield 'data: ' + json.dumps(payload, ensure_ascii=False) + '\n\n'
    finally:
        iterator.close()


async def async_events(iterator):
    """ASGI 下逐条调度同步模型和 ORM，避免 Django 将整个响应先收集到内存。"""
    try:
        while (chunk := await sync_to_async(next)(iterator, None)) is not None:
            yield chunk
    finally:
        await sync_to_async(iterator.close)()


def check_form_turn(state, data):
    """旧版按节点提交，新版额外校验暂停时签发的轮次，过期表单不能写入下一轮。"""
    runtime = data.get('runtime_node_id')
    if not runtime and not data.get('node_id') and data.get('node_data') is None:
        return
    pending = state.get('flow_state', {}).get('pending') or {}
    for token in (runtime, data.get('chat_record_id')):
        if token and str(token) != pending.get('runtime_node_id'):
            raise ValidationError('表单已失效，请重新提问')
    if runtime and not data.get('node_id'):
        data['node_id'] = pending.get('node_id')


def prepare_answer(request, chat_id, data):
    """在响应开始前校验会话、资源和表单参数。"""
    state = load_chat(request, chat_id)
    check_form_turn(state, data)
    model, datasets, config = sources(request, state)
    if file_list(data):
        policy = config if state['application_id'] else state
        data = load_workflow_files(chat_id, data, file_settings(policy, None))
        if 'flow' not in config:
            config['files'] = data
    if 'flow' in config:
        allow_api = not isinstance(request.auth, ApplicationAuth) or not request.auth.public
        config['form'] = form_values(config['flow'], data.get('form_data', {}), allow_api, state=state, data=data)
    reservation = reserve_question(request.auth)
    return events(request, chat_id, data, model, datasets, config, reservation)


def stream_answer(request, chat_id, data):
    """阻塞调用返回标准 JSON，异步部署继续逐字输出。"""
    result = prepare_answer(request, chat_id, data)
    if not data['stream']:
        records = list(result)
        if records[-1].get('error'):
            raise ValidationError(records[-1]['error'])
        payload = {**records[-1], 'content': ''.join(row['content'] for row in records)}
        if thought := ''.join(row.get('reasoning_content', '') for row in records):
            payload['reasoning_content'] = thought
        return StandardResponse(data=payload)
    iterator = encode_events(result)
    stream = async_events(iterator) if hasattr(request, 'scope') else iterator
    response = StreamingHttpResponse(stream, content_type='text/event-stream; charset=utf-8')
    response['Cache-Control'] = 'no-store'
    response['X-Accel-Buffering'] = 'no'
    return response
