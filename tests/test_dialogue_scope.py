"""法规用途、澄清续办及范围边界回归；离线不访问模型或数据库。"""
import json
import unittest
from contextlib import ExitStack
from unittest.mock import patch

DOC = {'id': 'law', 'filename': '中国矿业权评估准则-2008年首批9项-公开汇编整理版.pdf',
       'document_title': '中国矿业权评估准则'}
OTHER = {'id': 'other', 'filename': '其他规定.pdf'}
ORIGINAL = '《矿业权评估准则》（CMVS 11000-2008）规定，矿业权评估默认评估的是“市场价值”。对吗？'
BACKGROUND = ('对于服务年限长达数十年的大中型沉积型磷矿，收益途径评估（DCF）的核心要求是完整预测矿山全生命周期的现金流。'
              '除非《矿产资源开发利用方案》明确分期建设且第一期仅为30年，否则评估师必须基于全部可采储量，完整构建长周期的现金流模型。给出依据')


def history(record=None):
    from backend.core.conversations.conversation_history import recent_complete_turns
    record = record or {'original_question': ORIGINAL, 'needs_clarification': True,
                        'document_candidates': [dict(DOC, name_score=.8705)]}
    return recent_complete_turns([
        {'sequence_no': 1, 'turn_no': 1, 'role': 'user', 'content': record['original_question']},
        {'sequence_no': 2, 'turn_no': 1, 'role': 'assistant', 'content': '你指的是哪份文件？', 'rewrite_record': record},
    ])


def normalized(question, **extra):
    return dict(original_question=question, retrieval_query=question,
                needs_clarification=False, rewrite_status='success', **extra)


class ScopeIntegrationTests(unittest.TestCase):
    def prepare(self, question, past=None, result=None, docs=None):
        from backend.core.qa import agents
        rows = [{'doc_id': d['id'], 'text': '评估应依照规范确定目的与参数。', 'score': .9, 'metadata': {}}
                for d in (docs or [DOC, OTHER])]
        with ExitStack() as stack:
            stack.enter_context(patch('backend.core.qa.document_context.document_catalogue', return_value=docs or [DOC, OTHER]))
            rewrite = stack.enter_context(patch('backend.core.qa.query_rewrite.rewrite_question', return_value=result or normalized(question)))
            search = stack.enter_context(patch.object(agents.retriever, 'hybrid_search', return_value=rows))
            evidence = stack.enter_context(patch('backend.core.qa.document_context.document_evidence', return_value=rows[:1]))
            stack.enter_context(patch.object(agents, 'rerank', side_effect=lambda q, rows, **kw: rows))
            stack.enter_context(patch('backend.core.qa.generator.build_messages', return_value=[]))
            prepared = agents._prepare(question, None, past or [])
        return prepared, rewrite, search, evidence

    def test_background_missing_file_does_not_block(self):
        result = normalized(BACKGROUND, scope_action='all', document_mentions=[
            {'name': '矿产资源开发利用方案', 'role': 'background'}])
        (record, _, rows, messages), rewrite, search, _ = self.prepare(BACKGROUND, result=result)
        self.assertFalse(record['needs_clarification'])
        self.assertTrue(search.called)
        self.assertTrue(rows)
        self.assertIn('未核实', messages[0]['content'])
        self.assertEqual(rewrite.call_count, 1)

    def test_complete_new_question_does_not_scan_unresolved_name(self):
        q = '矿山服务年限与可采储量有什么关系？'
        past = history({'original_question': BACKGROUND, 'needs_clarification': True})
        (record, _, _, _), _, search, _ = self.prepare(q, past)
        self.assertFalse(record['needs_clarification'])
        self.assertTrue(search.called)

    def test_cancel_old_scope_goes_global(self):
        q = '不考虑该法规，在所有知识库中寻找判断：长周期现金流有什么要求？'
        (record, _, _, _), _, search, _ = self.prepare(q, history())
        self.assertFalse(record['needs_clarification'])
        self.assertTrue(search.called)
        self.assertEqual(record['dialogue_state']['status'], 'cleared')

    def test_yes_resumes_original_and_persists_input(self):
        (record, _, _, messages), _, search, evidence = self.prepare('是的', history(), result=normalized(ORIGINAL))
        self.assertFalse(record['needs_clarification'])
        self.assertEqual(record['original_question'], '是的')
        self.assertEqual(record['effective_question'], ORIGINAL)
        self.assertEqual(record['target_document']['id'], 'law')
        self.assertTrue(evidence.called)
        self.assertFalse(search.called)
        self.assertEqual(messages[-1]['content'], ORIGINAL)
        self.assertIn('编号', messages[0]['content'])

    def test_multiple_candidates_yes_keeps_choice_pending(self):
        past = history({'original_question': ORIGINAL, 'needs_clarification': True,
                        'document_candidates': [DOC, OTHER]})
        (record, _, _, _), _, search, _ = self.prepare('是的', past)
        self.assertTrue(record['needs_clarification'])
        self.assertFalse(search.called)
        self.assertEqual(len(record['dialogue_state']['candidates']), 2)

    def test_missing_explicit_file_must_not_broaden(self):
        q = '只根据《不存在的方案》回答其要求。'
        (record, _, _, _), _, search, _ = self.prepare(q, result=normalized(q, scope_action='documents'))
        self.assertTrue(record['needs_clarification'])
        self.assertFalse(search.called)
        self.assertIn('全库', record['clarification_question'])

    def test_excluded_document_is_absent_from_final_sources(self):
        q = '不要使用《其他规定》作为依据，查全库说明评估目的。'
        result = normalized(q, scope_action='all', excluded_document_ids=['other'],
                            document_mentions=[{'name': '其他规定', 'role': 'excluded'}])
        (record, _, rows, _), _, _, _ = self.prepare(q, result=result)
        self.assertFalse(record['needs_clarification'])
        self.assertEqual({r['doc_id'] for r in rows}, {'law'})

    def test_unavailable_candidate_does_not_select_another_file(self):
        (record, _, _, _), _, search, _ = self.prepare('是的', history(), docs=[OTHER])
        self.assertTrue(record['needs_clarification'])
        self.assertFalse(search.called)
        self.assertIn('不可用', record['clarification_question'])

    def test_no_pending_in_other_conversation(self):
        (record, _, _, _), _, search, evidence = self.prepare('是的')
        self.assertTrue(record['needs_clarification'])
        self.assertFalse(search.called)
        self.assertFalse(evidence.called)

    def test_new_turn_closes_old_pending_after_reload(self):
        (record, _, _, _), _, _, _ = self.prepare('矿山企业有什么安全责任？', history())
        past = history(record)
        (next_record, _, _, _), _, search, _ = self.prepare('是的', past)
        self.assertTrue(next_record['needs_clarification'])
        self.assertFalse(search.called)

    def test_reject_closes_pending(self):
        (record, _, _, _), rewrite, search, _ = self.prepare('不是', history())
        self.assertEqual(record['dialogue_state']['status'], 'cleared')
        self.assertFalse(search.called)
        self.assertFalse(rewrite.called)

    def test_second_candidate_by_number_resumes_original(self):
        past = history({'original_question': ORIGINAL, 'needs_clarification': True,
                        'document_candidates': [OTHER, DOC]})
        (record, _, _, _), _, _, _ = self.prepare('第二个', past, result=normalized(ORIGINAL))
        self.assertEqual(record['target_document']['id'], 'law')
        self.assertEqual(record['effective_question'], ORIGINAL)

    def test_typo_scope_still_requires_strong_candidate(self):
        q = '《矿业权评估准则》有什么要求？'
        (record, _, _, _), _, _, _ = self.prepare(q, result=normalized(q, scope_action='documents', target_document_id='law'))
        self.assertEqual(record['target_document']['id'], 'law')
        self.assertTrue(record['evidence_verification']['supported_by_target'])

    def test_model_failure_with_explicit_missing_file_stays_scoped(self):
        q = '只根据《不存在的方案》回答其要求。'
        result = {'retrieval_query': q, 'needs_clarification': False, 'rewrite_status': 'degraded',
                  'degradation_reason': 'model_call_failed'}
        (record, _, _, _), _, search, _ = self.prepare(q, result=result)
        self.assertTrue(record['needs_clarification'])
        self.assertFalse(search.called)
        self.assertEqual(record['scope_diagnostics']['rewrite_failure'], 'model_call_failed')

    def test_model_failure_after_confirmation_keeps_document(self):
        result = {'retrieval_query': ORIGINAL, 'needs_clarification': False, 'rewrite_status': 'degraded'}
        (record, _, _, _), _, search, evidence = self.prepare('是的', history(), result=result)
        self.assertFalse(record['needs_clarification'])
        self.assertEqual(record['target_document']['id'], 'law')
        self.assertFalse(search.called)
        self.assertTrue(evidence.called)

    def test_model_must_not_override_only_document_with_global(self):
        q = '只根据《不存在的方案》回答其要求。'
        result = normalized(q, scope_action='all', document_mentions=[{'name': '不存在的方案', 'role': 'background'}])
        (record, _, _, _), _, search, _ = self.prepare(q, result=result)
        self.assertTrue(record['needs_clarification'])
        self.assertFalse(search.called)

    def test_arbitrary_model_exclusion_is_rejected(self):
        q = '评估目的是什么？'
        (record, _, _, _), _, search, _ = self.prepare(q, result=normalized(q, scope_action='all', excluded_document_ids=['law']))
        self.assertTrue(record['needs_clarification'])
        self.assertFalse(search.called)

    def test_changed_generation_requires_reconfirmation(self):
        pending = history({'original_question': ORIGINAL, 'needs_clarification': True,
                           'document_candidates': [dict(DOC, generation=1)]})
        (record, _, _, _), rewrite, search, _ = self.prepare('是的', pending, docs=[dict(DOC, generation=2)])
        self.assertTrue(record['needs_clarification'])
        self.assertIn('更新', record['clarification_question'])
        self.assertFalse(rewrite.called)

    def test_state_not_in_model_messages(self):
        from backend.core.qa.generator import build_messages
        messages = build_messages(messages=history())
        self.assertTrue(all(set(m) <= {'role', 'content'} for m in messages))

    def test_short_global_choice_resumes_pending_question(self):
        (record, _, _, messages), _, search, _ = self.prepare('改查全库', history(), result=normalized(ORIGINAL))
        self.assertFalse(record['needs_clarification'])
        self.assertTrue(search.called)
        self.assertEqual(record['effective_question'], ORIGINAL)
        self.assertEqual(messages[-1]['content'], ORIGINAL)

    def test_conflicting_global_and_only_file_requires_choice(self):
        q = '只根据《其他规定》回答，同时查全部知识库。'
        (record, _, _, _), rewrite, search, _ = self.prepare(q)
        self.assertTrue(record['needs_clarification'])
        self.assertFalse(search.called)
        self.assertFalse(rewrite.called)

    def test_inherit_without_context_does_not_search_global(self):
        q = '该文件第三条要求什么？'
        (record, _, _, _), _, search, _ = self.prepare(q, result=normalized(q, scope_action='inherit'))
        self.assertTrue(record['needs_clarification'])
        self.assertFalse(search.called)

    def test_explicit_target_role_cannot_use_global_action(self):
        q = '根据《不存在的方案》说明第三条。'
        (record, _, _, _), _, search, _ = self.prepare(q, result=normalized(q, scope_action='all',
            document_mentions=[{'name': '不存在的方案', 'role': 'target'}]))
        self.assertTrue(record['needs_clarification'])
        self.assertFalse(search.called)

    def test_background_role_overrides_contradictory_document_clarification(self):
        result = normalized(BACKGROUND, scope_action='clarify', clarification_reason='document_reference',
                            document_mentions=[{'name': '矿产资源开发利用方案', 'role': 'background'}])
        result['needs_clarification'] = True
        result['clarification_question'] = '请确认背景文件名称。'
        (record, _, _, _), _, search, _ = self.prepare(BACKGROUND, result=result)
        self.assertFalse(record['needs_clarification'])
        self.assertTrue(search.called)

    def test_new_missing_target_cannot_be_replaced_by_inherited_document(self):
        past = history({'original_question': '旧问题', 'target_document': DOC})
        q = '只根据《不存在的方案》回答其第三条要求。'
        (record, _, _, _), _, search, evidence = self.prepare(q, past, result=normalized(q, scope_action='inherit'))
        self.assertTrue(record['needs_clarification'])
        self.assertFalse(search.called)
        self.assertFalse(evidence.called)

    def test_invalid_number_then_valid_selection_preserves_original(self):
        past = history({'original_question': ORIGINAL, 'needs_clarification': True, 'document_candidates': [DOC, OTHER]})
        (record, _, _, _), _, _, _ = self.prepare('第三个', past)
        self.assertEqual(record['dialogue_state']['original_question'], ORIGINAL)
        (selected, _, _, _), _, _, _ = self.prepare('第一个', history(record), result=normalized(ORIGINAL))
        self.assertEqual(selected['effective_question'], ORIGINAL)

    def test_exclude_one_and_target_another_is_not_conflict(self):
        q = '不要使用《其他规定》，只根据《中国矿业权评估准则》说明评估目的。'
        result = normalized(q, scope_action='documents', target_document_ids=['law'], excluded_document_ids=['other'],
                            document_mentions=[{'name': '其他规定', 'role': 'excluded'},
                                               {'name': '中国矿业权评估准则', 'role': 'target'}])
        (record, _, rows, _), _, _, evidence = self.prepare(q, result=result)
        self.assertFalse(record['needs_clarification'])
        self.assertTrue(evidence.called)
        self.assertEqual({r['doc_id'] for r in rows}, {'law'})

    def test_target_plus_background_cannot_inherit_previous_file(self):
        q = '根据《不存在的方案》说明第三条要求，《背景资料》仅供背景。'
        result = normalized(q, scope_action='inherit', document_mentions=[
            {'name': '不存在的方案', 'role': 'target'}, {'name': '背景资料', 'role': 'background'}])
        (record, _, _, _), _, search, evidence = self.prepare(q, history({'original_question': '旧问题', 'target_document': DOC}), result=result)
        self.assertTrue(record['needs_clarification'])
        self.assertFalse(search.called)
        self.assertFalse(evidence.called)

    def test_full_chinese_law_name_can_be_excluded(self):
        doc = {'id': 'other', 'filename': '中华人民共和国安全生产法.pdf'}
        q = '不要使用《中华人民共和国安全生产法》，查全库说明培训要求。'
        result = normalized(q, scope_action='all', excluded_document_ids=['other'],
                            document_mentions=[{'name': '中华人民共和国安全生产法', 'role': 'excluded'}])
        (record, _, rows, _), _, search, _ = self.prepare(q, result=result, docs=[DOC, doc])
        self.assertFalse(record['needs_clarification'])
        self.assertTrue(search.called)
        self.assertNotIn('other', {r['doc_id'] for r in rows})


class NormalizationScopeTests(unittest.TestCase):
    def rewrite(self, question, payload):
        from backend.core.qa.query_rewrite import rewrite_question
        with patch('backend.core.qa.query_rewrite._call_llm', return_value=json.dumps(payload, ensure_ascii=False)):
            return rewrite_question(question, [], candidates=[DOC, OTHER], scope_context={})

    def test_roles_preserve_background_condition(self):
        payload = dict(retrieval_query=BACKGROUND, needs_clarification=False, clarification_question=None,
                       scope_action='all', document_mentions=[{'name': '矿产资源开发利用方案', 'role': 'background'}])
        self.assertEqual(self.rewrite(BACKGROUND, payload)['rewrite_status'], 'success')

    def test_removing_conditional_clause_degrades(self):
        payload = dict(retrieval_query='对于磷矿，必须完整预测现金流。', needs_clarification=False,
                       clarification_question=None, scope_action='all')
        self.assertEqual(self.rewrite(BACKGROUND, payload)['rewrite_status'], 'degraded')

    def test_unknown_scope_id_degrades(self):
        payload = dict(retrieval_query='评估目的是什么？', needs_clarification=False,
                       clarification_question=None, scope_action='documents', target_document_ids=['invented'])
        self.assertEqual(self.rewrite(payload['retrieval_query'], payload)['degradation_reason'], 'unknown_document')

    def test_new_name_role_not_in_question_degrades(self):
        q = '评估目的是什么？'
        payload = dict(retrieval_query=q, needs_clarification=False, clarification_question=None,
                       scope_action='all', document_mentions=[{'name': '安全生产法', 'role': 'background'}])
        self.assertEqual(self.rewrite(q, payload)['rewrite_status'], 'degraded')


class EffectiveQuestionTests(unittest.TestCase):
    def test_sync_and_stream_use_effective_question_for_finalization(self):
        from backend.core.qa import agents
        record = normalized('是的', effective_question=ORIGINAL)
        rows = [{'text': '评估目的应明确。', 'doc_id': 'law', 'metadata': {}}]
        with patch.object(agents, '_prepare', return_value=(record, 'rag', rows, [])), \
             patch('backend.core.qa.date_evidence.evidence_answer', return_value='原问题的回答[来源1]') as answer, \
             patch.object(agents, '_refine_summary_result', side_effect=lambda q, a, *args, **kw: (a, {}), create=True), \
             patch('backend.core.qa.answer_style.refine_answer', side_effect=lambda q, a, *args, **kw: (a, {})), \
             patch('backend.config.settings.ANSWER_GROUNDING_ENABLED', False):
            agents.chat('是的', history=history())
            self.assertEqual(answer.call_args.args[0], ORIGINAL)
            list(agents.chat_stream('是的', history=history()))
            self.assertEqual(answer.call_args.args[0], ORIGINAL)


if __name__ == '__main__':
    unittest.main()
