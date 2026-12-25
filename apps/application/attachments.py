"""聊天附件随会话隔离，工作流只读取服务端保存的原始内容。"""

from base64 import b64encode
from pathlib import Path

from django.core.cache import cache
from django.db.models import Count
from django.db.models import Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.http import content_disposition_header
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from PIL import Image
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser

from apps.dataset.formats import read_file
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import StandardResponseSerializer

from .authentication import ApplicationAuth
from .authentication import application_for
from .authentication import participant
from .models import ChatFile
from .serializers import UploadSettings
from .services import published_application
from .views import InvocationView

FORMATS = {
    'document': 'txt md docx pdf html htm csv json xml log'.split(),
    'image': 'png jpg jpeg gif webp bmp'.split(),
    'audio': 'mp3 wav m4a ogg flac aac'.split(),
    'video': 'mp4 webm mov'.split(),
    'other': (),
}
MAX_BYTES = 50 * 1024 * 1024


def metadata(file):
    """返回附件的安全描述，下载地址仍需携带当前凭证。"""
    return {
        'id': str(file.pk),
        'name': file.name,
        'size': file.size,
        'type': file.kind,
        'content_type': file.content_type,
        'url': f'/api/application/chat_file/{file.pk}',
    }


def file_application(request, state):
    """正式会话遵守发布配置，调试附件随管理员授权失效。"""
    if state.get('application_id'):
        return published_application(application_for(request, state['application_id']))
    if state.get('managed_id'):
        application_for(request, state['managed_id'], 'MANAGE')
    return None


def file_settings(state, app):
    """调试使用本次提交的草稿设置，正式会话每轮复查最新上传开关。"""
    if app:
        enabled, config = app.file_upload_enable, app.file_upload_setting
    else:
        enabled, config = state.get('file_upload_enable'), state.get('file_upload_setting')
    if not enabled:
        raise PermissionDenied('本应用未开放附件上传')
    return validated(UploadSettings, config or {})


def check_file(name, size, settings):
    """扩展名、单个文件大小与每次发送数量均在服务端执行限制。"""
    if size > settings['fileLimit'] * 1024 * 1024:
        raise ValidationError('文件过大，请检查应用上传限制')
    ext = Path(name).suffix.lower().lstrip('.')
    for kind, extensions in FORMATS.items():
        if settings[kind] and ext in extensions:
            return kind
    if settings['other'] and ext in [item.lower().lstrip('.') for item in settings['otherExtensions']]:
        return 'other'
    raise ValidationError('未允许此文件格式')


class Upload(serializers.Serializer):
    """上传必须先获得真实会话标识。"""

    chat_id = serializers.UUIDField()
    file = serializers.FileField(max_length=255)


class ChatUpload(InvocationView):
    """对话文件不进入公开静态资源。"""

    parser_classes = [MultiPartParser]

    @extend_schema(tags=['应用会话'], summary='上传对话附件', request=Upload, responses=StandardResponseSerializer)
    def post(self, request):
        """只保存通过当前应用策略的附件，限制同一访问者的待发送体积。"""
        from .chat import load_chat

        data = validated(Upload, request.data)
        upload, chat_id = data['file'], data['chat_id']
        state = load_chat(request, chat_id)
        app = file_application(request, state)
        rules = file_settings(state, app)
        kind = check_file(upload.name, upload.size, rules)
        pending = ChatFile.objects.filter(participant=participant(request), record=None).aggregate(
            count=Count('pk'), size=Sum('size', default=0)
        )
        if pending['count'] >= 30 or pending['size'] + upload.size > 2 * MAX_BYTES:
            raise ValidationError('待发送附件过多或总大小超过 100 MB')
        mime = 'application/octet-stream'
        text = ''
        if kind == 'document':
            text = read_file(upload, {}, request.user)
            if not text.strip() or '\x00' in text or len(text) > 500000:
                raise ValidationError('文档为空、无法解析或正文超过五十万字')
        elif kind == 'image':
            try:
                with Image.open(upload) as image:
                    if image.format not in {'PNG', 'JPEG', 'GIF', 'WEBP', 'BMP'}:
                        raise ValidationError('图片格式不支持')
                    mime = Image.MIME[image.format]
                    image.verify()
            except (KeyError, SyntaxError, ValueError, OSError, Image.DecompressionBombError) as exc:
                raise ValidationError('图片格式无效') from exc
        elif kind in ('audio', 'video'):
            import mimetypes

            mime = mimetypes.guess_type(upload.name)[0] or mime
        upload.seek(0)
        file = ChatFile.objects.create(
            chat_id=chat_id,
            participant=participant(request),
            name=upload.name,
            size=upload.size,
            content=upload.read(),
            content_type=mime,
            kind=kind,
            text=text,
        )
        return StandardResponse(data=metadata(file))


class ChatDownload(InvocationView):
    """参与者下载自己的附件，应用管理员可从日志下载已入库附件。"""

    @extend_schema(tags=['应用会话'], summary='下载对话附件', responses={200: OpenApiTypes.BINARY})
    def get(self, request, file_id):
        """不采信请求中的应用或用户编号，强制下载避免浏览器执行附件。"""
        from .chat import load_chat

        # 权限核对只加载关联标识和文件描述，授权通过后才读取二进制内容。
        files = ChatFile.objects.select_related('record__chat').only(
            'chat_id',
            'participant',
            'name',
            'content_type',
            'record__chat__application_id',
            'record__chat__is_deleted',
        )
        file = get_object_or_404(files, pk=file_id)
        if file.record_id:
            chat = file.record.chat
            if isinstance(request.auth, ApplicationAuth):
                if file.participant != participant(request) or chat.is_deleted:
                    raise PermissionDenied()
                application_for(request, chat.application_id)
            else:
                permission = 'USE' if file.participant == participant(request) else 'MANAGE'
                application_for(request, chat.application_id, permission)
        else:
            state = load_chat(request, file.chat_id)
            file_application(request, state)
        response = HttpResponse(bytes(file.content), content_type=file.content_type)
        response['Content-Disposition'] = content_disposition_header(True, file.name)
        response['Cache-Control'] = 'private, no-store'
        response['X-Content-Type-Options'] = 'nosniff'
        return response


def save_generated_file(chat_id, content, name, content_type):
    """节点生成的媒体沿用会话附件权限，日志中只保留描述和编号。"""
    from .chat import chat_key

    state = cache.get(chat_key(chat_id))
    if not state or len(content) > MAX_BYTES:
        raise ValidationError('会话过期或生成文件过大')
    kind = content_type.split('/')[0]
    if kind not in ('audio', 'image', 'video'):
        raise ValidationError('生成文件格式无效')
    return metadata(
        ChatFile.objects.create(
            chat_id=chat_id,
            participant=state['participant'],
            name=Path(name).name[:255],
            size=len(content),
            content=content,
            content_type=content_type,
            kind=kind,
            text='',
        )
    )


def file_list(data):
    """按提交类别展开文件描述。"""
    return [file for kind in FORMATS for file in data.get(kind + '_list', [])]


def load_workflow_files(chat_id, data, rules=None):
    """一次批查并替换全部附件，拒绝私自指定其他会话编号、描述或下载地址。"""
    refs = file_list(data)
    if not refs:
        return data
    ids = {str(ref['id']) for ref in refs}
    if len(ids) != len(refs) or len(ids) > (rules['maxFiles'] if rules else 10):
        raise ValidationError('附件重复或超过数量限制')
    rows = ChatFile.objects.filter(chat_id=chat_id, pk__in=ids)
    # 先在数据库检查总体积，避免攻击者提交多个大文件使进程一次载入过多字节。
    aggregate = rows.aggregate(count=Count('pk'), size=Sum('size', default=0))
    if aggregate['count'] != len(ids) or aggregate['size'] > 2 * MAX_BYTES:
        raise ValidationError('附件不存在或总大小超过限制')
    if not any(data.get(kind + '_list') for kind in ('image', 'audio', 'video')):
        rows = rows.defer('content')
    files = {str(row.pk): row for row in rows}
    if len(files) != len(ids):
        raise ValidationError('附件已失效')
    result = dict(data)
    for kind in FORMATS:
        key = kind + '_list'
        result[key] = []
        for ref in data.get(key, []):
            file = files[str(ref['id'])]
            if file.kind != kind or (rules and check_file(file.name, file.size, rules) != kind):
                raise ValidationError('附件类型不匹配')
            item = metadata(file)
            if kind == 'document':
                item['text'] = file.text
            elif kind in ('image', 'audio', 'video'):
                encoded = b64encode(file.content).decode('ascii')
                item['data_url'] = f'data:{file.content_type};base64,{encoded}'
            result[key].append(item)
    return result
