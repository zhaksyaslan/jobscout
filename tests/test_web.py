import asyncio
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from starlette.testclient import TestClient
from history_store import HistoryStore
from web_app import create_app


class WebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = HistoryStore(Path(self.temp.name) / 'history.sqlite3')
        self.client = TestClient(create_app(self.store))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def create(self, chat_id=-100123):
        response = self.client.post('/api/collections', json=dict(
            chat_ids=[chat_id], date_from='2026-12-01T00:00:00+05:00',
            date_to='2026-12-14T00:00:00+05:00', keywords=['php']))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()['id']

    def wait_finished(self, cid):
        for _ in range(100):
            result = self.client.get(f'/api/collections/{cid}').json()
            if not result['running']:
                return result
            time.sleep(.01)
        self.fail('Background collection did not stop')

    def test_create_background_collect_and_negative_id_detail(self):
        cid = self.create()
        page = dict(messages=[dict(chat_id=-100123, id=5, sender_id=77,
                    text='<script>alert(1)</script>\n#вакансия PHP developer',
                    date='2026-12-10T00:00:00+00:00', matched_keywords=['php'])],
                    scanned_count=10, has_more=False, next_offset_id=None)
        with patch('history_collector.telegram.get_history_page', AsyncMock(return_value=page)):
            self.assertEqual(self.client.post(f'/api/collections/{cid}/start', json={}).status_code, 202)
            state = self.wait_finished(cid)
        self.assertEqual(state['status'], 'completed')
        self.assertEqual(state['matched_count'], 1)
        saved = self.client.get(f'/api/collections/{cid}/messages').json()
        self.assertEqual(saved['total'], 1)
        detail = self.client.get(f'/api/collections/{cid}/messages/-100123/5')
        self.assertEqual(detail.status_code, 200)
        self.assertIn('<script>', detail.json()['text'])  # UI renders with textContent
        other = self.create(-100456)
        self.assertEqual(self.client.get(f'/api/collections/{other}/messages/-100123/5').status_code, 404)
        self.assertEqual(len(self.client.get('/api/collections').json()), 2)

    def test_background_stop_and_concurrent_start(self):
        first, second = self.create(), self.create(-100456)
        async def slow(*args, **kwargs):
            await asyncio.sleep(30)
        with patch('history_collector.telegram.get_history_page', slow):
            self.client.post(f'/api/collections/{first}/start', json={})
            self.assertEqual(self.client.post(f'/api/collections/{first}/start', json={}).status_code, 202)
            self.assertEqual(self.client.post(f'/api/collections/{second}/start', json={}).status_code, 409)
            stopped = self.client.post(f'/api/collections/{first}/stop', json={})
        self.assertFalse(stopped.json()['running'])
        self.assertEqual(stopped.json()['sources'][0]['offset_id'], 0)

    def test_source_error_exposed_and_run_stops(self):
        cid = self.create()
        with patch('history_collector.telegram.get_history_page', AsyncMock(side_effect=RuntimeError('offline'))):
            self.client.post(f'/api/collections/{cid}/start', json={})
            state = self.wait_finished(cid)
        self.assertEqual(state['status'], 'partial_error')
        self.assertIn('offline', state['sources'][0]['error'])

    def test_validation_status_codes_and_local_boundary(self):
        self.assertEqual(self.client.post('/api/collections', json={}).status_code, 422)
        self.assertEqual(self.client.post('/api/collections', content='bad', headers={'Content-Type':'application/json'}).status_code, 422)
        self.assertEqual(self.client.post('/api/collections', content='{}').status_code, 415)
        self.assertEqual(self.client.post('/api/collections', json={}, headers={'Origin':'https://example.com'}).status_code, 403)
        self.assertEqual(self.client.get('/api/collections', headers={'Host':'example.com'}).status_code, 400)
        self.assertEqual(self.client.get('/api/collections/missing').status_code, 404)
        self.assertEqual(self.client.get('/api/collections/missing/messages?limit=oops').status_code, 422)
        self.assertEqual(self.client.get('/api/collections/missing/messages?limit=101').status_code, 422)
        self.assertEqual(self.client.get('/.env').status_code, 404)
        self.assertEqual(self.client.get('/telegram.session').status_code, 404)

    def test_ui_assets_and_no_store(self):
        home = self.client.get('/')
        self.assertEqual(home.status_code, 200)
        self.assertIn('Найденные сообщения', home.text)
        self.assertEqual(home.headers['cache-control'], 'no-store')
        self.assertIn("script-src 'self'", home.headers['content-security-policy'])
        self.assertEqual(self.client.get('/assets/app.js').status_code, 200)
        self.assertEqual(self.client.get('/assets/style.css').status_code, 200)

    def test_saved_searches_survive_new_app_instance(self):
        cid = self.create()
        with TestClient(create_app(HistoryStore(self.store.path))) as reopened:
            self.assertEqual(reopened.get('/api/collections').json()[0]['id'], cid)
            self.assertFalse(reopened.get(f'/api/collections/{cid}').json()['running'])

    def test_chat_loading_has_explicit_endpoint(self):
        with patch('web_app.telegram_service.get_folder_chats', AsyncMock(return_value=[{'id':42,'name':'Jobs','unread':0}])) as get:
            self.client.get('/')
            get.assert_not_awaited()
            self.assertEqual(self.client.get('/api/chats').status_code, 422)
            response = self.client.get('/api/chats?folder_id=2')
            self.assertEqual(response.json()[0]['name'], 'Jobs')
            get.assert_awaited_once_with(2)


if __name__ == '__main__':
    unittest.main()
