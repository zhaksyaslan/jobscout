from pathlib import Path
import tempfile
import unittest

from starlette.testclient import TestClient
from history_store import HistoryStore
from outreach_store import OutreachStore
from vacancy_filter import is_employer_message
from web_app import create_app


class VacancyRulesTests(unittest.TestCase):
    def test_candidate_posts_are_not_vacancies(self):
        for text in [
            'Здравствуйте, меня зовут Даниял, ищу работу/стажировку в backend разработке. PHP Laravel',
            '#резюме #битрикс #ищуработу Разработчик PHP. Условия: remote. Зарплата: 200000 руб.',
            '#CV #Backend #PHP #OpenToWork Engineer. Company: previous employer. Salary: 3000$',
            'Looking for a job as a PHP developer. Remote employment. Send resume on request.',
            "I'm open to work. Senior Golang engineer.",
            'Делаю сайты, веб-интерфейсы и Telegram Mini Apps на заказ. PHP',
            'Ищем работу в команде PHP разработчиков',
            'Рассматриваю предложения. Backend developer. Формат: удалённо. Зарплата: 2000$',
            'Подборка каналов по поиску работы: PHP @phpjobs',
            'Компания открыла ваши контакты. PHP вакансия. Отклик отправлен.',
        ]:
            with self.subTest(text=text): self.assertFalse(is_employer_message(text))

    def test_employer_posts_in_both_languages(self):
        for text in [
            'Fullstack-разработчик Bitrix PHP\nКомпания: ИдаПроджект\nФормат: удалённо\nОткликнуться: https://example.com',
            'Senior PHP developer. Ищем коллегу в команду. Присылайте резюме @hr',
            'Нужен PHP-разработчик. @hr',
            'Милленниум ищет PHP-разработчика с опытом бронирования авиабилетов',
            'We are hiring a Golang engineer. Send your CV to @recruiter.',
            "We're looking for an AI Engineer. Remote. Apply now.",
            'Backend developer\nCompany: Example\nRequirements: PHP, PostgreSQL\nApply: @recruiter',
            '#вакансия PHP developer: если вы ищете работу, присылайте резюме',
        ]:
            with self.subTest(text=text): self.assertTrue(is_employer_message(text))

    def test_unrelated_or_ambiguous_messages_are_excluded(self):
        for text in [None,'','PHP releases new version','Книги для PHP разработчиков','Golang meetup on Cyprus']:
            with self.subTest(text=text): self.assertFalse(is_employer_message(text))


class ResultFilterTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.history=HistoryStore(Path(self.temp.name)/'history.sqlite3')
        self.chat=-1001234567890
        self.job=self.history.create([self.chat],'2026-12-01T00:00:00Z','2026-12-14T00:00:00Z',['php'])
        # Save raw historic matches, including candidate posts. Filtering must
        # apply retroactively without mutating their text or deleting records.
        texts={1:'Ищу работу PHP developer',2:'Вакансия: PHP Developer',
               3:'We are hiring a PHP developer',4:'#резюме PHP developer'}
        self.history.save_page(self.job['id'],self.chat,0,dict(messages=[dict(
            chat_id=self.chat,id=mid,sender_id=1,text=text,date=f'2026-12-{mid:02d}T12:00:00+00:00',
            matched_keywords=['php']) for mid,text in texts.items()],
            scanned_count=4,has_more=False,next_offset_id=None))
        self.outreach=OutreachStore(self.history)
        resume=self.outreach.upload('CV.pdf',b'%PDF-1.4\nfixture\n%%EOF')
        self.outreach.save_recipient(dict(id=99,name='Recruiter',username='recruiter',access_hash=1))
        draft=self.outreach.prepare(self.job['id'],self.chat,2,99,resume['id'],'Hello')
        self.outreach.claim(draft['id'],draft['confirmation_token'])
        self.outreach.finish(draft['id'],'sent',23)

    def test_vacancies_and_application_filters_before_pagination(self):
        for mode,expected in [('all',[2,3]),('applied',[2]),('unapplied',[3])]:
            with self.subTest(mode=mode):
                result=self.history.list_messages(self.job['id'],limit=1,order='asc',
                    application_filter=mode,vacancies_only=True)
                self.assertEqual(result['total'],len(expected))
                self.assertEqual(result['messages'][0]['id'],expected[0])
                if result['next_offset'] is not None:
                    second=self.history.list_messages(self.job['id'],limit=1,offset=result['next_offset'],
                        order='asc',application_filter=mode,vacancies_only=True)
                    self.assertEqual(second['messages'][0]['id'],expected[1])
        self.assertEqual(self.history.list_messages(self.job['id'])['total'],4)
        self.assertEqual(self.history.list_messages(self.job['id'],application_filter='applied')['messages'][0]['application_status'],'sent')

    def test_api_counts_and_no_candidate_leakage(self):
        with TestClient(create_app(self.history)) as client:
            prefix=f"/api/collections/{self.job['id']}"
            result=client.get(prefix+'/messages?application_filter=unapplied').json()
            self.assertEqual(result['total'],1)
            self.assertEqual(result['messages'][0]['id'],3)
            applied=client.get(prefix+'/messages?application_filter=applied').json()
            self.assertEqual(applied['messages'][0]['application_status'],'sent')
            self.assertEqual(client.get(prefix).json()['vacancy_count'],2)
            self.assertEqual(client.get(prefix+'/messages?application_filter=bad').status_code,422)


if __name__=='__main__': unittest.main()
