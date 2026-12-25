"""工作流多模态节点只处理当前会话中已校验的附件。"""

import base64
import mimetypes
from urllib.parse import urlsplit

from rest_framework.exceptions import ValidationError

from apps.setting import providers


def file_metadata(rows):
    """流程变量、调试日志和 Redis 不保存音视频编码及文档原文。"""
    return [{k: v for k, v in row.items() if k not in ('data_url', 'text')} for row in rows]


def files_for(flow, path):
    """仅从会话附件表解析引用，忽略变量中的外部链接、文件路径和伪造内容。"""
    rows = flow.resolve(path) or []
    if not isinstance(rows, list) or len(rows) > 100:
        raise ValidationError('附件变量必须是文件列表')
    for item in rows:
        key = str(item.get('id') or item.get('file_id')) if isinstance(item, dict) else None
        if key not in flow.files:
            raise ValidationError('附件不属于当前会话或已失效')
        yield flow.files[key]


def generated(flow, content, mime):
    """生成文件沿用会话上传的归属控制，保留短期内容供后续节点使用。"""
    from ..attachments import save_generated_file

    suffix = mimetypes.guess_extension(mime) or '.bin'
    row = save_generated_file(flow.chat_id, content, 'generated' + suffix, mime)
    flow.data.setdefault('generated_files', []).append(row)
    encoded = base64.b64encode(content).decode('ascii')
    flow.files[str(row['id'])] = {**row, 'data_url': f'data:{mime};base64,{encoded}'}
    return row


def image_messages(flow, messages, path):
    """将会话内图像与问题一起发送给视觉模型。"""
    content = [{'type': 'text', 'text': messages[-1]['content']}]
    for row in files_for(flow, path):
        source = row.get('data_url') or row.get('url', '')
        if not source.startswith(('data:image/', 'https://', 'http://')):
            raise ValidationError('视觉模型只能使用图片附件')
        content.append({'type': 'image_url', 'image_url': {'url': source}})
    messages[-1]['content'] = content


def create_images(flow, model, data, history):
    """生成模型可返回远程图片链接或内嵌图片；后者先写入会话附件。"""
    prompt = flow.render(data['prompt'])
    context = '\n'.join(row['question'] for row in history)
    full = f'{context}\n{prompt}' if context else prompt
    negative = flow.render(data.get('negative_prompt')) or None
    rows = []
    for url in providers.generate_image(model, full, data.get('model_params_setting'), negative_prompt=negative):
        if url.startswith('data:image/'):
            header, payload = url.split(',', 1)
            mime = header.split(';', 1)[0][5:]
            if mime not in ('image/png', 'image/jpeg', 'image/webp', 'image/gif'):
                raise ValidationError('不支持的图片格式')
            row = generated(flow, base64.b64decode(payload, validate=True), mime)
        elif urlsplit(url).scheme in ('http', 'https') and urlsplit(url).netloc:
            # 供应商临时链接直接返回，服务端不再访问外部地址。
            key = 'image-' + str(len(flow.files))
            row = flow.files[key] = {'id': key, 'name': '生成图片', 'url': url}
        else:
            raise ValidationError('图片地址无效')
        rows.append(row)
    answer = '\n'.join('![生成图片](' + row['url'] + ')' for row in rows)
    return {'question': prompt, 'answer': answer, 'image_list': rows, 'result': rows}


def document_text(flow, data):
    """合并已解析的文档，保留文件名以区分引用来源。"""
    rows = files_for(flow, data['document_list'])
    text = '\n\n---\n\n'.join('### ' + row['name'] + '\n' + row.get('text', '') for row in rows)
    if len(text) > 1024000:
        raise ValidationError('文档正文超出工作流长度限制')
    return {'content': text, 'result': text}


def transcribe(flow, data):
    """按输入文件顺序合并每条录音的识别结果。"""
    model = flow.plan.models[data['stt_model_id']]
    answers = []
    for row in files_for(flow, data['audio_list']):
        url = row.get('data_url', '')
        if not url.startswith(('data:audio/', 'data:video/')):
            raise ValidationError('录音格式不正确')
        audio = base64.b64decode(url.split(',', 1)[1], validate=True)
        answers.append(providers.speech_to_text(model, audio, row['name']))
    text = '\n'.join(answers)
    return {'answer': text, 'result': text, 'content': answers}


def synthesize(flow, data):
    """生成音频附件，供后续节点引用或客户端播放。"""
    model = flow.plan.models[data['tts_model_id']]
    text = flow.resolve(data['content_list'])
    if not isinstance(text, str) or not 0 < len(text) <= 10240:
        raise ValidationError('语音合成文本长度应在 1 至 10240 字符之间')
    content = providers.text_to_speech(model, text, data.get('model_params_setting'))
    row = generated(flow, content, 'audio/mpeg')
    return {'answer': '[播放语音](' + row['url'] + ')', 'content': text, 'result': [row]}
