"""应用和会话请求的字段约束，以及对外返回的数据结构。"""

from rest_framework import serializers

from core.serializers import SimilarityField

from .models import Application
from .models import ApplicationAccessToken
from .models import ApplicationApiKey
from .models import Chat
from .models import ChatRecord
from .models import VoteChoices


class SourceInput(serializers.Serializer):
    """临时会话与持久应用共用的数据源配置。"""

    model_id = serializers.UUIDField(required=False, allow_null=True)
    dataset_id_list = serializers.ListField(child=serializers.UUIDField(), required=False, allow_null=True)
    multiple_rounds_dialogue = serializers.BooleanField(default=False)


class ApplicationInput(SourceInput):
    """创建或编辑应用时的字段白名单。"""

    name = serializers.CharField(max_length=128)
    desc = serializers.CharField(max_length=128, required=False, allow_blank=True, allow_null=True)
    prologue = serializers.CharField(max_length=1024, required=False, allow_blank=True, allow_null=True)
    example = serializers.ListField(
        child=serializers.CharField(max_length=256, allow_blank=True), required=False, allow_null=True
    )


class ApplicationQuery(serializers.Serializer):
    """应用名称、描述均支持部分匹配。"""

    name = serializers.CharField(max_length=128, required=False, allow_blank=True)
    desc = serializers.CharField(max_length=128, required=False, allow_blank=True)


class HitInput(serializers.Serializer):
    """命中测试与知识库问答共用检索服务。"""

    query_text = serializers.CharField(max_length=4096)
    top_number = serializers.IntegerField(min_value=1, max_value=10, default=3)
    similarity = SimilarityField(default=0)


class KeyInput(serializers.Serializer):
    """密钥只允许切换启用状态。"""

    is_active = serializers.BooleanField()


class LinkInput(serializers.Serializer):
    """独立控制公开链接的启停和重置。"""

    is_active = serializers.BooleanField(required=False)
    access_token_reset = serializers.BooleanField(default=False)


class ExchangeInput(serializers.Serializer):
    """用户分享链接中的访问码。"""

    access_token = serializers.CharField(max_length=128)


class LogQuery(serializers.Serializer):
    """按摘要和最近天数查找日志。"""

    abstract = serializers.CharField(max_length=256, required=False, allow_blank=True)
    history_day = serializers.IntegerField(min_value=1, max_value=36500, default=7)


class MessageInput(serializers.Serializer):
    """每轮会话只接受本次提出的问题。"""

    message = serializers.CharField(max_length=1024)


class VoteInput(serializers.Serializer):
    """投票使用兼容历史客户端的字符串值。"""

    vote_status = serializers.ChoiceField(choices=VoteChoices.choices)


class ImproveInput(serializers.Serializer):
    """将人工修订内容添加到已有的知识库文档。"""

    title = serializers.CharField(required=False, allow_blank=True, default='', max_length=256)
    content = serializers.CharField(max_length=4096)


class TimestampFields(serializers.Serializer):
    """沿用应用前端的时间字段，内部统一使用公共模型。"""

    create_time = serializers.DateTimeField(source='created_at')
    update_time = serializers.DateTimeField(source='updated_at')


class ProfileSerializer(serializers.ModelSerializer):
    """公开访问只提供聊天界面需要的应用字段。"""

    multiple_rounds_dialogue = serializers.SerializerMethodField()

    def get_multiple_rounds_dialogue(self, obj) -> bool:
        """按实际保留的对话轮次显示开关。"""
        return obj.dialogue_number > 0

    class Meta:
        """不返回模型配置或密钥。"""

        model = Application
        fields = ('id', 'name', 'desc', 'prologue', 'example', 'multiple_rounds_dialogue')


class ApplicationSerializer(ProfileSerializer, TimestampFields):
    """管理页的应用详情及关联知识库。"""

    dataset_id_list = serializers.PrimaryKeyRelatedField(many=True, read_only=True, source='datasets')
    user_id = serializers.IntegerField(read_only=True)
    model_id = serializers.UUIDField(read_only=True, allow_null=True)

    class Meta(ProfileSerializer.Meta):
        """保留应用列表与历史详情接口的字段名。"""

        fields = ProfileSerializer.Meta.fields + (
            'user_id',
            'model_id',
            'user',
            'model',
            'dataset_id_list',
            'create_time',
            'update_time',
        )


class KeySerializer(TimestampFields, serializers.ModelSerializer):
    """密钥管理接口仅列出调用者本人创建的密钥。"""

    application_id = serializers.UUIDField(read_only=True)
    user_id = serializers.IntegerField(read_only=True)

    class Meta:
        """兼容旧客户端的 application 和 user 字段。"""

        model = ApplicationApiKey
        fields = (
            'id',
            'application_id',
            'user_id',
            'application',
            'user',
            'secret_key',
            'is_active',
            'create_time',
            'update_time',
        )


class LinkSerializer(serializers.ModelSerializer):
    """公开访问设置。"""

    application_id = serializers.UUIDField(read_only=True)

    class Meta:
        """不返回审计或账户字段。"""

        model = ApplicationAccessToken
        fields = ('application_id', 'access_token', 'is_active')


class ChatSerializer(TimestampFields, serializers.ModelSerializer):
    """对话列表和汇总数据。"""

    application_id = serializers.UUIDField(read_only=True)
    chat_record_count = serializers.IntegerField()
    star_num = serializers.IntegerField()
    trample_num = serializers.IntegerField()
    mark_sum = serializers.IntegerField()

    class Meta:
        """不包含用户或临时会话凭证。"""

        model = Chat
        fields = (
            'id',
            'application_id',
            'abstract',
            'chat_record_count',
            'star_num',
            'trample_num',
            'mark_sum',
            'create_time',
            'update_time',
        )


class RecordSerializer(TimestampFields, serializers.ModelSerializer):
    """按轮次输出问答、来源、投票及标注信息。"""

    chat_id = serializers.UUIDField(read_only=True)
    dataset_id = serializers.UUIDField(read_only=True, allow_null=True)
    paragraph_id = serializers.UUIDField(read_only=True, allow_null=True)
    improve_paragraph_id_list = serializers.PrimaryKeyRelatedField(source='improvements', many=True, read_only=True)

    class Meta:
        """提供原始外键和明确的 ID 字段。"""

        model = ChatRecord
        fields = (
            'id',
            'chat',
            'chat_id',
            'index',
            'vote_status',
            'dataset',
            'dataset_id',
            'paragraph',
            'paragraph_id',
            'source_id',
            'source_type',
            'message_tokens',
            'answer_tokens',
            'problem_text',
            'answer_text',
            'improve_paragraph_id_list',
            'create_time',
            'update_time',
        )
