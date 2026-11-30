import re
import fitz  # PyMuPDF
from langchain.text_splitter import RecursiveCharacterTextSplitter
from backend.config import settings


# 中英文句子结束标记
_SENTENCE_END = re.compile(r"[。！？.!?\n]")


def _trim_to_sentence(text: str, min_len: int = 20) -> str:
    """清理开头标点，保留没有句末标点的尾部正文。"""
    # 去掉开头空白和标点
    cleaned = re.sub(r"^[\s，,。、；;：:！!？?…·\.\-—]+", "", text)
    return cleaned.strip()


def _is_noise_chunk(text: str) -> bool:
    """判断是否为噪声碎片: 不含足够中文字符"""
    chinese_chars = re.findall(r"[一-鿿]", text)
    return len(chinese_chars) < 5


def _corrupt_text_layer(text: str) -> bool:
    """只识别明显的控制/替换字符污染，不把英文或公式视为乱码。"""
    visible = [char for char in text if not char.isspace()]
    bad = sum(ord(char) < 32 or 127 <= ord(char) <= 159 or char == '\ufffd'
              for char in visible)
    return bad >= 3 and bad / max(1, len(visible)) >= .01


def extract_text(pdf_path: str) -> list[dict]:
    """优先提取文字层；扫描页本地OCR，保留真实页码。"""
    import tempfile
    from pathlib import Path
    doc = fitz.open(pdf_path)
    try:
        if doc.needs_pass:
            raise ValueError("PDF已加密，请先解密后重新上传")
        pages = []
        with tempfile.TemporaryDirectory(prefix="rag-pdf-ocr-") as folder:
            for page_num, page in enumerate(doc):
                text = page.get_text()
                method = "text"
                corrupted = _corrupt_text_layer(text)
                if corrupted or not text.strip() or (len(text.strip()) < 30 and page.get_images()):
                    pix = page.get_pixmap(dpi=150, colorspace=fitz.csGRAY, alpha=False)
                    if not corrupted and min(pix.samples, default=255) >= 245:
                        continue  # 真正的空白页不当作识别失败。
                    from backend.core.documents.ocr_engine import ocr_image
                    image = Path(folder) / f"page-{page_num + 1}.png"
                    pix.save(str(image))
                    text = ocr_image(str(image), strict=True)
                    if not text.strip():
                        raise ValueError(f"PDF第{page_num + 1}页OCR未识别出正文，请检查扫描清晰度后重试")
                    if _corrupt_text_layer(text):
                        raise ValueError(f"PDF第{page_num + 1}页OCR仍含明显乱码，未作为有效正文入库")
                    method = "ocr"
                if text.strip():
                    lines = []
                    if method == "text":
                        for block in page.get_text("dict").get("blocks", []):
                            for line in block.get("lines", []):
                                lines.append({"text": "".join(span["text"] for span in line.get("spans", [])),
                                              "bbox": list(line["bbox"]), "page_height": page.rect.height})
                    pages.append({"page": page_num + 1, "text": text, "extraction_method": method, "lines": lines})
        return pages
    finally:
        doc.close()


def split_text(pages: list[dict]) -> list[dict]:
    """语义分块: 句子边界 + embedding 相似度检测语义断点"""
    from backend.core.retrieval.embedder import embed_text
    import numpy as np

    # Step 1: 按标点切句子
    all_sentences = []
    for page in pages:
        text = page.get("text", "")
        sents = re.split(r"(?<=[。！？.!?\n])\s*", text)
        for s in sents:
            s = s.strip()
            if len(s) >= 10:
                all_sentences.append({
                    "text": s,
                    "page": page.get("page", 1),
                })

    if not all_sentences:
        return []

    # Step 2: 嵌入所有句子（Chinese-CLIP）
    try:
        embeddings = [embed_text(s["text"]) for s in all_sentences]
    except Exception:
        # 嵌入失败时退回到简单分块
        return split_text_simple(pages)

    # Step 3: 按语义相似度合并句子
    chunks = []
    current = all_sentences[0]
    current_text = current["text"]
    current_page = current["page"]

    for i in range(1, len(all_sentences)):
        sim = float(np.dot(embeddings[i - 1], embeddings[i]))
        merged = current_text + " " + all_sentences[i]["text"]

        if sim > 0.6 and len(merged) <= settings.CHUNK_SIZE:
            current_text = merged
        else:
            if len(current_text) >= 20 and not _is_noise_chunk(current_text):
                chunks.append({
                    "text": _trim_to_sentence(current_text),
                    "page": current_page,
                    "chunk_index": len(chunks),
                })
            current_text = all_sentences[i]["text"]
            current_page = all_sentences[i]["page"]

    # 最后一个 chunk
    if len(current_text) >= 20 and not _is_noise_chunk(current_text):
        chunks.append({
            "text": _trim_to_sentence(current_text),
            "page": current_page,
            "chunk_index": len(chunks),
        })

    return chunks


def split_text_simple(pages: list[dict]) -> list[dict]:
    """固定大小分块（回退方案）"""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=settings.CHUNK_SIZE,
        chunk_overlap=settings.CHUNK_OVERLAP,
        separators=["\n\n", "\n", "。", "！", "？", ".", "!", "?", " "],
    )

    chunks = []
    for page in pages:
        splits = splitter.split_text(page["text"])
        for i, text in enumerate(splits):
            trimmed = _trim_to_sentence(text)
            if trimmed and not _is_noise_chunk(trimmed):
                chunks.append({
                    "text": trimmed,
                    "page": page["page"],
                    "chunk_index": i,
                })

    return chunks


# ── 多格式文档解析器统一入口 ──

_parsers: dict[str, object] = {}


def _get_parser(ext: str):
    if ext not in _parsers:
        match ext:
            case ".pdf":
                _parsers[ext] = extract_text
            case ".docx":
                from backend.core.documents.docx_parser import parse_docx
                _parsers[ext] = parse_docx
            case ".pptx":
                from backend.core.documents.pptx_parser import parse_pptx
                _parsers[ext] = parse_pptx
            case ".xlsx":
                from backend.core.documents.xlsx_parser import parse_xlsx
                _parsers[ext] = parse_xlsx
            case ".md":
                from backend.core.documents.md_parser import parse_markdown
                _parsers[ext] = parse_markdown
            case ".html" | ".htm":
                from backend.core.documents.md_parser import parse_html
                _parsers[ext] = parse_html
            case ".jpg" | ".jpeg" | ".png" | ".bmp" | ".webp":
                from backend.core.documents.img_parser import parse_image
                _parsers[ext] = parse_image
            case _:
                raise ValueError(f"不支持的文件类型: {ext}")
    return _parsers[ext]


def parse_document(file_path: str, file_type: str) -> list[dict]:
    """统一入口 — 根据文件扩展名调用对应解析器，返回 pages 列表"""
    ext = file_type.lower()
    if not ext.startswith("."):
        ext = f".{ext}"
    parser = _get_parser(ext)
    return parser(file_path)
