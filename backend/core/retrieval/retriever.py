from backend.core.retrieval import embedder, vectorstore


def rrf_fusion(text_results: list[dict], image_results: list[dict], k: int = 60) -> list[dict]:
    """2 路 Reciprocal Rank Fusion（保留向后兼容）"""
    return rrf_fusion_3way(text_results, [], image_results, k=k)


def rrf_fusion_3way(vec_results: list[dict], bm25_results: list[dict],
                    img_results: list[dict], k: int = 60) -> list[dict]:
    """3 路 RRF 融合: 向量文本 + BM25 关键词 + 向量图片"""
    scores: dict[tuple, dict] = {}

    def add_results(results: list[dict], prefix: str):
        for rank, item in enumerate(results):
            # 同一片段合并，多文档和同页多图片必须保留独立身份。
            kind = "image" if item.get("image_path") else "text"
            content = item.get("image_path") if kind == "image" else item.get("text", "")
            dedup = (kind, item["chunk_id"]) if item.get("chunk_id") else (kind, item.get("doc_id", ""), item.get("page", 0), content)
            rrf = 1.0 / (k + rank + 1)
            if dedup in scores:
                scores[dedup]["rrf_score"] = scores[dedup]["rrf_score"] + rrf
            else:
                item_copy = dict(item)
                item_copy["rrf_score"] = rrf
                scores[dedup] = item_copy

    add_results(vec_results, "vec")
    add_results(bm25_results, "bm25")
    add_results(img_results, "img")

    sorted_items = sorted(scores.values(), key=lambda x: x["rrf_score"], reverse=True)
    return sorted_items


def hybrid_search(question: str, image_base64: str = None, top_k: int = 5) -> list[dict]:
    """条例混合检索：文字向量与 BM25 两路融合，保留旧索引可见性过滤。"""
    if image_base64:
        raise ValueError("图片检索功能已停用，请上传 PDF 或 Word 后提问")
    # 多路检索时扩大候选池
    pool_size = top_k * 3

    # 1. 向量文本检索
    text_embedding = embedder.embed_text(question)
    vec_results = vectorstore.search_text(text_embedding, pool_size)

    # 2. BM25 关键词检索
    from backend.core.retrieval.bm25_index import search as bm25_search
    bm25_results = bm25_search(question, pool_size)
    from backend.core.retrieval.chunk_store import enrich_hits, filter_image_hits
    modern = [r for r in bm25_results if r.get("chunk_id")]
    legacy = [r for r in bm25_results if not r.get("chunk_id")]
    bm25_results = enrich_hits(modern) + filter_image_hits(legacy)

    # 标记来源
    for r in vec_results:
        r["source"] = "vector"
    for r in bm25_results:
        r["source"] = "bm25"

    return rrf_fusion_3way(vec_results, bm25_results, [])[:top_k]


def image_only_search(image_base64: str, top_k: int = 10) -> list[dict]:
    raise ValueError("图片检索功能已停用")
