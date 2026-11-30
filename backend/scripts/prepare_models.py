"""首次联网准备模型缓存；文档入库仍使用本地模型计算。"""
from huggingface_hub import snapshot_download
from backend.config import settings


def main():
    models = [(settings.CLIP_MODEL_NAME, settings.CLIP_MODEL_REVISION),
              ("BAAI/bge-reranker-v2-m3", "main")]
    for name, revision in models:
        path = snapshot_download(repo_id=name, revision=revision)
        print(f"模型缓存已准备：{name}；本地路径：{path}")
    print("后续编码仅本地加载；请保留缓存，并在重建报告中核对实际模型版本。")


if __name__ == "__main__":
    main()
