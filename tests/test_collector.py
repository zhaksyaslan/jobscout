import tempfile
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

from fastmcp import Client
from server import mcp
import history_collector as collector
from history_store import HistoryStore

START = '2026-12-01T00:00:00+05:00'
END = '2026-12-14T00:00:00+05:00'


def page(chat_id, mid=7, more=False, cursor=None, text='PHP job'):
    return dict(messages=[dict(chat_id=chat_id, id=mid, sender_id=99,
                              text=text, date='2026-12-10T00:00:00+00:00',
                              matched_keywords=['php'])],
                scanned_count=2, has_more=more, next_offset_id=cursor)


class CollectorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'history.sqlite3'
        self.store = HistoryStore(self.path)

    def create(self, chats=None, words=None):
        return collector.create_collection(chats or [10, 20], START, END,
                                           words or [' PHP '], store=self.store)

    async def test_resume_across_reopening_database_with_empty_page(self):
        job = self.create()
        empty_page = dict(messages=[], scanned_count=2, has_more=True, next_offset_id=8)
        with patch.object(collector.telegram, 'get_history_page', AsyncMock(
                side_effect=[empty_page, page(20)])) as fetch:
            first = await collector.collect_history(job['id'], store=self.store)
        self.assertEqual(first['status'], 'pending')
        self.assertEqual(first['matched_count'], 1)
        self.assertEqual(fetch.await_count, 2)
        reopened = HistoryStore(self.path)
        with patch.object(collector.telegram, 'get_history_page', AsyncMock(
                return_value=page(10))) as fetch:
            done = await collector.collect_history(job['id'], store=reopened)
        self.assertEqual(fetch.await_count, 1)  # completed source skipped
        self.assertEqual(fetch.await_args.args[-1], 8)
        self.assertEqual(done['status'], 'completed')
        self.assertEqual(done['matched_count'], 2)  # identical message IDs, different chats
        self.assertEqual(done['sources'][0]['pages_count'], 2)
        with patch.object(collector.telegram, 'get_history_page', AsyncMock()) as fetch:
            await collector.collect_history(job['id'], store=reopened)
            fetch.assert_not_awaited()

    async def test_source_failure_isolated_and_retried(self):
        job = self.create()
        with patch.object(collector.telegram, 'get_history_page', AsyncMock(
                side_effect=[RuntimeError('access denied'), page(20)])):
            first = await collector.collect_history(job['id'], store=self.store)
        self.assertEqual(first['status'], 'partial_error')
        self.assertIn('access denied', first['sources'][0]['error'])
        self.assertEqual(first['sources'][0]['offset_id'], 0)
        self.assertEqual(first['sources'][1]['status'], 'completed')
        with patch.object(collector.telegram, 'get_history_page', AsyncMock(return_value=page(10))):
            done = await collector.collect_history(job['id'], store=self.store)
        self.assertEqual(done['status'], 'completed')
        self.assertIsNone(done['sources'][0]['error'])

    async def test_transaction_rollback_does_not_advance_cursor(self):
        job = self.create([10])
        broken = page(10, more=True, cursor=5)
        broken['messages'].append(dict(broken['messages'][0], chat_id=999))
        with self.assertRaises(ValueError):
            self.store.save_page(job['id'], 10, 0, broken)
        state = self.store.get(job['id'])
        self.assertEqual(state['sources'][0]['offset_id'], 0)
        self.assertEqual(state['sources'][0]['pages_count'], 0)
        self.assertEqual(state['matched_count'], 0)
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 0)

    async def test_stale_page_does_not_duplicate_counts(self):
        job = self.create([10])
        first = page(10, more=True, cursor=6)
        self.store.save_page(job['id'], 10, 0, first)
        with self.assertRaises(RuntimeError):
            self.store.save_page(job['id'], 10, 0, first)
        self.assertEqual(self.store.get(job['id'])['sources'][0]['scanned_count'], 2)

    async def test_dedup_across_searches_and_result_pagination(self):
        first, second = self.create(), self.create([10])
        self.store.save_page(first['id'], 10, 0, page(10))
        self.store.save_page(first['id'], 20, 0, page(20))
        self.store.save_page(second['id'], 10, 0, page(10, text='PHP updated'))
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 2)
        one = self.store.list_messages(first['id'], limit=1)
        two = self.store.list_messages(first['id'], limit=1, offset=one['next_offset'])
        self.assertEqual(one['total'], 2)
        self.assertEqual(one['messages'][0]['chat_id'], 10)
        self.assertEqual(two['messages'][0]['chat_id'], 20)
        self.assertIsNone(two['next_offset'])
        self.assertEqual(self.store.list_messages(second['id'])['total'], 1)
        self.assertEqual(one['messages'][0]['text'], 'PHP updated')

    async def test_pages_budget_and_unique_sources(self):
        job = self.create([10, 10])
        self.assertEqual(len(job['sources']), 1)
        self.assertEqual(job['keywords'], ['php'])
        with patch.object(collector.telegram, 'get_history_page', AsyncMock(side_effect=[
                page(10, 10, True, 9), page(10, 8, True, 7)])) as fetch:
            result = await collector.collect_history(job['id'], 2, store=self.store)
        self.assertEqual(fetch.await_count, 2)
        self.assertEqual(result['sources'][0]['offset_id'], 7)
        self.assertEqual(result['sources'][0]['pages_count'], 2)

    async def test_cancellation_leaves_page_for_retry(self):
        import asyncio
        job = self.create([10])
        with patch.object(collector.telegram, 'get_history_page', AsyncMock(
                side_effect=asyncio.CancelledError)):
            with self.assertRaises(asyncio.CancelledError):
                await collector.collect_history(job['id'], store=self.store)
        self.assertEqual(self.store.get(job['id'])['sources'][0]['offset_id'], 0)
        self.assertFalse(collector.collection_lock.locked())

    async def test_validation_and_unknown_collection(self):
        for chats in ([], [0], ['10'], [True], list(range(1, 102))):
            with self.subTest(chats=chats), self.assertRaises(ValueError):
                collector.create_collection(chats, START, END, store=self.store)
        with self.assertRaises(ValueError):
            await collector.collect_history('missing', store=self.store)
        with self.assertRaises(ValueError):
            await collector.collect_history('missing', pages_per_source=11, store=self.store)
        with self.assertRaises(ValueError):
            self.store.list_messages('missing', limit=0)

    async def test_mcp_create_collect_read(self):
        with patch('server.HistoryStore', return_value=self.store), \
             patch('history_collector.HistoryStore', return_value=self.store), \
             patch.object(collector.telegram, 'get_history_page', AsyncMock(return_value=page(10))):
            async with Client(mcp) as client:
                created = await client.call_tool('create_collection', dict(
                    chat_ids=[10], date_from=START, date_to=END, keywords=['php']))
                job_id = created.data['id']
                result = await client.call_tool('collect_history', dict(collection_id=job_id))
                state = await client.call_tool('get_collection', dict(collection_id=job_id))
                saved = await client.call_tool('list_saved_messages', dict(collection_id=job_id))
        self.assertEqual(result.data['status'], 'completed')
        self.assertEqual(state.data['matched_count'], 1)
        self.assertEqual(saved.data['messages'][0]['id'], 7)


if __name__ == '__main__':
    unittest.main()
