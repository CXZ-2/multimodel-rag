"""法规结构解析：保留原始提取，目录与章名不充当正文证据。"""
import re
from collections import Counter

PARSER_VERSION = "regulation-v6"
NUMBER = r"[零〇一二三四五六七八九十百千万两\d]+"
# 保留分隔约束，避免把“第十条规定的情形”当作新条文。
# PDF常在量值与单位之间插空格，不将“1.5 米为...”识别成1.5条。
MEASUREMENT_UNIT = r"(?:毫米|厘米|千米|米|千克|公斤|吨|小时|分钟|秒|mm|cm|km|m|kg|MPa|kPa|%|％)(?=\s|[。，；：、]|为|是|的|以|及|$)"
ARTICLE = re.compile(rf"^\s*(第{NUMBER}条(?=\s|[　：:、]|$)|"
                     rf"(?:\d+|[A-Z])(?:\.\d+)+(?![\d.]|\s*{MEASUREMENT_UNIT})(?=\s|[　：:、\u4e00-\u9fff]|$))")
CHAPTER = re.compile(rf"^\s*(第{NUMBER}[章节])(?:\s|$)(.*)$")
ANNEX = re.compile(r"^\s*(附录\s*[A-Z])(?:\s|(?=[（(])|$)(.*)$")
NUMERIC_CHAPTER = re.compile(r"^\s*([1-9]\d*)\s*([^\d\s.．。；！？\n][^。；！？\n]{0,29})\s*$")
NOTICE_HEADING = re.compile(rf"^\s*({NUMBER}[、．.])(?!\d)\s*(.*)$")
TOC_LINE = re.compile(r"(?:[.．…·]{2,}|\s{2,})\s*\d+\s*$")
PAGE_MARK = re.compile(r"^\s*[－—-]\s*\d+\s*[－—-]\s*$")


def _lines(pages):
    result = []
    for page in pages:
        source = page.get("lines") or [{"text": text} for text in page.get("text", "").splitlines()]
        for index, line in enumerate(source, 1):
            if not line["text"].strip():
                continue
            result.append({**{k: v for k, v in page.items() if k not in ("text", "lines")},
                           **line, "text": line["text"].strip(), "line": index})
    return result


def _page_mark(line):
    # Word段落编号/表格数字不当作PDF页脚；纯数字仅在已知页边缘时判断。
    if line.get("paragraph_start") is not None or line.get("table_index") is not None:
        return False
    if PAGE_MARK.fullmatch(line["text"]):
        return True
    box, height = line.get("bbox"), line.get("page_height")
    return bool(box and height and re.fullmatch(r"\d+(?:\s*/\s*\d+)?", line["text"])
                and (box[3] < height * .08 or box[1] > height * .92))


def _chapter(text, numeric):
    return CHAPTER.match(text) or ANNEX.match(text) or (NUMERIC_CHAPTER.match(text) if numeric else None)


def _numeric_chapter(lines, index, current):
    heading = NUMERIC_CHAPTER.match(lines[index]["text"])
    if not heading:
        return None
    number, name = heading.groups()
    if re.match(MEASUREMENT_UNIT, name.strip()):
        return None
    # 同一首级编号下的数字列项不是新章节，必须留在当前条文中。
    if current and (current.get("article_number") or "").split(".")[0] == number:
        return None
    if name.strip() in ("总则", "范围", "规范性引用文件", "定义", "术语和定义", "术语及定义", "附则"):
        return heading
    # 其他数字短标题必须得到随后小数条款的编号佐证，不跨另一个标题寻找。
    for line in lines[index + 1:]:
        article = ARTICLE.match(line["text"])
        if article:
            return heading if article.group(1).split(".")[0] == number else None
        if _chapter(line["text"], True):
            break
    return None


def _inferred_ocr_toc_ranges(lines, numeric):
    """OCR漏掉目录标题时，必须同时有布局和后续正文重复标题佐证。"""
    if not numeric:
        return {}
    by_page = {}
    for index, line in enumerate(lines):
        by_page.setdefault(line.get("page"), []).append(index)
    ranges = {}
    clean_title = lambda value: re.sub(r"[.．…·\s]+$", "", re.sub(r"\s+", "", value))
    for page, indexes in by_page.items():
        rows = [lines[index] for index in indexes]
        if page is None or any(row.get("extraction_method") != "ocr" for row in rows):
            continue
        texts = [row["text"] for row in rows]
        if any("。" in text for text in texts) or sum(bool(re.fullmatch(r"\d+", text)) for text in texts) < 4:
            continue
        titles = [clean_title(text) for text in texts]
        if sum(bool(ARTICLE.match(text) or _chapter(text, True)) for text in titles) < 5:
            continue
        repeated = set()
        for title in titles:
            if not NUMERIC_CHAPTER.fullmatch(title):
                continue
            for later in range(indexes[-1] + 1, len(lines)):
                if clean_title(lines[later]["text"]) != title:
                    continue
                following = [row["text"] for row in lines[later + 1:later + 7]
                             if row.get("page") == lines[later].get("page")]
                if any(len(text) >= 15 and "。" in text for text in following):
                    repeated.add(title)
                    break
        if len(repeated) >= 2:
            ranges[indexes[0]] = indexes[-1] + 1
    return ranges


def _toc_ranges(lines, numeric=False, inferred=None):
    ranges = dict(inferred or {})
    index = 0
    first_article = next((i for i, line in enumerate(lines) if ARTICLE.match(line["text"])
                          and not TOC_LINE.search(line["text"])), len(lines))
    while index < len(lines):
        if index in ranges:
            index = ranges[index]
            continue
        text = re.sub(r"\s+", "", lines[index]["text"])
        marker_size = 1 if text in ("目录", "目次") else (2 if text == "目" and index + 1 < len(lines)
                                                   and lines[index + 1]["text"] in ("录", "次") else 0)
        if not marker_size or index > first_article:
            index += 1
            continue
        seen = set()
        has_page_entry = False
        end = len(lines)
        for cursor in range(index + marker_size, len(lines)):
            value = lines[cursor]["text"]
            heading = _chapter(value, numeric) or NOTICE_HEADING.match(value)
            is_entry = bool(TOC_LINE.search(value))
            # OCR常把标题与右侧页码分开；不能把这种小数目录项当成正文起点。
            for following in lines[cursor + 1:cursor + 3]:
                if following.get("page") != lines[cursor].get("page"):
                    break
                if re.fullmatch(r"\d+", following["text"]):
                    is_entry = True
                    break
                if ARTICLE.match(following["text"]) or _chapter(following["text"], numeric):
                    break
            if heading:
                label = heading.group(1)
                # 裸编号仍可能是分行目录项，不能仅凭前项有页码就当正文。
                bare_notice = heading.re is NOTICE_HEADING and not heading.group(2).strip()
                if not is_entry and (label in seen or (has_page_entry and not bare_notice)):
                    end = cursor
                    break
                seen.add(label)
            has_page_entry = has_page_entry or is_entry
            if ARTICLE.match(value) and not is_entry:
                end = cursor
                break
        ranges[index] = end
        index = end
    return ranges


def parse_regulation(pages):
    lines = _lines(pages)
    # 仅在确有小数式条款的文档中启用“1 总则”式章节。
    numeric = any((m := ARTICLE.match(line["text"])) and m.group(1)[0].isdigit() for line in lines)
    standard_sections = numeric or any(ANNEX.match(line["text"]) for line in lines)
    inferred_toc = _inferred_ocr_toc_ranges(lines, numeric)
    toc_ranges = _toc_ranges(lines, numeric, inferred_toc)
    blocks = []
    current = None
    chapter = None
    index = 0
    while index < len(lines):
        line = lines[index]
        text = line["text"]
        if index in toc_ranges:
            end = toc_ranges[index]
            blocks.append({"kind": "toc", "lines": lines[index:end]})
            current = None
            index = end
            continue
        if _page_mark(line) or (index == 0 and re.fullmatch(r"https?://\S+", text)):
            blocks.append({"kind": "noise", "reason": "页码或页首网址", "lines": [line]})
            index += 1
            continue
        if standard_sections and text in ("前言", "参考文献"):
            chapter = text
            current = None
            blocks.append({"kind": "heading", "chapter": chapter, "lines": [line]})
            index += 1
            continue
        # 编号通知项可能整句都是要求，必须作为正文；条文内部列项不另拆。
        chapter_heading = CHAPTER.match(text) or ANNEX.match(text) or (_numeric_chapter(lines, index, current) if numeric else None)
        heading = chapter_heading or (NOTICE_HEADING.match(text)
                  if current is None or current["kind"] != "article" else None)
        if heading and not TOC_LINE.search(text):
            heading_lines = [line]
            name = heading.group(2).strip()
            if not name and index + 1 < len(lines):
                following = lines[index + 1]
                candidate = following["text"]
                if (not ARTICLE.match(candidate) and not _chapter(candidate, numeric)
                        and not _page_mark(following) and len(candidate) <= 30
                        and not re.search(r"[。；！？]", candidate)):
                    heading_lines.append(following)
                    index += 1
                    name = candidate
                    # “总\n则”“附\n则”必须保留并合并，不按短行噪声丢弃。
            if name in ("总", "附") and index + 1 < len(lines) and lines[index + 1]["text"] == "则":
                index += 1
                name += lines[index]["text"]
                heading_lines.append(lines[index])
            chapter = heading.group(1) + (" " + name if name else "")
            if chapter_heading:
                blocks.append({"kind": "heading", "chapter": chapter, "lines": heading_lines})
                current = None
            else:
                current = {"kind": "paragraph", "article_number": None, "chapter": chapter, "lines": heading_lines}
                blocks.append(current)
        else:
            article = ARTICLE.match(text) if chapter not in ("前言", "参考文献") else None
            label = article.group(1) if article else None
            if article and (current is None or current.get("article_number") != label):
                current = {"kind": "article", "article_number": label, "chapter": chapter, "lines": []}
                blocks.append(current)
            elif current is None:
                current = {"kind": "paragraph", "article_number": None, "chapter": chapter, "lines": []}
                blocks.append(current)
            current["lines"].append(line)
        index += 1
    for block in blocks:
        block["text"] = "\n".join(line["text"] for line in block["lines"])
    articles = [b for b in blocks if b["kind"] == "article"]
    substantive = [b for b in blocks if b["kind"] in ("article", "paragraph")]
    counts = Counter(b["article_number"] for b in articles)
    warnings = []
    if inferred_toc:
        warnings.append("部分OCR页目录标题缺失，已按目录布局及后续重复正文标题识别，请核对")
    if articles and articles[0]["article_number"].startswith("第") and articles[0]["article_number"] != "第一条":
        warnings.append("条文并非从第一条开始，请确认是否为节选或修订文件")
    if any(count > 1 for count in counts.values()):
        warnings.append("存在非连续重复条号，请结合修订结构核对，不自动删除")
    quality = {"parser_version": PARSER_VERSION, "article_count": len(articles),
               "heading_count": sum(b["kind"] == "heading" for b in blocks),
               "toc_lines": sum(len(b["lines"]) for b in blocks if b["kind"] == "toc"),
               "noise_removed": sum(len(b["lines"]) for b in blocks if b["kind"] == "noise"),
               "warnings": warnings, "blocking_errors": [] if substantive else ["未识别可检索正文"]}
    if any(end == len(lines) for end in toc_ranges.values()):
        quality["blocking_errors"].append("识别到目录，但未定位其后的正文，请核对目录边界")
    quality["source_line_count"] = len(lines)
    quality["classified_line_count"] = sum(len(b["lines"]) for b in blocks)
    if quality["source_line_count"] != quality["classified_line_count"]:
        quality["blocking_errors"].append("结构分类未覆盖所有原始行，禁止激活")
    return {"raw_pages": pages, "blocks": blocks,
            "full_text": "\n\n".join(b["text"] for b in blocks if b["kind"] not in ("toc", "noise")),
            "quality": quality}
