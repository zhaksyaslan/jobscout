"""Resume versions, resolved recipients and durable application delivery state."""

import hashlib
import json
from uuid import uuid4

from history_store import HistoryStore

SCHEMA = '''
CREATE TABLE IF NOT EXISTS resumes (
 id TEXT PRIMARY KEY, filename TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE,
 size INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS outreach_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recipients (
 id INTEGER PRIMARY KEY, username TEXT, name TEXT NOT NULL, access_hash INTEGER NOT NULL,
 is_bot INTEGER NOT NULL DEFAULT 0,
 updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS recipient_vacancies (
 recipient_id INTEGER NOT NULL REFERENCES recipients(id),
 collection_id TEXT NOT NULL REFERENCES collections(id),
 chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
 PRIMARY KEY (recipient_id, collection_id, chat_id, message_id),
 FOREIGN KEY(collection_id,chat_id,message_id)
 REFERENCES collection_messages(collection_id,chat_id,message_id)
);
CREATE TABLE IF NOT EXISTS applications (
 id TEXT PRIMARY KEY, collection_id TEXT NOT NULL REFERENCES collections(id),
 chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
 recipient_id INTEGER NOT NULL REFERENCES recipients(id),
 resume_id TEXT NOT NULL REFERENCES resumes(id), text TEXT NOT NULL,
 recipient_snapshot TEXT NOT NULL, confirmation_token TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('draft','sending','sent','failed','unknown')),
 telegram_message_id INTEGER, error TEXT, sent_at TEXT,
 created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 UNIQUE(chat_id,message_id),
 FOREIGN KEY(collection_id,chat_id,message_id)
 REFERENCES collection_messages(collection_id,chat_id,message_id)
);
CREATE TABLE IF NOT EXISTS delivery_attempts (
 id INTEGER PRIMARY KEY AUTOINCREMENT, application_id TEXT NOT NULL REFERENCES applications(id),
 recipient_snapshot TEXT NOT NULL, resume_id TEXT NOT NULL REFERENCES resumes(id), text TEXT NOT NULL,
 status TEXT NOT NULL, telegram_message_id INTEGER, error TEXT,
 created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS delivery_reviews (
 id INTEGER PRIMARY KEY AUTOINCREMENT, application_id TEXT NOT NULL REFERENCES applications(id),
 outcome TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
'''


class ConflictError(Exception):
    pass


class OutreachStore:
    def __init__(self, history: HistoryStore):
        self.history = history
        self.files = history.path.parent / 'resumes'
        with history.connect() as db:
            db.executescript(SCHEMA)

    def recover_interrupted(self):
        with self.history.connect() as db:
            db.execute("UPDATE applications SET status='unknown', error=? WHERE status='sending'",
                       ('Backend перезапущен во время отправки. Проверьте чат вручную; повтор заблокирован.',))
            db.execute("UPDATE delivery_attempts SET status='unknown',error='Backend restarted during delivery' WHERE status='sending'")

    def upload(self, filename: str, data: bytes) -> dict:
        # Basic file-type checks, not a full PDF parser.
        if not filename.lower().endswith('.pdf') or not data.startswith(b'%PDF-') or b'%%EOF' not in data[-1024:]:
            raise ValueError('Загрузите PDF-файл с заголовком %PDF и маркером завершения %%EOF')
        if not 0 < len(data) <= 10 * 1024 * 1024:
            raise ValueError('Размер PDF должен быть не более 10 МБ')
        filename = filename.replace('\\', '/').split('/')[-1]
        filename = ''.join(c for c in filename if c.isprintable())[:180]
        if not filename or not filename.lower().endswith('.pdf'):
            filename = 'resume.pdf'
        digest = hashlib.sha256(data).hexdigest()
        with self.history.connect() as db:
            row = db.execute('SELECT * FROM resumes WHERE sha256=?', (digest,)).fetchone()
            if row:
                return dict(row)
        self.files.mkdir(parents=True, exist_ok=True)
        resume_id = uuid4().hex
        path = self.files / f'{resume_id}.pdf'
        try:
            with path.open('xb') as file:
                file.write(data)
            with self.history.connect() as db:
                db.execute('INSERT INTO resumes(id,filename,sha256,size) VALUES (?,?,?,?)',
                           (resume_id, filename, digest, len(data)))
                db.execute("INSERT OR IGNORE INTO outreach_settings VALUES ('default_resume',?)", (resume_id,))
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return self.get_resume(resume_id)

    def get_resume(self, resume_id):
        with self.history.connect() as db:
            row = db.execute('SELECT * FROM resumes WHERE id=?', (resume_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown resume')
        return dict(row)

    def resume_path(self, resume_id):
        self.get_resume(resume_id)
        # Only generated IDs from SQLite can become filenames.
        path = self.files / f'{resume_id}.pdf'
        if not path.is_file():
            raise ValueError('PDF-файл отсутствует на диске')
        return path

    def settings(self):
        with self.history.connect() as db:
            rows = dict(db.execute('SELECT key,value FROM outreach_settings').fetchall())
            resumes = [dict(r) for r in db.execute('SELECT * FROM resumes ORDER BY created_at DESC,id')]
        return dict(resumes=resumes, default_resume=rows.get('default_resume'),
                    template=rows.get('template', 'Добрый день! Пишу по поводу вакансии. Прикрепил резюме. Буду рад обсудить детали.'))

    def set_settings(self, default_resume, template):
        if default_resume is not None:
            self.get_resume(default_resume)
        with self.history.connect() as db:
            db.execute("INSERT OR REPLACE INTO outreach_settings VALUES ('template',?)", (template,))
            if default_resume is not None:
                db.execute("INSERT OR REPLACE INTO outreach_settings VALUES ('default_resume',?)", (default_resume,))
        return self.settings()

    def save_recipient(self, recipient):
        with self.history.connect() as db:
            db.execute('''INSERT INTO recipients(id,username,name,access_hash,is_bot) VALUES (?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET username=excluded.username,name=excluded.name,
                access_hash=excluded.access_hash,is_bot=excluded.is_bot,
                updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')''',
                       (recipient['id'], recipient.get('username'), recipient['name'],
                        recipient['access_hash'], int(recipient.get('is_bot', False))))
        return self.get_recipient(recipient['id'])

    def get_recipient(self, recipient_id, private=False):
        with self.history.connect() as db:
            row = db.execute('SELECT * FROM recipients WHERE id=?', (recipient_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown recipient')
        result = dict(row)
        if not private:
            result.pop('access_hash')
        return result

    def list_recipients(self):
        with self.history.connect() as db:
            rows = db.execute('''SELECT r.id,r.username,r.name,r.is_bot,r.updated_at,
                (SELECT count(*) FROM applications a WHERE a.recipient_id=r.id AND a.status='sent') AS sent_count,
                (SELECT count(*) FROM recipient_vacancies v WHERE v.recipient_id=r.id) AS vacancy_count
                FROM recipients r ORDER BY r.updated_at DESC,r.id''').fetchall()
        return [dict(r) for r in rows]

    def link_recipient(self, recipient_id, collection_id, chat_id, message_id):
        self.history.get_message(collection_id, chat_id, message_id)
        self.get_recipient(recipient_id)
        with self.history.connect() as db:
            db.execute('INSERT OR IGNORE INTO recipient_vacancies VALUES (?,?,?,?)',
                       (recipient_id, collection_id, chat_id, message_id))

    def context(self, collection_id, chat_id, message_id):
        self.history.get_message(collection_id, chat_id, message_id)
        with self.history.connect() as db:
            linked = [r['recipient_id'] for r in db.execute('''SELECT recipient_id FROM recipient_vacancies
                WHERE collection_id=? AND chat_id=? AND message_id=?''', (collection_id, chat_id, message_id))]
            application = db.execute('SELECT id FROM applications WHERE chat_id=? AND message_id=?',
                                     (chat_id, message_id)).fetchone()
        return dict(linked_recipient_ids=linked,
                    application=self.get_application(application['id']) if application else None)

    def prepare(self, collection_id, chat_id, message_id, recipient_id, resume_id, text):
        self.history.get_message(collection_id, chat_id, message_id)
        self.resume_path(resume_id)
        recipient = self.get_recipient(recipient_id)
        snapshot = json.dumps({key: recipient[key] for key in ('id','username','name','is_bot')})
        with self.history.connect() as db:
            # Serialize drafts against concurrent sends before reading the old state.
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT * FROM applications WHERE chat_id=? AND message_id=?',
                             (chat_id, message_id)).fetchone()
            if old and old['status'] in ('sending','sent','unknown'):
                raise ConflictError('Отклик уже отправлен или результат отправки требует ручной проверки')
            application_id = old['id'] if old else uuid4().hex
            token = uuid4().hex
            if old:
                db.execute('''UPDATE applications SET collection_id=?,recipient_id=?,resume_id=?,text=?,
                    recipient_snapshot=?,confirmation_token=?,status='draft',error=NULL WHERE id=?''',
                           (collection_id,recipient_id,resume_id,text,snapshot,token,application_id))
            else:
                db.execute('''INSERT INTO applications(id,collection_id,chat_id,message_id,recipient_id,
                    resume_id,text,recipient_snapshot,confirmation_token,status) VALUES (?,?,?,?,?,?,?,?,?,'draft')''',
                           (application_id,collection_id,chat_id,message_id,recipient_id,resume_id,text,snapshot,token))
            db.execute('INSERT OR IGNORE INTO recipient_vacancies VALUES (?,?,?,?)',
                       (recipient_id,collection_id,chat_id,message_id))
        return self.get_application(application_id)

    def get_application(self, application_id):
        with self.history.connect() as db:
            row = db.execute('SELECT * FROM applications WHERE id=?', (application_id,)).fetchone()
            if row is None:
                raise ValueError('Unknown application')
            result = dict(row)
            result['recipient'] = json.loads(result.pop('recipient_snapshot'))
            result['previous_sent_count'] = db.execute('''SELECT count(*) FROM applications
                WHERE recipient_id=? AND status='sent' AND id!=?''',
                (result['recipient_id'],application_id)).fetchone()[0]
        with self.history.connect() as db:
            result['attempts'] = [dict(r) for r in db.execute(
                'SELECT id,status,telegram_message_id,error,created_at,resume_id,text FROM delivery_attempts WHERE application_id=? ORDER BY id', (application_id,))]
        with self.history.connect() as db:
            result['manual_reviews'] = [dict(r) for r in db.execute(
                'SELECT outcome,created_at FROM delivery_reviews WHERE application_id=? ORDER BY id', (application_id,))]
        result['resume'] = self.get_resume(result['resume_id'])
        return result

    def claim(self, application_id, token):
        with self.history.connect() as db:
            updated = db.execute("""UPDATE applications SET status='sending',error=NULL
                WHERE id=? AND status='draft' AND confirmation_token=?""", (application_id, token))
            if updated.rowcount != 1:
                raise ConflictError('Черновик изменился или отправка уже выполнялась. Обновите карточку.')
            db.execute("""INSERT INTO delivery_attempts(application_id,recipient_snapshot,resume_id,text,status)
                SELECT id,recipient_snapshot,resume_id,text,'sending' FROM applications WHERE id=?""", (application_id,))
        return self.get_application(application_id)

    def finish(self, application_id, status, message_id=None, error=None):
        if status not in ('sent', 'unknown', 'failed'):
            raise ValueError('Invalid delivery status')
        with self.history.connect() as db:
            db.execute('''UPDATE applications SET status=?, telegram_message_id=?, error=?,
                sent_at=CASE WHEN ?='sent' THEN strftime('%Y-%m-%dT%H:%M:%fZ','now') ELSE NULL END
                WHERE id=? AND status='sending' ''', (status, message_id, error, status, application_id))
            db.execute("""UPDATE delivery_attempts SET status=?,telegram_message_id=?,error=?
                WHERE application_id=? AND status='sending'""", (status,message_id,error,application_id))
        return self.get_application(application_id)

    def reconcile(self, application_id, outcome):
        if outcome not in ('sent', 'not_sent'):
            raise ValueError('Invalid review outcome')
        with self.history.connect() as db:
            updated = db.execute("""UPDATE applications SET status=?, error=?,
                sent_at=CASE WHEN ?='sent' THEN strftime('%Y-%m-%dT%H:%M:%fZ','now') ELSE NULL END
                WHERE id=? AND status='unknown'""", (
                'sent' if outcome == 'sent' else 'failed',
                'Результат подтверждён пользователем после проверки Telegram',outcome,application_id))
            if updated.rowcount != 1:
                raise ConflictError('Ручная проверка доступна только для неопределённого результата')
            db.execute('INSERT INTO delivery_reviews(application_id,outcome) VALUES (?,?)',
                       (application_id,outcome))
        return self.get_application(application_id)

    def list_applications(self, recipient_id=None):
        with self.history.connect() as db:
            rows = db.execute('''SELECT id FROM applications WHERE (? IS NULL OR recipient_id=?)
                ORDER BY created_at DESC LIMIT 100''', (recipient_id,recipient_id)).fetchall()
        return [self.get_application(r['id']) for r in rows]
