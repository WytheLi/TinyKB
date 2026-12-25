"""验证图像模型的协议分发和参数，外部请求全部模拟。"""

from io import BytesIO
from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from apps.setting import endpoints
from apps.setting import providers
from apps.setting.models import Model
from apps.setting.parameters import ParameterField
from core.exceptions import AppApiException


class ImageProvidersTests(SimpleTestCase):
    """按模型用途区分混元接口凭据，同时验证百炼原生文生图参数。"""

    @patch('apps.setting.providers.post')
    def test_hunyuan_vision(self, post):
        """视觉模型携带 API Key，保留原始多模态输入和流式响应。"""
        fields = providers.model_fields(endpoints.TENCENT, 'IMAGE')
        self.assertEqual([item['field'] for item in fields], ['api_key'])
        model = Model(
            provider=endpoints.TENCENT,
            model_type='IMAGE',
            model_name='hunyuan-vision',
            credential=providers.encrypt({'api_key': 'example'}),
        )
        messages = [
            {'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,YQ=='}}]}
        ]
        post.return_value.__enter__.return_value = BytesIO(
            b'data: {"choices":[{"delta":{"content":"answer"}}]}\ndata: [DONE]\n'
        )
        self.assertEqual(list(providers.chat(model, messages)), ['answer'])
        host, path, body, headers = post.call_args.args
        self.assertEqual((host, path), ('api.hunyuan.cloud.tencent.com', '/v1/chat/completions'))
        self.assertEqual(headers['Authorization'], 'Bearer example')
        self.assertEqual(body['messages'], messages)

    @patch('apps.setting.inference.hunyuan')
    def test_hunyuan_tti(self, client):
        """图像生成使用 Secret ID 和 Secret Key，供应商字段大小写不变。"""
        keys = {'hunyuan_secret_id': 'demo', 'hunyuan_secret_key': 'secret'}
        self.assertEqual({item['field'] for item in providers.model_fields(endpoints.TENCENT, 'TTI')}, set(keys))
        model = Model(
            provider=endpoints.TENCENT, model_type='TTI', model_name='hunyuan-dit', credential=providers.encrypt(keys)
        )
        self.assertEqual(providers.model_parameters(model), {'Style': '201', 'Resolution': '768:768'})
        call = client.return_value.TextToImageLite
        call.return_value.ResultImage = 'https://images.example.org/a.png'
        params = {'Style': '101', 'Resolution': '720:1280'}
        result = providers.generate_image(model, '书房', params, negative_prompt='人物')
        self.assertEqual(result, [call.return_value.ResultImage])
        client.assert_called_once_with(keys, 'ap-guangzhou')
        payload = call.call_args.args[0]
        self.assertEqual((payload.Style, payload.Resolution, payload.RspImgType), ('101', '720:1280', 'url'))
        self.assertEqual((payload.Prompt, payload.NegativePrompt), ('书房', '人物'))
        with self.assertRaises(ValidationError):
            providers.generate_image(model, '书房', {'Resolution': '1024x1024'})
        call.assert_called_once()

    @patch('dashscope.ImageSynthesis.call')
    def test_bailian_tti(self, generate):
        """图像数量和风格只能从表单允许的范围选择，错误响应不向客户端暴露密钥。"""
        model = Model(
            provider=endpoints.BAILIAN,
            model_type='TTI',
            model_name='wanx-v1',
            credential=providers.encrypt({'api_key': 'example'}),
        )
        self.assertEqual(providers.model_parameters(model), {'size': '1024*1024', 'style': '<auto>', 'n': 1})
        urls = ['https://images.example.org/a.png', 'https://images.example.org/b.png']
        generate.return_value.status_code = 200
        generate.return_value.output = {'results': [{'url': url} for url in urls]}
        params = {'size': '720*1280', 'style': '<photography>', 'n': 2}
        self.assertEqual(providers.generate_image(model, '山河', params, negative_prompt='阴天'), urls)
        generate.assert_called_once_with(
            api_key='example', model='wanx-v1', prompt='山河', negative_prompt='阴天', **params
        )
        with self.assertRaises(ValidationError):
            providers.generate_image(model, '山河', {'n': 5})
        generate.return_value.status_code = 403
        with self.assertRaises(AppApiException):
            providers.generate_image(model, '山河')

    def test_image_parameter_schema(self):
        """推荐表单可原样保存为自定义表单，模型之间不可混用参数。"""
        for provider in (endpoints.BAILIAN, endpoints.TENCENT, endpoints.OPENAI):
            model = Model(provider=provider, model_type='TTI')
            serializer = ParameterField(data=providers.model_params_form(model), context={'model': model}, many=True)
            self.assertTrue(serializer.is_valid(), serializer.errors)
            with self.assertRaises(ValidationError):
                providers.model_parameters(model, {'api_key': 'credential override'})
