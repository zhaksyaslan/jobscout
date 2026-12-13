import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from starlette.testclient import TestClient
from telethon.tl.types import User, InputPeerUser, PeerChannel

import history_collector
from history_store import HistoryStore
from outreach_store import OutreachStore, ConflictError
import outreach_service as service
from web_app import create_app

PDF = b'%PDF-1.4\nTest fixture\n%%EOF\n'


class StoreFixture:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.history = HistoryStore(Path(self.temp.name) / 'history.sqlite3')
        self.store = OutreachStore(self.history)
        self.job = history_collector.create_collection([-1001], '2026-12-01T00:00:00Z',
            '2026-12-14T00:00:00Z', ['php'], store=self.history)
        self.history.save_page(self.job['id'], -1001, 0, dict(messages=[dict(
            chat_id=-1001,id=10,sender_id=5,text='PHP job @recruiter',
            date='2026-12-10T00:00:00+00:00',matched_keywords=['php'])],
            scanned_count=1,has_more=False,next_offset_id=None))
        self.resume = self.store.upload('CV.pdf', PDF)
        self.recipient = self.store.save_recipient(dict(id=99,name='Recruiter',username='recruiter',access_hash=1234))

    def draft(self, **overrides):
        data = dict(collection_id=self.job['id'],chat_id=-1001,message_id=10,
                    recipient_id=99,resume_id=self.resume['id'],text='Добрый день! Резюме приложено.')
        data.update(overrides)
        return self.store.prepare(**data)


class OutreachStoreTests(StoreFixture, unittest.TestCase):
    def test_file_dedup_defaults_and_settings(self):
        duplicate = self.store.upload('../../second.pdf', PDF)
        self.assertEqual(duplicate['id'],self.resume['id'])
        other = self.store.upload('../../CV2.pdf',PDF+b'\n')
        self.assertEqual(other['filename'],'CV2.pdf')
        self.assertNotEqual(other['id'],duplicate['id'])
        self.assertEqual(self.store.settings()['default_resume'],duplicate['id'])
        self.store.set_settings(other['id'],'Другой шаблон')
        reopened = OutreachStore(HistoryStore(self.history.path))
        self.assertEqual(reopened.settings()['template'],'Другой шаблон')
        self.assertEqual(reopened.resume_path(other['id']).read_bytes(), PDF+b'\n')

    def test_invalid_pdf(self):
        for name, data in [('cv.txt',PDF),('cv.pdf',b'bad'),('cv.pdf',b'%PDF-1.4')]:
            with self.subTest(name=name,data=data), self.assertRaises(ValueError):
                self.store.upload(name,data)

    def test_recipient_dedup_and_no_hash_disclosure(self):
        r = self.store.save_recipient(dict(id=99,name='Changed',username='new_name',access_hash=456))
        self.assertEqual(r['name'],'Changed')
        self.assertNotIn('access_hash',r)
        self.assertNotIn('access_hash',self.store.list_recipients()[0])
        self.assertEqual(len(self.store.list_recipients()),1)
        self.store.link_recipient(99,self.job['id'],-1001,10)
        self.assertEqual(self.store.context(self.job['id'],-1001,10)['linked_recipient_ids'],[99])

    def test_changed_draft_invalidates_old_confirmation(self):
        draft = self.draft()
        updated = self.draft(text='Changed text')
        self.assertEqual(draft['id'],updated['id'])
        self.assertNotEqual(draft['confirmation_token'],updated['confirmation_token'])
        with self.assertRaises(ConflictError):
            self.store.claim(draft['id'],draft['confirmation_token'])
        self.assertEqual(self.store.get_application(draft['id'])['status'],'draft')

    def test_success_blocks_new_draft_across_searches(self):
        draft = self.draft()
        self.store.claim(draft['id'],draft['confirmation_token'])
        self.store.finish(draft['id'],'sent',42)
        other = history_collector.create_collection([-1001], self.job['date_from'],self.job['date_to'],store=self.history)
        with self.history.connect() as db:
            db.execute('INSERT INTO collection_messages VALUES (?,?,?,?)',(other['id'],-1001,10,'[]'))
        with self.assertRaises(ConflictError):
            self.draft(collection_id=other['id'])
        self.assertEqual(self.store.list_recipients()[0]['sent_count'],1)

    def test_failed_attempt_history_is_preserved(self):
        draft = self.draft()
        self.store.claim(draft['id'],draft['confirmation_token'])
        self.store.finish(draft['id'],'failed',error='not connected')
        second = self.draft(text='Second attempt')
        self.store.claim(second['id'],second['confirmation_token'])
        result = self.store.finish(second['id'],'sent',23)
        self.assertEqual([a['status'] for a in result['attempts']],['failed','sent'])
        self.assertEqual(result['attempts'][0]['text'],draft['text'])
        self.assertEqual(result['attempts'][1]['text'],'Second attempt')

    def test_recovery_locks_uncertain_delivery(self):
        draft = self.draft()
        self.store.claim(draft['id'],draft['confirmation_token'])
        reopened = OutreachStore(HistoryStore(self.history.path))
        reopened.recover_interrupted()
        recovered = reopened.get_application(draft['id'])
        self.assertEqual(recovered['status'],'unknown')
        self.assertEqual(recovered['attempts'][0]['status'],'unknown')
        with self.assertRaises(ConflictError):
            self.draft()

    def test_manual_review_unlocks_only_unknown_and_preserves_attempt(self):
        draft = self.draft()
        with self.assertRaises(ConflictError):
            self.store.reconcile(draft['id'],'not_sent')
        self.store.claim(draft['id'],draft['confirmation_token'])
        self.store.finish(draft['id'],'unknown',error='connection lost')
        reviewed = self.store.reconcile(draft['id'],'not_sent')
        self.assertEqual(reviewed['status'],'failed')
        self.assertEqual(reviewed['attempts'][0]['status'],'unknown')
        self.assertEqual(reviewed['manual_reviews'][0]['outcome'],'not_sent')
        self.assertEqual(self.draft()['status'],'draft')



class OutreachDeliveryTests(StoreFixture, unittest.IsolatedAsyncioTestCase):
    def client_context(self, client):
        @asynccontextmanager
        async def context():
            yield client
        return context

    async def test_send_exact_pdf_text_and_peer_once(self):
        draft = self.draft()
        client = SimpleNamespace(send_file=AsyncMock(return_value=SimpleNamespace(id=812)))
        with patch.object(service.telegram_service,'telegram',self.client_context(client)):
            result = await service.send_application(self.store,draft['id'],draft['confirmation_token'])
            with self.assertRaises(ConflictError):
                await service.send_application(self.store,draft['id'],draft['confirmation_token'])
        self.assertEqual(result['status'],'sent')
        self.assertEqual(result['telegram_message_id'],812)
        self.assertEqual(client.send_file.await_count,1)
        args,kwargs = client.send_file.await_args
        self.assertEqual(args[0].user_id,99)
        self.assertEqual(args[0].access_hash,1234)
        self.assertEqual(args[1].getvalue(),PDF)
        self.assertEqual(args[1].name,'CV.pdf')
        self.assertEqual(kwargs['caption'],draft['text'])
        self.assertIsNone(kwargs['parse_mode'])
        self.assertTrue(kwargs['force_document'])

    async def test_concurrent_send_requests_call_telegram_once(self):
        draft = self.draft()
        async def delayed_send(*args, **kwargs):
            await asyncio.sleep(.01)
            return SimpleNamespace(id=42)
        client = SimpleNamespace(send_file=AsyncMock(side_effect=delayed_send))
        with patch.object(service.telegram_service,'telegram',self.client_context(client)):
            results = await asyncio.gather(*[
                service.send_application(self.store,draft['id'],draft['confirmation_token'])
                for _ in range(2)
            ], return_exceptions=True)
        self.assertEqual(client.send_file.await_count,1)
        self.assertEqual(sum(isinstance(result,ConflictError) for result in results),1)
        self.assertEqual(self.store.get_application(draft['id'])['status'],'sent')

    async def test_transport_failure_is_unknown_not_retried(self):
        draft = self.draft()
        client = SimpleNamespace(send_file=AsyncMock(side_effect=OSError('connection lost')))
        with patch.object(service.telegram_service,'telegram',self.client_context(client)):
            result = await service.send_application(self.store,draft['id'],draft['confirmation_token'])
        self.assertEqual(result['status'],'unknown')
        self.assertIn('connection lost',result['error'])
        with self.assertRaises(ConflictError):
            self.draft()

    async def test_connection_failure_before_send_is_retryable(self):
        draft = self.draft()
        @asynccontextmanager
        async def busy():
            raise RuntimeError('session busy')
            yield
        with patch.object(service.telegram_service,'telegram',busy):
            result = await service.send_application(self.store,draft['id'],draft['confirmation_token'])
        self.assertEqual(result['status'],'failed')
        self.assertEqual(self.draft()['status'],'draft')

    async def test_cancelled_send_is_unknown(self):
        draft = self.draft()
        client = SimpleNamespace(send_file=AsyncMock(side_effect=asyncio.CancelledError))
        with patch.object(service.telegram_service,'telegram',self.client_context(client)):
            with self.assertRaises(asyncio.CancelledError):
                await service.send_application(self.store,draft['id'],draft['confirmation_token'])
        self.assertEqual(self.store.get_application(draft['id'])['status'],'unknown')

    async def test_tampered_file_never_sent(self):
        draft = self.draft()
        self.store.resume_path(self.resume['id']).write_bytes(PDF+b'changed')
        with patch.object(service.telegram_service,'telegram') as connect:
            with self.assertRaises(ValueError):
                await service.send_application(self.store,draft['id'],draft['confirmation_token'])
            connect.assert_not_called()
        self.assertEqual(self.store.get_application(draft['id'])['status'],'draft')

    async def test_cleanup_failure_keeps_success(self):
        draft = self.draft()
        @asynccontextmanager
        async def context():
            yield SimpleNamespace(send_file=AsyncMock(return_value=SimpleNamespace(id=23)))
            raise OSError('disconnect failure')
        with patch.object(service.telegram_service,'telegram',context):
            result = await service.send_application(self.store,draft['id'],draft['confirmation_token'])
        self.assertEqual(result['status'],'sent')
        self.assertEqual(result['attempts'][0]['status'],'sent')

    async def test_resolve_user_but_reject_channel(self):
        user = User(99,first_name='Recruiter',username='recruiter',access_hash=1234)
        client = SimpleNamespace(get_entity=AsyncMock(return_value=user),
                                 get_input_entity=AsyncMock(return_value=InputPeerUser(99,1234)))
        with patch.object(service.telegram_service,'telegram',self.client_context(client)):
            result = await service.resolve_recipient('https://t.me/recruiter')
            self.assertEqual(result['id'],99)
            client.get_entity.assert_awaited_with('@recruiter')
            client.get_entity.return_value = PeerChannel(123)
            with self.assertRaises(ValueError):
                await service.resolve_recipient('@channel')

    async def test_contact_suggestions_and_text_limit(self):
        candidates = service.contact_candidates('Mail abc@example.com; @Recruiter https://t.me/other_person @recruiter')
        self.assertEqual(candidates,['@recruiter','@other_person'])
        for value in ('https://example.com/user','https://t.me/channel/123','-10012','@bad name'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                service.normalize_contact(value)
        with self.assertRaises(ValueError):
            service.validate_text('😀'*501)
        service.validate_text('😀'*500)


class OutreachApiTests(StoreFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.client = TestClient(create_app(self.history))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__,None,None,None)

    def test_upload_download_settings_and_validation(self):
        response = self.client.post('/api/resumes',content=PDF+b'\n',
            headers={'Content-Type':'application/pdf','X-Filename':'CV2.pdf'})
        self.assertEqual(response.status_code,201,response.text)
        resume = response.json()
        download = self.client.get(f"/api/resumes/{resume['id']}/file")
        self.assertEqual(download.content,PDF+b'\n')
        self.assertTrue(download.headers['content-disposition'].startswith('inline'))
        bad = self.client.post('/api/resumes',content=b'bad',headers={'Content-Type':'application/pdf'})
        self.assertEqual(bad.status_code,422)
        self.assertEqual(self.client.post('/api/resumes',content=PDF).status_code,415)
        self.assertEqual(self.client.post('/api/resumes',content=b'x'*(10*1024*1024+1),headers={'Content-Type':'application/pdf'}).status_code,413)
        self.assertEqual(self.client.put('/api/outreach/settings',json={'default_resume':resume['id'],'template':'Hello'}).status_code,200)
        self.assertEqual(self.client.get('/api/resumes').json()['template'],'Hello')

    def test_prepare_does_not_send_and_confirm_requires_current_token(self):
        data = dict(collection_id=self.job['id'],chat_id=-1001,message_id=10,
                    recipient_id=99,resume_id=self.resume['id'],text='Hello')
        with patch('outreach_service.telegram_service.telegram') as connect:
            draft_response = self.client.post('/api/applications',json=data)
            self.assertEqual(draft_response.status_code,201,draft_response.text)
            connect.assert_not_called()
            draft = draft_response.json()
            self.assertEqual(self.client.post(f"/api/applications/{draft['id']}/send",json={}).status_code,422)
            self.assertEqual(self.client.post(f"/api/applications/{draft['id']}/send",json={'confirmation_token':'x'*32}).status_code,409)
            connect.assert_not_called()
        context = self.client.get(f"/api/collections/{self.job['id']}/messages/-1001/10").json()
        self.assertEqual(context['contact_candidates'],['@recruiter'])
        self.assertEqual(context['outreach']['application']['status'],'draft')
        self.assertEqual(self.client.get('/api/applications?recipient_id=99').json()[0]['id'],draft['id'])

    def test_send_route_and_repeat_prevention(self):
        draft = self.draft()
        client = SimpleNamespace(send_file=AsyncMock(return_value=SimpleNamespace(id=900)))
        @asynccontextmanager
        async def context():
            yield client
        with patch.object(service.telegram_service,'telegram',context):
            path = f"/api/applications/{draft['id']}/send"
            result = self.client.post(path,json={'confirmation_token':draft['confirmation_token']})
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(result.json()['status'],'sent')
            self.assertEqual(self.client.post(path,json={'confirmation_token':draft['confirmation_token']}).status_code,409)
        self.assertEqual(client.send_file.await_count,1)

    def test_manual_review_requires_explicit_verification(self):
        draft = self.draft()
        self.store.claim(draft['id'],draft['confirmation_token'])
        self.store.finish(draft['id'],'unknown')
        path = f"/api/applications/{draft['id']}/review"
        self.assertEqual(self.client.post(path,json={'outcome':'not_sent'}).status_code,422)
        self.assertEqual(self.client.post(path,json={'outcome':'not_sent','verified':False}).status_code,422)
        with patch.object(service.telegram_service,'telegram') as connect:
            response = self.client.post(path,json={'outcome':'sent','verified':True})
            connect.assert_not_called()
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['status'],'sent')
        self.assertEqual(response.json()['manual_reviews'][0]['outcome'],'sent')

    def test_recipient_resolution_and_linking(self):
        with patch('outreach_service.resolve_recipient',AsyncMock(return_value=dict(id=100,name='Other',username='other_person',access_hash=321))):
            response = self.client.post('/api/recipients',json={'contact':'@other_person'})
        self.assertEqual(response.status_code,201)
        self.assertNotIn('access_hash',response.json())
        link = self.client.post('/api/recipients/100/vacancies',json=dict(
            collection_id=self.job['id'],chat_id=-1001,message_id=10))
        self.assertEqual(link.status_code,200)
        context = self.client.get(f"/api/collections/{self.job['id']}/messages/-1001/10").json()
        self.assertIn(100,context['outreach']['linked_recipient_ids'])
        self.assertEqual(self.client.get('/api/recipients').json()[0]['vacancy_count'],1)


if __name__ == '__main__':
    unittest.main()
