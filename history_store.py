"""SQLite persistence for immutable history searches and resumable source cursors."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4
from vacancy_filter import is_employer_message

DEFAULT_DB = Path(os.environ.get('JOBSCOUT_DATA_DIR', Path(__file__).resolve().parent / 'data')) / 'history.sqlite3'

SCHEMA = '''
CREATE TABLE IF NOT EXISTS collections (
    id TEXT PRIMARY KEY,
    date_from TEXT NOT NULL,
    date_to TEXT NOT NULL,
    keywords TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
    collection_id TEXT NOT NULL REFERENCES collections(id),
    chat_id INTEGER NOT NULL,
    offset_id INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    scanned_count INTEGER NOT NULL DEFAULT 0,
    pages_count INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    PRIMARY KEY (collection_id, chat_id)
);
CREATE TABLE IF NOT EXISTS messages (
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    sender_id INTEGER,
    text TEXT NOT NULL,
    date TEXT NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);
CREATE TABLE IF NOT EXISTS collection_messages (
    collection_id TEXT NOT NULL,
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    matched_keywords TEXT NOT NULL,
    PRIMARY KEY (collection_id, chat_id, message_id),
    FOREIGN KEY (collection_id, chat_id) REFERENCES sources(collection_id, chat_id),
    FOREIGN KEY (chat_id, message_id) REFERENCES messages(chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS messages_date ON messages(date DESC, chat_id, message_id DESC);
'''


class HistoryStore:
    def __init__(self, path: str | Path = DEFAULT_DB):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.create_function('is_employer_message',1,is_employer_message,deterministic=True)
        db.execute('PRAGMA foreign_keys = ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, chat_ids: list[int], date_from: str, date_to: str,
               keywords: list[str]) -> dict:
        collection_id = uuid4().hex
        with self.connect() as db:
            db.execute('INSERT INTO collections VALUES (?, ?, ?, ?, ?)', (
                collection_id, date_from, date_to, json.dumps(keywords),
                datetime.now(timezone.utc).isoformat(),
            ))
            db.executemany('INSERT INTO sources(collection_id, chat_id) VALUES (?, ?)',
                           [(collection_id, chat_id) for chat_id in chat_ids])
        return self.get(collection_id)

    def get(self, collection_id: str) -> dict:
        with self.connect() as db:
            row = db.execute('SELECT * FROM collections WHERE id = ?', (collection_id,)).fetchone()
            if row is None:
                raise ValueError('Unknown collection_id')
            result = dict(row)
            result['keywords'] = json.loads(result['keywords'])
            result['sources'] = [dict(source) for source in db.execute('''
                SELECT s.*, (SELECT COUNT(*) FROM collection_messages m
                    WHERE m.collection_id = s.collection_id AND m.chat_id = s.chat_id) AS matched_count
                FROM sources s WHERE collection_id = ? ORDER BY chat_id
            ''', (collection_id,))]
        statuses = [source['status'] for source in result['sources']]
        result['status'] = ('completed' if all(s == 'completed' for s in statuses)
                            else 'partial_error' if 'error' in statuses else 'pending')
        result['matched_count'] = sum(s['matched_count'] for s in result['sources'])
        return result

    def save_page(self, collection_id: str, chat_id: int, expected_offset: int,
                  page: dict) -> None:
        """Save results and advance the cursor in one transaction."""
        with self.connect() as db:
            # Cursor check also prevents stale workers from double-counting pages.
            updated = db.execute('''
                UPDATE sources SET offset_id = ?, status = ?,
                    scanned_count = scanned_count + ?, pages_count = pages_count + 1, error = NULL
                WHERE collection_id = ? AND chat_id = ? AND offset_id = ? AND status != 'completed'
            ''', (page['next_offset_id'] if page['has_more'] else expected_offset,
                  'pending' if page['has_more'] else 'completed', page['scanned_count'],
                  collection_id, chat_id, expected_offset))
            if updated.rowcount != 1:
                raise RuntimeError('Source cursor changed; reload collection before continuing')
            for msg in page['messages']:
                if msg['chat_id'] != chat_id:
                    raise ValueError('Message belongs to a different source')
                db.execute('''
                    INSERT INTO messages VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(chat_id, message_id) DO UPDATE SET
                        sender_id=excluded.sender_id, text=excluded.text, date=excluded.date
                ''', (chat_id, msg['id'], msg['sender_id'], msg['text'], msg['date']))
                db.execute('''
                    INSERT INTO collection_messages VALUES (?, ?, ?, ?)
                    ON CONFLICT(collection_id, chat_id, message_id)
                    DO UPDATE SET matched_keywords=excluded.matched_keywords
                ''', (collection_id, chat_id, msg['id'], json.dumps(msg['matched_keywords'])))

    def record_error(self, collection_id: str, chat_id: int, error: str) -> None:
        with self.connect() as db:
            db.execute('''UPDATE sources SET status = 'error', error = ?
                          WHERE collection_id = ? AND chat_id = ? AND status != 'completed' ''',
                       (error, collection_id, chat_id))

    def list_messages(self, collection_id: str, limit: int = 50, offset: int = 0,
                      order: str = 'desc', application_filter: str = 'all',
                      vacancies_only: bool = False) -> dict:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError('limit must be 1..100; offset must be nonnegative')
        if order not in ('asc', 'desc'):
            raise ValueError('Invalid date order')
        if application_filter not in ('all','applied','unapplied'):
            raise ValueError('Invalid application filter')
        self.get(collection_id)
        direction = 'ASC' if order == 'asc' else 'DESC'
        with self.connect() as db:
            has_applications = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='applications'").fetchone()
            join = 'LEFT JOIN applications a ON a.chat_id=m.chat_id AND a.message_id=m.message_id' if has_applications else ''
            status = 'a.status' if has_applications else 'NULL'
            conditions=['cm.collection_id = ?']
            if vacancies_only:
                conditions.append('is_employer_message(m.text) = 1')
            if application_filter == 'applied':
                conditions.append(f"{status} = 'sent'")
            elif application_filter == 'unapplied':
                conditions.append(f"({status} IS NULL OR {status} != 'sent')")
            source=f"""FROM collection_messages cm JOIN messages m
                ON m.chat_id=cm.chat_id AND m.message_id=cm.message_id {join}
                WHERE {' AND '.join(conditions)}"""
            total=db.execute(f'SELECT COUNT(*) {source}',(collection_id,)).fetchone()[0]
            rows=db.execute(f"""SELECT m.chat_id,m.message_id AS id,m.sender_id,m.text,m.date,
                cm.matched_keywords,{status} AS application_status {source}
                ORDER BY m.date {direction},m.chat_id ASC,m.message_id {direction} LIMIT ? OFFSET ?""",
                (collection_id,limit,offset)).fetchall()
        messages=[dict(row) for row in rows]
        for msg in messages:
            msg['matched_keywords']=json.loads(msg['matched_keywords'])
        next_offset=offset+len(messages)
        return dict(messages=messages,total=total,next_offset=next_offset if next_offset < total else None)

    def list_collections(self, limit: int = 100) -> list[dict]:
        with self.connect() as db:
            rows = db.execute('SELECT id FROM collections ORDER BY created_at DESC LIMIT ?',
                              (limit,)).fetchall()
        return [self.get(row['id']) for row in rows]

    def get_message(self, collection_id: str, chat_id: int, message_id: int) -> dict:
        self.get(collection_id)
        with self.connect() as db:
            row = db.execute('''
                SELECT m.chat_id, m.message_id AS id, m.sender_id, m.text, m.date, cm.matched_keywords
                FROM collection_messages cm JOIN messages m
                  ON m.chat_id = cm.chat_id AND m.message_id = cm.message_id
                WHERE cm.collection_id = ? AND cm.chat_id = ? AND cm.message_id = ?
            ''', (collection_id, chat_id, message_id)).fetchone()
        if row is None:
            raise ValueError('Unknown message')
        result = dict(row)
        result['matched_keywords'] = json.loads(result['matched_keywords'])
        return result
