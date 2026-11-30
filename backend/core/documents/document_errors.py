"""对外只返回受控中文错误；原始异常由调用方留在诊断日志。"""
import re

MESSAGES = {
    'PDF_UNREADABLE': 'PDF无法读取，文件可能损坏或格式异常，请先用阅读器打开并重新导出后上传。',
    'ENCRYPTED': '文档有密码或已加密，请先解除密码后重新上传。',
    'NO_TEXT': '未提取到可检索正文，请检查是否空白、扫描不清或正文不可读。',
    'VECTOR_UNAVAILABLE': '向量处理服务暂不可用，请检查服务运行状态后重试。',
    'LIMIT': '附件内容超过处理限制，请拆分文件后重新上传。',
    'UNSUPPORTED': '当前仅支持PDF和Word .docx，请转换格式后上传。',
    'PROCESSING_FAILED': '文件处理失败，请重试；仍失败时请提供文档编号以便排查。',
}


def public_document_error(value):
    if not value:
        return None
    text = str(value)
    known = re.match(r'^\[DOC_([A-Z_]+)\]', text)
    if known and known[1] in MESSAGES:
        code = known[1]
    elif re.search(r'password|encrypt|加密|密码', text, re.I):
        code = 'ENCRYPTED'
    elif re.search(r'failed to open file|FileDataError|cannot open broken|EmptyFileError', text, re.I):
        code = 'PDF_UNREADABLE'
    elif re.search(r'未提取到|未识别可检索|无可检索|没有有效正文', text):
        code = 'NO_TEXT'
    elif re.search(r'milvus|向量.*(?:不可用|失败)|connect.*(?:19530|6333)', text, re.I):
        code = 'VECTOR_UNAVAILABLE'
    elif re.search(r'片段.*(?:过多|最多)|附件内容过多', text):
        code = 'LIMIT'
    elif '仅支持' in text:
        code = 'UNSUPPORTED'
    else:
        code = 'PROCESSING_FAILED'
    return f'[DOC_{code}] {MESSAGES[code]}'
