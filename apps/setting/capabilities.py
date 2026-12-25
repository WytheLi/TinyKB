"""供应商协议、用途与表单字段的唯一注册表，模型 ID 仍从管理员维护的目录选择。"""

from . import endpoints as ep

AZURE = 'model_azure_provider'
WENXIN = 'model_wenxin_provider'
MODEL_TYPES = {
    'LLM': '大语言模型',
    'EMBEDDING': '向量模型',
    'RERANKER': '重排模型',
    'STT': '语音识别',
    'TTS': '语音合成',
}
API_KEY = {'api_key': 'API Key'}
OPENAI_FIELDS = {'api_base': 'API 域名', **API_KEY}
SPARK_KEYS = {'spark_app_id': 'APP ID', 'spark_api_key': 'API Key', 'spark_api_secret': 'API Secret'}
SPARK_FIELDS = {'spark_api_url': 'WebSocket 地址', **SPARK_KEYS}
VOLC_FIELDS = {
    'volcanic_api_url': '语音服务地址',
    'volcanic_app_id': 'APP ID',
    'volcanic_token': 'Access Token',
    'volcanic_cluster': '集群名',
}
TENCENT_FIELDS = {'hunyuan_secret_id': 'Secret ID', 'hunyuan_secret_key': 'Secret Key'}
BEDROCK_FIELDS = {'access_key_id': 'Access Key ID', 'secret_access_key': 'Secret Access Key', 'region_name': '区域'}
BAILIAN_FIELDS = {'dashscope_api_key': 'DashScope API Key'}

# 本地模型的路径由服务器指定，客户端无权传入文件系统路径。
ADAPTER_FIELDS = {
    AZURE: {'LLM': {**OPENAI_FIELDS, 'deployment_name': '部署名', 'api_version': 'API 版本'}},
    WENXIN: {'LLM': API_KEY, 'EMBEDDING': API_KEY},
    ep.DEEPSEEK: {'LLM': API_KEY},
    ep.QWEN: {'LLM': API_KEY},
    ep.GLM: {'LLM': API_KEY},
    ep.KIMI: {'LLM': OPENAI_FIELDS},
    ep.OPENAI: dict.fromkeys(('LLM', 'EMBEDDING', 'STT', 'TTS'), OPENAI_FIELDS),
    ep.OLLAMA: {'LLM': OPENAI_FIELDS, 'EMBEDDING': OPENAI_FIELDS},
    ep.SPARK: {'LLM': SPARK_FIELDS, 'EMBEDDING': SPARK_KEYS, 'TTS': SPARK_FIELDS, 'STT': SPARK_FIELDS},
    ep.GEMINI: {'LLM': API_KEY},
    ep.VOLC: {'LLM': OPENAI_FIELDS, 'EMBEDDING': OPENAI_FIELDS, 'STT': VOLC_FIELDS, 'TTS': VOLC_FIELDS},
    ep.TENCENT: dict.fromkeys(('LLM', 'EMBEDDING'), TENCENT_FIELDS),
    ep.BEDROCK: dict.fromkeys(('LLM', 'EMBEDDING'), BEDROCK_FIELDS),
    ep.LOCAL: {'EMBEDDING': {}, 'RERANKER': {}},
    ep.XINFERENCE: dict.fromkeys(MODEL_TYPES, OPENAI_FIELDS),
    ep.VLLM: {'LLM': OPENAI_FIELDS},
    ep.BAILIAN: {'EMBEDDING': BAILIAN_FIELDS, 'RERANKER': BAILIAN_FIELDS, 'STT': API_KEY, 'TTS': API_KEY},
}

OPTIONAL_FIELDS = {
    (AZURE, 'api_version'),
    *((provider, 'api_base') for provider in (*ep.CLOUD_BASES, *ep.SELF_HOSTED)),
    *((provider, 'api_key') for provider in ep.SELF_HOSTED),
}
SECRET_SUFFIXES = ('_key', '_secret', '_token', '_secret_id', '_key_id')
