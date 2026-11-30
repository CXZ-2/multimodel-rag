"""本轮资料用途与文件澄清续办；状态只来自当前会话已保存的最近回答。"""
import re

from backend.core.qa.document_context import _names, _normal, _forms, name_candidates, resolve_document

AFFIRM = r'是的|是|对|对的|没错|就是这份|就这个|确认|确定'
REJECT = r'不是|不是这份|不是这个|不对|取消|跳过|算了|不用了'
REFERENCE = r'它|该法|本法|这部|这份|这个方法|上述|刚才|继续|何时|什么时候|有哪些|有什么|讲了什么|讲了些|为什么|第[一二三四五六七八九十百\d]+条'
GLOBAL = r'(?:所有|全部|整个|全)(?:的)?知识库|查全库|改查全库|不限(?:定)?(?:文件|法规|范围)|取消(?:文件|法规|范围)?限定'
UNAVAILABLE = '所选文件当前不可用，请重新选择、上传资料或改查全库。'


def latest_state(history):
    for row in reversed(history or []):
        if row.get('role') == 'assistant':
            return row.get('_scope_state') or {'status': 'confirmed',
                'documents': row.get('_documents') or ([row['_document']] if row.get('_document') else [])}
    return {}


def _refs(docs):
    return [{k: doc[k] for k in ('id', 'filename', 'generation') if k in doc} for doc in docs]


def build_background_notice(names, catalogue, rows):
    obtained, missing = [], []
    for name in dict.fromkeys(names):
        matches = [doc for doc in catalogue
                   if _normal(name).removeprefix('中华人民共和国') in _forms(doc)]
        found = len(matches) == 1 and any(
            row.get('text', '').strip()
            and str(row.get('doc_id') or row.get('metadata', {}).get('source_doc_id')) == str(matches[0]['id'])
            and (row.get('generation') is None or matches[0].get('generation') is None
                 or row['generation'] == matches[0]['generation']) for row in rows)
        (obtained if found else missing).append('《' + name + '》')
    parts = []
    if obtained:
        parts.append('本轮已取得' + '、'.join(obtained) + '的部分原文，仅据所列片段作答，片段以外的背景前提未核实')
    if missing:
        parts.append('本轮未确认取得' + '、'.join(missing) + '的对应原文，相关背景前提未核实')
    return '背景说明：' + '；'.join(parts) + '。' if parts else ''


def prepare_scope(question, history, catalogue, normalizer):
    state = latest_state(history)
    previous = state.get('documents', [])
    excluded = list(state.get('excluded_document_ids', []))
    short = question.strip().strip('。！!？?，, ')
    affirmative = bool(re.fullmatch(AFFIRM, short))
    rejected = bool(re.fullmatch(REJECT, short))
    global_request = bool(re.search(GLOBAL, question))
    effective = question
    resumed = False
    diagnostics = {'stage': 'scope', 'action': 'new_question'}
    scope = {'document': None, 'clarification': None}
    pending = state.get('status') == 'pending'

    def finish(record, selected_scope=scope, status='cleared'):
        docs = selected_scope.get('documents') or ([selected_scope['document']] if selected_scope.get('document') else [])
        record.update(original_question=question, effective_question=effective,
                      scope_diagnostics=diagnostics,
                      dialogue_state={'version': 1, 'status': status, 'original_question': effective,
                                      'documents': _refs(docs), 'candidates': selected_scope.get('candidates', []),
                                      'excluded_document_ids': excluded})
        return selected_scope, record, effective

    def clarify(message, options=None):
        options = [{**row, **({'generation': doc['generation']} if 'generation' in doc else {})}
                   for row in (options or [])
                   for doc in catalogue if str(doc['id']) == str(row['id'])]
        selected_scope = {'document': None, 'clarification': message, 'candidates': options or []}
        record = {'retrieval_query': effective, 'rewrite_status': 'clarification', 'needs_clarification': True,
                  'clarification_reason': 'document_reference', 'clarification_question': message,
                  'document_candidates': options or []}
        diagnostics['reason'] = message
        return finish(record, selected_scope, 'pending')

    if global_request and re.search(r'只(?:能)?(?:根据|依据|按|用)\s*《', question):
        return clarify('本轮同时要求只用指定文件和查全库，请选择检索范围。')

    numbered = re.fullmatch(r'(?:第)?([一二三123])(?:个|份)?', short) if pending else None
    named_choice = pending and any(_normal(short).removeprefix('就是') == _normal(d['filename'].rsplit('.', 1)[0])
                                  for d in state.get('candidates', []))
    if affirmative or numbered or named_choice:
        options = state.get('candidates', []) if pending else []
        if not options and affirmative:
            return clarify('当前没有待确认的文件，请提出具体问题或重新选择文件。')
        effective = state.get('original_question') or question
        if numbered:
            number = {'一': 1, '二': 2, '三': 3, '1': 1, '2': 2, '3': 3}[numbered[1]]
            chosen = options[number - 1:number]
            if not chosen:
                return clarify('该序号不在候选中，请重新选择。', options)
        else:
            chosen = options if affirmative else [d for d in options if _normal(d['filename'].rsplit('.', 1)[0]) in _normal(question)]
        if chosen:
            effective = state.get('original_question') or question
            if len(chosen) != 1:
                return clarify('请明确选择哪份文件：' + '、'.join(d['filename'] for d in chosen), chosen)
            doc = next((d for d in catalogue if str(d['id']) == str(chosen[0]['id'])), None)
            if doc is None:
                return clarify(UNAVAILABLE)
            if chosen[0].get('generation') is not None and chosen[0]['generation'] != doc.get('generation'):
                return clarify('候选文件内容已更新，请重新确认当前文件。', _refs([doc]))
            scope = {'document': doc, 'clarification': None}
            resumed = True
            diagnostics['action'] = 'confirm_document'
    if rejected:
        diagnostics['action'] = 'cancel'
        return finish({'retrieval_query': question, 'rewrite_status': 'success', 'needs_clarification': True,
                       'clarification_question': '已取消本次文件确认。请直接提出新问题，或说明要查全库。'})

    # 全库取消旧限定，不自动把该文件列入黑名单；显式“不使用X”另行排除。
    if global_request:
        diagnostics['action'] = 'all'
        previous = []
        excluded = []
        if re.fullmatch(r'(?:改查|查询|查|在)?(?:全部知识库|所有知识库|全库)(?:中查找)?', short) and state.get('original_question'):
            effective = state['original_question']
            diagnostics['action'] = 'resume_global'
    if not resumed:
        inherited = []
        if not global_request and re.search(REFERENCE, question):
            inherited = [d for d in catalogue if any(str(d['id']) == str(p['id']) for p in previous)]
            if previous and len(inherited) != len(previous) and not _names(question):
                return clarify(UNAVAILABLE)
        context = [{'role': 'assistant', 'content': '', '_documents': _refs(inherited)}] if inherited else []
        scope = resolve_document(question, context, catalogue)
        if global_request:
            scope = {'document': None, 'clarification': None}

    options = scope.get('candidates') or name_candidates(effective, catalogue)
    docs = scope.get('documents') or ([scope['document']] if scope.get('document') else [])
    attachments = [doc for doc in catalogue if 'attachment' in doc]
    if re.search(r'刚上传', question) and not _names(question) and attachments:
        scope = {'document': attachments[-1], 'clarification': None}
        docs = [attachments[-1]]
    if docs and re.search(r'附件|补充资料', question) and len(attachments) > 1 and all('attachment' not in doc for doc in docs):
        return clarify('请明确要补充使用哪份当前会话附件。', _refs(attachments))
    if any('attachment' in doc and getattr(doc['attachment'], 'status', 'done') != 'done' for doc in docs):
        return clarify('所选附件尚未处理完成或处理失败，请检查状态后重试。')
    # 每个提及各取名称候选，避免把无关全目录塞进每次模型调用。
    pool = list(docs) + options + [d for d in catalogue if any(str(d['id']) == str(p['id']) for p in previous)]
    for name in _names(effective):
        pool += name_candidates('《' + name + '》', catalogue)
    candidates = _refs(list({str(d['id']): d for d in pool}.values()))
    # 分数仅随名称候选提供；其余目录用于让模型选择真实ID，不提供正文或私有配置。
    scores = {str(d['id']): d.get('name_score') for d in options}
    for doc in candidates:
        if scores.get(str(doc['id'])) is not None:
            doc['name_score'] = scores[str(doc['id'])]
    record = normalizer(effective, history, candidates=candidates,
                        confirmed_documents=_refs(docs) or None,
                        scope_context={'previous_documents': previous, 'scope_cleared': global_request,
                                       'confirmed_selection': resumed,
                                       'current_instruction': question,
                                       'excluded_document_ids': excluded})
    diagnostics.update(rewrite_status=record.get('rewrite_status'),
                       rewrite_failure=record.get('degradation_reason'))
    action = record.get('scope_action')
    mentions = record.get('document_mentions') or []
    target_names = [m['name'] for m in mentions if m['role'] == 'target']
    background = [m['name'] for m in mentions if m['role'] == 'background']
    diagnostics['document_mentions'] = mentions
    if background and not target_names and action == 'clarify' and record.get('clarification_reason') == 'document_reference':
        # 背景缺失只能局部说明，不能由一次矛盾的模型输出升级成整问阻断。
        action = 'all'
        diagnostics['background_clarification_ignored'] = True

    ids = record.get('target_document_ids') or ([record['target_document_id']] if record.get('target_document_id') else [])
    if action is None and ids and record.get('rewrite_status') == 'success' and not record.get('needs_clarification'):
        action = 'documents'
    known = {str(d['id']): d for d in catalogue}
    if any(str(i) not in known for i in ids + list(record.get('excluded_document_ids') or [])):
        return clarify('文件识别结果未通过核验，请明确文件，或改查全库。')

    if action == 'all' and not re.search(REFERENCE, question):
        excluded = []
    for identity in record.get('excluded_document_ids') or []:
        valid_names = [m['name'] for m in mentions if m['role'] == 'excluded'
                       and _normal(m['name']).removeprefix('中华人民共和国') in _forms(known[str(identity)])]
        if not valid_names or not any(re.search(r'(?:不要使用|不使用|排除|不得使用)\s*《?' + re.escape(name), question)
                                             for name in valid_names):
            return clarify('排除文件的依据不明确，请明确要排除哪份文件。')
        if str(identity) not in excluded:
            excluded.append(str(identity))
    if re.search(r'不要使用|不使用|排除|不得使用', question):
        for name in _names(question):
            if re.search(r'(?:不要使用|不使用|排除|不得使用)\s*《?' + re.escape(name), question):
                matches = [d for d in catalogue if _normal(name).removeprefix('中华人民共和国') in _forms(d)]
                if len(matches) != 1:
                    return clarify('请明确要排除哪份文件；未擅自排除相似名称的资料。', name_candidates(name, catalogue))
                if str(matches[0]['id']) not in excluded:
                    excluded.append(str(matches[0]['id']))

    explicit_targets = re.findall(r'(?:只(?:能)?|仅(?:能)?)\s*(?:根据|依据|按|用|使用)\s*《([^》]+)》', effective)
    if resumed:
        action = 'documents'
    elif global_request:
        action = 'all'
    elif explicit_targets:
        action, target_names = 'documents', explicit_targets
    elif action == 'inherit' and (target_names or (_names(effective) and not background)):
        action = 'documents'
    elif action == 'all' and target_names:
        action = 'documents'
    elif action == 'all' and _names(effective) and not record.get('excluded_document_ids'):
        # 模型不得仅以“查全库”输出绕过用户明确指定的依据。
        if re.search(r'只(?:能)?(?:根据|依据|按|用)|必须(?:根据|依据)', effective):
            action = 'documents'

    if action == 'all':
        scope = {'document': None, 'clarification': None}
    elif action == 'documents' and not resumed:
        if target_names:
            target_text = '、'.join('《' + name + '》' for name in target_names)
            scope = resolve_document(target_text, [], catalogue)
        if ids and not scope.get('document') and not scope.get('documents'):
            lead = options[0].get('name_score', 0) if options else 0
            gap = lead - (options[1].get('name_score', 0) if len(options) > 1 else 0)
            if len(target_names) <= 1 and len(ids) == 1 and options and ids[0] == options[0]['id'] and lead >= .65 and gap >= .12:
                scope = {'document': known[str(ids[0])], 'clarification': None, 'inferred': True, 'candidates': options}
            elif scope.get('clarification'):
                diagnostics['candidate_rejection'] = 'name_score_or_selection_not_accepted'
    elif action == 'inherit':
        if not previous:
            return clarify('当前没有已确认的文件对象，请指定文件或改查全库。', options)
        selected = [known[str(p['id'])] for p in previous if str(p['id']) in known]
        if len(selected) != len(previous):
            return clarify(UNAVAILABLE)
        scope = {'document': selected[0] if len(selected) == 1 else None, 'documents': selected, 'clarification': None}
    elif action == 'clarify':
        return clarify(record.get('clarification_question') or '请明确查询对象，或说明改查全库。', options)

    docs = scope.get('documents') or ([scope['document']] if scope.get('document') else [])
    if docs and ids and set(map(str, ids)) != {str(d['id']) for d in docs} and action != 'all':
        return clarify('识别文件与本轮明确名称不一致，请确认使用哪份文件。', _refs(docs))
    if action == 'documents' and not docs and not scope.get('clarification'):
        return clarify('尚未确定指定文件，请选择文件、上传资料或改查全库。', options)
    if any(str(d['id']) in excluded for d in docs):
        return clarify('指定文件同时被要求排除，请选择使用该文件或排除后查全库。')
    if scope.get('clarification'):
        diagnostics['candidate_rejection'] = diagnostics.get('candidate_rejection') or record.get('degradation_reason') or 'selection_unconfirmed'
        return clarify(scope['clarification'] + ' 可上传资料、选择候选、跳过或改查全库。', scope.get('candidates') or options)
    if record.get('needs_clarification') and record.get('clarification_reason') != 'document_reference':
        return finish(record, scope)
    if docs or action == 'all':
        record.update(needs_clarification=False, clarification_question=None)
        if record.get('rewrite_status') == 'clarification':
            record['rewrite_status'] = 'success'
    if background:
        record['scope_notice'] = ('本轮书名用于背景或条件，不将其作为唯一检索范围；未提供文件内容或未取得对应原文的部分未核实：' +
                                  '、'.join(background) + '。不能将用户前提自动当作事实。')
        record['background_notice'] = build_background_notice(background, catalogue, [])
    if global_request:
        record['scope_notice'] = record.get('scope_notice', '') + '用户本轮已要求查全库，旧问题中的文件限定已取消，不得重新要求确认旧文件。'
    if docs:
        record['scope_notice'] = record.get('scope_notice', '') + '已确认文件对象；仍须核验其中具体规范编号、版本和条文，文件确认不等于结论正确。'
    diagnostics['action'] = 'documents' if docs else 'all'
    return finish(record, scope, 'confirmed' if docs else 'cleared')
