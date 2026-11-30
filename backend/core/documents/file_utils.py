"""上传文件名处理，避免客户端路径改变保存目录。"""
from fastapi import HTTPException
from pathlib import Path

DOCUMENT_EXTENSIONS = {".pdf", ".docx"}


def document_filename(filename: str | None) -> str:
    name = upload_filename(filename)
    if Path(name).suffix.lower() not in DOCUMENT_EXTENSIONS:
        raise HTTPException(415, "当前仅支持 PDF 和 Word .docx 文档；PDF 图片文字仍支持本地 OCR")
    return name


def is_business_document(doc) -> bool:
    return doc.source_type != "crawled" and Path(doc.file_path or "").suffix.lower() in DOCUMENT_EXTENSIONS


def upload_filename(filename: str | None) -> str:
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if not name or name in {".", ".."} or "\x00" in name:
        raise HTTPException(400, "无效文件名")
    return name
