from PIL import Image
from backend.config import settings
import threading
from pathlib import Path

_model = None
_processor = None
_model_lock = threading.Lock()


def local_model_path(name: str, revision: str = "main") -> str:
    """先解析缓存目录，避免旧 Transformers 仍按在线名称探测权重格式。"""
    if Path(name).is_dir():
        return name
    from huggingface_hub import snapshot_download
    return snapshot_download(repo_id=name, revision=revision, local_files_only=True)


def get_model():
    global _model, _processor
    with _model_lock:
        if _model is None:
            from transformers import ChineseCLIPModel, ChineseCLIPProcessor
            options = {"revision": settings.CLIP_MODEL_REVISION, "local_files_only": settings.EMBEDDING_LOCAL_ONLY}
            source = local_model_path(settings.CLIP_MODEL_NAME, settings.CLIP_MODEL_REVISION) if settings.EMBEDDING_LOCAL_ONLY else settings.CLIP_MODEL_NAME
            model = ChineseCLIPModel.from_pretrained(source, **options)
            options["revision"] = getattr(model.config, "_commit_hash", None) or settings.CLIP_MODEL_REVISION
            processor = ChineseCLIPProcessor.from_pretrained(source, **options)
            if model.config.projection_dim != 512:
                raise ValueError("首版 CLIP 集合为 512 维，更换编码模型需独立迁移，不能直接混用")
            model.eval()
            _model, _processor = model, processor
    return _model, _processor


def embed_text(text: str) -> list[float]:
    """文本编码为向量"""
    return embed_texts_batch([text])[0]


def _embed_image_pil(image: Image.Image) -> list[float]:
    """PIL Image 编码为向量"""
    import torch
    model, processor = get_model()
    inputs = processor(images=image, return_tensors="pt", input_data_format="channels_last")
    with torch.no_grad():
        features = model.get_image_features(**inputs)
    features = features / features.norm(dim=-1, keepdim=True)
    return features[0].tolist()


def embed_image(image_path: str) -> list[float]:
    """图片路径 → 向量"""
    image = Image.open(image_path).convert("RGB")
    return _embed_image_pil(image)


def embed_image_base64(image_base64: str) -> list[float]:
    """Base64 → 图片向量"""
    import base64
    from io import BytesIO
    img_bytes = base64.b64decode(image_base64)
    image = Image.open(BytesIO(img_bytes)).convert("RGB")
    return _embed_image_pil(image)


def embed_texts_batch(texts: list[str]) -> list[list[float]]:
    """批量文本编码，减少模型前向推理次数"""
    if not texts:
        return []
    import torch
    model, processor = get_model()
    limit = model.config.text_config.max_position_embeddings
    for text in texts:
        if len(processor.tokenizer.encode(text, add_special_tokens=True)) > limit:
            raise ValueError(f"文本超过本地编码模型 {limit} token 上限，请分块或缩短问题")
    all_embeddings = []
    batch_size = 32
    for i in range(0, len(texts), batch_size):
        batch = texts[i:i + batch_size]
        inputs = processor(text=batch, return_tensors="pt", padding=True)
        with torch.no_grad():
            features = model.get_text_features(**inputs)
        features = features / features.norm(dim=-1, keepdim=True)
        all_embeddings.extend(features.tolist())
    return all_embeddings


def embed_images_batch(image_paths: list[str]) -> list[list[float]]:
    """批量图片编码"""
    if not image_paths:
        return []
    import torch
    model, processor = get_model()
    all_embeddings = []
    batch_size = 16
    for i in range(0, len(image_paths), batch_size):
        batch = []
        try:
            for path in image_paths[i:i + batch_size]:
                with Image.open(path) as image:
                    batch.append(image.convert("RGB"))
            inputs = processor(images=batch, return_tensors="pt", input_data_format="channels_last")
            with torch.no_grad():
                features = model.get_image_features(**inputs)
            features = features / features.norm(dim=-1, keepdim=True)
            all_embeddings.extend(features.tolist())
        finally:
            for image in batch:
                image.close()
    return all_embeddings


def prepare_embedding_chunks(chunks: list[dict]) -> list[dict]:
    """按实际 tokenizer 校验子片段，字符二分保证尾部不会截断。"""
    if not chunks:
        return []
    from backend.core.documents.article_splitter import retrieval_text
    model, processor = get_model()
    limit = model.config.text_config.max_position_embeddings
    output = []
    for chunk in chunks:
        remaining = chunk["text"]
        part = 0
        while remaining:
            low, high = 1, len(remaining)
            while low <= high:
                middle = (low + high) // 2
                fits = len(processor.tokenizer.encode(retrieval_text(chunk, remaining[:middle]), add_special_tokens=True)) <= limit
                if fits:
                    low = middle + 1
                else:
                    high = middle - 1
            if high < 1:
                raise ValueError("编码模型无法容纳单个字符，请检查 tokenizer 配置")
            part += 1
            item = {**chunk, "text": remaining[:high], "chunk_id": f"{chunk['chunk_id']}:t{part}",
                    "embedding_text": retrieval_text(chunk, remaining[:high]),
                    "metadata": {**chunk["metadata"], "token_part_index": part}}
            output.append(item)
            remaining = remaining[high:]
    return output


def embedding_manifest() -> dict:
    model, _ = get_model()
    return {"model": settings.CLIP_MODEL_NAME,
            "revision": getattr(model.config, "_commit_hash", None) or settings.CLIP_MODEL_REVISION,
            "dimension": model.config.projection_dim,
            "max_tokens": model.config.text_config.max_position_embeddings,
            "text_template": "metadata-v1", "normalization": "l2", "query_prefix": "", "local_only": settings.EMBEDDING_LOCAL_ONLY}
