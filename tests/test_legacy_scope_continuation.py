"""旧澄清循环续办和状态屏障合成回归。"""
import json
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from backend.core.conversations.conversation_history import recent_complete_turns
from backend.core.qa.dialogue_scope import prepare_scope

DOC = {'id': 'law', 'filename': '中国矿业权评估准则.pdf', 'generation': 2}
QUESTION = '《中国矿业权评估准则》规定默认评估市场价值，对吗？'
OLD_LOOP = '上一轮提到的法规名称尚未确认，请补充完整文件名称后继续。'
NO_PENDING = '当前没有待确认的文件，请提出具体问题或重新选择文件。'


def rows_for(*turns):
    rows = []
    for n, (question, answer, record) in enumerate(turns, 1):
        rows.extend([
            {'sequence_no': n * 2 - 1, 'turn_no': n, 'role': 'user', 'content': question},
            {'sequence_no': n * 2, 'turn_no': n, 'role': 'assistant', 'content': answer,
             'rewrite_record': record},
        ])
    return rows


def selection(docs=None):
    return QUESTION, '请选择文件。', {'original_question': QUESTION, 'needs_clarification': True,
                                     'document_candidates': docs or [DOC]}


def loop():
    return '是的', OLD_LOOP, {'original_question': '是的', 'retrieval_query': '是的',
                              'needs_clarification': True, 'clarification_question': OLD_LOOP}


def normalize(question, history, **kwargs):
    return {'retrieval_query': question, 'rewrite_status': 'success', 'needs_clarification': False}


class LegacyContinuationTests(unittest.TestCase):
    def scope(self, rows, docs=None):
        return prepare_scope('是的', recent_complete_turns(rows), docs or [DOC], normalize)

    def test_two_legacy_loops_keep_candidate_and_original(self):
        scope, record, effective = self.scope(rows_for(selection(), loop(), loop()))
        self.assertFalse(record['needs_clarification'])
        self.assertEqual(scope['document']['id'], 'law')
        self.assertEqual(effective, QUESTION)
        self.assertEqual(record['original_question'], '是的')

    def test_first_new_empty_loop_keeps_only_contiguous_pending(self):
        empty = ('是的', NO_PENDING, {'needs_clarification': True, 'clarification_question': NO_PENDING,
                 'dialogue_state': {'status': 'pending', 'candidates': [], 'documents': [],
                                    'original_question': '是的'}})
        _, record, effective = self.scope(rows_for(selection(), loop(), empty))
        self.assertFalse(record['needs_clarification'])
        self.assertEqual(effective, QUESTION)

    def test_multiple_candidates_are_not_selected_by_yes(self):
        other = dict(DOC, id='other', filename='其他准则.pdf')
        scope, record, _ = self.scope(rows_for(selection([DOC, other]), loop()), [DOC, other])
        self.assertTrue(record['needs_clarification'])
        self.assertIsNone(scope['document'])
        self.assertEqual(len(record['dialogue_state']['candidates']), 2)

    def test_cancel_or_new_question_or_completed_answer_stops_old_continuation(self):
        for turn in [
            ('不是', '已取消。', {}),
            ('取消限定，查全库。', '已查全库。', {}),
            ('矿山安全责任有哪些？', '请说明想了解的责任类别。', {'needs_clarification': True}),
            ('是的', '评估目的应明确。', {'needs_clarification': False}),
            ('是的', OLD_LOOP, {'needs_clarification': True,
                             'dialogue_state': {'status': 'cleared', 'candidates': [], 'documents': []}}),
        ]:
            with self.subTest(turn=turn[0:2]):
                scope, record, _ = self.scope(rows_for(selection(), turn, loop()))
                self.assertTrue(record['needs_clarification'])
                self.assertIsNone(scope['document'])
                self.assertEqual(record['dialogue_state']['candidates'], [])

    def test_unrelated_short_confirmation_clarification_is_not_old_file_loop(self):
        other = ('是的', '请确认你要查询的是哪个年份。', {'needs_clarification': True})
        scope, record, _ = self.scope(rows_for(selection(), other))
        self.assertTrue(record['needs_clarification'])
        self.assertIsNone(scope['document'])

    def test_incomplete_or_orphan_turn_is_a_continuation_barrier(self):
        for gap in [
            {'sequence_no': 3, 'turn_no': 2, 'role': 'user', 'content': '换一个问题'},
            {'sequence_no': 3, 'turn_no': None, 'role': 'user', 'content': '取消'},
            {'sequence_no': 3, 'turn_no': 2, 'role': 'assistant', 'content': '已取消'},
        ]:
            rows = rows_for(selection()) + [gap]
            tail = rows_for(loop())
            for row in tail:
                row['sequence_no'] += 4
                row['turn_no'] += 2
            scope, record, _ = self.scope(rows + tail)
            self.assertTrue(record['needs_clarification'])
            self.assertIsNone(scope['document'])

    def test_deleted_or_updated_document_is_still_checked_after_recovery(self):
        rows = rows_for(selection(), loop())
        for docs, message in [([dict(DOC, id='other')], '不可用'),
                              ([dict(DOC, generation=3)], '更新')]:
            with self.subTest(message=message):
                scope, record, _ = self.scope(rows, docs)
                self.assertTrue(record['needs_clarification'])
                self.assertIsNone(scope['document'])
                self.assertIn(message, record['clarification_question'])

    def test_pending_is_not_borrowed_from_another_history(self):
        self.scope(rows_for(selection(), loop()))
        scope, record, _ = self.scope(rows_for(loop()))
        self.assertTrue(record['needs_clarification'])
        self.assertIsNone(scope['document'])


class HistoryEntryTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_entry_reloads_history_before_confirming_old_candidate(self):
        from backend.api.query import _conversation
        conversation = SimpleNamespace(id=uuid.uuid4())
        request = SimpleNamespace(question='是的', conversation_id=str(conversation.id))
        db = SimpleNamespace(get=AsyncMock(return_value=conversation))
        restored = recent_complete_turns(rows_for(selection(), loop(), loop()))
        with patch('backend.core.conversations.conversation_history.load_history',
                   AsyncMock(return_value=restored)) as load:
            _, history = await _conversation(request, db)
        load.assert_awaited_once_with(db, conversation.id)
        scope, record, effective = prepare_scope('是的', history, [DOC], normalize)
        self.assertFalse(record['needs_clarification'])
        self.assertEqual(scope['document']['id'], DOC['id'])
        self.assertEqual(effective, QUESTION)


if __name__ == '__main__':
    unittest.main()
