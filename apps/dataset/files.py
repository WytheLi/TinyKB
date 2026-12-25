"""以不可猜测的独立地址交付上传的文件。"""

from datetime import timedelta

from django.apps import apps
from django.http import HttpResponse
from django.utils import timezone
from django.utils.http import content_disposition_header
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import ValidationError

from apps.setting.access import visible

from .models import File

# 仅支持显式列出的资源，避免客户端指定任意模型或数据库字段。
SOURCES = {
    'KNOWLEDGE': ('dataset.Dataset', 'DATASET'),
    'DOCUMENT': ('dataset.Document', 'DATASET'),
    'APPLICATION': ('application.Application', 'APPLICATION'),
    'CHAT': ('application.Chat', 'APPLICATION'),
    'TOOL': ('function_lib.FunctionLib', 'TOOL'),
}
LIFETIMES = {
    'TEMPORARY_30_MINUTE': timedelta(minutes=30),
    'TEMPORARY_120_MINUTE': timedelta(hours=2),
    'TEMPORARY_1_DAY': timedelta(days=1),
}

MEDIA_TYPES = {
    'mp3': 'audio/mpeg',
    'wav': 'audio/wav',
    'flac': 'audio/flac',
    'ogg': 'audio/ogg',
    'm4a': 'audio/mp4',
    'webm': 'audio/webm',
    'mp4': 'video/mp4',
}


def attached_resources(source_type, user=None):
    """校验文档和会话所属的父资源，后台清理时只检查来源是否仍存在。"""
    label, kind = SOURCES[source_type]
    rows = apps.get_model(label).objects.all()
    if user is None:
        return rows
    if source_type == 'DOCUMENT':
        datasets = apps.get_model('dataset.Dataset').objects.all()
        return rows.filter(dataset__in=visible(datasets, user, kind, 'MANAGE'))
    if source_type == 'CHAT':
        applications = apps.get_model('application.Application').objects.all()
        return rows.filter(application__in=visible(applications, user, kind, 'MANAGE'))
    return visible(rows, user, kind, 'MANAGE')


def cleanup():
    """按来源批量删除失效附件，永久保留早期版本无来源标识的记录。"""
    now = timezone.now()
    for kind, duration in LIFETIMES.items():
        File.objects.filter(source_type=kind, created_at__lt=now - duration).delete()
    for kind in SOURCES:
        File.objects.filter(source_type=kind).exclude(source_id__in=attached_resources(kind).values('pk')).delete()


def save_file(upload, user=None, *, source_type='', source_id=None):
    """供上传接口与语音合成复用，保留原文件名和创建者。"""
    owner = user if getattr(user, 'is_authenticated', False) else None
    if source_type in SOURCES and (
        not owner or not attached_resources(source_type, owner).filter(pk=source_id).exists()
    ):
        raise ValidationError('附件关联的资源不存在或无权操作')
    item = File.objects.create(
        file_name=upload.name[:256],
        source_type=source_type,
        source_id=source_id,
        content=upload.read(),
        created_by=owner,
        updated_by=owner,
    )
    return f'/api/file/{item.pk}'


def download(item):
    """浏览器可播放音视频，其他附件强制下载，避免在工作区来源中执行上传的 HTML。"""
    ttl = LIFETIMES.get(item.source_type)
    if ttl and item.created_at + ttl <= timezone.now():
        raise NotFound('临时文件已过期')
    if item.source_type in SOURCES and not attached_resources(item.source_type).filter(pk=item.source_id).exists():
        raise NotFound('文件所关联的资源已删除')
    media = MEDIA_TYPES.get(item.file_name.rsplit('.', 1)[-1].lower())
    response = HttpResponse(item.get_byte(), content_type=media or 'application/octet-stream')
    response['Content-Disposition'] = content_disposition_header(not media, item.file_name)
    response['X-Content-Type-Options'] = 'nosniff'
    return response
