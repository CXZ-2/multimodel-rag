import os
import logging
from backend.core.jobs.celery_app import app
from backend.core.documents.cleaning import clean_document_pages
from backend.core.documents import pdf_parser, image_extractor, ocr_engine
from backend.core.retrieval import embedder, vectorstore
from backend.core.infrastructure import redis_client

from sqlalchemy import update
from backend.models.database import async_session
from backend.models.documents import Document
from backend.core.infrastructure.operation_lock import operation_lock, OperationBusy


async def _update_doc_status(doc_id: str, **kwargs):
    async with async_session() as db:
        stmt = update(Document).where(Document.id == doc_id,
                                      Document.status.notin_(["deleting", "delete_failed"])).values(**kwargs)
        result = await db.execute(stmt)
        if result.rowcount == 0:
            raise ValueError("文档已不存在或正在删除，处理已停止")
        await db.commit()


async def _task_document(doc_id):
    async with async_session() as db:
        return await db.get(Document, doc_id)


def _run_document_task(doc_id: str, coroutine, generation: int = 1, migration: bool = False):
    """锁覆盖检查、入库和失败清理；旧任务不触碰新版数据。"""
    import asyncio
    async def managed():
        from contextlib import AsyncExitStack
        try:
            async with AsyncExitStack() as stack:
                if not migration:
                    await stack.enter_async_context(operation_lock("index", "migration", shared=True))
                await stack.enter_async_context(operation_lock("document", str(doc_id)))
                doc = await _task_document(doc_id)
                if doc is None or doc.generation != generation or doc.status in ("done", "deleting", "delete_failed"):
                    coroutine.close()
                    return
                try:
                    # 重试前清理上次半成品；锁内不会和删除或新版任务交错。
                    vectorstore.delete_collection(str(doc_id), generation)
                    return await coroutine
                except Exception as exc:
                    from backend.core.documents.document_errors import public_document_error
                    logging.getLogger('omnimind').exception('文档处理失败 doc_id=%s generation=%s', doc_id, generation)
                    try:
                        await _update_doc_status(str(doc_id), status="failed", error_message=public_document_error(exc))
                    except Exception:
                        logging.getLogger("omnimind").exception("记录文档失败状态失败: %s", doc_id)
                    try:
                        vectorstore.delete_collection(str(doc_id), generation)
                    except Exception:
                        logging.getLogger("omnimind").exception("清理失败文档索引失败: %s", doc_id)
                    raise
        except OperationBusy:
            coroutine.close()
            raise
        finally:
            coroutine.close()
    result = asyncio.run(managed())
    redis_client.mark_text_index_changed()
    return result


def _load_bm25_on_startup():
    """启动时从所有 done 文档加载 BM25 索引"""
    import asyncio

    async def _load():
        from backend.models.database import async_session
        from backend.models.documents import Document
        from backend.core.retrieval.bm25_index import build_index
        from backend.core.documents.pdf_parser import split_text
        from sqlalchemy import select

        all_chunks = []
        async with async_session() as db:
            rows = await db.execute(
                select(Document).where(Document.status == "done")
            )
            docs = rows.scalars().all()

        for doc in docs:
            # 爬取文档: 从 Milvus 取不到正文，跳过（下次爬取时增量加入）
            if doc.source_type == "crawled":
                continue
            fpath = doc.file_path
            if not fpath or not os.path.exists(fpath):
                continue
            try:
                ext = os.path.splitext(fpath)[1].lower()
                from backend.core.documents.pdf_parser import parse_document
                pages = parse_document(fpath, ext)
                chunks = split_text(pages)
                for c in chunks:
                    c["doc_id"] = str(doc.id)
                all_chunks.extend(chunks)
            except Exception:
                continue

        build_index(all_chunks)

    asyncio.run(_load())


def _add_to_bm25(doc_id: str, pdf_path: str):
    """增量添加文档 chunk 到 BM25 索引（文件解析）"""
    try:
        ext = os.path.splitext(pdf_path)[1].lower()
        from backend.core.documents.pdf_parser import parse_document, split_text
        from backend.core.retrieval.bm25_index import add_chunks
        pages = parse_document(pdf_path, ext)
        chunks = split_text(pages)
        for c in chunks:
            c["doc_id"] = str(doc_id)
        add_chunks(chunks)
    except Exception:
        pass


def _add_text_to_bm25(doc_id: str, text: str):
    """增量添加文本 chunk 到 BM25 索引（纯文本，用于爬取文档）"""
    try:
        from backend.core.documents.pdf_parser import split_text
        from backend.core.retrieval.bm25_index import add_chunks
        pages = [{"page": 1, "text": text}]
        chunks = split_text(pages)
        for c in chunks:
            c["doc_id"] = str(doc_id)
        add_chunks(chunks)
    except Exception:
        pass


@app.task(name="backend.core.tasks.process_document", bind=True, max_retries=3, default_retry_delay=60)
def process_document(self, doc_id: str, pdf_path: str, generation: int = 1, migration: bool = False):
    async def _process():
        from backend.core.documents.article_splitter import split_articles
        from backend.core.documents.regulation_parser import parse_regulation
        from backend.core.retrieval.chunk_store import save_parse_result
        ext = os.path.splitext(pdf_path)[1].lower()
        if ext not in (".pdf", ".docx"):
            raise ValueError("当前仅支持 PDF 和 Word .docx，历史资料不再重新入库")
        await _update_doc_status(str(doc_id), status="cleaning", error_message=None)
        pages = pdf_parser.parse_document(pdf_path, ext)
        parsed = parse_regulation(pages)
        report_dict = {"headers_removed": parsed["quality"]["noise_removed"],
                       "noise_removed": parsed["quality"]["noise_removed"], "paragraphs_merged": 0, "duplicates_found": 0,
                       "toc_lines": parsed["quality"]["toc_lines"], "article_count": parsed["quality"]["article_count"]}
        report_dict["ocr_pages"] = sum(p.get("extraction_method") == "ocr" for p in pages)
        if not any(p.get("text", "").strip() for p in pages):
            raise ValueError("未提取到可检索正文，请检查文件是否为空白、损坏或扫描内容不可读")
        if parsed["quality"]["blocking_errors"]:
            raise ValueError("；".join(parsed["quality"]["blocking_errors"]))
        doc = await _task_document(doc_id)
        metadata = {**(doc.index_metadata or {}), "uploaded_at": doc.uploaded_at.isoformat(), "source_url": doc.source_url}
        chunks = split_articles(pages, str(doc_id), doc.filename, generation=generation, metadata=metadata,
                                source_type=ext.lstrip("."), parsed=parsed)
        if not chunks:
            raise ValueError("未识别可检索正文，章节标题和目录不计为入库完成")
        save_parse_result(str(doc_id), generation, parsed, metadata=metadata)
        await _update_doc_status(str(doc_id), status="embedding")
        chunks = embedder.prepare_embedding_chunks(chunks)
        manifest = embedder.embedding_manifest()
        if not migration:
            from backend.core.retrieval.index_state import register_embedding
            await register_embedding(manifest)
        await _update_doc_status(str(doc_id), status="indexing")
        embeddings = embedder.embed_texts_batch([c["embedding_text"] for c in chunks])
        vectorstore.insert_texts(str(doc_id), chunks, embeddings)
        vectorstore.verify_text_chunks(str(doc_id), generation, [c["chunk_id"] for c in chunks])
        await _update_doc_status(str(doc_id), status="done", active_generation=generation, text_chunks=len(chunks), image_count=0,
                                 cleaning_report=report_dict,
                                 index_metadata={**(doc.index_metadata or {}), "embedding": manifest,
                                                 "parsing_quality": parsed["quality"]})
    try:
        return _run_document_task(doc_id, _process(), generation, migration)
    except OperationBusy as exc:
        raise self.retry(exc=exc)


async def _mark_retired_task(doc_id, generation):
    async with operation_lock("document", str(doc_id)):
        doc = await _task_document(doc_id)
        if doc is not None and doc.generation == generation and doc.status not in ("done", "deleting", "delete_failed"):
            await _update_doc_status(str(doc_id), status="failed", error_message="该历史功能已停用，原文和已有效索引保留")


def _retired_task(doc_id, generation):
    import asyncio
    asyncio.run(_mark_retired_task(doc_id, generation))
    raise ValueError("该历史功能已停用，任务未执行，原文及历史资料保留")


# 保留旧任务名称作为拒绝执行的兼容入口，防止历史队列触发外部业务。
@app.task(name="backend.core.tasks.process_crawled_document", bind=True, max_retries=3, default_retry_delay=60)
def process_crawled_document(self, doc_id: str, title: str, body_text: str, source_url: str, generation: int = 1):
    return _retired_task(doc_id, generation)


@app.task(name="backend.core.tasks.process_video", bind=True, max_retries=3, default_retry_delay=60)
def process_video(self, doc_id: str, video_path: str, generation: int = 1):
    return _retired_task(doc_id, generation)


@app.task(name="backend.core.tasks.extract_conversation_memories", bind=True, max_retries=3, default_retry_delay=30)
def extract_conversation_memories(self, conversation_id: str, messages_json: str):
    raise ValueError("长期记忆提取任务已停用；最近10轮完整问答仍由会话服务保存")


@app.task(name="backend.core.tasks.delete_document_task", bind=True, max_retries=60, default_retry_delay=5)
def delete_document_task(self, doc_id: str):
    import asyncio
    from backend.core.documents.document_lifecycle import delete_document_data
    try:
        return asyncio.run(delete_document_data(doc_id))
    except OperationBusy as exc:
        if self.request.retries >= self.max_retries:
            async def failed():
                async with async_session() as db:
                    doc = await db.get(Document, doc_id)
                    if doc:
                        doc.status = "delete_failed"
                        doc.error_message = "等待文档处理结束超时，请重试删除"
                        await db.commit()
            asyncio.run(failed())
            raise
        raise self.retry(exc=exc)
