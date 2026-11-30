"""Redis 客户端 — 答案缓存 + 共享连接"""
import json
import hashlib
import redis
from backend.config import settings

CACHE_DB = 1
CACHE_TTL = 3600  # 1 小时

_client = None


def get_client() -> redis.Redis:
    global _client
    if _client is None:
        url = settings.REDIS_URL
        if "/0" in url:
            url = url.replace("/0", f"/{CACHE_DB}")
        _client = redis.from_url(url, decode_responses=True)
    return _client


def cache_key(question: str) -> str:
    return f"qa:ordinance-v1:{hashlib.md5(question.strip().encode()).hexdigest()}"


def get_cached(question: str) -> dict | None:
    try:
        raw = get_client().get(cache_key(question))
        return json.loads(raw) if raw else None
    except Exception:
        return None


def set_cache(question: str, answer: str, sources: list[dict], agent: str, answer_quality: dict | None = None):
    try:
        get_client().setex(
            cache_key(question),
            CACHE_TTL,
            json.dumps({
                "answer": answer,
                "sources": sources,
                "agent": agent,
                "answer_quality": answer_quality or {},
            }, ensure_ascii=False),
        )
    except Exception:
        pass


def clear_cache():
    try:
        client = get_client()
        for key in client.scan_iter(match="qa:*"):
            client.delete(key)
    except Exception:
        pass


def mark_text_index_changed():
    """让所有 API/任务进程在下次检索时刷新关键词索引。"""
    try:
        get_client().incr("bm25:revision")
    except Exception:
        pass
    clear_cache()


# ── 短期记忆（会话窗口 + 摘要）──
SHORT_MEMORY_TTL = 86400  # 24 小时


def add_conversation_turn(conversation_id: str, role: str, content: str):
    """兼容入口追加一条原文消息，最多 20 条；正式问答采用完整窗口原子替换。"""
    try:
        r = get_client()
        key = f"conv:{conversation_id}"
        r.rpush(key, json.dumps({"role": role, "content": content}, ensure_ascii=False))
        r.ltrim(key, -20, -1)
        r.expire(key, SHORT_MEMORY_TTL)
    except Exception:
        pass


def get_conversation_window(conversation_id: str) -> list[dict]:
    """获取会话窗口中的最近对话"""
    try:
        raw = get_client().lrange(f"conv:{conversation_id}", 0, -1)
        return [json.loads(r) for r in raw] if raw else []
    except Exception:
        return []


def set_conversation_window(conversation_id: str, history: list[dict]):
    """完整轮次缓存原子替换，数据库始终是历史依据。"""
    try:
        pipe = get_client().pipeline(transaction=True)
        key = f"conv:{conversation_id}"
        pipe.delete(key)
        if history:
            pipe.rpush(key, *[json.dumps(m, ensure_ascii=False) for m in history[-20:]])
            pipe.expire(key, SHORT_MEMORY_TTL)
        pipe.execute()
    except Exception:
        pass


def get_conversation_summary(conversation_id: str) -> str | None:
    """获取 LLM 生成的会话摘要"""
    try:
        return get_client().get(f"conv_summary:{conversation_id}")
    except Exception:
        return None


def set_conversation_summary(conversation_id: str, summary: str):
    """设置会话摘要"""
    try:
        get_client().setex(f"conv_summary:{conversation_id}", SHORT_MEMORY_TTL, summary)
    except Exception:
        pass
