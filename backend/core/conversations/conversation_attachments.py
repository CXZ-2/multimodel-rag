"""少量会话补充资料：本地解析和编码，按会话加载后计算相似度。"""
from pathlib import Path
import shutil
import uuid
from sqlalchemy import select
from backend.config import settings
from backend.models.attachments import ConversationAttachment

MAX_ATTACHMENTS = 10
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024
MAX_ATTACHMENT_CHUNKS = 2000


def attachment_directory(conv_id, attachment_id):
    root = (Path(settings.UPLOAD_DIR) / "conversation-attachments").resolve()
    return root / str(uuid.UUID(str(conv_id))) / str(uuid.UUID(str(attachment_id)))


def remove_attachment_files(row):
    directory = attachment_directory(row.conversation_id, row.id)
    # 只移除由本功能生成的 UUID 子目录，不触碰公共文档或任意 file_path。
    if Path(row.file_path).resolve().parent != directory:
        raise ValueError("附件路径异常，已停止删除，请检查存储路径")
    root = (Path(settings.UPLOAD_DIR) / "conversation-attachments").resolve()
    resolved = directory.resolve()
    if not resolved.is_relative_to(root) or resolved == root or resolved != directory:
        raise ValueError("附件目录异常，已停止删除")
    if directory.exists():
        shutil.rmtree(directory)


async def load_ready_attachments(db, conv_id, require_all=True):
    if not conv_id:
        return []
    rows = (await db.execute(select(ConversationAttachment).where(
        ConversationAttachment.conversation_id == uuid.UUID(str(conv_id))
    ).order_by(ConversationAttachment.created_at, ConversationAttachment.id))).scalars().all()
    unavailable = [row.filename for row in rows if row.status != "done"]
    if unavailable and require_all:
        raise ValueError("补充资料尚未就绪或处理失败：" + "、".join(unavailable) + "；请等待处理完成，或移除失败附件后发送")
    return rows


def rank_chunks(rows, query_vector, top_k=20):
    import numpy as np
    query = np.asarray(query_vector, dtype=float)
    candidates = []
    for row in rows:
        for chunk in row.chunks:
            vector = np.asarray(chunk["vector"], dtype=float)
            if vector.shape != query.shape:
                raise ValueError("附件编码模型与当前模型不一致，请移除并重新上传附件")
            score = float(np.dot(query, vector) / max(np.linalg.norm(query) * np.linalg.norm(vector), 1e-12))
            candidates.append({**{k: v for k, v in chunk.items() if k not in ("vector", "embedding_text")},
                "type": "text", "doc_id": str(row.id), "doc_name": row.filename, "score": score,
                "metadata": {**chunk.get("metadata", {}), "source_scope": "conversation_attachment", "source_file": row.filename}})
    return sorted(candidates, key=lambda item: item["score"], reverse=True)[:top_k]


def search_attachments(rows, question, top_k=20):
    from backend.core.retrieval import embedder
    manifest = embedder.embedding_manifest()
    for row in rows:
        if any(row.embedding.get(key) != manifest.get(key) for key in ("model", "revision", "dimension", "text_template")):
            raise ValueError("附件编码模型已变更，请移除并重新上传附件")
    return rank_chunks(rows, embedder.embed_text(question), top_k)


async def cleanup_conversation_attachments(db, conv_id):
    rows = (await db.execute(select(ConversationAttachment).where(
        ConversationAttachment.conversation_id == uuid.UUID(str(conv_id))
    ))).scalars().all()
    for row in rows:
        remove_attachment_files(row)
        await db.delete(row)
