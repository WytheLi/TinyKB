"""访客历史、OpenAI 兼容调用与音频接口。"""

import json
from time import time

from django.core.cache import cache
from django.http import HttpResponse
from django.http import JsonResponse
from django.http import StreamingHttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.renderers import JSONRenderer

from apps.setting import providers
from apps.setting.access import require_access
from apps.setting.models import Model
from core.locks import redis_lock
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import ACTION_RESPONSES
from core.swagger_schema import PAGE_PARAMETERS
from core.swagger_schema import TEXT_RESPONSES

from . import schema
from .authentication import ApplicationAuth
from .authentication import application_for
from .authentication import participant
from .chat import CHAT_TTL
from .chat import async_events
from .chat import chat_key
from .chat import estimate_tokens
from .chat import load_chat
from .chat import open_chat
from .chat import prepare_answer
from .chat_views import EventStreamRenderer
from .models import Chat
from .serializers import ChatSerializer
from .services import chat_list
from .services import published_application
from .views import InvocationView
from .views import ManagementView
from .views import allowed_models
from .views import serialized_list


def client_app(request, application_id):
    """历史会话仅限当前参与者，公开访问还要遵守应用的历史显示开关。"""
    app = application_for(request, application_id)
    if isinstance(request.auth, ApplicationAuth) and request.auth.public and not request.auth.link.show_history:
        raise PermissionDenied('此应用未启用访客历史')
    return app


class ClientHistory(InvocationView):
    """当前客户端的历史会话。"""

    @extend_schema(tags=['应用会话'], summary='个人对话历史', parameters=PAGE_PARAMETERS, responses=schema.CHAT_PAGE)
    def get(self, request, application_id, current_page=None, page_size=None):
        """会话身份来自服务端签发的凭证，忽略调用者指定的用户编号。"""
        app = client_app(request, application_id)
        chats = (
            chat_list(app, {}).filter(participant=participant(request), is_deleted=False).order_by('-updated_at', 'id')
        )
        return serialized_list(chats, ChatSerializer, current_page, page_size)


class HistoryTitle(serializers.Serializer):
    """历史会话名称不可为空。"""

    abstract = serializers.CharField(max_length=1024)


class ClientDelete(InvocationView):
    """客户端删除不改动管理员需要的用量和日志。"""

    @extend_schema(tags=['应用会话'], summary='重命名个人会话', request=HistoryTitle, responses=ACTION_RESPONSES)
    def put(self, request, application_id, chat_id):
        """参与者仅可修改自己的有效会话。"""
        app = client_app(request, application_id)
        data = validated(HistoryTitle, request.data)
        row = get_object_or_404(Chat, application=app, pk=chat_id, participant=participant(request), is_deleted=False)
        row.abstract = data['abstract']
        row.save(update_fields=['abstract', 'updated_at'])
        return StandardResponse(data=True)

    @extend_schema(tags=['应用会话'], summary='删除个人历史会话', responses=ACTION_RESPONSES)
    def delete(self, request, application_id, chat_id):
        """和回答共用会话锁，防止删除后又写回缓存。"""
        app = client_app(request, application_id)
        with redis_lock(chat_key(chat_id)):
            row = get_object_or_404(
                Chat, application=app, pk=chat_id, participant=participant(request), is_deleted=False
            )
            row.is_deleted = True
            row.save(update_fields=['is_deleted', 'updated_at'])
            cache.delete(chat_key(chat_id))
        return StandardResponse(data=True)


class Message(serializers.Serializer):
    """兼容聊天接口的纯文本历史。"""

    role = serializers.ChoiceField(choices=['user', 'assistant', 'system'])
    content = serializers.CharField(max_length=102400)


class CompletionInput(serializers.Serializer):
    """指定 chat_id 时复用已核验的服务端上下文。"""

    messages = Message(many=True, allow_empty=False, max_length=201)
    model = serializers.CharField(max_length=256, required=False)
    chat_id = serializers.UUIDField(required=False, allow_null=True)
    stream = serializers.BooleanField(default=False)
    re_chat = serializers.BooleanField(default=False)
    form_data = serializers.DictField(default=dict)

    def validate_messages(self, messages):
        """仅末条用户消息作为新问题，历史问答成对传递。"""
        if messages[-1]['role'] != 'user':
            raise ValidationError('最后一条消息应为用户问题')
        return messages


def completion_stream(events, base):
    """通过兼容的 SSE 帧逐条写入增量，并在断开时关闭底层生成器。"""
    try:
        for item in events:
            if item.get('error'):
                body = {'error': {'message': item['error'], 'type': 'server_error'}}
            else:
                delta = {'content': item['content']}
                if item.get('reasoning_content'):
                    delta['reasoning_content'] = item['reasoning_content']
                body = {
                    **base,
                    'id': 'chatcmpl-' + item['id'],
                    'object': 'chat.completion.chunk',
                    'choices': [{'index': 0, 'delta': delta, 'finish_reason': 'stop' if item['is_end'] else None}],
                }
            yield 'data: ' + json.dumps(body, ensure_ascii=False) + '\n\n'
        yield 'data: [DONE]\n\n'
    finally:
        events.close()


class Completions(InvocationView):
    """使用应用 API 密钥的 OpenAI 兼容对话端点。"""

    renderer_classes = [JSONRenderer, EventStreamRenderer]

    @extend_schema(
        tags=['应用会话'],
        summary='兼容 OpenAI 的应用对话',
        request=CompletionInput,
        responses={(200, 'application/json'): OpenApiTypes.OBJECT, (200, 'text/event-stream'): OpenApiTypes.STR},
    )
    def post(self, request, application_id):
        """授权范围始终由路径中的应用和对应密钥决定，model 参数不能切换凭据。"""
        if not isinstance(request.auth, ApplicationAuth) or not request.auth.key:
            raise PermissionDenied('请使用应用 API Key')
        app = application_for(request, application_id)
        data = validated(CompletionInput, request.data)
        chat_id = data.get('chat_id') or open_chat(request, application=app)
        state = load_chat(request, chat_id)
        if state['application_id'] != str(app.pk):
            raise PermissionDenied()
        messages = data['messages']
        if not data.get('chat_id'):
            state['history'] = [
                {'question': first['content'], 'answer': second['content']}
                for first, second in zip(messages, messages[1:])
                if first['role'] == 'user' and second['role'] == 'assistant'
            ]
            cache.set(chat_key(chat_id), state, timeout=CHAT_TTL)
        data['message'] = messages[-1]['content']
        events = prepare_answer(request, chat_id, data)
        base = {'created': int(time()), 'model': data.get('model') or app.name, 'chat_id': str(chat_id)}
        if data['stream']:
            stream = completion_stream(events, base)
            if hasattr(request, 'scope'):
                stream = async_events(stream)
            response = StreamingHttpResponse(stream, content_type='text/event-stream; charset=utf-8')
            response['Cache-Control'] = 'no-store'
            response['X-Accel-Buffering'] = 'no'
            return response
        rows = list(events)
        if rows[-1].get('error'):
            raise ValidationError(rows[-1]['error'])
        answer = ''.join(item['content'] for item in rows)
        message = {'role': 'assistant', 'content': answer}
        if reasoning := ''.join(item.get('reasoning_content', '') for item in rows):
            message['reasoning_content'] = reasoning
        incoming = sum(estimate_tokens(m['content']) for m in messages)
        outgoing = estimate_tokens(answer)
        return JsonResponse(
            {
                **base,
                'object': 'chat.completion',
                'id': 'chatcmpl-' + rows[0]['id'],
                'choices': [{'index': 0, 'message': message, 'finish_reason': 'stop'}],
                'usage': {
                    'prompt_tokens': incoming,
                    'completion_tokens': outgoing,
                    'total_tokens': incoming + outgoing,
                },
            }
        )


class Recording(serializers.Serializer):
    """录音上传限制单次读取大小。"""

    file = serializers.FileField()

    def validate_file(self, value):
        """超过限制时不读取文件。"""
        if value.size > 25 * 1024 * 1024:
            raise ValidationError('录音不能超过 25 MB')
        return value


class Text(serializers.Serializer):
    """待播放的回答文本。"""

    text = serializers.CharField(max_length=10240)


class Demo(serializers.Serializer):
    """管理员可以试听尚未保存的模型参数。"""

    text = serializers.CharField(max_length=500, default='你好，欢迎使用 TinyKB。')
    tts_model_id = serializers.UUIDField()
    tts_model_params_setting = serializers.DictField(default=dict)


def voice_model(app, kind):
    """语音开关、模型状态和当前可见性必须同时满足。"""
    if kind == 'TTS':
        enabled, model_id = app.tts_model_enable and app.tts_type == 'TTS', app.tts_model_id
    else:
        enabled, model_id = app.stt_model_enable, app.stt_model_id
    if not enabled or not model_id:
        raise ValidationError('应用未启用该语音模型')
    model = get_object_or_404(Model, pk=model_id, model_type=kind)
    require_access(model, app.user, 'MODEL')
    providers.check_model(model, kind)
    return model


def audio(model, text, params):
    """直接输出音频流，禁止中间缓存保留敏感对话。"""
    response = HttpResponse(providers.text_to_speech(model, text, params), content_type='audio/mpeg')
    response['Cache-Control'] = 'no-store'
    return response


class SpeechToText(InvocationView):
    """用户录音转成待发送问题。"""

    parser_classes = [MultiPartParser]

    @extend_schema(tags=['应用语音'], summary='语音识别', request=Recording, responses=TEXT_RESPONSES)
    def post(self, request, application_id):
        """只调用应用绑定模型。"""
        model = voice_model(published_application(application_for(request, application_id)), 'STT')
        upload = validated(Recording, request.data)['file']
        return StandardResponse(data=providers.speech_to_text(model, upload.read(), upload.name))


class TextToSpeech(InvocationView):
    """用应用发布时的合成参数播放文本。"""

    @extend_schema(
        tags=['应用语音'], summary='语音合成', request=Text, responses={(200, 'audio/mpeg'): OpenApiTypes.BINARY}
    )
    def post(self, request, application_id):
        """访客不可覆盖语音凭据和模型设置。"""
        app = published_application(application_for(request, application_id))
        return audio(voice_model(app, 'TTS'), validated(Text, request.data)['text'], app.tts_model_params_setting)


class DemoVoice(ManagementView):
    """编辑器语音试听。"""

    @extend_schema(
        tags=['应用语音'], summary='试听合成参数', request=Demo, responses={(200, 'audio/mpeg'): OpenApiTypes.BINARY}
    )
    def post(self, request, application_id):
        """仅管理员可以试听工作区内可用的合成模型。"""
        app = application_for(request, application_id, 'MANAGE')
        data = validated(Demo, request.data)
        model = get_object_or_404(allowed_models(app, request.user), pk=data['tts_model_id'], model_type='TTS')
        providers.check_model(model, 'TTS')
        return audio(model, data['text'], data['tts_model_params_setting'])
