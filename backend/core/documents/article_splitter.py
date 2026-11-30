"""条例结构分割：保留条文身份、原文和来源；未知日期不猜测。"""
import hashlib
import re
from pathlib import Path

ARTICLE = re.compile(r"^\s*(第[零〇一二三四五六七八九十百千万两\d]+条)(?:\s|[　：:、]|$)")
CHAPTER = re.compile(r"^\s*(第[零〇一二三四五六七八九十百千万两\d]+[章节])(?:\s|[　：:]|$)")
TOC = re.compile(r"(?:[.．…·]{2,}|\s{2,})\s*\d+\s*$")


def retrieval_text(chunk: dict, text: str | None = None) -> str:
    """已知 metadata 参与检索；引用正文仍单独保存。"""
    meta = chunk.get("metadata") or {}
    labels = {"document_title": "文档名称", "document_version": "版本", "article_number": "条号",
              "published_at": "发布日期", "effective_at": "施行日期"}
    lines = [f"{label}：{meta[key]}" for key, label in labels.items() if meta.get(key) and meta[key] != "未确认"]
    lines.append(chunk.get("text", "") if text is None else text)
    return "\n".join(lines)


def split_long_text(text: str, max_chars: int) -> list[str]:
    """按句子/款项边界切分；单句过长也完整保留，不丢尾部。"""
    parts = []
    while len(text) > max_chars:
        window = text[:max_chars]
        ends = [m.end() for m in re.finditer(r"[。！？；\n]", window)]
        cut = ends[-1] if ends and ends[-1] >= max_chars // 2 else max_chars
        parts.append(text[:cut])
        text = text[cut:]
    if text.strip():
        parts.append(text)
    return parts


def split_articles(pages: list[dict], doc_id: str, filename: str, generation: int = 1,
                   metadata: dict | None = None, source_type: str | None = None,
                   max_chars: int = 380, parsed: dict | None = None) -> list[dict]:
    if max_chars < 1:
        raise ValueError("分块长度必须大于零")
    meta = metadata or {}
    source_type = source_type or Path(filename).suffix.lstrip(".") or "text"
    base = {
        "document_title": meta.get("document_title") or Path(filename).stem,
        "document_version": meta.get("document_version") or "未确认",
        "published_at": meta.get("published_at"), "effective_at": meta.get("effective_at"),
        "uploaded_at": meta.get("uploaded_at"), "source_file": filename,
        "source_type": source_type, "source_url": meta.get("source_url"),
        "metadata_origin": "用户确认" if meta.get("confirmed") else "文件名及结构规则，业务日期未猜测",
    }
    from backend.core.documents.regulation_parser import parse_regulation
    parsed = parsed if parsed is not None else parse_regulation(pages)
    groups = [block for block in parsed["blocks"] if block["kind"] in ("article", "paragraph")]
    chunks = []
    for index, group in enumerate(groups):
        lines = [(line["text"], line) for line in group["lines"]]
        full_text = "\n".join(line for line, _ in lines)
        article_id = hashlib.sha256(f"{doc_id}:{generation}:{index}".encode()).hexdigest()
        source_pages = [p.get("page", 1) for _, p in lines]
        paragraphs = [p.get("paragraph_start") for _, p in lines if p.get("paragraph_start")]
        paragraph_ends = [p.get("paragraph_end") for _, p in lines if p.get("paragraph_end")]
        group_meta = {**base, "chapter": group["chapter"], "article_number": group["article_number"],
                      "parser_version": parsed["quality"]["parser_version"],
                      "content_type": group["kind"],
                      "source_locations": [{k: p[k] for k in ("page", "line", "bbox", "paragraph_start", "table_index") if k in p} for _, p in lines],
                      "extraction_method": "+".join(sorted({p.get("extraction_method", "text") for _, p in lines})),
                      "article_title": None, "split_strategy": "article" if group["article_number"] else "paragraph",
                      "page_start": min(source_pages) if source_type == "pdf" else None,
                      "page_end": max(source_pages) if source_type == "pdf" else None,
                      "paragraph_start": min(paragraphs) if paragraphs else None,
                      "paragraph_end": max(paragraph_ends) if paragraph_ends else None}
        for part, text in enumerate(split_long_text(full_text, max_chars), 1):
            chunks.append({"chunk_id": f"{article_id}:{part}", "article_id": article_id,
                           "doc_id": doc_id, "generation": generation, "text": text,
                           "article_text": full_text, "page": min(source_pages),
                           "chunk_index": len(chunks), "metadata": {**group_meta, "part_index": part}})
    return chunks
