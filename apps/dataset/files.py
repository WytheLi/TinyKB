"""以不可猜测的独立地址交付上传的文件。"""

from django.http import HttpResponse
from django.utils.http import content_disposition_header

from .models import File

MEDIA_TYPES = {
    'mp3': 'audio/mpeg',
    'wav': 'audio/wav',
    'flac': 'audio/flac',
    'ogg': 'audio/ogg',
    'm4a': 'audio/mp4',
    'webm': 'audio/webm',
    'mp4': 'video/mp4',
}


def save_file(upload, user=None):
    """供上传接口与语音合成复用，保留原文件名和创建者。"""
    owner = user if getattr(user, 'is_authenticated', False) else None
    item = File.objects.create(
        file_name=upload.name[:256],
        content=upload.read(),
        created_by=owner,
        updated_by=owner,
    )
    return f'/api/file/{item.pk}'


def download(item):
    """浏览器可播放音视频，其他附件强制下载，避免在工作区来源中执行上传的 HTML。"""
    media = MEDIA_TYPES.get(item.file_name.rsplit('.', 1)[-1].lower())
    response = HttpResponse(item.get_byte(), content_type=media or 'application/octet-stream')
    response['Content-Disposition'] = content_disposition_header(not media, item.file_name)
    response['X-Content-Type-Options'] = 'nosniff'
    return response
