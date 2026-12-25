"""可安装的工具模板。外部搜索和数据库连接只在独立沙箱执行。"""

from uuid import NAMESPACE_URL
from uuid import uuid5


def search_code(url):
    """两个搜索接口采用相同的查询参数和令牌格式。"""
    return f'''def main(query, apikey):
    import requests
    response = requests.post('{url}', json={{'query': query}}, headers={{'Authorization': 'Bearer ' + apikey}}, timeout=10)
    response.raise_for_status()
    return response.json()'''


GOOGLE = '''def main(query, apikey, cx):
    import requests
    response = requests.get('https://customsearch.googleapis.com/customsearch/v1',
                            params={'key': apikey, 'cx': cx, 'q': query}, timeout=10)
    response.raise_for_status()
    return response.json()'''


def query_code(engine):
    """数据库查询模板仅使用只读事务并限制结果数，部署者还应使用只读账号。"""
    driver, database, mode = (
        ('pymysql', 'database', 'START TRANSACTION READ ONLY')
        if engine == 'mysql'
        else ('psycopg', 'dbname', 'SET TRANSACTION READ ONLY')
    )
    return f'''def main(sql, host, port, user, password, database):
    import {driver}
    if not sql.strip().lower().startswith('select ') or ';' in sql.strip().rstrip(';'):
        raise ValueError('仅支持单条 SELECT 查询')
    with {driver}.connect(host=host, port=int(port), user=user, password=password, {database}=database,
                          connect_timeout=5) as connection:
        with connection.cursor() as cursor:
            cursor.execute('{mode}')
            cursor.execute(sql)
            return [dict(zip([column[0] for column in cursor.description], row)) for row in cursor.fetchmany(100)]'''


def preset(name, code, fields, query='query'):
    """模板编号稳定，复制后不再依赖模板内容。"""
    return {
        'id': uuid5(NAMESPACE_URL, 'tinykb/tool/' + name),
        'name': name,
        'code': code,
        'tool_type': 'INTERNAL',
        'scope': 'INTERNAL',
        'label': '数据库' if query == 'sql' else '联网搜索',
        'desc': '独立沙箱内执行，需配置启动参数',
        'input_field_list': [{'name': query, 'type': 'string', 'is_required': True, 'source': 'reference'}],
        'init_field_list': [
            {
                'label': key,
                'field': key,
                'required': True,
                'input_type': 'PasswordInput' if key in ('password', 'apikey') else 'TextInput',
            }
            for key in fields
        ],
    }


DATABASE = ['host', 'port', 'user', 'password', 'database']
TEMPLATES = [
    preset('博查搜索', search_code('https://api.bochaai.com/v1/web-search'), ['apikey']),
    preset('Google Search', GOOGLE, ['apikey', 'cx']),
    preset('LangSearch', search_code('https://api.langsearch.com/v1/web-search'), ['apikey']),
    preset('MySQL 查询', query_code('mysql'), DATABASE, 'sql'),
    preset('PostgreSQL 查询', query_code('postgres'), DATABASE, 'sql'),
]
