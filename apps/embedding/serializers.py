"""校验知识库与应用共用的检索参数。"""

from rest_framework import serializers

from core.serializers import SimilarityField

from .models import SearchMode


class SearchInput(serializers.Serializer):
    """全文和向量分数各自上限为 1，混合模式以二者之和排序。"""

    query_text = serializers.CharField(max_length=4096)
    top_number = serializers.IntegerField(min_value=1, max_value=100)
    search_mode = serializers.ChoiceField(choices=SearchMode.choices, default=SearchMode.EMBEDDING)
    similarity = SimilarityField(max_value=2)

    def validate(self, attrs):
        """只有混合检索可提交超过 1 的阈值。"""
        if attrs['search_mode'] != SearchMode.BLEND and attrs['similarity'] > 1:
            raise serializers.ValidationError({'similarity': '当前检索模式的相似度不能大于 1'})
        return attrs
