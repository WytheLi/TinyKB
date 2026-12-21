from django.core.paginator import Paginator

from core.serializers import PaginationSerializer
from core.serializers import validated


def page(queryset, current_page, page_size, serialize):
    """使用 Django 分页器，按实际返回的页码和记录组装响应。"""
    params = validated(PaginationSerializer, {'current_page': current_page, 'page_size': page_size})
    paginator = Paginator(queryset, params['page_size'])
    result = paginator.get_page(params['current_page'])
    return {
        'total': paginator.count,
        'records': [serialize(item) for item in result.object_list],
        'current': result.number,
        'size': paginator.per_page,
    }
