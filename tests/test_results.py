from pathlib import Path
import tempfile
import unittest

from starlette.testclient import TestClient
from history_store import HistoryStore
from telegram_links import message_url
from web_app import create_app


class ResultsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store=HistoryStore(Path(self.temp.name)/'history.sqlite3')
        self.chat=-1001234567890
        self.job=self.store.create([self.chat], '2026-12-01T00:00:00+00:00',
                                   '2026-12-14T00:00:00+00:00', ['php'])
        self.store.save_page(self.job['id'],self.chat,0,dict(messages=[
            dict(chat_id=self.chat,id=mid,sender_id=1,text=f'Вакансия: PHP Developer {mid}',date=date,matched_keywords=['php'])
            for mid,date in [(4,'2026-12-11T12:00:00+00:00'),(2,'2026-12-10T12:00:00+00:00'),
                             (1,'2026-12-09T12:00:00+00:00'),(3,'2026-12-10T12:00:00+00:00')]],
            scanned_count=4,has_more=False,next_offset_id=None))

    def test_both_date_orders_sort_before_pagination(self):
        for order,expected in [('asc',[1,2,3,4]),('desc',[4,3,2,1])]:
            with self.subTest(order=order):
                first=self.store.list_messages(self.job['id'],2,0,order)
                second=self.store.list_messages(self.job['id'],2,first['next_offset'],order)
                self.assertEqual([m['id'] for m in first['messages']+second['messages']],expected)
                self.assertIsNone(second['next_offset'])
        with self.assertRaises(ValueError):
            self.store.list_messages(self.job['id'],order='desc; DROP TABLE messages')

    def test_api_order_and_message_permalink(self):
        with TestClient(create_app(self.store)) as client:
            prefix=f"/api/collections/{self.job['id']}/messages"
            asc=client.get(prefix+'?limit=2&order=asc')
            self.assertEqual(asc.status_code,200)
            self.assertEqual([m['id'] for m in asc.json()['messages']],[1,2])
            self.assertEqual(client.get(prefix+'?order=invalid').status_code,422)
            msg=client.get(prefix+f'/{self.chat}/3').json()
            self.assertEqual(msg['telegram_url'],'https://t.me/c/1234567890/3')

    def test_no_fake_links_for_private_dialogs_and_basic_groups(self):
        self.assertIsNone(message_url(12345,3))
        self.assertIsNone(message_url(-12345,3))
        self.assertIsNone(message_url(self.chat,0))
        self.assertEqual(message_url(self.chat,754),'https://t.me/c/1234567890/754')



if __name__=='__main__':
    unittest.main()
