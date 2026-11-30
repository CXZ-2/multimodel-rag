# OmniMind 条例知识问答平台

面向 PDF／Word 条例资料的 RAG 项目，支持文档管理、条例解析与切片、本地向量编码、知识库问答、全文总结、会话补充附件和原文引用。

当前业务入口为文档上传、知识库管理和智能问答。网页爬取、图片检索、视频理解与生成已停用。GitHub代码更新不表示服务器已经部署或验收。

## 主要能力

- 上传PDF／docx，支持多选、文件夹上传、进度、失败分类和重试。
- 区分目录、章节与条例正文，保留完整解析、条号和位置元数据。
- 本地Chinese-CLIP编码，Milvus与BM25融合召回，BGE本地重排。
- 结合真实文档候选规范化问题；对象不明确时澄清。
- 针对规定检索条文；针对指定文档走全文取材与分层汇总。
- 展示原文引用；当前会话附件作为补充资料，可同时参考公共知识库。
- 保存最近十轮完整问答，支持停止、补充提问和会话草稿。

## 技术组成

| 部分 | 使用方案 |
| --- | --- |
| 前端 | React、TypeScript、Vite；Nginx提供页面和接口代理 |
| 后端 | FastAPI、SQLAlchemy、Celery |
| 解析 | PyMuPDF、python-docx、本地PaddleOCR |
| 编码与重排 | Chinese-CLIP、BAAI/bge-reranker-v2-m3 |
| 检索与存储 | Milvus、BM25、PostgreSQL、Redis；etcd和MinIO支持Milvus |
| 回答生成 | 配置的百炼兼容API，通过httpx调用 |

## 新克隆仓库的本机启动

需要Docker Engine／Docker Desktop及Compose。首次构建、依赖安装和模型准备需要网络；已有缓存可复用。前端测试已在Node.js 24验证。

以下命令在新克隆目录复制配置示例；已有`.env`的环境不要覆盖原文件：

```powershell
Copy-Item -LiteralPath '.env.example' -Destination '.env'
```

在本机编辑`.env`，填写账号可用的API密钥和模型名称，不要提交真实密钥。

以下命令显式使用可移植配置构建并启动服务，不读取本机专用覆盖文件：

```powershell
docker compose -f docker-compose.yml -f deploy/local/compose.build.yaml up -d --build
```

以下命令准备编码、重排和OCR模型缓存，不处理业务文档：

```powershell
docker compose -f docker-compose.yml -f deploy/local/compose.build.yaml exec backend python -m backend.scripts.prepare_models
```

以下命令检查组件连通性，不能代替真实上传和问答验收：

```powershell
Invoke-RestMethod -Uri 'http://localhost:3000/api/health'
```

网页：`http://localhost:3000`；接口说明：`http://localhost:8000/docs`。`Downloading`表示下载，`Built`表示构建完成，`healthy`表示组件连通。出现错误时按原始原因处理，不删除数据卷或恢复出厂设置。

已有运行资料的环境应先核对镜像、上传目录、数据库和数据卷，不直接套用新克隆命令替换服务。

## 目录与阅读顺序

| 目录 | 内容 |
| --- | --- |
| `backend/api/` | 上传、文档、会话、附件、问答及预览接口 |
| `backend/core/` | 按 documents、retrieval、qa、conversations、jobs、infrastructure 分类，见[核心代码导航](backend/core/README.md) |
| `backend/models/` | 文档、正文片段、会话及附件结构 |
| `frontend/src/` | 页面、组件、接口调用与草稿处理 |
| `tests/`、`frontend/tests/` | 后端回归、合成样例及前端测试 |
| `deploy/local/` | 本机构建配置 |

## 问答范围修复

- 作为背景提及的文件不限制检索范围，明确要求仅依据某个文件时保留限定。
- 取消旧限定后，按本轮问题重新检索。
- 确认唯一文件候选后恢复原题。多候选仍需明确选择。
- 问题改写不符合原问时，回退至原问，并保留已核验的背景范围。

后端离线回归需先安装 `backend/requirements.txt`，然后在项目根目录运行 `python -m unittest discover -s tests`。前端在 `frontend` 目录执行 `npm ci`、`npm test` 和 `npm run build`。

## 当前限制

- 问题重写与生成可能向外部API发送问题、历史及检索正文；非公开资料不外发的要求尚未通过内部模型部署实现。
- 复杂表格、不规则排版及扫描件质量需按文档检查；引用编号核验不等于全部回答语义正确。
- CPU重排可能较慢；换模型、启用GPU或调整检索规则需要重新验证效果。
- 密钥、真实法规原件、聊天附件、数据库、模型和原始日志不随源码上传。
