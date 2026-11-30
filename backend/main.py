from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import asyncio

from backend.api import upload, query, documents, conversations, health, document_view, attachments
from backend.core.retrieval import vectorstore
from backend.core.infrastructure.logging import RequestLoggingMiddleware, logger
from backend.models.database import init_db

app = FastAPI(title="OmniMind 条例知识问答平台", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Request logging middleware (pure ASGI, avoids greenlet issues)
app.add_middleware(RequestLoggingMiddleware)


@app.middleware("http")
async def protect_index_migration(request: Request, call_next):
    from backend.core.infrastructure.operation_lock import operation_lock, OperationBusy
    from backend.models.documents import IndexState
    from backend.models.database import async_session
    prefixes = ("/api/documents", "/api/upload")
    if request.url.path.startswith(("/api/documents/crawl", "/api/documents/sources")):
        return JSONResponse(status_code=410, content={"detail": "网页爬取功能已停用，历史资料保留"})
    if request.method in ("GET", "HEAD", "OPTIONS") or not request.url.path.startswith(prefixes):
        return await call_next(request)
    try:
        async with operation_lock("index", "migration", shared=True):
            async with async_session() as db:
                current = await db.get(IndexState, "collections")
                removal = request.method == "DELETE" or request.url.path.endswith("/batch-delete")
                if current and (current.value.get("migrating") or ((current.value.get("needs_migration") or current.value.get("text") != vectorstore.TEXT_COLLECTION) and not removal)):
                    return JSONResponse(status_code=409, content={"detail": "旧索引待升级或正在迁移，请先完成索引重建；现有资料仍可查询"})
            return await call_next(request)
    except OperationBusy:
        return JSONResponse(status_code=503, content={"detail": "索引正在迁移，文档写入暂时停止"})

# Routers
app.include_router(upload.router, prefix="/api", tags=["upload"])
app.include_router(query.router, prefix="/api", tags=["query"])
app.include_router(documents.router, prefix="/api", tags=["documents"])
app.include_router(document_view.router, prefix="/api", tags=["documents"])
app.include_router(conversations.router, prefix="/api", tags=["conversations"])
app.include_router(attachments.router, prefix="/api", tags=["conversations"])
app.include_router(health.router, prefix="/api", tags=["health"])


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error("[%s] %s — %s: %s", request.method, request.url.path,
                  type(exc).__name__, str(exc))
    return JSONResponse(
        status_code=500,
        content={"detail": "服务器内部错误", "error": str(exc)},
    )


@app.on_event("startup")
async def startup():
    vectorstore.create_collections()
    await init_db()
    from backend.core.retrieval.index_state import initialize_index_state
    await initialize_index_state()
    # 启动时初始化 BM25 索引
    try:
        from backend.core.retrieval.bm25_index import refresh_index
        await asyncio.to_thread(refresh_index, force=True)
    except Exception:
        logger.exception("启动时加载 BM25 索引失败，将在检索时重试")


@app.get("/")
def root():
    return {"message": "条例知识问答系统 API"}
