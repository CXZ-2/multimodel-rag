from pymilvus import (
    connections,
    Collection,
    CollectionSchema,
    FieldSchema,
    DataType,
    utility,
)
from backend.config import settings
from backend.core.infrastructure.redis_client import mark_text_index_changed
import json

TEXT_COLLECTION = settings.TEXT_COLLECTION_NAME
IMAGE_COLLECTION = "image_collection_v2"
MEMORY_COLLECTION = "memory_collection"

_connected = False


def connect():
    global _connected
    if not _connected:
        connections.connect(host=settings.MILVUS_HOST, port=settings.MILVUS_PORT)
        _connected = True


def create_collections(dim: int = 512):
    """创建文本和图片向量集合"""
    connect()

    # 文本集合
    if not utility.has_collection(TEXT_COLLECTION):
        fields = [
            FieldSchema(name="id", dtype=DataType.VARCHAR, max_length=160, is_primary=True, auto_id=False),
            FieldSchema(name="doc_id", dtype=DataType.VARCHAR, max_length=64),
            FieldSchema(name="generation", dtype=DataType.INT64),
            FieldSchema(name="text", dtype=DataType.VARCHAR, max_length=65535),
            FieldSchema(name="page", dtype=DataType.INT64),
            FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=dim),
        ]
        schema = CollectionSchema(fields)
        col = Collection(TEXT_COLLECTION, schema)
        col.create_index("embedding", {
            "index_type": "IVF_FLAT",
            "metric_type": "COSINE",
            "params": {"nlist": 128},
        })

    # 图片集合
    if not utility.has_collection(IMAGE_COLLECTION):
        fields = [
            FieldSchema(name="id", dtype=DataType.VARCHAR, max_length=160, is_primary=True, auto_id=False),
            FieldSchema(name="doc_id", dtype=DataType.VARCHAR, max_length=64),
            FieldSchema(name="generation", dtype=DataType.INT64),
            FieldSchema(name="image_path", dtype=DataType.VARCHAR, max_length=512),
            FieldSchema(name="page", dtype=DataType.INT64),
            FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=dim),
        ]
        schema = CollectionSchema(fields)
        col = Collection(IMAGE_COLLECTION, schema)
        col.create_index("embedding", {
            "index_type": "IVF_FLAT",
            "metric_type": "COSINE",
            "params": {"nlist": 128},
        })

    # memory_collection
    if not utility.has_collection(MEMORY_COLLECTION):
        mem_fields = [
            FieldSchema(name="id", dtype=DataType.INT64, is_primary=True, auto_id=True),
            FieldSchema(name="memory_text", dtype=DataType.VARCHAR, max_length=65535),
            FieldSchema(name="memory_type", dtype=DataType.VARCHAR, max_length=32),
            FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=dim),
        ]
        mem_schema = CollectionSchema(mem_fields)
        mem_col = Collection(MEMORY_COLLECTION, mem_schema)
        mem_col.create_index("embedding", {
            "index_type": "IVF_FLAT",
            "metric_type": "COSINE",
            "params": {"nlist": 128},
        })

    # 加载集合到内存
    for name in [TEXT_COLLECTION, IMAGE_COLLECTION]:
        if utility.has_collection(name):
            Collection(name).load()


def insert_texts(doc_id: str, chunks: list[dict], embeddings: list[list[float]]):
    """插入文本数据"""
    connect()
    col = Collection(TEXT_COLLECTION)
    if not chunks:
        return
    if len(chunks) != len(embeddings):
        raise ValueError("片段数量与向量数量不一致")
    if "chunk_id" not in chunks[0]:
        # 兼容既有网页/视频入口，其文字也保存统一片段身份。
        from backend.core.documents.article_splitter import split_articles
        normalized = []
        for index, c in enumerate(chunks):
            item = split_articles([c], doc_id, f"{doc_id}.txt", metadata={})
            if len(item) != 1:
                raise ValueError("旧入口片段过长，请先进行条例及 tokenizer 分块")
            item[0]["chunk_id"] = f"{doc_id}:legacy:{index}"
            normalized.append(item[0])
        chunks = normalized
    from backend.core.retrieval.chunk_store import save_chunks
    save_chunks(doc_id, chunks)
    data = [{"id": c["chunk_id"], "doc_id": doc_id, "generation": c.get("generation", 1),
             "text": c["text"], "page": c.get("page", 1), "embedding": e}
            for c, e in zip(chunks, embeddings)]
    col.upsert(data)
    col.flush()
    mark_text_index_changed()


def read_text_chunks() -> list[dict]:
    """分批读取真实入库文字，供各进程构建相同的 BM25 语料。"""
    from backend.core.retrieval.chunk_store import active_chunks
    from backend.core.retrieval.index_state import state
    name = state().get("text", TEXT_COLLECTION)
    if name == TEXT_COLLECTION:
        return active_chunks()
    connect()
    Collection(name).load()
    iterator = Collection(name).query_iterator(batch_size=1000, expr="id >= 0",
                        output_fields=["doc_id", "text", "page"], consistency_level="Strong")
    items = []
    try:
        while True:
            batch = iterator.next()
            if not batch:
                break
            items.extend({**r, "type": "text"} for r in batch)
    finally:
        iterator.close()
    from backend.core.retrieval.chunk_store import filter_image_hits
    return filter_image_hits(items)


def insert_images(doc_id: str, images: list[dict], embeddings: list[list[float]], generation: int = 1):
    """插入图片数据"""
    connect()
    col = Collection(IMAGE_COLLECTION)
    import hashlib
    if len(images) != len(embeddings):
        raise ValueError("图片数量与向量数量不一致")
    data = [{"id": hashlib.sha256(f"{doc_id}:{generation}:{i['page']}:{i['path']}".encode()).hexdigest(),
             "doc_id": doc_id, "generation": generation, "image_path": i["path"], "page": i["page"], "embedding": e}
            for i, e in zip(images, embeddings)]
    if data:
        col.upsert(data)
    col.flush()


def verify_text_chunks(doc_id: str, generation: int, chunk_ids: list[str]):
    connect()
    iterator = Collection(TEXT_COLLECTION).query_iterator(batch_size=500,
               expr=f"doc_id == {json.dumps(doc_id)} && generation == {int(generation)}",
               output_fields=["id"], consistency_level="Strong")
    actual = set()
    try:
        while True:
            rows = iterator.next()
            if not rows:
                break
            actual.update(r["id"] for r in rows)
    finally:
        iterator.close()
    if actual != set(chunk_ids):
        raise RuntimeError("向量写入核验失败，新版本未启用")


def search_text(query_embedding: list[float], top_k: int = 5) -> list[dict]:
    """文本向量检索"""
    connect()
    from backend.core.retrieval.index_state import state
    name = state().get("text", TEXT_COLLECTION)
    col = Collection(name)
    from backend.core.retrieval.index_state import same_embedding
    indexed_model = state().get("embedding")
    if indexed_model:
        from backend.core.retrieval.embedder import embedding_manifest
        if not same_embedding(indexed_model, embedding_manifest()):
            raise ValueError("本地编码模型版本与有效索引不一致，请先重建索引")
    col.load()
    results = col.search(
        data=[query_embedding],
        anns_field="embedding",
        param={"metric_type": "COSINE", "params": {"nprobe": 16}},
        limit=top_k,
        output_fields=["text", "page", "doc_id", "id"] + (["generation"] if name == TEXT_COLLECTION else []),
        consistency_level="Strong",
    )
    hits = []
    for hit in results[0]:
        hits.append({
            "type": "text",
            "chunk_id": hit.entity.get("id"),
            "text": hit.entity.get("text"),
            "page": hit.entity.get("page"),
            "doc_id": hit.entity.get("doc_id"),
            "score": hit.score,
        })
    from backend.core.retrieval.chunk_store import enrich_hits, filter_image_hits
    if name != TEXT_COLLECTION:
        for hit in hits:
            hit.pop("chunk_id", None)
            hit["metadata"] = {"split_strategy": "legacy", "notice": "旧索引，待条例分割迁移"}
        return filter_image_hits(hits)
    return enrich_hits(hits)


def search_image(query_embedding: list[float], top_k: int = 5) -> list[dict]:
    """图片向量检索"""
    connect()
    from backend.core.retrieval.index_state import state
    name = state().get("image", IMAGE_COLLECTION)
    col = Collection(name)
    col.load()
    results = col.search(
        data=[query_embedding],
        anns_field="embedding",
        param={"metric_type": "COSINE", "params": {"nprobe": 16}},
        limit=top_k,
        output_fields=["image_path", "page", "doc_id"] + (["generation"] if name == IMAGE_COLLECTION else []),
        consistency_level="Strong",
    )
    hits = []
    for hit in results[0]:
        hits.append({
            "type": "image",
            "image_path": hit.entity.get("image_path"),
            "generation": hit.entity.get("generation") if name == IMAGE_COLLECTION else None,
            "page": hit.entity.get("page"),
            "doc_id": hit.entity.get("doc_id"),
            "score": hit.score,
        })
    from backend.core.retrieval.chunk_store import filter_image_hits
    return filter_image_hits(hits)


def insert_memories(memories: list[dict], embeddings: list[list[float]]) -> list[int]:
    """插入长期记忆到 memory_collection"""
    connect()
    col = Collection(MEMORY_COLLECTION)
    data = [
        [m["content"] for m in memories],
        [m.get("memory_type", "fact") for m in memories],
        embeddings,
    ]
    ids = col.insert(data).primary_keys
    col.flush()
    return ids


def search_memories(query_embedding: list[float], top_k: int = 3) -> list[dict]:
    """语义检索相关记忆"""
    connect()
    col = Collection(MEMORY_COLLECTION)
    results = col.search(
        data=[query_embedding],
        anns_field="embedding",
        param={"metric_type": "COSINE", "params": {"nprobe": 16}},
        limit=top_k,
        output_fields=["memory_text", "memory_type"],
    )
    hits = []
    for hit in results[0]:
        hits.append({
            "content": hit.entity.get("memory_text"),
            "type": hit.entity.get("memory_type"),
            "score": hit.score,
        })
    return hits


def delete_collection(collection_id: str, generation: int | None = None):
    """删除集合"""
    connect()
    for name in dict.fromkeys([TEXT_COLLECTION, "text_collection", IMAGE_COLLECTION, "image_collection"]):
        if utility.has_collection(name):
            col = Collection(name)
            expression = f'doc_id == {json.dumps(collection_id)}'
            if generation is not None:
                if name not in (TEXT_COLLECTION, IMAGE_COLLECTION):
                    continue
                expression += f" && generation == {int(generation)}"
            # 重启后任务可能早于 API 启动；删除及残留查询都要求集合已加载。
            col.load()
            col.delete(expression)
            col.flush()
            if col.query(expression, output_fields=["id"], limit=1, consistency_level="Strong"):
                raise RuntimeError("删除后仍有向量残留，请重试")
    from backend.core.retrieval.chunk_store import delete_chunks
    delete_chunks(collection_id, generation)
    mark_text_index_changed()
