"""通过管理员登记的 MCP 服务进行工具发现和调用，配置与访问凭据分离。"""

import json
import re
from contextlib import contextmanager
from urllib.parse import urljoin
from urllib.parse import urlsplit

import requests
from django.conf import settings
from rest_framework.exceptions import ValidationError

LIMIT = 2 * 1024 * 1024


def selected(servers):
    """工作流可以选择服务，不能覆盖实际连接目标或服务端鉴权头。"""
    if isinstance(servers, str):
        try:
            servers = json.loads(servers)
        except ValueError:
            raise ValidationError('MCP 配置不是有效的 JSON') from None
    if not isinstance(servers, dict):
        raise ValidationError('MCP 服务列表应为对象')
    servers = servers.get('mcpServers', servers)
    if not isinstance(servers, dict) or not 1 <= len(servers) <= 10:
        raise ValidationError('请配置 1 至 10 个 MCP 服务')
    result = {}
    for name, params in servers.items():
        approved = settings.MCP_SERVERS.get(name)
        if isinstance(approved, str):
            approved = {'url': approved}
        if not isinstance(approved, dict) or not isinstance(params, dict):
            raise ValidationError('MCP 服务未登记或配置无效')
        url = approved.get('url', '')
        if params.get('url', url) != url or urlsplit(url).scheme not in ('http', 'https'):
            raise ValidationError('MCP 服务地址与管理员配置不符')
        result[name] = approved
    return result


def events(response):
    """限制事件流总量，按 SSE 的空行分隔多行消息。"""
    size, data, event = 0, [], ''
    for line in response.iter_lines(chunk_size=1024):
        size += len(line) + 1
        if size > LIMIT:
            raise ValidationError('MCP 返回数据过大')
        if not line:
            if data:
                yield event, '\n'.join(data)
            data, event = [], ''
        elif line.startswith(b'data:'):
            data.append(line[5:].decode().lstrip())
        elif line.startswith(b'event:'):
            event = line[6:].decode().strip()


def check_response(response):
    """不接受跳转，避免把服务凭证转交到其他地址。"""
    if response.status_code not in (200, 201, 202, 204):
        raise ValidationError('MCP 服务请求失败')


@contextmanager
def connect(config):
    """支持 Streamable HTTP 与传统 SSE，初始化及业务请求使用同一会话。"""
    url = config['url']
    options = {'timeout': (4, 30), 'allow_redirects': False, 'stream': True}
    with requests.Session() as session:
        session.headers.update(config.get('headers', {}))
        session.headers['Accept'] = 'application/json, text/event-stream'
        stream = None
        try:
            if config.get('transport') == 'sse':
                stream = session.get(url, **options)
                check_response(stream)
                iterator = events(stream)
                endpoint = urljoin(url, next(data for event, data in iterator if event == 'endpoint'))
                if urlsplit(endpoint)[:2] != urlsplit(url)[:2]:
                    raise ValidationError('MCP 消息地址必须同源')
                url = endpoint

            def send(method, params, seq=None):
                """按 JSON-RPC 请求编号匹配返回值，忽略进度通知。"""
                payload = {'jsonrpc': '2.0', 'method': method, 'params': params}
                if seq is not None:
                    payload['id'] = seq
                with session.post(url, json=payload, **options) as response:
                    check_response(response)
                    if seq is None:
                        return None
                    if sid := response.headers.get('Mcp-Session-Id'):
                        session.headers['Mcp-Session-Id'] = sid
                    if stream is not None or 'text/event-stream' in response.headers.get('Content-Type', ''):
                        records = iterator if stream is not None else events(response)
                        reply = next(item for _, raw in records if (item := json.loads(raw)).get('id') == seq)
                    else:
                        raw = response.raw.read(LIMIT + 1, decode_content=True)
                        if len(raw) > LIMIT:
                            raise ValidationError('MCP 返回数据过大')
                        reply = json.loads(raw)
                    if reply.get('id') != seq or not isinstance(reply.get('result'), dict):
                        raise ValidationError('MCP 服务未返回有效结果')
                    return reply['result']

            info = send(
                'initialize',
                {
                    'protocolVersion': '2025-03-26',
                    'capabilities': {},
                    'clientInfo': {'name': 'TinyKB', 'version': settings.TINYKB_VERSION},
                },
                1,
            )
            session.headers['MCP-Protocol-Version'] = info.get('protocolVersion', '2025-03-26')
            send('notifications/initialized', {})
            yield send
        except (requests.RequestException, OSError, ValueError, AttributeError, TypeError, StopIteration):
            raise ValidationError('MCP 服务连接失败或响应格式错误') from None
        finally:
            if stream is not None:
                stream.close()


def list_tools(servers):
    """分页读取发现结果，拒绝同名工具以避免调用到错误服务。"""
    result = {}
    for server, config in selected(servers).items():
        with connect(config) as send:
            params = {}
            for seq in range(2, 12):
                page = send('tools/list', params, seq)
                for tool in page.get('tools', []):
                    name = tool.get('name', '')
                    if name in result or not re.fullmatch(r'[\w.-]{1,128}', name) or len(result) >= 128:
                        raise ValidationError('MCP 工具名重复、无效或数量过多')
                    result[name] = {
                        'server': server,
                        'name': name,
                        'description': tool.get('description', ''),
                        'inputSchema': tool.get('inputSchema') or {'type': 'object', 'properties': {}},
                    }
                if not page.get('nextCursor'):
                    break
                params = {'cursor': page['nextCursor']}
            else:
                raise ValidationError('MCP 工具分页过多')
    return list(result.values())


def call_tool(servers, name, arguments):
    """将工具响应转换为文本供后续节点引用。"""
    choices = selected(servers)
    if len(choices) > 1:
        server = next((tool['server'] for tool in list_tools(servers) if tool['name'] == name), None)
    else:
        server = next(iter(choices))
    if server not in choices or not isinstance(arguments, dict):
        raise ValidationError('MCP 工具或入参无效')
    with connect(choices[server]) as send:
        reply = send('tools/call', {'name': name, 'arguments': arguments}, 2)
        if reply.get('isError'):
            raise ValidationError('MCP 工具执行失败')
        if 'structuredContent' in reply:
            return json.dumps(reply['structuredContent'], ensure_ascii=False)
        return '\n'.join(item.get('text', '') for item in reply.get('content', []) if item.get('type') == 'text')
