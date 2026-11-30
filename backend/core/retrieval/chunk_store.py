"""PostgreSQL 保存片段；检索只返回有效、已完成文档的当前处理版本。"""
import uuid
from sqlalchemy import select, delete, or_, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from backend.models.database import sync_engine
from backend.models.documents import Document, DocumentChunk, DocumentParse


def business_scope():
    """历史停用类型仍保留存储，但不参与当前条例检索。"""
    return (Document.source_type != "crawled") & or_(
        func.lower(Document.filename).endswith(".pdf"), func.lower(Document.filename).endswith(".docx"))


def save_chunks(doc_id: str, chunks: list[dict]):
    with Session(sync_engine) as db:
        for c in chunks:
            values = dict(chunk_id=c["chunk_id"], doc_id=uuid.UUID(doc_id), generation=c.get("generation", 1),
                          article_id=c["article_id"], text=c["text"], article_text=c.get("article_text", c["text"]),
                          page=c.get("page", 1), chunk_metadata=c.get("metadata", {}))
            stmt = insert(DocumentChunk).values(**values)
            db.execute(stmt.on_conflict_do_update(index_elements=[DocumentChunk.chunk_id], set_=values))
        db.commit()


def save_parse_result(doc_id: str, generation: int, parsed: dict, metadata: dict | None = None):
    values = {"doc_id": uuid.UUID(doc_id), "generation": generation, "full_text": parsed["full_text"],
              "structure": {"raw_pages": parsed["raw_pages"], "blocks": parsed["blocks"],
                            **({"metadata_snapshot": metadata} if metadata is not None else {})}, "quality": parsed["quality"]}
    with Session(sync_engine) as db:
        stmt = insert(DocumentParse).values(**values)
        db.execute(stmt.on_conflict_do_update(index_elements=[DocumentParse.doc_id, DocumentParse.generation], set_=values))
        db.commit()


def _item(c):
    return {"type": "text", "chunk_id": c.chunk_id, "doc_id": str(c.doc_id), "generation": c.generation,
            "text": c.text, "page": c.page, "metadata": c.chunk_metadata, "article_id": c.article_id}


def active_chunks(chunk_ids: list[str] | None = None) -> list[dict]:
    stmt = select(DocumentChunk).join(Document, Document.id == DocumentChunk.doc_id).where(
        Document.status.notin_(["deleting", "delete_failed"]), DocumentChunk.generation == Document.active_generation,
        business_scope())
    if chunk_ids is not None:
        if not chunk_ids:
            return []
        stmt = stmt.where(DocumentChunk.chunk_id.in_(chunk_ids))
    with Session(sync_engine) as db:
        return [_item(c) for c in db.scalars(stmt).all()]


def enrich_hits(hits: list[dict]) -> list[dict]:
    items = {c["chunk_id"]: c for c in active_chunks([h["chunk_id"] for h in hits])}
    return [{**h, **items[h["chunk_id"]]} for h in hits if h["chunk_id"] in items]


def delete_chunks(doc_id: str, generation: int | None = None):
    stmt = delete(DocumentChunk).where(DocumentChunk.doc_id == uuid.UUID(doc_id))
    parsed_stmt = delete(DocumentParse).where(DocumentParse.doc_id == uuid.UUID(doc_id))
    if generation is not None:
        stmt = stmt.where(DocumentChunk.generation == generation)
        parsed_stmt = parsed_stmt.where(DocumentParse.generation == generation)
    with Session(sync_engine) as db:
        db.execute(stmt)
        db.execute(parsed_stmt)
        db.commit()


def filter_image_hits(hits: list[dict]) -> list[dict]:
    if not hits:
        return []
    ids = {uuid.UUID(h["doc_id"]) for h in hits}
    with Session(sync_engine) as db:
        docs = {str(d.id): d for d in db.scalars(select(Document).where(Document.id.in_(ids),
                                    Document.status.notin_(["deleting", "delete_failed"]), business_scope(),
                                    (Document.status == "done") | (Document.active_generation != 0))).all()}
        return [h for h in hits if h["doc_id"] in docs and
                (h.get("generation") is None or h["generation"] == docs[h["doc_id"]].active_generation)]
