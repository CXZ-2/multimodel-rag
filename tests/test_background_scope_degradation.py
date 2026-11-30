"""重写文本失败时，原问题与已核验背景范围分别处理；不调用模型。"""
import json
import unittest
from unittest.mock import patch

from backend.core.qa.dialogue_scope import prepare_scope
from backend.core.qa.query_rewrite import rewrite_question

NAME = '示例勘查规范-TEST-2020'
DOC = {'id': 'gb', 'filename': NAME + '.pdf', 'generation': 1}
QUESTION = f'《{NAME}》作为背景参考。请在知识库中说明勘查工作分为哪几个阶段？'


class BackgroundScopeDegradationTests(unittest.TestCase):
    def prepare(self, question=QUESTION, **changes):
        result = dict(retrieval_query='勘查工作分为哪几个阶段？',
                      needs_clarification=False, clarification_question=None,
                      scope_action='all', document_mentions=[{
                          'name': NAME, 'role': 'background',
                          'evidence': f'《{NAME}》作为背景参考。'}])
        result.update(changes)
        with patch('backend.core.qa.query_rewrite._call_llm',
                   return_value=json.dumps(result, ensure_ascii=False)):
            return prepare_scope(question, [], [DOC], rewrite_question)[:2]

    def test_filename_numbers_do_not_turn_background_into_target_on_degradation(self):
        scope, record = self.prepare()
        self.assertEqual(record['degradation_reason'], 'changed_number')
        self.assertEqual(record['retrieval_query'], QUESTION)
        self.assertEqual(record['retrieval_queries'], [QUESTION])
        self.assertIsNone(scope.get('document'))
        self.assertEqual(record['scope_diagnostics']['action'], 'all')
        self.assertEqual(record['dialogue_state']['status'], 'cleared')
        self.assertIn(NAME, record['background_notice'])
        self.assertTrue(record['scope_decision_retained'])

    def test_business_number_negation_and_date_still_use_full_original(self):
        for prefix, reason in [('第一期仅为30年，', 'changed_number'),
                               ('不得跨阶段，', 'changed_negation'),
                               ('2020年发布，', 'lost_date')]:
            question = f'《{NAME}》作为背景参考。{prefix}这个结论有依据吗？'
            with self.subTest(prefix=prefix):
                scope, record = self.prepare(question,
                    retrieval_query=f'《{NAME}》作为背景参考。这个结论有依据吗？')
                self.assertEqual(record['degradation_reason'], reason)
                self.assertEqual(record['rewrite_status'], 'degraded')
                self.assertEqual(record['retrieval_query'], question)
                self.assertIsNone(scope.get('document'))
                self.assertIn('background_notice', record)

    def test_missing_evidence_does_not_keep_scope_decision(self):
        _, record = self.prepare(document_mentions=[{'name': NAME, 'role': 'background'}])
        self.assertNotIn('scope_decision_retained', record)

    def test_fabricated_evidence_does_not_keep_scope_decision(self):
        _, record = self.prepare(document_mentions=[{
            'name': NAME, 'role': 'background', 'evidence': NAME + '只是例子'}])
        self.assertNotIn('scope_decision_retained', record)

    def test_unknown_id_does_not_keep_scope_decision(self):
        for changes in [{'target_document_ids': ['invented']},
                        {'target_document_id': 'invented'},
                        {'excluded_document_ids': ['invented']}]:
            with self.subTest(changes=changes):
                _, record = self.prepare(**changes)
                self.assertNotIn('scope_decision_retained', record)

    def test_conflicting_role_does_not_keep_scope_decision(self):
        _, record = self.prepare(target_document_id='gb')
        self.assertNotIn('scope_decision_retained', record)

    def test_explicit_only_remains_target(self):
        question = f'只根据《{NAME}》回答：勘查工作分为哪几个阶段？'
        scope, record = self.prepare(question, document_mentions=[{
            'name': NAME, 'role': 'background', 'evidence': question}])
        self.assertEqual(scope['document']['id'], 'gb')
        self.assertNotIn('scope_decision_retained', record)

    def test_unclassified_second_file_does_not_keep_global_scope(self):
        _, record = self.prepare(QUESTION + '还要依据《相关规定》回答。')
        self.assertNotIn('scope_decision_retained', record)

    def test_model_failure_does_not_invent_background_classification(self):
        with patch('backend.core.qa.query_rewrite._call_llm', side_effect=RuntimeError()):
            record = rewrite_question(QUESTION, candidates=[DOC], scope_context={})
        self.assertNotIn('scope_decision_retained', record)
        self.assertEqual(record['degradation_reason'], 'model_call_failed')

    def test_legacy_call_without_scope_context_keeps_existing_degradation(self):
        output = dict(retrieval_query='勘查阶段是什么？', needs_clarification=False,
                      clarification_question=None, scope_action='all', document_mentions=[{
                          'name': NAME, 'role': 'background', 'evidence': QUESTION}])
        with patch('backend.core.qa.query_rewrite._call_llm', return_value=json.dumps(output)):
            record = rewrite_question(QUESTION, candidates=[DOC])
        self.assertNotIn('scope_decision_retained', record)

    def test_background_sentence_cannot_hide_later_target_or_exclusion(self):
        for instruction in [f'但请依据《{NAME}》4.2.1回答。',
                            f'请核查《{NAME}》有没有这一规定。',
                            f'请按《{NAME}》回答。',
                            f'请从《{NAME}》中查找依据。',
                            f'不要使用《{NAME}》作为依据。']:
            question = QUESTION + instruction
            with self.subTest(instruction=instruction):
                _, record = self.prepare(question, document_mentions=[{
                    'name': NAME, 'role': 'background', 'evidence': question}])
                self.assertNotIn('scope_decision_retained', record)

    def test_unvalidated_clarification_text_is_not_retained(self):
        _, record = self.prepare(clarification_question='请确认其他文件')
        self.assertNotIn('scope_decision_retained', record)

    def test_background_after_old_confirmed_scope_does_not_inherit_target(self):
        result = dict(retrieval_query='勘查工作分为哪几个阶段？',
                      needs_clarification=False, clarification_question=None,
                      scope_action='all', document_mentions=[{
                          'name': NAME, 'role': 'background', 'evidence': QUESTION}])
        history = [{'role': 'assistant', 'content': '此前回答',
                    '_scope_state': {'status': 'confirmed', 'documents': [DOC]}}]
        with patch('backend.core.qa.query_rewrite._call_llm', return_value=json.dumps(result)):
            scope, record, _ = prepare_scope(QUESTION, history, [DOC], rewrite_question)
        self.assertIsNone(scope.get('document'))
        self.assertEqual(record['dialogue_state']['status'], 'cleared')

    def test_final_notice_uses_retrieved_sources_after_query_degradation(self):
        from backend.core.qa import agents
        output = dict(retrieval_query='勘查阶段是什么？', needs_clarification=False,
                      clarification_question=None, scope_action='all', document_mentions=[{
                          'name': NAME, 'role': 'background', 'evidence': QUESTION}])
        for rows, expected in [([], '未确认取得'),
                              ([{'doc_id': 'gb', 'generation': 1, 'text': '普查、详查和勘探'}], '已取得')]:
            with self.subTest(expected=expected), \
                 patch('backend.core.qa.document_context.document_catalogue', return_value=[DOC]), \
                 patch('backend.core.qa.query_rewrite._call_llm', return_value=json.dumps(output)), \
                 patch.object(agents, '_prepare_scoped', side_effect=lambda *args: (args[-1], 'rag', rows, [])):
                record = agents._prepare(QUESTION, None, [])[0]
            self.assertIn(expected, record['background_notice'])
            self.assertEqual(record['retrieval_query'], QUESTION)
