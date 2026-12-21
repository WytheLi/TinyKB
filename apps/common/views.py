from django.conf import settings
from django.http import FileResponse
from django.http import Http404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from core.authentication import AnonymousAuthentication
from core.response import StandardResponse


class PublicView(APIView):
    """公开接口允许匿名访问，跳过令牌校验。"""

    authentication_classes = [AnonymousAuthentication]
    permission_classes = [AllowAny]


class ApiNotFound(APIView):
    """通过 DRF 处理未知 API，写请求也使用相同的 404 JSON 响应。"""

    schema = None
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        """未知路径不参与认证，也不回退到前端路由。"""
        return StandardResponse(404, '找不到接口', status=404)

    post = put = patch = delete = options = get


@never_cache
@require_safe
def webui(request):
    """允许直接刷新 Vue 路由，开发时读取构建结果，生产优先使用收集后的静态文件。"""
    index = settings.STATIC_ROOT / 'webui' / 'index.html'
    if settings.DEBUG or not index.is_file():
        index = settings.WEBUI_DIST / 'index.html'
    if not index.is_file():
        raise Http404('请先在 webui 目录执行 npm run build')
    response = FileResponse(index.open('rb'), content_type='text/html; charset=utf-8')
    if request.resolver_match.url_name == 'embedded_chat':
        # 分享链接可按应用限制允许嵌入的站点，其他页面保持默认拒绝嵌入。
        from apps.application.authentication import apply_embedding_policy

        return apply_embedding_policy(request, response)
    return response
