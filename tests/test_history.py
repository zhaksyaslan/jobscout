import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastmcp import Client
from server import mcp
import telegram_service as service


def message(mid, date, text):
    return SimpleNamespace(id=mid, date=datetime.fromisoformat(date),
                           message=text, sender_id=123)


START = '2026-12-01T00:00:00+05:00'
END = '2026-12-02T00:00:00+05:00'


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.telegram = SimpleNamespace(
            connect=AsyncMock(), disconnect=AsyncMock(),
            is_user_authorized=AsyncMock(return_value=True),
            get_messages=AsyncMock(),
        )
        self.factory = patch.object(service, 'create_client', return_value=self.telegram)
        self.factory.start()
        self.addCleanup(self.factory.stop)

    async def test_or_dates_timezone_and_empty_text(self):
        self.telegram.get_messages.return_value = [
            message(6, END, 'PHP'),  # upper bound excluded
            message(5, '2026-12-01T18:00:00+05:00', 'Hiring PHP'),
            message(4, '2026-12-01T17:00:00+05:00', 'AI Engineer wanted'),
            message(3, '2026-12-01T16:00:00+05:00', None),
            message(2, START, 'GoLang'),  # lower bound included
            message(1, '2026-11-30T23:59:59+05:00', 'PHP'),
        ]
        result = await service.get_history_page(
            42, START, END, [' PHP ', 'golang', 'AI Engineer', '', 'php']
        )
        self.assertEqual([m['id'] for m in result['messages']], [5, 4, 2])
        self.assertEqual(result['messages'][0]['matched_keywords'], ['php'])
        self.assertEqual(result['messages'][-1]['date'], '2026-11-30T19:00:00+00:00')
        self.assertFalse(result['has_more'])
        self.assertIsNone(result['next_offset_id'])
        self.telegram.get_messages.assert_awaited_once_with(
            42, limit=101, offset_id=0,
            offset_date=datetime(2026, 12, 1, 19, tzinfo=timezone.utc),
        )

    async def test_empty_matching_page_still_advances_without_skipping_lookahead(self):
        self.telegram.get_messages.side_effect = [
            [message(10, START, 'Python'), message(8, START, 'Java'),
             message(7, START, 'PHP')],
            [message(7, START, 'PHP'), message(3, START, 'golang')],
        ]
        first = await service.get_history_page(42, START, END, ['php', 'golang'], 2)
        self.assertEqual(first['messages'], [])
        self.assertEqual(first['scanned_count'], 2)
        self.assertTrue(first['has_more'])
        self.assertEqual(first['next_offset_id'], 8)
        second = await service.get_history_page(
            42, START, END, ['php', 'golang'], 2, first['next_offset_id']
        )
        self.assertEqual([m['id'] for m in second['messages']], [7, 3])
        self.assertFalse(second['has_more'])
        self.assertEqual(self.telegram.get_messages.await_args.kwargs['offset_id'], 8)

    async def test_lookahead_older_than_start_finishes(self):
        self.telegram.get_messages.return_value = [
            message(2, START, 'PHP'),
            message(1, '2026-11-01T00:00:00Z', 'PHP'),
        ]
        result = await service.get_history_page(42, START, END, page_size=1)
        self.assertFalse(result['has_more'])
        self.assertEqual(len(result['messages']), 1)

    async def test_empty_history(self):
        self.telegram.get_messages.return_value = []
        result = await service.get_history_page(42, START, END)
        self.assertEqual(result, dict(messages=[], scanned_count=0,
                                     has_more=False, next_offset_id=None))

    async def test_fractional_upper_bound_is_not_truncated(self):
        self.telegram.get_messages.return_value = [message(1, END, 'PHP')]
        result = await service.get_history_page(
            42, START, '2026-12-02T00:00:00.500000+05:00'
        )
        self.assertEqual(len(result['messages']), 1)
        self.assertEqual(self.telegram.get_messages.await_args.kwargs['offset_date'],
                         datetime(2026, 12, 1, 19, 0, 1, tzinfo=timezone.utc))

    async def test_invalid_input_does_not_connect(self):
        invalid = [
            dict(date_from='2026-12-01'), dict(date_to='garbage'),
            dict(date_from=END), dict(date_from='2026-12-03T00:00:00Z'),
            dict(page_size=0), dict(page_size=101), dict(offset_id=-1),
            dict(keywords='php'), dict(keywords=[1]),
        ]
        for overrides in invalid:
            with self.subTest(overrides=overrides):
                params = dict(chat_id=42, date_from=START, date_to=END)
                params.update(overrides)
                with self.assertRaises(ValueError):
                    await service.get_history_page(**params)
        service.create_client.assert_not_called()

    async def test_mcp_tool_accepts_list_and_returns_cursor(self):
        self.telegram.get_messages.return_value = [
            message(3, START, 'PHP'), message(2, START, 'golang')
        ]
        async with Client(mcp) as client:
            result = await client.call_tool('get_history_page', dict(
                chat_id=42, date_from=START, date_to=END,
                keywords=['php', 'golang'], page_size=1,
            ))
        self.assertFalse(result.is_error)
        self.assertEqual(result.data['next_offset_id'], 3)
        self.assertEqual(result.data['messages'][0]['id'], 3)

    async def test_no_keywords_includes_captionless_message(self):
        self.telegram.get_messages.return_value = [message(1, START, None)]
        result = await service.get_history_page(42, START, END, [' '])
        self.assertEqual(result['messages'][0]['text'], '')
        self.assertEqual(result['messages'][0]['matched_keywords'], [])


if __name__ == '__main__':
    unittest.main()
