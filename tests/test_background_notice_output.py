"""背景未核实说明必须进入最终回答，不能仅依赖模型遵守提示。"""
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from backend.core.qa.dialogue_scope import prepare_scope

QUESTION = '《示例评估办法》作为背景，请说明评估期限的依据。'
NOTICE = '背景说明：本轮未核实《示例评估办法》中的具体内容。'
SOURCE = {'text': '未明确期限的，按相关规定确定。', 'doc_id': 'law', 'metadata': {}}


class BackgroundNoticeTests(unittest.TestCase):
    def prepared_notice(self, docs, sources, names=None):
        from backend.core.qa import agents
        names = names or ['示例评估办法']
        question = '、'.join('《' + name + '》' for name in names) + '只是背景。这个判断有依据吗？'
        record = {'retrieval_query': question, 'needs_clarification': False, 'rewrite_status': 'success',
                  'scope_action': 'all', 'document_mentions': [
                      {'name': name, 'role': 'background', 'evidence': question} for name in names]}
        with patch('backend.core.qa.document_context.document_catalogue', return_value=docs), \
             patch('backend.core.qa.query_rewrite.rewrite_question', return_value=record), \
             patch.object(agents, '_prepare_scoped', side_effect=lambda *args: (args[-1], 'rag', sources, [])):
            return agents._prepare(question, None, [])[0]['background_notice']

    def record(self, **extra):
        return dict(retrieval_query=QUESTION, effective_question=QUESTION, rewrite_status='success',
                    needs_clarification=False, background_notice=NOTICE, **extra)

    def run_answer(self, stream=False, sources=None, answer='详细正文[来源1]',
                   refined='精简后的正文[来源1]', record=None, grounding=False, cached=None):
        from backend.core.qa import agents
        record = record or self.record()
        sources = [SOURCE] if sources is None else sources
        with ExitStack() as stack:
            stack.enter_context(patch.object(agents, '_prepare', return_value=(record, 'rag', sources, [])))
            stack.enter_context(patch('backend.config.settings.ANSWER_GROUNDING_ENABLED', grounding))
            stack.enter_context(patch('backend.core.qa.date_evidence.evidence_answer', return_value=None))
            stack.enter_context(patch.object(agents, '_call_llm', return_value=answer))
            stack.enter_context(patch.object(agents, '_call_llm_stream', return_value=iter([answer])))
            stack.enter_context(patch('backend.core.qa.answer_style.refine_answer',
                return_value=(refined, {'status': 'shortened'})))
            stack.enter_context(patch('backend.core.qa.answer_grounding.check_grounding',
                return_value={'status': 'checked'}))
            cache = stack.enter_context(patch.object(agents, 'get_cached', return_value=cached))
            stack.enter_context(patch.object(agents, 'set_cache'))
            result = list(agents.chat_stream(QUESTION)) if stream else agents.chat(QUESTION)
        return result, cache

    @staticmethod
    def replay(events):
        text = ''
        for event in events:
            if event['event'] == 'token':
                text += event['data']
            elif event['event'] == 'answer_revision':
                text = event['data']['answer']
        return text

    def test_scope_creates_user_notice_separate_from_internal_instruction(self):
        def normalize(question, history, **kwargs):
            return {'retrieval_query': question, 'needs_clarification': False, 'rewrite_status': 'success',
                    'scope_action': 'all', 'document_mentions': [
                        {'name': '示例评估办法', 'role': 'background', 'evidence': question}]}
        _, record, _ = prepare_scope(QUESTION, [], [], normalize)
        notice = record.get('background_notice', '')
        self.assertIn('《示例评估办法》', notice)
        self.assertIn('未核实', notice)
        self.assertNotIn('不能将用户前提自动当作事实', notice)

    def test_sync_notice_survives_model_omission_and_refinement(self):
        result, _ = self.run_answer()
        self.assertTrue(result['answer'].endswith(NOTICE))
        self.assertIn('精简后的正文', result['answer'])

    def test_stream_notice_is_after_last_shortening_and_grounding_revision(self):
        events, _ = self.run_answer(stream=True, grounding=True)
        self.assertTrue(self.replay(events).endswith(NOTICE))
        notice_index = next(i for i, e in enumerate(events)
                            if e['event'] == 'token' and NOTICE in e['data'])
        self.assertGreater(notice_index, max(i for i, e in enumerate(events)
                                            if e['event'] == 'answer_revision'))
        self.assertEqual(events[-1]['event'], 'done')

    def test_background_question_does_not_reuse_cross_question_cache(self):
        result, cache = self.run_answer()
        cache.assert_not_called()
        self.assertIn(NOTICE, result['answer'])

    def test_no_evidence_still_discloses_unverified_background(self):
        for stream in [False, True]:
            with self.subTest(stream=stream):
                result, _ = self.run_answer(stream=stream, sources=[])
                text = self.replay(result) if stream else result['answer']
                self.assertIn('未找到足够的原文依据', text)
                self.assertTrue(text.endswith(NOTICE))

    def test_existing_identical_notice_is_not_duplicated(self):
        for stream in [False, True]:
            with self.subTest(stream=stream):
                result, _ = self.run_answer(stream=stream, refined='正文[来源1]\n\n' + NOTICE)
                text = self.replay(result) if stream else result['answer']
                self.assertEqual(text.count(NOTICE), 1)

    def test_clarification_and_normal_answer_do_not_get_false_background_notice(self):
        for stream in [False, True]:
            record = self.record()
            record.update(needs_clarification=True, clarification_question='请确认文件。')
            result, _ = self.run_answer(stream=stream, record=record)
            self.assertNotIn(NOTICE, self.replay(result) if stream else result['answer'])
            record = self.record()
            record.pop('background_notice')
            result, _ = self.run_answer(stream=stream, record=record)
            self.assertNotIn(NOTICE, self.replay(result) if stream else result['answer'])

    def test_background_with_retrieved_original_or_attachment_is_not_called_missing(self):
        for extra in [{}, {'attachment': object()}]:
            with self.subTest(attachment=bool(extra)):
                doc = {'id': 'bg', 'filename': '示例评估办法.pdf', 'generation': 2, **extra}
                notice = self.prepared_notice([doc], [dict(SOURCE, doc_id='bg', generation=2)])
                self.assertIn('已取得', notice)
                self.assertIn('部分原文', notice)
                self.assertNotIn('未取得', notice)

    def test_no_sources_notice_does_not_imply_references_exist(self):
        notice = self.prepared_notice([], [])
        self.assertIn('未核实', notice)
        self.assertNotIn('列出的参考来源', notice)

    def test_empty_text_stale_generation_and_ambiguous_alias_do_not_claim_obtained(self):
        doc = {'id': 'bg', 'filename': '示例评估办法.pdf', 'generation': 2}
        for docs, sources in [
            ([doc], [dict(SOURCE, doc_id='bg', text='')]),
            ([doc], [dict(SOURCE, doc_id='bg', generation=1)]),
            ([doc, dict(doc, id='bg2')], [dict(SOURCE, doc_id='bg', generation=2)]),
        ]:
            with self.subTest(docs=len(docs), sources=sources):
                notice = self.prepared_notice(docs, sources)
                self.assertNotIn('已取得', notice)
                self.assertIn('未核实', notice)

    def test_mixed_available_and_missing_background_are_described_separately(self):
        doc = {'id': 'bg', 'filename': '示例评估办法.pdf'}
        notice = self.prepared_notice([doc], [dict(SOURCE, doc_id='bg')],
                                      ['示例评估办法', '缺失的背景资料'])
        self.assertIn('已取得《示例评估办法》', notice)
        self.assertIn('未确认取得《缺失的背景资料》', notice)


if __name__ == '__main__':
    unittest.main()
