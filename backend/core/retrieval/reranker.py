"""Cross-Encoder 语义重排序 — BGE-Reranker v2 M3，失败时回退到 2-gram"""
import os
import re
import threading
from backend.core.documents.article_splitter import retrieval_text

_model = None
_tried = False
_load_lock = threading.Lock()


def _tokenize(text: str) -> set[str]:
    """中文 2-gram 分词"""
    chars = re.findall(r'[一-鿿]+', text)
    words: set[str] = set()
    for seg in chars:
        for i in range(len(seg) - 1):
            words.add(seg[i:i+2])
        if len(seg) >= 2:
            words.add(seg)
    en_words = re.findall(r'[a-zA-Z0-9]{2,}', text)
    words.update(w.lower() for w in en_words)
    return words


def _get_model():
    global _model, _tried
    with _load_lock:
        _load_model()


def _load_model():
    global _model, _tried
    if _model is not None or _tried:
        return
    _tried = True
    try:
        from sentence_transformers import CrossEncoder
        from backend.core.retrieval.embedder import local_model_path
        _model = CrossEncoder(
            local_model_path("BAAI/bge-reranker-v2-m3"),
            max_length=512,
            device="cpu",
            local_files_only=True,
        )
    except Exception:
        pass


def rerank(query: str, results: list[dict], top_k: int = 5) -> list[dict]:
    if not results:
        return results

    text_items = [r for r in results if r.get("type") != "image" and r.get("text")]
    image_items = [r for r in results if r.get("type") == "image" or not r.get("text")]

    if not text_items:
        return image_items[:top_k]

    # 尝试加载模型
    _get_model()

    if _model is None:
        # 2-gram 混合评分回退
        query_tokens = _tokenize(query)
        scored = []
        if query_tokens:
            for r in text_items:
                chunk_tokens = _tokenize(retrieval_text(r))
                if chunk_tokens:
                    overlap = len(query_tokens & chunk_tokens) / len(query_tokens)
                    hybrid = 0.6 * r.get("score", 0) + 0.4 * overlap
                else:
                    hybrid = r.get("score", 0)
                r["score"] = hybrid
                scored.append((hybrid, r))
        else:
            scored = [(r.get("score", 0), r) for r in text_items]
    else:
        # Cross-Encoder 精排
        pairs = []
        owners = []
        limit = _model.max_length or 512
        if len(_model.tokenizer(query, "", truncation=False)["input_ids"]) >= limit:
            raise ValueError("问题超过本地重排输入预算，请缩短问题")
        for owner, result in enumerate(text_items):
            remaining = retrieval_text(result)
            while remaining:
                low, high = 1, len(remaining)
                while low <= high:
                    middle = (low + high) // 2
                    if len(_model.tokenizer(query, remaining[:middle], truncation=False)["input_ids"]) <= limit:
                        low = middle + 1
                    else:
                        high = middle - 1
                if high < 1:
                    raise ValueError("重排无法容纳片段，请缩短问题")
                pairs.append((query, remaining[:high]))
                owners.append(owner)
                remaining = remaining[high:]
        scores = _model.predict(pairs, show_progress_bar=False)
        best = {}
        for owner, score in zip(owners, scores):
            best[owner] = max(best.get(owner, float("-inf")), float(score))
        scored = []
        for i, r in enumerate(text_items):
            r["score"] = best[i]
            scored.append((best[i], r))

    for r in image_items:
        scored.append((r.get("score", 0), r))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in scored[:top_k]]
