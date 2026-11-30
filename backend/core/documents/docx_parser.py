"""Word 文档解析器"""
from docx import Document as DocxDocument
from docx.text.paragraph import Paragraph
from docx.table import Table


def parse_docx(file_path: str) -> list[dict]:
    doc = DocxDocument(file_path)
    pages = []
    paragraph_num = table_num = 0
    for node in doc.element.body.iterchildren():
        if node.tag.endswith("}p"):
            paragraph_num += 1
            text = Paragraph(node, doc).text.strip()
            if text:
                pages.append({"page": len(pages) + 1, "text": text,
                              "paragraph_start": paragraph_num, "paragraph_end": paragraph_num})
        elif node.tag.endswith("}tbl"):
            table_num += 1
            rows = [[cell.text for cell in row.cells] for row in Table(node, doc).rows]
            if any(cell.strip() for row in rows for cell in row):
                pages.append({"page": len(pages) + 1, "text": "\n".join(" | ".join(row) for row in rows),
                              "table_index": table_num, "rows": rows})

    return pages
