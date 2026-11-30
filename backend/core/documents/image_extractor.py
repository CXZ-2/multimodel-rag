import os
import fitz  # PyMuPDF


def extract_images(pdf_path: str, output_dir: str) -> list[dict]:
    """从 PDF 提取图片，返回图片元信息列表"""
    os.makedirs(output_dir, exist_ok=True)
    doc = fitz.open(pdf_path)
    try:
        images = []
        for page_num in range(len(doc)):
            page = doc[page_num]
            image_list = page.get_images(full=True)

            for img_index, img in enumerate(image_list):
                xref = img[0]
                pix = fitz.Pixmap(doc, xref)
                if pix.colorspace is None or min(pix.width, pix.height) < 16:
                    continue  # 蒙版与极细装饰条不作为检索图片。
                if pix.colorspace.n != 3:
                    pix = fitz.Pixmap(fitz.csRGB, pix)
                if pix.alpha:
                    pix = fitz.Pixmap(pix, 0)
                while max(pix.width, pix.height) > 2400:
                    pix.shrink(1)
                image_bytes = pix.tobytes("png")
                ext = "png"  # MuPDF解码JBIG2等PDF原生格式，统一输出可读RGB图片。

                filename = f"page{page_num + 1}_img{img_index + 1}.{ext}"
                filepath = os.path.join(output_dir, filename)

                with open(filepath, "wb") as f:
                    f.write(image_bytes)

                images.append({
                    "path": filepath,
                    "page": page_num + 1,
                    "index": img_index + 1,
                    "filename": filename,
                })
        return images
    finally:
        doc.close()
