"""附件处理复用本地文档解析与编码，不调用云端 API，不写公共索引。"""
import asyncio
import uuid
from pathlib import Path
from backend.core.jobs.celery_app import app
from backend.core.infrastructure.operation_lock import operation_lock, OperationBusy
from backend.models.database import async_session
from backend.models.attachments import ConversationAttachment
import backend.models.conversations  # noqa: F401；独立 worker 也需注册附件外键依赖。


def parse_attachment(row):
    from backend.core.documents.pdf_parser import parse_document
    from backend.core.documents.article_splitter import split_articles
    from backend.core.documents.regulation_parser import parse_regulation
    from backend.core.retrieval import embedder
    from backend.core.conversations.conversation_attachments import MAX_ATTACHMENT_CHUNKS
    pages = parse_document(row.file_path, Path(row.filename).suffix.lower())
    parsed = parse_regulation(pages)
    if parsed["quality"]["blocking_errors"]:
        raise ValueError("；".join(parsed["quality"]["blocking_errors"]))
    chunks = split_articles(pages, str(row.id), row.filename, parsed=parsed)
    if not chunks:
        raise ValueError("附件未提取到可检索正文，请检查文件是否为空白或损坏")
    chunks = embedder.prepare_embedding_chunks(chunks)
    if len(chunks) > MAX_ATTACHMENT_CHUNKS:
        raise ValueError(f"附件内容过多，单个附件最多 {MAX_ATTACHMENT_CHUNKS} 个片段，请拆分文件")
    vectors = embedder.embed_texts_batch([chunk["embedding_text"] for chunk in chunks])
    return [{**chunk, "vector": vector} for chunk, vector in zip(chunks, vectors)], embedder.embedding_manifest()


@app.task(name="backend.core.attachment_tasks.process_attachment", bind=True, max_retries=30, default_retry_delay=2)
def process_attachment(self, conv_id, attachment_id):
    async def process():
        async with operation_lock("conversation", conv_id, shared=True):
            async with operation_lock("attachment", attachment_id):
                async with async_session() as db:
                    row = await db.get(ConversationAttachment, uuid.UUID(attachment_id))
                    if row is None or str(row.conversation_id) != conv_id or row.status == "done":
                        return
                    row.status = "processing"
                    row.error_message = None
                    await db.commit()
                    try:
                        # Celery 单进程内串行调用 PyMuPDF，与网页预览在不同进程。
                        row.chunks, row.embedding = parse_attachment(row)
                        row.status = "done"
                    except Exception as exc:
                        import logging
                        from backend.core.documents.document_errors import public_document_error
                        logging.getLogger('omnimind').exception('附件处理失败 attachment_id=%s', attachment_id)
                        row.status = "failed"
                        row.error_message = public_document_error(exc)
                        row.chunks = []
                    await db.commit()
    try:
        asyncio.run(process())
    except OperationBusy as exc:
        raise self.retry(exc=exc)
