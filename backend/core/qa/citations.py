"""核对回答引用编号；编号存在不代表原文支持答案语义。"""
import re


def check_citations(answer: str, source_count: int) -> dict:
    # 代码示例和显式 Markdown 链接不是系统生成的引用按钮。
    text = re.sub(r"(?ms)^ {0,3}```[^\n]*\n.*?^ {0,3}```[ \t]*$|^ {0,3}~~~[^\n]*\n.*?^ {0,3}~~~[ \t]*$", "", answer)
    text = re.sub(r"`+[^`]*`+", "", text)
    numbers = {int(n) for n in re.findall(r"\[来源(\d+)\](?!\s*\()", text)}
    invalid = sorted(n for n in numbers if not 1 <= n <= source_count)
    status = "warning" if invalid or (source_count and not numbers) else ("valid" if numbers else "not_applicable")
    result = {"status": status, "invalid_indices": invalid}
    if invalid:
        result["notice"] = "回答含不存在的来源编号，请核对原文；本轮未计入完整问答"
    elif source_count and not numbers:
        result["notice"] = "回答未标注有效来源编号；本轮未计入完整问答，请重试并核对原文"
    return result


def validate_citations(answer: str, source_count: int) -> dict:
    result = check_citations(answer, source_count)
    if result["invalid_indices"] or (source_count and result["status"] == "warning"):
        raise ValueError(result["notice"])
    return result
