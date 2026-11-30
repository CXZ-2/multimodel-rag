import asyncio
import json
import uuid

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.core.qa import agents
from backend.models.schemas import QueryRequest, QueryResponse, SourceItem
from backend.models.database import get_db, async_session
from backend.core.qa.citations import validate_citations
from backend.models.conversations import Conversation, Message
from backend.models.documents import Document

router = APIRouter()


class LockedStreamingResponse(StreamingResponse):
    """锁覆盖整个 ASGI 响应，包括响应头发送失败和未开始迭代。"""
    def __init__(self, *args, cleanup, **kwargs):
        super().__init__(*args, **kwargs)
        self.cleanup = cleanup

    async def __call__(self, scope, receive, send):
        import anyio
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self.cleanup()
                await self.body_iterator.aclose()


def _build_sources(results: list[dict], doc_names: dict[str, str]) -> list[SourceItem]:
    """构建前端来源列表（query 和 query_stream 共用）"""
    sources = []
    for i, r in enumerate(results):
        if "text" in r and r["text"]:
            sources.append(SourceItem(
                type="text", index=i + 1,
                content=r["text"], page=r["page"],
                score=r.get("score", 0),
                doc_name=doc_names.get(r.get("doc_id", ""), r.get("doc_name") or r.get("doc_id", "")),
                chunk_id=r.get("chunk_id"), metadata=r.get("metadata", {}),
            ))
    return sources


async def _resolve_doc_names(results: list[dict], db: AsyncSession) -> dict[str, str]:
    """批量查询 doc_id → filename"""
    doc_ids = {r["doc_id"] for r in results if r.get("doc_id")}
    doc_names: dict[str, str] = {}
    if doc_ids:
        try:
            from uuid import UUID
            uuids = [UUID(d) for d in doc_ids]
            rows = await db.execute(
                select(Document.filename, Document.id).where(Document.id.in_(uuids))
            )
            for filename, did in rows:
                doc_names[str(did)] = filename
        except ValueError:
            pass
    return doc_names


async def _conversation(req, db):
    from fastapi import HTTPException
    if not req.question.strip():
        raise HTTPException(422, "请输入有效问题")
    if not req.conversation_id:
        return None, []
    try:
        identity = uuid.UUID(req.conversation_id)
    except ValueError:
        raise HTTPException(422, "会话编号无效")
    conv = await db.get(Conversation, identity)
    if conv is None:
        raise HTTPException(404, "会话不存在")
    from backend.core.conversations.conversation_history import load_history
    return conv, await load_history(db, conv.id)


@router.post("/query", response_model=QueryResponse)
async def query(req: QueryRequest, db: AsyncSession = Depends(get_db)):
    if req.conversation_id:
        try:
            req.conversation_id = str(uuid.UUID(req.conversation_id))
        except ValueError:
            from fastapi import HTTPException
            raise HTTPException(422, "会话编号无效")
    from contextlib import AsyncExitStack
    from backend.core.infrastructure.operation_lock import operation_lock, OperationBusy
    from backend.core.conversations.conversation_history import save_turn
    from fastapi import HTTPException
    async with AsyncExitStack() as stack:
        if req.conversation_id:
            try:
                await stack.enter_async_context(operation_lock("conversation", req.conversation_id))
            except OperationBusy as exc:
                raise HTTPException(409, str(exc))
        conv, history = await _conversation(req, db)
        try:
            from backend.core.conversations.conversation_attachments import load_ready_attachments
            attachments = await load_ready_attachments(db, req.conversation_id, require_all=False)
            result = await asyncio.to_thread(agents.chat, req.question, image_base64=req.image_base64,
                                             history=history, conversation_id=req.conversation_id,
                                             **({"attachments": attachments} if attachments else {}))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        sources = _build_sources(result["sources"], await _resolve_doc_names(result["sources"], db))
        try:
            citation_check = validate_citations(result["answer"], len(sources))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if conv is not None:
            await save_turn(db, conv, req.question, result["answer"], [s.model_dump() for s in sources], req.image_base64, result.get("rewrite"))
        return QueryResponse(answer=result["answer"], sources=sources, rewrite=result.get("rewrite", {}), citation_check=citation_check)


@router.post("/query/stream")
async def query_stream(req: QueryRequest, db: AsyncSession = Depends(get_db)):
    if req.conversation_id:
        try:
            req.conversation_id = str(uuid.UUID(req.conversation_id))
        except ValueError:
            from fastapi import HTTPException
            raise HTTPException(422, "会话编号无效")
    from contextlib import AsyncExitStack
    from backend.core.infrastructure.operation_lock import operation_lock, OperationBusy
    from backend.core.conversations.conversation_history import save_turn
    from fastapi import HTTPException
    stack = AsyncExitStack()
    try:
        if req.conversation_id:
            await stack.enter_async_context(operation_lock("conversation", req.conversation_id))
        conv, history = await _conversation(req, db)
        from backend.core.conversations.conversation_attachments import load_ready_attachments
        try:
            attachments = await load_ready_attachments(db, req.conversation_id, require_all=False)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
    except OperationBusy as exc:
        await stack.aclose()
        raise HTTPException(409, str(exc))
    except BaseException:
        await stack.aclose()
        raise

    from backend.core.qa.generator import StreamControl
    control = StreamControl()
    step = None
    cleanup_task = None
    events = agents.chat_stream(req.question, req.image_base64, history=history,
                                conversation_id=req.conversation_id, stream_control=control,
                                **({"attachments": attachments} if attachments else {}))

    async def cleanup():
        nonlocal cleanup_task
        async def release():
            try:
                await asyncio.to_thread(control.cancel)
            except Exception:
                pass
            if step is not None:
                try:
                    await step
                except Exception:
                    pass
            try:
                events.close()
            except AttributeError:
                pass
            await stack.aclose()
        if cleanup_task is None:
            cleanup_task = asyncio.create_task(release())
        import anyio
        with anyio.CancelScope(shield=True):
            await asyncio.shield(cleanup_task)

    async def event_generator():
        nonlocal step
        full_answer = ""
        results = []
        rewrite_record = {}
        phase = "generation"
        try:
            async with async_session() as stream_db:
                while True:
                    step = asyncio.create_task(asyncio.to_thread(next, events, None))
                    while not (await asyncio.wait({step}, timeout=15))[0]:
                        # 保持长重排/模型等待期间的连接；不重启任务，也不把保活当成答案。
                        yield 'event: status\ndata: "仍在处理本次问题，请稍候；可点击停止"\n\n'
                    ev = await asyncio.shield(step)
                    if ev is None:
                        raise RuntimeError("回答流未正常结束")
                    if ev["event"] == "done":
                        break
                    if ev["event"] == "token":
                        full_answer += ev["data"]
                    elif ev['event'] == 'answer_revision':
                        # 最终文本为替换语义；保存、编号检查与客户端必须使用同一份答案。
                        full_answer = ev['data']['answer']
                    elif ev["event"] == "rewrite":
                        rewrite_record = ev["data"]
                    elif ev["event"] == "sources":
                        results = ev["data"]
                        names = await _resolve_doc_names(results, stream_db)
                        ev = {"event": "sources", "data": [s.model_dump() for s in _build_sources(results, names)]}
                    elif ev['event'] == 'status' and '核对结论' in ev['data']:
                        phase = 'grounding'
                    yield f"event: {ev['event']}\ndata: {json.dumps(ev['data'], ensure_ascii=False)}\n\n"
                if control.cancelled.is_set():
                    raise RuntimeError('回答已取消')
                phase = "citation"
                citation_check = validate_citations(full_answer, len(_build_sources(results, {})))
                yield f"event: citation_check\ndata: {json.dumps(citation_check, ensure_ascii=False)}\n\n"
                if conv is not None:
                    phase = "save"
                    stream_conv = await stream_db.get(Conversation, conv.id)
                    if stream_conv is None:
                        raise RuntimeError("会话在生成期间不存在")
                    names = await _resolve_doc_names(results, stream_db)
                    sources = _build_sources(results, names)
                    if control.cancelled.is_set():
                        raise RuntimeError('回答已取消')
                    await save_turn(stream_db, stream_conv, req.question, full_answer, [s.model_dump() for s in sources], req.image_base64, rewrite_record)
                yield 'event: done\ndata: ""\n\n'
        except Exception as exc:
            import logging
            from backend.core.qa.generator import ModelResponseError
            logging.getLogger("omnimind").exception("流式问答失败，阶段=%s", phase)
            message = (str(exc) if isinstance(exc, (ValueError, ModelResponseError)) else
                       "回答已生成，但会话保存失败，请重试；未计入完整轮次" if phase == "save" else
                       "模型回答生成失败或连接中断，请重试；未计入完整轮次")
            yield f"event: error\ndata: {json.dumps(message, ensure_ascii=False)}\n\n"
        finally:
            await cleanup()

    return LockedStreamingResponse(event_generator(), cleanup=cleanup, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"})
