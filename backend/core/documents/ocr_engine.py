from backend.config import settings

_ocr = None


class OCRQualityError(RuntimeError):
    """文字区域仍无法恢复时拒绝返回缺行正文。"""


def get_ocr():
    global _ocr
    if _ocr is None:
        from paddleocr import PaddleOCR
        _ocr = PaddleOCR(use_angle_cls=True, lang=settings.OCR_LANG, show_log=False, drop_score=0.0, use_gpu=False, cpu_threads=2)
    return _ocr


def ocr_image(image_path: str, strict: bool = False) -> str:
    """对图片进行 OCR，返回识别文字"""
    try:
        ocr = get_ocr()
        result = ocr.ocr(image_path, cls=True)

        texts = []
        image = None
        if result and result[0]:
            for line in result[0]:
                text, score = line[1]
                if not text.strip() or score < .5:
                    import cv2
                    import numpy as np
                    if image is None:
                        image = cv2.imread(image_path)
                    if image is None:
                        raise OCRQualityError("本地OCR无法读取原图，不能可靠识别文字区域")
                    points = np.asarray(line[0], dtype=np.float32)
                    x0, y0 = np.floor(points.min(axis=0)).astype(int)
                    x1, y1 = np.ceil(points.max(axis=0)).astype(int)
                    if x1 <= x0 or y1 <= y0:
                        raise OCRQualityError("本地OCR文字区域无效，不能可靠识别")
                    original = image[max(0, y0):max(0, min(image.shape[0], y1)),
                                     max(0, x0):max(0, min(image.shape[1], x1))]
                    if not original.size:
                        raise OCRQualityError("本地OCR文字区域无效，不能可靠识别")
                    if original.min() == 255:
                        continue  # 纯白框是检测误报，不能扩边后冒用邻近文字。
                    # 小页码的检测框可能切断笔画；只为失败区域补取少量原图边缘。
                    crop = image[max(0, y0 - 4):max(0, min(image.shape[0], y1 + 4)),
                                 max(0, x0 - 4):max(0, min(image.shape[1], x1 + 4))]
                    if not crop.size:
                        raise OCRQualityError("本地OCR文字区域无效，不能可靠识别")
                    trials = []
                    for region in (crop, cv2.rotate(crop, cv2.ROTATE_180)):
                        retry = ocr.ocr(region, det=False, cls=False)
                        if retry and retry[0]:
                            trials.extend(retry[0])
                    reliable = [(value, confidence) for value, confidence in trials
                                if value.strip() and confidence >= .5]
                    if not reliable:
                        raise OCRQualityError("本地OCR仍有无法可靠识别的文字区域，未静默丢弃正文")
                    text, _ = max(reliable, key=lambda pair: pair[1])
                texts.append(text)

        return "\n".join(texts)
    except OCRQualityError:
        if strict:
            raise
        return ""
    except Exception as exc:
        if strict:
            raise RuntimeError("本地OCR执行失败，请检查模型缓存及图片可读性") from exc
        return ""


def ocr_images_batch(image_paths: list[str]) -> list[str]:
    """保持结果与输入一一对应，复用模型并按单图接口识别。"""
    return [ocr_image(path) for path in image_paths]
