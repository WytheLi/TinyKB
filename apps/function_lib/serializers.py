"""函数库的接口输入、声明与调试约束。"""

import keyword

from rest_framework import serializers

from . import runner
from .models import FunctionLib


class Field(serializers.Serializer):
    """工作流节点允许参数来自固定值或上游节点。"""

    name = serializers.RegexField(r'^[^\W\d]\w*$', max_length=64)
    type = serializers.ChoiceField(choices=['string', 'int', 'float', 'array', 'dict'])
    is_required = serializers.BooleanField(default=True)
    source = serializers.ChoiceField(choices=['custom', 'reference'], default='custom')

    def validate_name(self, value):
        """关键字不能用作参数名称。"""
        if keyword.iskeyword(value):
            raise serializers.ValidationError('参数名不能是 Python 关键字')
        return value


def check_fields(fields):
    """参数按名称绑定，拒绝覆盖。"""
    if len({item['name'] for item in fields}) != len(fields):
        raise serializers.ValidationError('存在重复的参数名')
    return fields


class FunctionSerializer(serializers.ModelSerializer):
    """函数详情只允许所有者管理，归属与时间均从服务端读取。"""

    input_field_list = Field(many=True, max_length=64)
    user_id = serializers.IntegerField(read_only=True)
    create_time = serializers.DateTimeField(source='created_at', read_only=True)
    update_time = serializers.DateTimeField(source='updated_at', read_only=True)
    code = serializers.CharField(max_length=102400, trim_whitespace=False)

    def validate_code(self, value):
        """创建和更新前检查函数的语法和运行方式。"""
        runner.parse(value)
        return value

    def validate_input_field_list(self, fields):
        """局部更新也需完整提交每个参数的名称和类型。"""
        serializer = Field(data=fields, many=True)
        serializer.is_valid(raise_exception=True)
        return check_fields(serializer.validated_data)

    class Meta:
        """只接收脚本、入参和展示配置。"""

        model = FunctionLib
        fields = (
            'id',
            'name',
            'desc',
            'code',
            'input_field_list',
            'permission_type',
            'is_active',
            'user_id',
            'create_time',
            'update_time',
        )


class Query(serializers.Serializer):
    """列表与分页接口的筛选条件。"""

    name = serializers.CharField(required=False, allow_blank=True, max_length=64)
    desc = serializers.CharField(required=False, allow_blank=True, max_length=128)
    is_active = serializers.BooleanField(required=False)


class Code(serializers.Serializer):
    """单次语法检查不写数据库。"""

    code = serializers.CharField(max_length=102400, trim_whitespace=False)


class Argument(serializers.Serializer):
    """调试时按字段定义转换值。"""

    name = serializers.CharField(max_length=64)
    value = serializers.JSONField(allow_null=True, required=False)


class Debug(Code):
    """调试输入和工作流共用参数定义。"""

    input_field_list = Field(many=True, max_length=64)
    debug_field_list = Argument(many=True, max_length=64)

    def validate(self, attrs):
        """避免同一字段传入多个值。"""
        check_fields(attrs['input_field_list'])
        check_fields(attrs['debug_field_list'])
        return attrs
