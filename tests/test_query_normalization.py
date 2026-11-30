"""错字/缺字、候选约束、原意保护及联合检索，不调用外部模型。"""
import json
import unittest
from unittest.mock import patch


CATALOGUE = [
    {'id': 'mining', 'filename': '中华人民共和国矿山安全法.pdf', 'aliases': ['矿安法']},
    {'id': 'production', 'filename': '中华人民共和国安全生产法.pdf', 'aliases': ['安生法']},
    {'id': 'flood', 'filename': '中华人民共和国防汛条例.pdf'},
]


class CandidateTests(unittest.TestCase):
    def test_confirmed_alias_selects_real_document(self):
        from backend.core.qa.document_context import resolve_document
        result = resolve_document('矿安法第七条有什么规定？', [], CATALOGUE)
        self.assertEqual((result['document'] or {}).get('id'), 'mining')

    def test_shared_national_prefix_does_not_create_unrelated_candidates(self):
        from backend.core.qa.document_context import resolve_document
        result = resolve_document('中华人民共和国劳动合同法何时施行？', [], CATALOGUE)
        self.assertNotIn('矿山安全法.pdf', result['clarification'])
        self.assertNotIn('防汛条例.pdf', result['clarification'])

    def test_missing_and_wrong_characters_offer_grounded_candidates(self):
        from backend.core.qa.document_context import resolve_document
        for name, expected in [('中华人民共和国生产法', 'production'), ('矿山安权法', 'mining')]:
            with self.subTest(name=name):
                result = resolve_document(name + '有什么规定？', [], CATALOGUE)
                candidates = result.get('candidates', [])
                self.assertTrue(candidates)
                self.assertEqual(candidates[0]['id'], expected)
                self.assertNotIn('flood', [c['id'] for c in candidates])

    def test_alias_shared_by_versions_requires_clarification(self):
        from backend.core.qa.document_context import resolve_document
        docs = [{'id': 'old', 'filename': '旧版矿山制度.pdf', 'aliases': ['矿安规']},
                {'id': 'new', 'filename': '新版矿山制度.pdf', 'aliases': ['矿安规']}]
        result = resolve_document('矿安规有什么要求？', [], docs)
        self.assertIsNone(result['document'])
        self.assertTrue(result['clarification'])

    def test_unknown_new_name_in_history_must_not_restore_old_scope(self):
        from backend.core.qa.document_context import resolve_document
        history = [{'role': 'assistant', 'content': '旧文件回答', '_document': {'id': 'mining'}},
                   {'role': 'user', 'content': '劳动合同法有什么要求？'},
                   {'role': 'assistant', 'content': '请确认名称。'}]
        result = resolve_document('它何时施行？', history, CATALOGUE)
        self.assertIsNone(result['document'])
        self.assertTrue(result['clarification'])


class RewriteValidationTests(unittest.TestCase):
    def rewrite(self, original, proposed, **kwargs):
        from backend.core.qa.query_rewrite import rewrite_question
        payload = {'retrieval_query': proposed, 'needs_clarification': False, 'clarification_question': None}
        with patch('backend.core.qa.query_rewrite._call_llm', return_value=json.dumps(payload, ensure_ascii=False)):
            return rewrite_question(original, [], **kwargs)

    def test_publication_must_not_be_changed_to_effective_date(self):
        result = self.rewrite('安全生产法是什么时候颁布的？', '安全生产法是什么时候施行的？')
        self.assertEqual(result['rewrite_status'], 'degraded')

    def test_complete_number_cannot_be_changed_by_substring(self):
        for original, proposed in [('要求保存20年吗？', '要求保存200年吗？'),
                                   ('上限是2.5%吗？', '上限是25%吗？')]:
            with self.subTest(original=original):
                self.assertEqual(self.rewrite(original, proposed)['rewrite_status'], 'degraded')

    def test_prohibition_must_be_preserved(self):
        result = self.rewrite('禁止酒后作业吗？', '酒后作业有什么要求？')
        self.assertEqual(result['rewrite_status'], 'degraded')
        self.assertEqual(result.get('degradation_stage'), 'validation')

    def test_new_quantity_cannot_reuse_an_existing_number_with_another_unit(self):
        result = self.rewrite('保存20年有什么要求？', '保存20年且不超过20米有什么要求？')
        self.assertEqual(result['rewrite_status'], 'degraded')

    def test_bound_revision_date_cannot_become_publication_date(self):
        result = self.rewrite('2021年修订的安全生产法有哪些规定？', '2021年公布的安全生产法有哪些规定？')
        self.assertEqual(result['rewrite_status'], 'degraded')

    def test_distance_cannot_be_changed_into_mass(self):
        result = self.rewrite('上限是20公里吗？', '上限是20公斤吗？')
        self.assertEqual(result['rewrite_status'], 'degraded')

    def test_positive_question_cannot_gain_a_negative_condition(self):
        result = self.rewrite('允许酒后作业吗？', '不允许酒后作业吗？')
        self.assertEqual(result['rewrite_status'], 'degraded')

    def test_adding_book_title_punctuation_is_not_inventing_a_known_law(self):
        result = self.rewrite('它第七条有什么规定？', '《中华人民共和国矿山安全法》第七条有什么规定？',
                              document_title='中华人民共和国矿山安全法.pdf')
        self.assertEqual(result['rewrite_status'], 'success')

    def test_original_and_normalized_queries_are_retained(self):
        result = self.rewrite('安权设施怎样检修？', '安全设施怎样检修？')
        self.assertEqual(result.get('retrieval_queries'), ['安权设施怎样检修？', '安全设施怎样检修？'])
        self.assertTrue(result.get('corrections'))

    def test_date_format_change_keeps_the_same_date(self):
        result = self.rewrite('检修条例2025年1月2日发布吗？', '检修条例2025-01-02发布吗？')
        self.assertEqual(result['rewrite_status'], 'success')

    def test_model_cannot_select_document_outside_candidates(self):
        from backend.core.qa.query_rewrite import rewrite_question
        payload = {'retrieval_query': '中华人民共和国安全生产法何时公布？', 'target_document_id': 'fake',
                   'needs_clarification': False, 'clarification_question': None}
        with patch('backend.core.qa.query_rewrite._call_llm', return_value=json.dumps(payload)):
            result = rewrite_question('生产法何时公布？', [], candidates=[{'id': 'production', 'filename': CATALOGUE[1]['filename']}])
        self.assertEqual(result['rewrite_status'], 'degraded')


class RetrievalTests(unittest.TestCase):
    def test_named_document_reranks_each_query_own_candidate_pool(self):
        from backend.core.qa import agents
        rewrite = {'retrieval_query': '中华人民共和国安全生产法何时公布？', 'target_document_id': 'production',
                   'needs_clarification': False, 'rewrite_status': 'success'}
        evidence = [{'type': 'text', 'text': '正文' + str(index), 'doc_id': 'production',
                     'chunk_id': str(index), 'metadata': {}} for index in range(48)]
        def candidates(query, rows):
            return rows[:24] if '生产法' in query else rows[24:]
        def rank(query, rows, top_k):
            return [{**row, 'score': .9} for row in rows[:top_k]]
        with patch('backend.core.qa.document_context.document_catalogue', return_value=CATALOGUE), \
                patch('backend.core.qa.query_rewrite.rewrite_question', return_value=rewrite), \
                patch('backend.core.qa.document_context.document_evidence', return_value=evidence), \
                patch('backend.core.qa.document_context.document_candidates', side_effect=candidates), \
                patch.object(agents, 'rerank', side_effect=rank) as ranking:
            result = agents._prepare('生产法何时公布？', None, [])
        self.assertEqual(ranking.call_count, 2)
        self.assertTrue(all(len(call.args[1]) <= 24 for call in ranking.call_args_list))
        self.assertEqual(len(result[2]), 5)

    def test_joint_reranking_keeps_strong_original_query_score(self):
        from backend.core.qa import agents
        original, normalized = '安权设施怎样检修？', '安全设施怎样检修？'
        rewrite = {'retrieval_query': normalized, 'needs_clarification': False, 'rewrite_status': 'success'}
        def search(**kwargs):
            return [{'type': 'text', 'doc_id': 'a', 'chunk_id': 'a', 'text': '安全设施检修要求', 'metadata': {}}]
        def rank(query, rows, top_k):
            for row in rows:
                row['score'] = .9 if query == original else .01
            return rows[:top_k]
        with patch('backend.core.qa.query_rewrite.rewrite_question', return_value=rewrite), \
                patch.object(agents.retriever, 'hybrid_search', side_effect=search), \
                patch.object(agents, 'rerank', side_effect=rank):
            prepared = agents._prepare(original, None, [])
        self.assertEqual(len(prepared[2]), 1)
        self.assertEqual(prepared[2][0]['score'], .9)

    def test_budget_removing_only_target_evidence_requires_clarification(self):
        from backend.core.qa import agents
        rewrite = {'retrieval_query': '中华人民共和国安全生产法何时公布？', 'target_document_id': 'production',
                   'needs_clarification': False, 'rewrite_status': 'success'}
        rows = [{'type': 'text', 'text': text, 'doc_id': doc, 'metadata': {}, 'score': score}
                for doc, text, score in [('other', '附件说明', .9), ('production', '目标正文', .8)]]
        def budget(*args, **kwargs):
            if '目标正文' in kwargs['messages'][0]['content']:
                raise ValueError('模拟资料超出预算')
            return kwargs['messages']
        with patch('backend.core.qa.document_context.document_catalogue', return_value=CATALOGUE), \
                patch('backend.core.qa.query_rewrite.rewrite_question', return_value=rewrite), \
                patch('backend.core.qa.document_context.document_evidence', return_value=rows), \
                patch.object(agents, 'rerank', return_value=rows), \
                patch('backend.core.qa.generator.build_messages', side_effect=budget):
            prepared = agents._prepare('生产法何时公布？', None, [])
        self.assertTrue(prepared[0]['needs_clarification'])
        self.assertFalse(prepared[0]['evidence_verification']['supported_by_target'])
        self.assertNotIn('target_document', prepared[0])
        self.assertNotIn('normalization_notice', prepared[0])
        self.assertEqual(prepared[2], [])

    def test_original_and_rewrite_both_contribute_evidence(self):
        from backend.core.qa import agents
        original, normalized = '安权设施怎样检修？', '安全设施怎样检修？'
        rewrite = {'retrieval_query': normalized, 'needs_clarification': False, 'rewrite_status': 'success'}
        def search(question, **kwargs):
            return [{'type': 'text', 'doc_id': 'a', 'chunk_id': question, 'text': question, 'metadata': {}}]
        def rank(query, rows, top_k):
            return [{**row, 'score': .9} for row in rows[:top_k]]
        with patch('backend.core.qa.query_rewrite.rewrite_question', return_value=rewrite), \
                patch.object(agents.retriever, 'hybrid_search', side_effect=search) as lookup, \
                patch.object(agents, 'rerank', side_effect=rank):
            prepared = agents._prepare(original, None, [])
        self.assertEqual({call.kwargs['question'] for call in lookup.call_args_list}, {original, normalized})
        self.assertEqual({row['text'] for row in prepared[2]}, {original, normalized})

    def test_semantic_candidate_selection_is_bound_to_real_strong_candidate(self):
        from backend.core.qa import agents
        rewrite = {'retrieval_query': '中华人民共和国安全生产法是什么时候颁布的？',
                   'target_document_id': 'production', 'needs_clarification': False, 'rewrite_status': 'success'}
        evidence = [{'type': 'text', 'text': '2002年通过，2021年修正。', 'doc_id': 'production', 'metadata': {}}]
        with patch('backend.core.qa.document_context.document_catalogue', return_value=CATALOGUE), \
                patch('backend.core.qa.query_rewrite.rewrite_question', return_value=rewrite), \
                patch('backend.core.qa.document_context.document_evidence', return_value=evidence), \
                patch.object(agents, 'rerank', return_value=[{**evidence[0], 'score': .9}]):
            prepared = agents._prepare('中华人民共和国生产法是什么时候颁布的？', None, [])
        self.assertFalse(prepared[0]['needs_clarification'])
        self.assertEqual(prepared[0]['target_document']['id'], 'production')

    def test_model_choice_cannot_resolve_ambiguous_name_by_itself(self):
        from backend.core.qa import agents
        rewrite = {'retrieval_query': '中华人民共和国矿山安全法何时公布？', 'target_document_id': 'mining',
                   'needs_clarification': False, 'rewrite_status': 'success'}
        with patch('backend.core.qa.document_context.document_catalogue', return_value=CATALOGUE), \
                patch('backend.core.qa.query_rewrite.rewrite_question', return_value=rewrite):
            result = agents._prepare('安全法何时公布？', None, [])
        self.assertTrue(result[0]['needs_clarification'])

    def test_other_document_evidence_cannot_verify_inferred_target(self):
        from backend.core.qa import agents
        rewrite = {'retrieval_query': '中华人民共和国安全生产法何时公布？', 'target_document_id': 'production',
                   'needs_clarification': False, 'rewrite_status': 'success'}
        unrelated = {'type': 'text', 'text': '其他文件内容', 'doc_id': 'other', 'metadata': {}, 'score': .9}
        with patch('backend.core.qa.document_context.document_catalogue', return_value=CATALOGUE), \
                patch('backend.core.qa.query_rewrite.rewrite_question', return_value=rewrite), \
                patch('backend.core.qa.document_context.document_evidence', return_value=[unrelated]), \
                patch.object(agents, 'rerank', return_value=[unrelated]):
            result = agents._prepare('生产法何时公布？', None, [])
        self.assertTrue(result[0]['needs_clarification'])


class StreamKeepaliveTests(unittest.IsolatedAsyncioTestCase):
    async def test_long_step_emits_waiting_status_without_restarting_step(self):
        from unittest.mock import MagicMock
        from backend.api import query
        from backend.models.schemas import QueryRequest
        real_wait = query.asyncio.wait
        calls = 0
        async def wait_once_pending(tasks, timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return set(), set(tasks)
            return await real_wait(tasks, timeout=timeout)
        events = iter([{'event': 'agent', 'data': 'rag'}, {'event': 'token', 'data': '测试'},
                       {'event': 'done', 'data': ''}])
        with patch.object(query.agents, 'chat_stream', return_value=events), \
                patch.object(query.asyncio, 'wait', side_effect=wait_once_pending):
            response = await query.query_stream(QueryRequest(question='测试'), MagicMock())
            first = await anext(response.body_iterator)
            frames = [frame async for frame in response.body_iterator]
        self.assertTrue(first.startswith('event: status'))
        self.assertTrue(any(frame.startswith('event: token') for frame in frames))
        self.assertEqual(sum(frame.startswith('event: done') for frame in frames), 1)


if __name__ == '__main__':
    unittest.main()
