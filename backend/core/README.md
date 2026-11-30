# 核心代码导航

| 目录 | 职责 | 主要入口 |
| --- | --- | --- |
| documents | 解析、清洗、法规分条和文件生命周期 | [pdf_parser.py](documents/pdf_parser.py)、[regulation_parser.py](documents/regulation_parser.py)、[article_splitter.py](documents/article_splitter.py)、[document_lifecycle.py](documents/document_lifecycle.py) |
| retrieval | 编码、索引、召回和重排 | [embedder.py](retrieval/embedder.py)、[vectorstore.py](retrieval/vectorstore.py)、[retriever.py](retrieval/retriever.py)、[reranker.py](retrieval/reranker.py) |
| qa | 问题规范化、证据、生成与引用 | [query_rewrite.py](qa/query_rewrite.py)、[agents.py](qa/agents.py)、[generator.py](qa/generator.py)、[citations.py](qa/citations.py) |
| conversations | 会话历史、补充附件和记忆 | [conversation_history.py](conversations/conversation_history.py)、[conversation_attachments.py](conversations/conversation_attachments.py) |
| jobs | Celery 应用及后台任务 | [celery_app.py](jobs/celery_app.py)、[tasks.py](jobs/tasks.py)、[attachment_tasks.py](jobs/attachment_tasks.py) |
| infrastructure | Redis、日志、时间和互斥锁 | [redis_client.py](infrastructure/redis_client.py)、[operation_lock.py](infrastructure/operation_lock.py) |

接口层在 `backend/api/`，数据库模型在 `backend/models/`，维护脚本在 `backend/scripts/`。

根目录 [celery_app.py](celery_app.py) 仅兼容既有启动命令。任务实现已移动，但队列中的任务名称继续使用 `backend.core.tasks.*` 和 `backend.core.attachment_tasks.*`。停用的视频和爬取任务仅保留拒绝执行入口，不包含原业务实现。
