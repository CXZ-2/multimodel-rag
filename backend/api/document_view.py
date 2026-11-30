"""文档原文件、本地 Word 阅读与有效片段查看；不触发重新入库。"""
import asyncio
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import FileResponse, Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import settings
from backend.models.database import get_db
from backend.models.documents import Document, DocumentChunk

router = APIRouter()
# PyMuPDF 不支持同进程多线程并发；页数检查与页面渲染共用专用单线程。
# 请求取消不会让其他线程提前进入仍在执行的底层操作。
_pdf_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pdf-preview')


async def _document(doc_id: UUID, db: AsyncSession):
    doc = await db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "文档不存在，可能已被删除")
    return doc


def _original(doc):
    root = Path(settings.UPLOAD_DIR).resolve()
    path = Path(doc.file_path).resolve() if doc.file_path else None
    if path is None or not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "原文件不存在或已移走；入库内容可能仍可查看")
    if path.suffix.lower() not in ('.pdf', '.docx'):
        raise HTTPException(415, "该历史文件格式不支持在线查看")
    return path


def _word_blocks(path: Path):
    from docx import Document as WordDocument
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    try:
        word = WordDocument(path)
        blocks = []
        for element in word.element.body.iterchildren():
            if element.tag == qn('w:p'):
                text = Paragraph(element, word).text
                if text.strip():
                    blocks.append({'kind': 'paragraph', 'text': text})
            elif element.tag == qn('w:tbl'):
                table = Table(element, word)
                blocks.append({'kind': 'table', 'rows': [[cell.text for cell in row.cells] for row in table.rows]})
        return blocks
    except Exception as exc:
        raise HTTPException(422, "Word 文件无法读取，可能已损坏或受到加密保护；可下载原文件检查") from exc


@router.get('/documents/{doc_id}/file')
async def document_file(doc_id: UUID, download: bool = False, db: AsyncSession = Depends(get_db),
                        range_header: Annotated[str | None, Header(alias='Range')] = None,
                        if_range: Annotated[str | None, Header(alias='If-Range')] = None):
    doc = await _document(doc_id, db)
    path = _original(doc)
    media_type = ('application/pdf' if path.suffix.lower() == '.pdf' else
                  'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
    response = FileResponse(path, media_type=media_type, filename=doc.filename, stat_result=path.stat(),
        content_disposition_type='attachment' if download else 'inline',
        headers={'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'private, no-store', 'Accept-Ranges': 'bytes'})
    # 当前 Starlette 版本尚无 FileResponse Range 支持，补齐 PDF 阅读器的单范围请求。
    if not range_header or (if_range and if_range not in (response.headers['etag'], response.headers['last-modified'])):
        return response
    match = re.fullmatch(r'bytes=(\d*)-(\d*)', range_header)
    if not match:  # 不支持的多范围请求按完整文件响应，浏览器仍可阅读。
        return response
    size = path.stat().st_size
    first, last = match.groups()
    start = int(first) if first else max(0, size - int(last or 0))
    end = min(int(last), size - 1) if first and last else size - 1
    if start >= size or end < start or (not first and int(last or 0) == 0):
        raise HTTPException(416, '请求的文件范围无效', headers={'Content-Range': f'bytes */{size}'})
    def body():
        with path.open('rb') as stream:
            stream.seek(start)
            remaining = end - start + 1
            while remaining:
                block = stream.read(min(1024 * 1024, remaining))
                if not block:
                    break
                remaining -= len(block)
                yield block
    headers = dict(response.headers)
    headers.update({'content-range': f'bytes {start}-{end}/{size}', 'content-length': str(end - start + 1)})
    return StreamingResponse(body(), status_code=206, media_type=media_type, headers=headers)


def _pdf_pages(path):
    import fitz
    try:
        with fitz.open(path) as pdf:
            if pdf.needs_pass or not pdf.page_count:
                raise ValueError('加密文件或空文档')
            return pdf.page_count
    except Exception as exc:
        raise HTTPException(422, 'PDF 无法预览，可能已损坏或需要密码；可下载原文件检查') from exc


def _render_page(path, page):
    import fitz
    try:
        with fitz.open(path) as pdf:
            if pdf.needs_pass:
                raise HTTPException(422, 'PDF 需要密码，请下载原文件查看')
            if not 1 <= page <= pdf.page_count:
                raise HTTPException(404, '该 PDF 页码不存在')
            sheet = pdf[page - 1]
            # 限制最长边，防止超大尺寸页面一次占用过多内存。
            scale = min(1.6, 2200 / max(sheet.rect.width, sheet.rect.height))
            return sheet.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).tobytes('png')
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, 'PDF 页面渲染失败，请重试或下载原文件检查') from exc


@router.get('/documents/{doc_id}/pages/{page}')
async def document_page(doc_id: UUID, page: int, db: AsyncSession = Depends(get_db)):
    doc = await _document(doc_id, db)
    path = _original(doc)
    if path.suffix.lower() != '.pdf':
        raise HTTPException(415, '只有 PDF 支持逐页原文预览')
    image = await asyncio.get_running_loop().run_in_executor(_pdf_executor, _render_page, path, page)
    return Response(image, media_type='image/png',
        headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


@router.get('/documents/{doc_id}/preview')
async def preview_document(doc_id: UUID, db: AsyncSession = Depends(get_db)):
    doc = await _document(doc_id, db)
    path = _original(doc)
    if path.suffix.lower() == '.pdf':
        pages = await asyncio.get_running_loop().run_in_executor(_pdf_executor, _pdf_pages, path)
        return {'kind': 'pdf', 'url': f'/api/documents/{doc_id}/file', 'pages': pages}
    blocks = await asyncio.to_thread(_word_blocks, path)
    return {'kind': 'word', 'blocks': blocks}


def _article_number(label):
    text = re.sub(r'[^零〇一二三四五六七八九十百千万两\d]', '', label or '')
    if text.isdigit():
        return int(text)
    digits = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4,
              '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
    total = section = number = 0
    for char in text:
        if char in digits:
            number = digits[char]
        elif char == '万':
            total += (section + number) * 10000
            section = number = 0
        else:
            section += (number or 1) * {'十': 10, '百': 100, '千': 1000}[char]
            number = 0
    return total + section + number


def _chunk_order(row):
    meta = row.chunk_metadata or {}
    return (row.page, meta.get('paragraph_start') or 0, _article_number(meta.get('article_number')),
            row.article_id, meta.get('part_index') or 1, row.chunk_id)


@router.get('/documents/{doc_id}/chunks')
async def document_chunks(doc_id: UUID, page: int = Query(1, ge=1),
                          page_size: int = Query(10, ge=1, le=50),
                          db: AsyncSession = Depends(get_db)):
    doc = await _document(doc_id, db)
    generation = doc.active_generation
    if not generation:
        return {'items': [], 'total': 0, 'generation': 0}
    criteria = (DocumentChunk.doc_id == doc_id, DocumentChunk.generation == generation)
    # 历史数据未保存 chunk_index；按来源页/段落、自然条号和数值分段排序，不能按 SHA256 排阅读顺序。
    # 仅读取这一份文档的有效版本，排序后再截取分页，不读取整个资料库。
    rows = (await db.execute(select(DocumentChunk).where(*criteria)
        .order_by(DocumentChunk.page, DocumentChunk.chunk_id))).scalars().all()
    rows = sorted(rows, key=_chunk_order)
    total = len(rows)
    rows = rows[(page - 1) * page_size:page * page_size]
    return {'items': [{'chunk_id': row.chunk_id, 'text': row.text, 'page': row.page,
                      'metadata': row.chunk_metadata} for row in rows],
            'total': total, 'generation': generation}
