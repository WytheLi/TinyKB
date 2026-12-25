"""集中校验 OpenAI 兼容协议的服务地址，目录同步与推理共用受信任配置。"""

from urllib.parse import urlsplit

from django.conf import settings
from rest_framework.exceptions import ValidationError

DEEPSEEK = 'model_deepseek_provider'
QWEN = 'model_qwen_provider'
GLM = 'model_glm_provider'
KIMI = 'model_kimi_provider'
OPENAI = 'model_openai_provider'
OLLAMA = 'model_ollama_provider'
SPARK = 'model_xf_provider'
GEMINI = 'model_gemini_provider'
VOLC = 'model_volcanic_engine_provider'
TENCENT = 'model_tencent_provider'
BEDROCK = 'model_aws_bedrock_provider'
LOCAL = 'model_local_provider'
XINFERENCE = 'model_xinference_provider'
VLLM = 'model_vllm_provider'
BAILIAN = 'aliyun_bai_lian_model_provider'
ANTHROPIC = 'model_anthropic_provider'
SILICON = 'model_siliconCloud_provider'
REGOLO = 'model_regolo_provider'
TENCENT_CLOUD = 'model_tencent_cloud_provider'
SELF_HOSTED = (OLLAMA, XINFERENCE, VLLM)

# 供应商 API 地址与模型目录分离。Ollama 为自建服务，需部署者显式指定地址。
CLOUD_BASES = {
    ANTHROPIC: 'https://api.anthropic.com/v1',
    SILICON: 'https://api.siliconflow.cn/v1',
    REGOLO: 'https://api.regolo.ai/v1',
    TENCENT_CLOUD: 'https://api.lkeap.cloud.tencent.com/v1',
    BAILIAN: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    DEEPSEEK: 'https://api.deepseek.com',
    QWEN: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    GLM: 'https://open.bigmodel.cn/api/paas/v4',
    KIMI: 'https://api.moonshot.cn/v1',
    OPENAI: 'https://api.openai.com/v1',
    GEMINI: 'https://generativelanguage.googleapis.com/v1beta/openai',
    VOLC: 'https://ark.cn-beijing.volces.com/api/v3',
}


def service_url(provider, supplied=''):
    """兼容旧表单的 api_base，但只能等于部署者指定的地址，连接目标始终来自服务端。"""
    configured = settings.MODEL_PROVIDER_ENDPOINTS.get(provider, CLOUD_BASES.get(provider))
    if not configured or not isinstance(configured, str):
        raise ValidationError('请联系管理员配置供应商服务地址')
    base = configured.rstrip('/')
    if supplied and supplied.rstrip('/') != base:
        raise ValidationError('API 域名与管理员配置不一致')
    try:
        url = urlsplit(base)
        schemes = ('https', 'http') if provider in SELF_HOSTED else ('https',)
        if (
            url.scheme not in schemes
            or not url.hostname
            or url.port == 0
            or url.username is not None
            or url.query
            or url.fragment
        ):
            raise ValueError
    except ValueError:
        raise ValidationError('供应商服务地址配置无效') from None
    return url


def bearer(key):
    """无鉴权的本地服务不需要发送空的 Authorization。"""
    return {'Authorization': 'Bearer ' + key} if key else {}
