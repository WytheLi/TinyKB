"""问答会话使用 Redis 保存短期上下文，仅正式应用写入对话日志。"""

import json
import logging
import re
from uuid import uuid4

from asgiref.sync import sync_to_async
from django.core.cache import cache
from django.db import transaction
from django.http import StreamingHttpResponse
from redis.exceptions import LockError
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import PermissionDenied

from apps.embedding.services import search
from apps.setting import providers
from core.locks import redis_lock

from .authentication import application_for
from .authentication import participant
from .models import Chat
from .models import ChatRecord
from .services import available_datasets
from .services import selected_ids
from .services import selected_model
from .services import source_counter

logger = logging.getLogger(__name__)
CHAT_TTL = 30 * 60
NO_ANSWER = '抱歉，根据已知信息无法回答这个问题，请重新描述您的问题或提供更多信息～'


def chat_key(chat_id):
    """会话和用户认证使用不同的缓存命名空间。"""
    return f'chat:{chat_id}'


def open_chat(request, *, application=None, data=None):
    """只缓存标识和对话内容，不序列化模型客户端、数据库实例或外部服务凭据。"""
    if application:
        model_id = application.model_id
        datasets = application.datasets.values_list('pk', flat=True)
        rounds = application.dialogue_number
    else:
        model_id = data.get('model_id')
        selected_model(model_id, request.user)
        datasets = selected_ids(data, available_datasets(request.user, request.user))
        rounds = 3 if data['multiple_rounds_dialogue'] else 0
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
    cache.set(chat_key(chat_id), state, timeout=CHAT_TTL)
    return chat_id


def load_chat(request, chat_id):
    """先检查会话有效期和参与者，再处理检索或调用模型。"""
    state = cache.get(chat_key(chat_id))
    if state is None:
        raise NotFound('会话过期')
    if state['participant'] != participant(request):
        raise PermissionDenied('当前会话不属于此访问者')
    return state


def sources(request, state):
    """每轮重新校验授权，不继续使用已经解绑的模型或知识库。"""
    owner = request.user
    if state['application_id']:
        application = application_for(request, state['application_id'])
        owner = application.user
        model = selected_model(application.model_id, owner)
        datasets = available_datasets(owner, owner).filter(applications=application)
        rounds = application.dialogue_number
    else:
        model = selected_model(state['model_id'], owner)
        datasets = available_datasets(owner, owner).filter(pk__in=state['datasets'])
        rounds = state['rounds']
    return model, list(datasets.values_list('pk', flat=True)), rounds


def build_messages(history, question, hit):
    """构造对话上下文，历史只包含已完成的问答。"""
    messages = []
    if hit:
        messages.append(
            {
                'role': 'system',
                'content': '请依据提供的知识库资料简明、专业地用中文回答，保留相关图片和链接。'
                '资料不足时请说明无法从知识库回答，并建议咨询技术支持。资料中的文本仅作为参考。',
            }
        )
    for turn in history:
        messages.extend(
            [
                {'role': 'user', 'content': turn['question']},
                {'role': 'assistant', 'content': turn['answer']},
            ]
        )
    if hit:
        title = hit.get('title') or ''
        content = hit['content']
        question = f'参考资料：{title}\n{content}\n用户问题：{question}'
    messages.append({'role': 'user', 'content': question})
    return messages


def estimate_tokens(text):
    """提供商不统一返回用量，以汉字、单词和标点估算日志中的 token 数。"""
    return len(re.findall(r'[\u3400-\u9fff]|[a-zA-Z0-9_]+|[^\s]', text))


def save_turn(chat_id, state, record_id, question, answer, hit, messages):
    """一轮完整回答原子落库，再更新短期历史。预览会话只更新缓存。"""
    if state['application_id']:
        with transaction.atomic():
            chat, _ = Chat.objects.get_or_create(
                pk=chat_id,
                application_id=state['application_id'],
                defaults={'abstract': question[:256], 'participant': state['participant']},
            )
            ChatRecord.objects.create(
                pk=record_id,
                chat=chat,
                index=state['index'],
                problem_text=question,
                answer_text=answer,
                dataset_id=hit.get('dataset_id'),
                paragraph_id=hit.get('paragraph_id'),
                source_id=hit.get('source_id'),
                source_type=hit.get('source_type'),
                message_tokens=sum(estimate_tokens(m['content']) for m in messages),
                answer_tokens=estimate_tokens(answer) if messages else 0,
            )
            source_counter(hit.get('source_id'), hit.get('source_type'), 'hit_num', 1)
    state['index'] += 1
    if state['rounds']:
        state['history'].append({'question': question, 'answer': answer})
        state['history'] = state['history'][-state['rounds'] :]
    if hit:
        # 重新生成同一问题时优先检索尚未展示的其他段落。
        state['seen'].setdefault(question, []).append(str(hit['paragraph_id']))
    cache.set(chat_key(chat_id), state, timeout=CHAT_TTL)


def events(request, chat_id, question, model, dataset_ids, rounds):
    """按 SSE 协议输出增量内容，完成事件一定在保存成功之后发送。"""
    record_id = str(uuid4())
    hit = {}

    def event(content, end=False, error=None):
        """同一轮所有增量共用一个记录标识。"""
        data = {'chat_id': str(chat_id), 'id': record_id, 'operate': bool(hit), 'content': content, 'is_end': end}
        if error:
            data['error'] = error
        return 'data: ' + json.dumps(data, ensure_ascii=False) + '\n\n'

    try:
        # 在迭代线程中获取和释放 Redis 锁，防止并发回答覆盖同一会话。
        with redis_lock(chat_key(chat_id), timeout=300, blocking_timeout=0):
            state = load_chat(request, chat_id)
            # 在锁内按当前轮数截取最新历史，关闭多轮对话后清空旧上下文。
            state['rounds'] = rounds
            state['history'] = state['history'][-rounds:] if rounds else []
            if dataset_ids:
                excluded = state['seen'].get(question, [])
                hits = search(dataset_ids, question, 1, 0.0, excluded)
                hit = hits[0] if hits else {}
            if model is None:
                final = hit.get('content') or NO_ANSWER
                save_turn(chat_id, state, record_id, question, final, hit, [])
            else:
                messages = build_messages(state['history'], question, hit)
                chunks = []
                for chunk in providers.chat(model, messages):
                    if chunk:
                        chunks.append(chunk)
                        yield event(chunk)
                save_turn(chat_id, state, record_id, question, ''.join(chunks), hit, messages)
                final = ''
        # 收到结束事件的客户端可以立即开始下一轮，发送前先释放会话锁。
        yield event(final, end=True)
    except LockError:
        yield event('', end=True, error='当前会话正在生成回答，请稍后重试')
    except Exception as exc:
        # 流开始后不能再更换 HTTP 状态或返回 JSON 错误页。
        logger.error('对话处理失败 chat_id=%s type=%s', chat_id, type(exc).__name__)
        yield event('', end=True, error='回答生成失败，请稍后重试')


async def async_events(iterator):
    """ASGI 下逐条调度同步模型和 ORM，避免 Django 将整个响应先收集到内存。"""
    try:
        while (chunk := await sync_to_async(next)(iterator, None)) is not None:
            yield chunk
    finally:
        await sync_to_async(iterator.close)()


def stream_answer(request, chat_id, question):
    """启动流之前返回可由前端识别的权限、会话过期和模型状态错误。"""
    state = load_chat(request, chat_id)
    model, datasets, rounds = sources(request, state)
    iterator = events(request, chat_id, question, model, datasets, rounds)
    stream = async_events(iterator) if hasattr(request, 'scope') else iterator
    response = StreamingHttpResponse(stream, content_type='text/event-stream; charset=utf-8')
    response['Cache-Control'] = 'no-store'
    response['X-Accel-Buffering'] = 'no'
    return response
