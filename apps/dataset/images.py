"""正文插图和应用图标共用的图片上传、校验与访问地址。"""

from io import BytesIO

from PIL import Image as PillowImage
from rest_framework.exceptions import ValidationError

from .models import Image

TYPES = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'GIF': 'image/gif', 'WEBP': 'image/webp', 'BMP': 'image/bmp'}
MAX_BYTES = 10 * 1024 * 1024


def image_record(raw, name, user):
    """根据文件内容确定格式，不信任扩展名及客户端提供的媒体类型。"""
    if len(raw) > MAX_BYTES:
        raise ValidationError('单张图片不得超过 10 MB')
    try:
        with PillowImage.open(BytesIO(raw), formats=list(TYPES)) as image:
            if image.width * image.height > 25_000_000:
                raise ValidationError('图片分辨率过大')
            media_type = TYPES[image.format]
            image.verify()
    except (PillowImage.DecompressionBombError, OSError, SyntaxError, ValueError):
        raise ValidationError('请上传有效的 PNG、JPEG、GIF、WebP 或 BMP 图片') from None
    return Image(image=raw, image_name=name[:256], content_type=media_type, created_by=user, updated_by=user)


def save_image(upload, user):
    """持久化一张图片，返回 Markdown 和应用图标可直接引用的地址。"""
    image = image_record(upload.read(MAX_BYTES + 1), upload.name, user)
    image.save()
    return f'/api/image/{image.pk}'
