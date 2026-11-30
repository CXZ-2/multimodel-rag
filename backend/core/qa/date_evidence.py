"""日期问题的原文证据：法律动作分开记录，不把通过等同公布。"""
import re

DATE = r'\d{4}年\d{1,2}月\d{1,2}日|\d{4}[-/]\d{1,2}[-/]\d{1,2}'
ACTION = r'发布|公布|颁布|施行|生效|实施|通过|修订|修正'
LABELS = {'published': '公布', 'effective': '施行', 'adopted': '通过', 'revised': '修正'}


def date_events(text):
    """只认同一句、同一日期之后的首个动作，或紧邻日期之前的标签。"""
    text = re.sub(r'\s+', '', text)
    dates = list(re.finditer(DATE, text))
    events = []
    for i, match in enumerate(dates):
        before = text[max(0, match.start() - 12):match.start()]
        after = text[match.end():dates[i + 1].start() if i + 1 < len(dates) else len(text)]
        # 截止、区间、预计日期不能冒充已经发生事件的精确日期。
        if re.match(r'前|后|左右|许|至|到|以前|以后|之前|之后|以来', after) or re.search(
                r'(?:拟于|预计|计划|不晚于|不早于|截至|截止|至|到)$', before):
            continue
        label = re.search(rf'({ACTION})(?:日期|时间)?[为是：:于自从]*$', before)
        if label and re.search(r'(?:拟|预计|计划|尚未|未|建议).{0,8}$', before[:label.start()]):
            continue
        action = label[1] if label else None
        if not action:
            clause = re.split(r'[。；\n]', after, maxsplit=1)[0]
            direct = re.match(rf'(?:起|开始|正式|予以)*({ACTION})', clause)
            if direct:
                action = direct[1]
                following = clause[direct.end():]
                if (action == '通过' and re.match(r'验收|检查|考核|评审|测试|审核|培训|资格|审查', following) or
                        action == '实施' and following and not re.match(r'[，、）)]|$|日期', following)):
                    action = None
            elif before.endswith('根据') and re.search(r'(?:决定|条例|法)[》〉）)]*(?:第[一二三四五六七八九十]+次)?(修正|修订)', clause):
                action = re.search(r'(修正|修订)', clause)[1]
            elif re.match(r'第[^。；]{0,160}(?:全国人民代表大会|常务委员会)[^。；]{0,100}会议(?:审议)?通过', clause):
                action = '通过'
        if action:
            role = next(key for key, values in [('published', ('发布', '公布', '颁布')),
                ('effective', ('施行', '生效', '实施')), ('adopted', ('通过',)),
                ('revised', ('修订', '修正'))] if action in values)
            item = (role, match[0])
            if item not in events:
                events.append(item)
    return events


def required_evidence(question, rows, articles=None):
    """独立保留点名条文和日期证据，不参与语义分数阈值淘汰。"""
    from backend.core.qa.query_rewrite import _date_intents
    intents = _date_intents(question)
    articles = set(re.findall(r'第[零〇一二三四五六七八九十百千万两\d]+条', question)) if articles is None else articles
    selected = [dict(row, evidence_required=True) for row in rows
                if row.get('metadata', {}).get('article_number') in articles]
    if intents:
        # 所问动作不存在时保留已有日期，以明确说明通过/修正不等于公布。
        dated = [row for row in rows if date_events(row.get('text', ''))]
        for row in dated:
            if any(role in intents for role, _ in date_events(row['text'])) or not any(
                    role in intents for candidate in dated for role, _ in date_events(candidate['text'])):
                selected.append(dict(row, evidence_required=True))
    from backend.core.qa.document_context import substantive_evidence
    return substantive_evidence(selected)


def date_answer(question, rows):
    """日期单问及点名条文加日期的复合问，可直接引用原文完成。其余仍走常规生成。"""
    from backend.core.qa.query_rewrite import _date_intents
    intents = _date_intents(question)
    if not intents:
        return None
    articles = set(re.findall(r'第[零〇一二三四五六七八九十百千万两\d]+条', question))
    from backend.core.qa.document_context import _names
    remainder = question
    for name in _names(question):
        remainder = remainder.replace(name, '')
    if not articles and re.search(r'职责|要求|哪些|如何|为什么|能否|可以|登记|总结|概括|主要内容', remainder):
        return None
    identities = {str(row.get('doc_id') or row.get('doc_name') or '') for row in rows}
    if len(identities) > 1:
        return None  # 多对象必须分别回答，不能把甲文件的日期套到乙文件。
    output = []
    if articles:
        present = {r.get('metadata', {}).get('article_number') for r in rows}
        if articles - present:
            return None
        # 包含完整被问条文，不截掉签名、禁止复工等条件。
        for i, row in enumerate(rows, 1):
            if row.get('metadata', {}).get('article_number') in articles:
                output.append(row['text'].strip() + f'[来源{i}]')
    events = [(role, date, i) for i, row in enumerate(rows, 1)
              for role, date in date_events(row.get('text', ''))]
    if not events:
        if any(re.search(DATE, row.get('text', '')) for row in rows):
            refs = ''.join(f'[来源{i}]' for i, row in enumerate(rows, 1) if re.search(DATE, row.get('text', '')))
            output.append('当前原文中的日期未能明确对应所问法律动作，不能据此确认精确日期。' + refs)
            return '\n\n'.join(output)
        return None
    for role in LABELS:
        if role not in intents:
            continue
        matches = list(dict.fromkeys((date, i) for kind, date, i in events if kind == role))
        if matches:
            output.append('原文记载的' + LABELS[role] + '日期：' + '；'.join(
                f'{date}[来源{i}]' for date, i in matches) + '。')
        else:
            known = list(dict.fromkeys(f'{date}（{LABELS[kind]}）[来源{i}]' for kind, date, i in events))
            output.append('当前已读取原文记载：' + '；'.join(known) + '。这些日期不能直接等同于' +
                          LABELS[role] + '日期；尚无足够原文依据确认该日期。')
    return '\n\n'.join(output)


def evidence_answer(question, rows, summary=False):
    """生成前绑定证据，避免先向用户流出错误引用再修订。"""
    if summary:
        from backend.core.qa.answer_style import answer_limit, bound_summary
        limit = answer_limit(question, rows, summary=True)
        return bound_summary(question, rows, limit) if limit is not None else None
    return date_answer(question, rows)
