"""模型动态参数表单和运行时校验。表单只能控制推理参数，不能覆盖连接、认证或消息。"""

from math import isfinite

from rest_framework import serializers

from . import endpoints as ep
from .capabilities import AZURE

# 不向 SDK 透传任意关键字参数，避免借自定义表单替换请求地址或模型标识。
LIMITS = {
    'n': (1, 4),
    'temperature': (0, 2),
    'max_tokens': (1, 1000000),
    'top_p': (0, 1),
    'top_k': (1, 1000),
    'seed': (0, 2147483647),
    'frequency_penalty': (-2, 2),
    'presence_penalty': (-2, 2),
    'repetition_penalty': (0, 10),
    'speed': (0, 100),
    'speed_ratio': (0.2, 3),
    'speech_rate': (0.5, 2),
}
INTEGER_FIELDS = {'n', 'max_tokens', 'top_k', 'seed'}
VOICE_FIELDS = {'voice', 'vcn', 'voice_type'}
SELECT_FIELDS = VOICE_FIELDS | {'size', 'style', 'Style', 'Resolution'}
SPEECH_FIELDS = VOICE_FIELDS | {'speed', 'speed_ratio', 'speech_rate'}


def slider(field, label, default, minimum, maximum, step):
    """构建 Ant Design Vue 滑块与服务端共用的数值约束。"""
    return {
        'field': field,
        'label': label,
        'default_value': default,
        'input_type': 'Slider',
        'required': True,
        'attrs': {'min': minimum, 'max': maximum, 'step': step},
    }


def image_option(field, label, choices):
    """首项作为默认值，供应商原生字段的大小写与分隔符不可混用。"""
    options = [{'value': key, 'label': value} for key, value in choices.items()]
    return {
        'field': field,
        'label': label,
        'input_type': 'SingleSelect',
        'required': True,
        'default_value': options[0]['value'],
        'attrs': {'options': options},
    }


def defaults(model):
    """按供应商选择大模型和语音参数，不给其他模型强加生成参数。"""
    if model.model_type == 'TTI':
        if model.provider == ep.TENCENT:
            sizes = (
                '768:768',
                '768:1024',
                '1024:768',
                '1024:1024',
                '720:1280',
                '1280:720',
                '768:1280',
                '1280:768',
                '1080:1920',
                '1920:1080',
            )
            styles = {
                '201': '日系动漫',
                '000': '不限风格',
                '101': '水墨画',
                '102': '概念艺术',
                '103': '油画',
                '104': '水彩画',
                '105': '像素画',
                '106': '厚涂',
                '107': '插画',
                '108': '剪纸',
                '109': '印象派（莫奈）',
                '110': '2.5D',
                '111': '古典肖像',
                '112': '黑白素描',
                '113': '赛博朋克',
                '114': '科幻',
                '115': '暗黑',
                '116': '3D',
                '117': '蒸汽波',
                '118': '油画（梵高）',
                '119': '印象派',
                '202': '怪兽',
                '203': '唯美古风',
                '204': '复古动漫',
                '301': '游戏卡通手绘',
                '401': '通用写实',
            }
            return [
                image_option('Style', '绘画风格', styles),
                image_option('Resolution', '图片尺寸', {s: s for s in sizes}),
            ]
        if model.provider == ep.BAILIAN:
            sizes = ('1024*1024', '720*1280', '768*1152', '1280*720')
            styles = {
                '<auto>': '自动',
                '<photography>': '摄影',
                '<portrait>': '人像',
                '<3d cartoon>': '3D 卡通',
                '<anime>': '动画',
                '<oil painting>': '油画',
                '<watercolor>': '水彩画',
                '<sketch>': '素描',
                '<chinese painting>': '中国画',
                '<flat illustration>': '扁平插画',
            }
            return [
                image_option('size', '图片尺寸', {s: s for s in sizes}),
                slider('n', '生成张数', 1, 1, 4, 1),
                image_option('style', '绘画风格', styles),
            ]
        return [
            {
                'field': 'size',
                'label': '图片尺寸',
                'input_type': 'SingleSelect',
                'required': True,
                'default_value': '1024x1024',
                'attrs': {
                    'options': [
                        {'value': s, 'label': s}
                        for s in ('1024x1024', '1024x1536', '1536x1024', '1792x1024', '1024x1792')
                    ]
                },
            },
            slider('n', '生成张数', 1, 1, 4, 1),
        ]
    if model.model_type in ('LLM', 'IMAGE'):
        return [
            slider('temperature', '温度', 0.7, 0.1, 1, 0.01),
            slider('max_tokens', '输出最大 Tokens', 800, 1, 100000, 1),
        ]
    if model.model_type != 'TTS':
        return []
    voice, choices, speed = {
        ep.SILICON: ('voice', ['alex', 'anna', 'bella', 'benjamin', 'charles', 'claire', 'david', 'diana'], 'speed'),
        ep.OPENAI: ('voice', ['alloy', 'echo', 'fable', 'onyx', 'nova', 'shimmer'], None),
        ep.XINFERENCE: ('voice', ['中文女', '中文男', '英文女', '英文男'], None),
        ep.BAILIAN: ('voice', ['longxiaochun', 'longxiaoxia', 'longwan', 'longcheng'], 'speech_rate'),
        ep.SPARK: ('vcn', ['xiaoyan', 'aisjiuxu', 'aisxping', 'aisjinger'], 'speed'),
        ep.VOLC: ('voice_type', ['BV002_streaming', 'BV001_streaming', 'BV700_streaming'], 'speed_ratio'),
    }[ep.OPENAI if model.provider == AZURE else model.provider]
    rows = [
        {
            'field': voice,
            'label': '音色',
            'default_value': choices[0],
            'input_type': 'SingleSelect',
            'required': True,
            'attrs': {'options': [{'label': item, 'value': item} for item in choices]},
        }
    ]
    if speed:
        rows.append(
            slider(speed, '语速', 50, 0, 100, 1) if speed == 'speed' else slider(speed, '语速', 1, 0.5, 2, 0.1)
        )
    return rows


def model_params_form(model):
    """恢复自定义表单，清空时使用内置推荐值。"""
    return model.model_params_form or defaults(model)


class ParameterOption(serializers.Serializer):
    """下拉项只包含展示名称和供应商参数值。"""

    label = serializers.CharField(max_length=128)
    value = serializers.CharField(max_length=128)


class ParameterAttrs(serializers.Serializer):
    """限制控件属性，禁止透传模板、脚本或远程数据源。"""

    min = serializers.FloatField(required=False)
    max = serializers.FloatField(required=False)
    step = serializers.FloatField(required=False, min_value=0.000001)
    options = ParameterOption(many=True, required=False, allow_empty=False, max_length=100)


def validated_value(item, value):
    """默认值和调用方覆盖值按相同规则校验，拒绝超界、无穷和非法选项。"""
    key = item['field']
    attrs = item['attrs']
    if key in SELECT_FIELDS:
        if not isinstance(value, str) or not value.strip() or len(value) > 128:
            raise serializers.ValidationError('参数值无效')
        options = attrs.get('options')
        if options and value not in {row['value'] for row in options}:
            raise serializers.ValidationError('参数不在可选范围')
        return value
    low, high = LIMITS[key]
    field = serializers.IntegerField if key in INTEGER_FIELDS else serializers.FloatField
    number = field(min_value=attrs.get('min', low), max_value=attrs.get('max', high)).run_validation(value)
    if not isfinite(number) or not low <= number <= high:
        raise serializers.ValidationError(f'{key} 参数超出允许范围')
    return number


class ParameterField(serializers.Serializer):
    """允许编辑模型推理参数的名称、范围、默认值和选项。"""

    field = serializers.ChoiceField(choices=sorted(set(LIMITS) | SELECT_FIELDS))
    label = serializers.CharField(max_length=128)
    input_type = serializers.ChoiceField(choices=['Slider', 'NumberInput', 'SingleSelect', 'TextInput'])
    required = serializers.BooleanField(default=True)
    default_value = serializers.JSONField()
    attrs = ParameterAttrs(required=False, default=dict)

    def validate(self, attrs):
        """验证字段用途、控件类型和数字区间，拒绝无效表单。"""
        key = attrs['field']
        model = self.context['model']
        allowed = (
            set(LIMITS) - SPEECH_FIELDS - {'n'}
            if model.model_type in ('LLM', 'IMAGE')
            else {row['field'] for row in defaults(model)}
        )
        if key not in allowed:
            raise serializers.ValidationError('当前模型不支持该参数')
        extra = attrs['attrs']
        if key in SELECT_FIELDS:
            if attrs['input_type'] not in ('SingleSelect', 'TextInput'):
                raise serializers.ValidationError('此参数需要选择框或文本框')
            if attrs['input_type'] == 'SingleSelect' and not extra.get('options'):
                raise serializers.ValidationError('请填写参数选项')
        else:
            if attrs['input_type'] not in ('Slider', 'NumberInput'):
                raise serializers.ValidationError('数值参数需要滑块或数字框')
            low, high = LIMITS[key]
            if not low <= extra.get('min', low) < extra.get('max', high) <= high or not isfinite(extra.get('step', 1)):
                raise serializers.ValidationError('参数区间无效')
        attrs['default_value'] = validated_value(attrs, attrs['default_value'])
        return attrs


def model_parameters(model, params=None):
    """从受信任的字段清单组装参数，未知字段不会传给供应商。"""
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise serializers.ValidationError('模型参数必须为对象')
    result = {}
    for item in model_params_form(model):
        key = item['field']
        result[key] = validated_value(item, params.get(key, item['default_value']))
    if set(params) - set(result):
        raise serializers.ValidationError('模型参数包含未定义的字段')
    return result
