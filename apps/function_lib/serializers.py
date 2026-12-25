"""函数库的接口输入、声明与调试约束。"""

import keyword

from rest_framework import serializers

from apps.setting import providers
from apps.setting.folders import FolderField
from apps.setting.folders import validate_folder

from . import runner
from .models import FunctionLib
from .presets import TEMPLATES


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


class InitField(serializers.Serializer):
    """工具启动参数单独加密，声明中不保存默认密钥。"""

    field = serializers.RegexField(r'^[^\W\d]\w*$', max_length=64)
    label = serializers.CharField(max_length=128)
    input_type = serializers.ChoiceField(
        choices=['TextInput', 'PasswordInput', 'NumberInput', 'Textarea'], default='TextInput'
    )
    required = serializers.BooleanField(default=True)


def check_init(fields, inputs, values):
    """运行时输入不能覆盖部署工具时指定的凭据。"""
    names = {field['field'] for field in fields}
    if (
        len(names) != len(fields)
        or names.intersection(row['name'] for row in inputs)
        or any(map(keyword.iskeyword, names))
    ):
        raise serializers.ValidationError('初始化参数名无效或重复')
    if set(values) - names:
        raise serializers.ValidationError('包含未声明的初始化参数')


class FunctionSerializer(serializers.ModelSerializer):
    """按所有权和团队授权管理工具，归属与时间由服务端提供。"""

    input_field_list = Field(many=True, max_length=64)
    user_id = serializers.IntegerField(read_only=True)
    folder_id = FolderField()
    init_field_list = InitField(many=True, required=False, max_length=32)
    init_params = serializers.DictField(
        child=serializers.CharField(max_length=8192, allow_blank=True, trim_whitespace=False),
        write_only=True,
        required=False,
    )
    scope = serializers.SerializerMethodField()
    can_manage = serializers.SerializerMethodField()

    def get_scope(self, obj) -> str:
        """已有公开函数沿用共享标记。"""
        return 'SHARED' if obj.permission_type == 'PUBLIC' else 'WORKSPACE'

    def get_can_manage(self, obj) -> bool:
        """列表通过子查询一次标注授权，详情依照当前用户身份。"""
        return getattr(obj, 'manageable', False) or obj.user_id == getattr(self.context.get('user'), 'pk', None)

    def validate(self, attrs):
        """合并未更改的启动参数，移除不再声明的值并阻止受托用户改写含密钥的代码。"""
        user = self.context.get('user')
        old = self.instance
        if 'folder_id' in attrs:
            if not user or (old and old.user_id != user.pk):
                raise serializers.ValidationError('只能移动本人的工具')
            validate_folder(user, 'tool', attrs['folder_id'])
        if old and user and old.user_id != user.pk:
            if 'init_params' in attrs or 'permission_type' in attrs:
                raise serializers.ValidationError('启动凭据和共享范围仅限所有者维护')
            protected = ('code', 'input_field_list', 'init_field_list')
            if old.init_params and any(key in attrs and attrs[key] != getattr(old, key) for key in protected):
                raise serializers.ValidationError('含启动凭据的工具仅限所有者修改代码和参数')
        fields = attrs.get('init_field_list', old.init_field_list if old else [])
        if self.partial and 'init_field_list' in attrs:
            fields = InitField(data=fields, many=True)
            fields.is_valid(raise_exception=True)
            attrs['init_field_list'] = fields = fields.validated_data
        if (fields or 'init_params' in attrs or (old and old.init_params)) and attrs.keys() & {
            'init_params',
            'init_field_list',
            'input_field_list',
        }:
            inputs = attrs.get('input_field_list', old.input_field_list if old else [])
            values = attrs.pop('init_params', {})
            check_init(fields, inputs, values)
            previous = providers.decrypt(old.init_params) if old and old.init_params else {}
            merged = {item['field']: previous[item['field']] for item in fields if item['field'] in previous}
            merged.update(values)
            attrs['init_params'] = providers.encrypt(merged) if merged else ''
        return attrs

    create_time = serializers.DateTimeField(source='created_at', read_only=True)
    update_time = serializers.DateTimeField(source='updated_at', read_only=True)
    code = serializers.CharField(max_length=102400, trim_whitespace=False)

    def validate_code(self, value):
        """创建和更新前检查函数的语法和运行方式。"""
        # 未部署沙箱也可以保存原样的内置模板，实际执行时仍由运行器检查沙箱。
        if not any(item['code'] == value for item in TEMPLATES):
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
        read_only_fields = ('icon', 'tool_type', 'template_id')
        fields = (
            'id',
            'name',
            'desc',
            'code',
            'input_field_list',
            'permission_type',
            'is_active',
            'folder_id',
            'scope',
            'can_manage',
            'label',
            'icon',
            'tool_type',
            'template_id',
            'init_field_list',
            'init_params',
            'user_id',
            'create_time',
            'update_time',
        )


class Query(serializers.Serializer):
    """列表与分页接口的筛选条件。"""

    name = serializers.CharField(required=False, allow_blank=True, max_length=64)
    desc = serializers.CharField(required=False, allow_blank=True, max_length=128)
    is_active = serializers.BooleanField(required=False)
    folder_id = FolderField()
    scope = serializers.ChoiceField(choices=['WORKSPACE', 'SHARED', 'INTERNAL'], required=False)
    tool_type = serializers.ChoiceField(choices=['CUSTOM', 'INTERNAL'], required=False)
    create_user = serializers.IntegerField(min_value=1, required=False, source='user_id')
    label = serializers.CharField(max_length=128, required=False, allow_blank=True)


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
    init_field_list = InitField(many=True, required=False, default=list, max_length=32)
    init_params = serializers.DictField(child=serializers.CharField(max_length=8192, allow_blank=True), default=dict)

    def validate(self, attrs):
        """避免同一字段传入多个值。"""
        check_fields(attrs['input_field_list'])
        check_fields(attrs['debug_field_list'])
        check_init(attrs['init_field_list'], attrs['input_field_list'], attrs['init_params'])
        return attrs
