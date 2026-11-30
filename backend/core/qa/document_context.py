"""先确认文档，再按正文取材；不靠相似名称擅自选择法律。"""
import re
import json
from difflib import SequenceMatcher
from pathlib import Path

NAMES = re.compile(r'《([^》]+)》|(中华人民共和国[\u4e00-\u9fff]{1,25}?(?:法(?:实施条例|实施办法)?|条例|办法))')
PLAIN_NAMES = re.compile(r'(?:^|[，。！？；：:\s])(?:请问|请|帮我|根据|依据|关于|介绍|总结|概括|查一下|查阅)*([\u4e00-\u9fff]{1,25}?(?:法(?:实施条例|实施办法)?|条例|办法|法典))(?=的|是|有|讲|怎|如何|何时|什么时候|规定|要求|适用|第|[，。！？；\s]|$)')


def _names(text):
    names = [quoted or name for quoted, name in NAMES.findall(text)]
    if names:
        return names
    # “方法/做法”等日常表达不代表用户切换了法规。
    return [name for name in PLAIN_NAMES.findall(text)
            if not name.endswith(('方法', '做法', '说法', '看法', '想法', '算法', '写法', '用法'))
            and not re.fullmatch(r'(?:该|本|此|这部|这个|这份|上述)(?:法|条例|办法)', name)]


def _normal(text):
    return re.sub(r'[^\w\u4e00-\u9fff]', '', text).lower()


def _title(doc):
    return Path(doc['filename']).stem


def _forms(doc):
    """只使用文件本名、业务题名及人工确认别名，不让模型创建别名。"""
    config = Path(__file__).resolve().parents[2] / 'data' / 'regulation_aliases.json'
    aliases = json.loads(config.read_text(encoding='utf-8')) if config.exists() else {}
    names = [_title(doc), doc.get('document_title') or ''] + list(doc.get('aliases') or [])
    names += aliases.get(_title(doc), [])
    return {_normal(name).removeprefix('中华人民共和国') for name in names if isinstance(name, str) and len(_normal(name)) >= 2}


def name_candidates(question, catalogue):
    """核心名称的字符顺序和相邻片段共同排序；分数不是正确概率。"""
    names = [_normal(name).removeprefix('中华人民共和国') for name in _names(question)]
    result = []
    for doc in catalogue:
        best = 0.0
        for name in names:
            for form in _forms(doc):
                left = {name[i:i + 2] for i in range(len(name) - 1)}
                right = {form[i:i + 2] for i in range(len(form) - 1)}
                adjacent = 2 * len(left & right) / max(1, len(left) + len(right))
                score = .75 * SequenceMatcher(None, name, form).ratio() + .25 * adjacent
                best = max(best, score)
        if best >= .35:
            result.append({'id': doc['id'], 'filename': doc['filename'], 'name_score': round(best, 4)})
    return sorted(result, key=lambda row: row['name_score'], reverse=True)[:3]


BUSINESS_METADATA = ('document_title', 'document_version', 'published_at', 'effective_at',
                     'source_url', 'uploaded_at', 'metadata_origin')


def _legacy_metadata(rows):
    """历史代只恢复实际保存的字段，不读取待生效编辑值。"""
    result = {}
    for key in BUSINESS_METADATA:
        values = {row[key] for row in rows if key in row}
        if len(values) > 1:
            raise ValueError('当前版本资料信息不一致，请核对并重新入库')
        if values:
            result[key] = values.pop()
    if result.get('metadata_origin') == '用户确认':
        result['confirmed'] = True
    return result


def document_catalogue():
    from sqlalchemy import select, tuple_
    from sqlalchemy.orm import Session
    from backend.core.retrieval.chunk_store import business_scope
    from backend.models.database import sync_engine
    from backend.models.documents import Document, DocumentChunk, DocumentParse
    with Session(sync_engine) as db:
        active = [business_scope(), Document.active_generation > 0,
                  Document.status.notin_(['deleting', 'delete_failed'])]
        docs = db.execute(select(Document, DocumentParse.structure['metadata_snapshot']).outerjoin(
            DocumentParse, (DocumentParse.doc_id == Document.id) &
            (DocumentParse.generation == Document.active_generation)).where(*active)).all()
        legacy = {}
        for doc_id, generation, meta in db.execute(select(DocumentChunk.doc_id, DocumentChunk.generation,
                DocumentChunk.chunk_metadata).where(tuple_(DocumentChunk.doc_id, DocumentChunk.generation).in_(
                    [(d.id, d.active_generation) for d, _ in docs]))):
            legacy.setdefault((doc_id, generation), []).append(meta)
        result = []
        for d, snapshot in docs:
            meta = snapshot if snapshot is not None else _legacy_metadata(legacy.get((d.id, d.active_generation), []))
            result.append({'id': str(d.id), 'filename': d.filename, 'file_path': d.file_path,
                           'generation': d.active_generation, 'aliases': meta.get('aliases', []),
                           'document_title': meta.get('document_title'), 'metadata_snapshot': meta})
        return result


def resolve_document(question, history, catalogue):
    def exact(text):
        compact = _normal(text)
        explicit = [_normal(name) for name in _names(text)]
        plain = not NAMES.search(text)
        matches = []
        for doc in catalogue:
            title = _normal(_title(doc))
            alias = title.removeprefix('中华人民共和国')
            forms = _forms(doc)
            if not explicit and any(alias + suffix in compact for suffix in ('实施条例', '实施办法')):
                continue
            if ((explicit and any(name == title or name.removeprefix('中华人民共和国') in forms or
                                  (plain and any(len(form) >= 5 and name.endswith(form) for form in forms)) for name in explicit)) or
                    (not explicit and (title in compact or any(form in compact for form in forms)))):
                matches.append(doc)
        return matches

    matches = exact(question)
    explicit_names = list(dict.fromkeys(_normal(name) for name in _names(question)))
    if len(explicit_names) > 1:
        selected = []
        for name in explicit_names:
            candidates = [doc for doc in matches if name == _normal(_title(doc)) or
                          name.removeprefix('中华人民共和国') in _forms(doc)]
            if len(candidates) != 1:
                return {'document': None, 'clarification': '请明确每份资料的完整名称及版本。'}
            if candidates[0] not in selected:
                selected.append(candidates[0])
        return {'document': None, 'documents': selected, 'clarification': None}
    if not matches and re.search(r'它们|这些资料|这两份|上述文件', question):
        for message in reversed(history or []):
            remembered = message.get('_documents') or ([message['_document']] if message.get('_document') else [])
            if remembered:
                ids = {row['id'] for row in remembered}
                selected = [doc for doc in catalogue if doc['id'] in ids]
                if len(selected) != len(ids):
                    return {'document': None, 'clarification': '部分讨论资料已不可用，请重新选择。'}
                return {'document': selected[0] if len(selected) == 1 else None,
                        'documents': selected, 'clarification': None}
    if not matches:
        for doc in catalogue:
            alias = _normal(_title(doc)).removeprefix('中华人民共和国')
            if any(alias + suffix in _normal(question) for suffix in ('实施条例', '实施办法')):
                return {'document': None, 'clarification': '请确认完整法规名称；实施条例或实施办法不能直接当作其上位法回答。'}
        if re.search(r'附件|补充资料|刚上传', question):
            attached = [doc for doc in catalogue if 'attachment' in doc]
            if len(attached) == 1:
                return {'document': attached[0], 'clarification': None}
            return {'document': None, 'clarification': '请明确要使用哪份会话附件。' if attached else '当前会话没有可用附件，请先上传补充资料。'}
    if not matches:
        for candidate in _names(question):
            similar = name_candidates(question, catalogue)
            if similar:
                return {'document': None, 'candidates': similar,
                        'clarification': '未找到完全一致的名称。你指的是哪份文件：' + '、'.join(d['filename'] for d in similar) + '？'}
            return {'document': None, 'clarification': f'知识库没有匹配到《{candidate}》，请确认文件名称。'}
    if not matches:
        for message in reversed(history or []):
            if len(message.get('_documents', [])) > 1:
                return {'document': None, 'clarification': '上一轮涉及多份资料，请明确“它”指哪份文件。'}
            remembered = message.get('_document', {}).get('id')
            if remembered:
                matches = [doc for doc in catalogue if doc['id'] == remembered]
                if matches:
                    break
                return {'document': None, 'clarification': '当前讨论的文件已不在可用资料中，请重新选择文件。'}
            if message.get('role') != 'user':
                continue
            matches = exact(message.get('content', ''))
            if matches:
                break
            if _names(message.get('content', '')):
                return {'document': None, 'clarification': '上一轮提到的法规名称尚未确认，请补充完整文件名称后继续。'}
    if len(matches) > 1:
        return {'document': None, 'clarification': '找到多份匹配文件，请指定完整文件名或版本：' +
                '、'.join(d['filename'] for d in matches)}
    return {'document': matches[0] if matches else None, 'clarification': None}


def focus_question(question, doc):
    title = _title(doc)
    for name in sorted({title, title.removeprefix('中华人民共和国')}, key=len, reverse=True):
        question = question.replace(name, '')
    question = re.sub(r'^\s*(?:根据|依据|按照|请问|知识库这份|知识库里的)+', '', question)
    return question.strip('《》 ，,：:。') or title


def substantive_evidence(items):
    result, seen = [], set()
    for item in items:
        text = item.get('text', '').strip()
        meta = item.get('metadata') or {}
        if not text or (not meta.get('content_type') and not meta.get('article_number') and meta.get('chapter')
                        and len(re.sub(r'\s+', '', text)) < 35 and not re.search(r'[。；！？]', text)):
            continue
        key = ((item.get('doc_id'), item['chunk_id']) if item.get('chunk_id') else
               (item.get('doc_id'), item.get('article_id') or re.sub(r'\s+', '', text),
                meta.get('part_index'), meta.get('token_part_index')))
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def document_candidates(question, items, top_k=24):
    """仅在已确认文件内部召回；先保留相关候选再做昂贵的语义重排。"""
    if len(items) <= top_k:
        return items
    from rank_bm25 import BM25Okapi
    from backend.core.retrieval.bm25_index import _tokenize
    corpus = [_tokenize(re.sub(r'\s+', '', item['text'])) for item in items]
    scores = BM25Okapi(corpus).get_scores(_tokenize(question))
    return [item for _, item in sorted(zip(scores, items), key=lambda pair: pair[0], reverse=True)[:top_k]]


def document_evidence(doc):
    """读取当前版本原文结构；历史无结构时只读重解析，不覆盖旧索引。"""
    import uuid
    from sqlalchemy.orm import Session
    from backend.models.database import sync_engine
    from backend.models.documents import DocumentParse, DocumentChunk
    from sqlalchemy import select
    from backend.core.documents.article_splitter import split_articles
    from backend.core.documents.regulation_parser import parse_regulation
    with Session(sync_engine) as db:
        saved = db.get(DocumentParse, (uuid.UUID(doc['id']), doc['generation']))
        if saved:
            parsed = {**saved.structure, 'quality': saved.quality}
        else:
            from backend.core.documents.pdf_parser import parse_document
            parsed = parse_regulation(parse_document(doc['file_path'], Path(doc['filename']).suffix.lower()))
        metadata = doc.get('metadata_snapshot')
        if metadata is None:
            metadata = saved.structure.get('metadata_snapshot') if saved else None
        if metadata is None:
            rows = db.scalars(select(DocumentChunk).where(DocumentChunk.doc_id == uuid.UUID(doc['id']),
                             DocumentChunk.generation == doc['generation'])).all()
            metadata = _legacy_metadata([row.chunk_metadata for row in rows])
    if parsed['quality']['blocking_errors']:
        raise ValueError('文档正文质量检查未通过：' + '；'.join(parsed['quality']['blocking_errors']))
    chunks = split_articles(parsed['raw_pages'], doc['id'], doc['filename'], generation=doc['generation'],
                            parsed=parsed, metadata=metadata, max_chars=1200)
    # 直接读取原文的片段不是旧索引片段，不能冒用旧chunk_id。
    return [{**c, 'type': 'text', 'chunk_id': None, 'doc_name': doc['filename'],
             'score': 1.0, 'metadata': {**c['metadata'], 'source_doc_id': doc['id'],
                                      'source_scope': 'document_original'}} for c in chunks]


def attachment_evidence(row):
    return [{**{k: v for k, v in chunk.items() if k not in ('vector', 'embedding_text')},
             'type': 'text', 'doc_id': str(row.id), 'doc_name': row.filename, 'score': 1.0,
             'metadata': {**chunk.get('metadata', {}), 'source_scope': 'conversation_attachment',
                          'source_file': row.filename}} for chunk in row.chunks]
