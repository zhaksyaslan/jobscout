"""Resolve explicit Telegram contacts and send one reviewed PDF application."""

import asyncio
import hashlib
from io import BytesIO
import re

from telethon.tl.types import User, InputPeerUser

import telegram_service
from outreach_store import OutreachStore


def normalize_contact(contact: str):
    value = contact.strip()
    if value in ('me', 'self'):
        return 'me'
    if re.fullmatch(r'[1-9]\d{0,18}', value):
        numeric = int(value)
        if numeric > 2**63 - 1:
            raise ValueError('Слишком большой Telegram ID')
        return numeric
    value = re.sub(r'^https?://(?:www\.)?t\.me/', '', value, flags=re.I).rstrip('/')
    value = value.removeprefix('@')
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,31}', value):
        raise ValueError('Укажите @username, https://t.me/username или положительный Telegram ID')
    return '@' + value


def contact_candidates(text):
    # Suggestions only: no automatic recipient assignment or resolution.
    mentions = re.findall(r'(?<![\w@])@([A-Za-z][A-Za-z0-9_]{0,31})\b', text)
    links = re.findall(r'(?i)(?:https?://)?t\.me/([a-z][a-z0-9_]{0,31})(?![\w/])', text)
    return list(dict.fromkeys('@' + name.lower() for name in mentions + links))


async def resolve_recipient(contact: str):
    reference = normalize_contact(contact)
    async with telegram_service.telegram() as client:
        entity = await client.get_entity(reference)
        if not isinstance(entity, User) or entity.deleted:
            raise ValueError('Получатель должен быть пользователем Telegram, а не каналом или группой')
        peer = await client.get_input_entity(entity)
        if not isinstance(peer, InputPeerUser):
            # InputPeerSelf is valid for Saved Messages; resolve its user hash.
            if not entity.is_self or entity.access_hash is None:
                raise ValueError('Не удалось получить адрес пользователя для отправки')
            peer = InputPeerUser(entity.id, entity.access_hash)
        name = ' '.join(part for part in (entity.first_name,entity.last_name) if part) or entity.username or str(entity.id)
        return dict(id=entity.id, access_hash=peer.access_hash, username=entity.username,
                    name=name, is_bot=bool(entity.bot))


def validate_text(text):
    if not text.strip() or len(text.encode('utf-16-le')) // 2 > 1000:
        raise ValueError('Текст отклика: от 1 до 1000 символов UTF-16')


async def send_application(store: OutreachStore, application_id: str, token: str):
    draft = store.get_application(application_id)
    # Validate local data before marking any possible delivery.
    path = store.resume_path(draft['resume_id'])
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != draft['resume']['sha256']:
        raise ValueError('PDF изменился на диске. Загрузите резюме заново.')
    validate_text(draft['text'])
    recipient = store.get_recipient(draft['recipient_id'], private=True)
    draft = store.claim(application_id, token)
    # claim is the sole gate: a duplicate request never calls send_file.
    attempted = False
    try:
        async with telegram_service.telegram() as client:
            file = BytesIO(data)
            file.name = draft['resume']['filename']
            peer = InputPeerUser(recipient['id'], recipient['access_hash'])
            attempted = True
            message = await client.send_file(peer, file, caption=draft['text'],
                force_document=True, mime_type='application/pdf', parse_mode=None)
            if not message or not message.id:
                raise RuntimeError('Telegram не вернул ID отправленного сообщения')
            # Persist before disconnect: cleanup errors cannot erase success.
            store.finish(application_id, 'sent', message_id=message.id)
    except asyncio.CancelledError:
        store.finish(application_id, 'unknown' if attempted else 'failed',
                     error='Отправка прервана. Проверьте Telegram перед повтором.')
        raise
    except Exception as exc:
        # Conservatively treat every failure after entering send_file as uncertain.
        status = 'unknown' if attempted else 'failed'
        store.finish(application_id, status, error=f'{type(exc).__name__}: {exc}')
    return store.get_application(application_id)
