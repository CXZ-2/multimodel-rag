import httpx
import json as _json
import threading
from backend.config import settings

DASHSCOPE_BASE = "https://dashscope.aliyuncs.com/compatible-mode/v1"
API_KEY = settings.DASHSCOPE_API_KEY


class ModelResponseError(RuntimeError):
    """可向用户说明的模型响应异常，不包含请求正文或密钥。"""


def incomplete_message(reason):
    import logging
    logging.getLogger("omnimind").warning("模型未完整结束，finish_reason=%s", reason)
    description = {"length": "模型输出达到上限，回答被截断", "content_filter": "模型服务过滤了回答内容"}.get(reason, "模型未确认完整回答结束")
    return description + "；本轮未计入完整问答，可缩小问题范围后重试"


class StreamControl:
    """断连时关闭上游响应；锁在推进线程结束后释放。"""
    def __init__(self):
        self.cancelled = threading.Event()
        self.response = None
        self.client = None

    def attach_client(self, client):
        self.client = client
        if self.cancelled.is_set():
            client.close()

    def attach(self, response):
        self.response = response
        if self.cancelled.is_set():
            response.close()

    def cancel(self):
        self.cancelled.set()
        if self.response is not None:
            self.response.close()
        if self.client is not None:
            self.client.close()


from contextlib import contextmanager


@contextmanager
def _response_stream(headers, body, stream_control, deadline):
    if deadline is None:
        with httpx.stream('POST', f'{DASHSCOPE_BASE}/chat/completions', headers=headers, json=body, timeout=120) as response:
            yield response
    else:
        import time
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError('依据检查超时，未完成检查')
        with httpx.Client(timeout=remaining) as client:
            if stream_control:
                stream_control.attach_client(client)
                if stream_control.cancelled.is_set():
                    raise RuntimeError('回答已取消')
            with client.stream('POST', f'{DASHSCOPE_BASE}/chat/completions', headers=headers, json=body) as response:
                yield response


def build_messages(prompt: str = "", image_base64: str = None, messages: list[dict] | None = None, output_tokens: int | None = None) -> list[dict]:
    """保留角色历史，图片只附在当前提问；字节预算保守限制，不截断历史。"""
    result = [{"role": m["role"], "content": m["content"]} for m in messages] if messages is not None else [{"role": "user", "content": prompt}]
    text_size = sum(len(str(m.get("content", "")).encode("utf-8")) + 16 for m in result)
    # 对字节级 tokenizer，UTF-8 字节数是保守上界，另留角色开销、回答和图片预算。
    capacity = settings.VL_CONTEXT_TOKENS if image_base64 else settings.LLM_CONTEXT_TOKENS
    image_reserve = settings.VL_IMAGE_RESERVE_TOKENS if image_base64 else 0
    reserve = output_tokens if output_tokens is not None else settings.LLM_MAX_OUTPUT_TOKENS
    if text_size > min(settings.LLM_INPUT_MAX_BYTES, capacity - reserve - image_reserve):
        raise ValueError("历史与当前输入超出上下文预算，请缩短当前输入或开启新会话；完整历史未被截断")
    if image_base64:
        import base64
        from io import BytesIO
        from PIL import Image
        try:
            raw = base64.b64decode(image_base64, validate=True)
            if len(raw) > 4 * 1024 * 1024:
                raise ValueError("图片超过 4MB")
            with Image.open(BytesIO(raw)) as image:
                if image.width * image.height > 1024 * 1024:
                    raise ValueError("图片超过 1024×1024 像素预算，请缩小图片")
        except Exception as exc:
            raise ValueError("图片格式无效或超出输入预算，请使用不超过 4MB、总像素不超过 1048576 的图片") from exc
        current = result[-1]["content"]
        result[-1]["content"] = [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_base64}"}},
            {"type": "text", "text": current},
        ]
    return result


def _call_llm(prompt: str = "", image_base64: str = None, messages: list[dict] | None = None) -> str:
    """调用通义千问（OpenAI 兼容模式），有图片时自动切换 VL 模型"""
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    }

    model = settings.DASHSCOPE_VL_MODEL if image_base64 else settings.DASHSCOPE_MODEL
    body = {"model": model, "messages": build_messages(prompt, image_base64, messages), "max_tokens": settings.LLM_MAX_OUTPUT_TOKENS}
    if model.startswith("deepseek-v4"):
        body["enable_thinking"] = False
    resp = httpx.post(f"{DASHSCOPE_BASE}/chat/completions", headers=headers, json=body, timeout=60)
    if resp.status_code == 200:
        choice = resp.json()["choices"][0]
        if choice.get("finish_reason") != "stop" or not isinstance(choice["message"].get("content"), str) or not choice["message"]["content"].strip():
            raise ModelResponseError(incomplete_message(choice.get("finish_reason")))
        return choice["message"]["content"]
    else:
        raise ModelResponseError(f"模型调用失败 (code={resp.status_code})，请检查密钥、额度及模型配置")


def _call_llm_stream(prompt: str = "", image_base64: str = None, messages: list[dict] | None = None,
                     stream_control: StreamControl | None = None, output_tokens: int | None = None,
                     deadline: float | None = None):
    """流式调用通义千问"""
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    }

    model = settings.DASHSCOPE_VL_MODEL if image_base64 else settings.DASHSCOPE_MODEL
    limit = output_tokens if output_tokens is not None else settings.LLM_MAX_OUTPUT_TOKENS
    body = {"model": model, "messages": build_messages(prompt, image_base64, messages, output_tokens=limit), "stream": True,
            "max_tokens": limit}
    if model.startswith("deepseek-v4"):
        body["enable_thinking"] = False
    if stream_control and stream_control.cancelled.is_set():
        raise RuntimeError("回答已取消")
    with _response_stream(headers, body, stream_control, deadline) as resp:
        if stream_control:
            stream_control.attach(resp)
        if resp.status_code != 200:
            raise ModelResponseError(f"模型调用失败 (code={resp.status_code})，请检查模型服务状态")
        finished = False
        has_content = False
        for line in resp.iter_lines():
            if stream_control and stream_control.cancelled.is_set():
                raise RuntimeError("回答已取消")
            if line.startswith("data:"):
                data_str = line[len("data:"):].strip()
                if data_str == "[DONE]":
                    if not finished or not has_content:
                        raise ModelResponseError("模型未确认完整回答结束；本轮未计入完整问答")
                    return
                try:
                    data = _json.loads(data_str)
                except _json.JSONDecodeError:
                    continue
                if data.get("error"):
                    raise ModelResponseError("模型响应流返回错误；本轮未计入完整问答")
                choices = data.get("choices") or []
                if choices:
                    reason = choices[0].get("finish_reason")
                    if reason is not None:
                        import logging
                        logging.getLogger("omnimind").info("模型流结束，finish_reason=%s", reason)
                    if reason is not None and reason != "stop":
                        raise ModelResponseError(incomplete_message(reason))
                    finished = reason == "stop" or finished
                    token = choices[0].get("delta", {}).get("content", "")
                    if token:
                        has_content = bool(token.strip()) or has_content
                        yield token
        raise ModelResponseError("模型响应流提前中断；本轮未计入完整问答，可重试")
