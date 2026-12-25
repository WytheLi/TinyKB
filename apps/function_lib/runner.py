"""函数脚本校验与执行。默认只解释有界的纯数据操作，完整脚本交给独立沙箱。"""

import ast
import json
import math
import operator
from urllib.parse import urlsplit

import requests
from django.conf import settings
from rest_framework.exceptions import ValidationError

BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
COMPARE = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
}
CALLS = {
    'len': len,
    'str': str,
    'int': int,
    'float': float,
    'bool': bool,
    'sum': sum,
    'min': min,
    'max': max,
    'abs': abs,
    'round': round,
    'sorted': sorted,
    'list': list,
    'dict': dict,
}
METHODS = {
    str: {'strip', 'lstrip', 'rstrip', 'lower', 'upper', 'startswith', 'endswith', 'split', 'join', 'replace'},
    dict: {'get'},
    list: {'count', 'index'},
}
LIMIT = 102400


def bounded(value):
    """限制每步中间结果，拒绝非 JSON 数值和过大的返回值。"""
    if isinstance(value, int) and value.bit_length() > 4096:
        raise ValueError('整数过大')
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError('无效数字')
    if (
        isinstance(value, (str, list, dict, tuple))
        and len(json.dumps(value, ensure_ascii=False, allow_nan=False)) > LIMIT
    ):
        raise ValueError('结果过长')
    return value


def parse(code):
    """只接受单一函数声明，阻止顶层副作用及任意属性访问。"""
    try:
        tree = ast.parse(code.strip())
    except (SyntaxError, ValueError, RecursionError) as exc:
        line = getattr(exc, 'lineno', 1)
        raise ValidationError(f'第 {line} 行语法错误') from exc
    if settings.FUNCTION_SANDBOX_URL:
        if not any(isinstance(n, ast.FunctionDef) for n in tree.body):
            raise ValidationError('请定义函数')
        return None
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        raise ValidationError('请定义一个 Python 函数，复杂脚本需要独立沙箱')
    fn = tree.body[0]
    if fn.decorator_list or fn.args.kwarg or fn.args.vararg or fn.args.kwonlyargs or fn.args.posonlyargs:
        raise ValidationError('仅支持普通命名参数')
    nodes = list(ast.walk(fn))
    if len(nodes) > 1000:
        raise ValidationError('脚本过长')
    for node in nodes:
        if (
            isinstance(node, ast.stmt)
            and node is not fn
            and not isinstance(node, (ast.Return, ast.Assign, ast.If, ast.Expr))
        ):
            raise ValidationError('此语句需要独立沙箱')
        if isinstance(node, ast.expr) and not isinstance(
            node,
            (
                ast.Name,
                ast.Constant,
                ast.List,
                ast.Tuple,
                ast.Dict,
                ast.UnaryOp,
                ast.BinOp,
                ast.Compare,
                ast.BoolOp,
                ast.IfExp,
                ast.Subscript,
                ast.Slice,
                ast.Call,
                ast.Attribute,
                ast.JoinedStr,
                ast.FormattedValue,
            ),
        ):
            raise ValidationError('表达式不受支持')
        if isinstance(node, ast.Attribute) and node.attr not in set.union(*METHODS.values()):
            raise ValidationError('该属性不允许访问')
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Attribute) and not (
                isinstance(node.func, ast.Name) and node.func.id in CALLS
            ):
                raise ValidationError('该函数不能在内置解释器中调用')
        if isinstance(node, ast.BinOp) and type(node.op) not in BINARY:
            raise ValidationError('不支持的运算符')
    return fn


class Interpreter:
    """白名单解释器，变量表只保存本次调用的 JSON 值。"""

    def __init__(self, params):
        """每次调用隔离局部变量。"""
        self.scope = dict(bounded(params))

    def call(self, node):
        """仅调用明确列出的内置函数和数据方法，提前限制扩张操作。"""
        args = [self.value(a) for a in node.args]
        if node.keywords:
            raise ValueError
        if isinstance(node.func, ast.Name):
            return CALLS[node.func.id](*args)
        obj = self.value(node.func.value)
        name = node.func.attr
        if name not in METHODS.get(type(obj), set()):
            raise ValueError
        if name == 'join' and (not isinstance(args[0], list) or len(obj) * len(args[0]) > LIMIT):
            raise ValueError
        if name == 'replace' and (
            not all(isinstance(a, str) for a in args[:2]) or obj.count(args[0]) * len(args[1]) > LIMIT
        ):
            raise ValueError
        return getattr(obj, name)(*args)

    def value(self, node):
        """限制每一步的计算值，防止字符串重复和嵌套数据耗尽内存。"""
        return bounded(self.expression(node))

    def binary(self, node):
        """执行算术运算前限制序列扩展，并拒绝动态格式化字符串。"""
        left, right = self.value(node.left), self.value(node.right)
        if isinstance(node.op, ast.Mod) and isinstance(left, str):
            raise ValueError
        if isinstance(node.op, ast.Mult):
            if isinstance(left, int):
                left, right = right, left
            if isinstance(left, (str, list)) and (
                not isinstance(right, int) or len(json.dumps(left)) * abs(right) > LIMIT
            ):
                raise ValueError
        return BINARY[type(node.op)](left, right)

    def expression(self, node):
        """按语法树求值，不编译或执行用户源码。"""
        val = self.value
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str, type(None))):
            return node.value
        if isinstance(node, ast.Name):
            return self.scope[node.id]
        if isinstance(node, (ast.List, ast.Tuple)):
            return [val(n) for n in node.elts]
        if isinstance(node, ast.Dict):
            return {val(k): val(v) for k, v in zip(node.keys, node.values, strict=True)}
        if isinstance(node, ast.Subscript):
            if isinstance(node.slice, ast.Slice):
                key = slice(*(val(n) if n else None for n in (node.slice.lower, node.slice.upper, node.slice.step)))
            else:
                key = val(node.slice)
            return val(node.value)[key]
        if isinstance(node, ast.JoinedStr):
            return ''.join(str(val(n)) for n in node.values)
        if isinstance(node, ast.FormattedValue) and not node.format_spec:
            return val(node.value)
        if isinstance(node, ast.Call):
            return self.call(node)
        if isinstance(node, ast.UnaryOp):
            return {ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Not: operator.not_}[type(node.op)](
                val(node.operand)
            )
        if isinstance(node, ast.BinOp):
            return self.binary(node)
        if isinstance(node, ast.Compare):
            left = val(node.left)
            for op, rhs in zip(node.ops, node.comparators, strict=True):
                right = val(rhs)
                if not COMPARE[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.BoolOp):
            for part in node.values:
                result = val(part)
                if bool(result) == isinstance(node.op, ast.Or):
                    break
            return result
        if isinstance(node, ast.IfExp):
            return val(node.body if val(node.test) else node.orelse)
        raise ValueError

    def block(self, statements):
        """按顺序处理赋值、分支和返回，分支内 return 结束整个函数。"""
        for node in statements:
            if isinstance(node, ast.Return):
                return True, self.value(node.value) if node.value else None
            if isinstance(node, ast.If):
                done, result = self.block(node.body if self.value(node.test) else node.orelse)
                if done:
                    return done, result
            elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                self.scope[node.targets[0].id] = self.value(node.value)
            elif isinstance(node, ast.Expr):
                self.value(node.value)
            else:
                raise ValueError
        return False, None


def remote_result(code, params):
    """完整 Python 运行时由部署者提供，地址和鉴权不接受请求参数覆盖。"""
    url = settings.FUNCTION_SANDBOX_URL
    if urlsplit(url).scheme not in ('https', 'http'):
        raise ValidationError('沙箱地址未正确配置')
    headers = {'Authorization': 'Bearer ' + settings.FUNCTION_SANDBOX_TOKEN} if settings.FUNCTION_SANDBOX_TOKEN else {}
    with requests.post(
        url,
        json={'code': code, 'params': params},
        headers=headers,
        timeout=(3, 15),
        allow_redirects=False,
        stream=True,
    ) as response:
        if response.status_code != 200:
            raise ValidationError('沙箱执行失败')
        raw = bytearray()
        for chunk in response.iter_content(8192):
            raw.extend(chunk)
            if len(raw) > LIMIT:
                raise ValidationError('沙箱结果过长')
        return bounded(json.loads(raw)['result'])


def run(code, fields, values):
    """调试接口和工作流都按字段声明转换输入并执行同一份代码。"""
    fn = parse(code)
    params = {}
    try:
        for field in fields:
            key = field['name']
            value = values.get(key)
            if value is None or value == '':
                if field.get('is_required'):
                    raise ValidationError(f'缺少必填参数 {key}')
                continue
            kind = field.get('type', 'string')
            if kind in ('dict', 'array'):
                value = json.loads(value) if isinstance(value, str) else value
                if not isinstance(value, dict if kind == 'dict' else list):
                    raise ValueError
            else:
                value = {'string': str, 'float': float, 'int': int}[kind](value)
            params[key] = bounded(value)
        if fn is None:
            return remote_result(code, params)
        interp = Interpreter(params)
        defaults = fn.args.defaults
        for arg, default in zip(fn.args.args[len(fn.args.args) - len(defaults) :], defaults, strict=True):
            if arg.arg not in params:
                interp.scope[arg.arg] = interp.value(default)
        for arg in fn.args.args:
            interp.scope.setdefault(arg.arg, None)
        return interp.block(fn.body)[1]
    except (ArithmeticError, LookupError, TypeError, ValueError, RecursionError, requests.RequestException) as exc:
        raise ValidationError('函数运行失败，请检查参数、类型及表达式') from exc


def run_tool(script, params):
    """工作流执行前才解密启动参数，避免凭据进入节点配置和执行详情。"""
    from apps.setting.providers import decrypt

    values = decrypt(script.init_params) if script.init_params else {}
    return run_with_init(script.code, script.input_field_list, params, script.init_field_list, values)


def run_with_init(code, inputs, params, fields, values):
    """启动参数由工具所有者提供，与本轮节点参数隔离。"""
    declared = list(inputs)
    args = {item['name']: params.get(item['name']) for item in inputs}
    for field in fields:
        name = field['field']
        kind = 'float' if field['input_type'] == 'NumberInput' else 'string'
        declared.append({'name': name, 'is_required': field['required'], 'type': kind})
        args[name] = values.get(name)
    return run(code, declared, args)
