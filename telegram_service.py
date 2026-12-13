"""Shared Telegram operations for MCP and the future application backend.

Use from a single owner process/event loop; the lock serializes local calls only.
"""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from telegram_config import create_client, session_guard

lock = asyncio.Lock()


@asynccontextmanager
async def telegram():
    async with lock:
        with session_guard():
            client = create_client()

            try:
                await client.connect()
                if not await client.is_user_authorized():
                    raise RuntimeError("Run auth.py first")

                yield client
            finally:
                await client.disconnect()


async def get_chats(limit: int = 20) -> list[dict]:
    """Get Telegram chats and channels."""

    async with telegram() as client:
        dialogs = await client.get_dialogs(
            limit=max(1, min(limit, 100))
        )

        return [
            {
                "id": dialog.id,
                "name": dialog.name,
                "unread": dialog.unread_count
            }
            for dialog in dialogs
        ]


async def read_messages(
    chat_id: int,
    limit: int = 20
) -> list[dict]:
    """Read recent messages from a Telegram chat."""

    async with telegram() as client:
        messages = await client.get_messages(
            chat_id,
            limit=max(1, min(limit, 100))
        )

        return [
            {
                "id": msg.id,
                "sender_id": msg.sender_id,
                "text": msg.message,
                "date": msg.date.isoformat()
            }
            for msg in messages
        ]


async def search_messages(
    chat_id: int,
    query: str,
    limit: int = 20
) -> list[dict]:
    """Search messages in a Telegram chat."""

    async with telegram() as client:
        messages = await client.get_messages(
            chat_id,
            search=query,
            limit=max(1, min(limit, 100))
        )

        return [
            {
                "id": msg.id,
                "text": msg.message,
                "date": msg.date.isoformat()
            }
            for msg in messages
        ]


async def send_message(
    chat_id: int,
    text: str
) -> dict:
    """Send a message after explicit user approval."""

    async with telegram() as client:
        message = await client.send_message(
            chat_id,
            text
        )

        return {
            "success": True,
            "message_id": message.id
        }


def _parse_history_date(value: str, name: str) -> datetime:
    try:
        result = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValueError(f"{name} must be an ISO 8601 datetime with timezone") from None
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError(f"{name} must include a timezone")
    return result.astimezone(timezone.utc)


def normalize_history_filters(
    date_from: str, date_to: str, keywords: list[str] | None = None,
) -> tuple[datetime, datetime, list[str]]:
    """Validate and canonicalize immutable search parameters."""
    start = _parse_history_date(date_from, "date_from")
    end = _parse_history_date(date_to, "date_to")
    if start >= end:
        raise ValueError("date_from must be earlier than date_to")
    if keywords is not None and (
        not isinstance(keywords, list)
        or any(not isinstance(word, str) for word in keywords)
    ):
        raise ValueError("keywords must be a list of strings")
    terms = list(dict.fromkeys(
        word.strip().casefold() for word in (keywords or []) if word.strip()
    ))

    return start, end, terms


async def get_history_page(
    chat_id: int,
    date_from: str,
    date_to: str,
    keywords: list[str] | None = None,
    page_size: int = 100,
    offset_id: int = 0,
) -> dict:
    """Scan one history page, newest first, within [date_from, date_to).

    Dates must be ISO 8601 with timezone. Keywords use case-insensitive OR
    substring matching; empty keywords disable filtering. page_size bounds
    scanned messages, not matches. Continue with next_offset_id even when
    messages is empty. Keep chat, dates and keywords unchanged across pages.
    """
    start, end, terms = normalize_history_filters(date_from, date_to, keywords)
    if not 1 <= page_size <= 100:
        raise ValueError("page_size must be between 1 and 100")
    if offset_id < 0:
        raise ValueError("offset_id must be nonnegative")

    # Telegram dates have second precision. Round upward, then enforce the
    # exact exclusive upper bound locally, including on subsequent pages.
    upper = end.replace(microsecond=0)
    if end.microsecond:
        upper += timedelta(seconds=1)
    async with telegram() as client:
        batch = await client.get_messages(
            chat_id,
            limit=page_size + 1,
            offset_id=offset_id,
            offset_date=upper if offset_id == 0 else None,
        )

    matches = []
    scanned = 0
    last_id = None
    reached_start = False
    for msg in batch[:page_size]:
        scanned += 1
        last_id = msg.id
        date = msg.date.astimezone(timezone.utc)
        if date < start:
            reached_start = True
            break
        if date >= end:
            continue
        text = msg.message or ""
        folded = text.casefold()
        matched = [term for term in terms if term in folded]
        if terms and not matched:
            continue
        matches.append({
            "chat_id": chat_id,
            "id": msg.id,
            "sender_id": msg.sender_id,
            "text": text,
            "date": date.isoformat(),
            "matched_keywords": matched,
        })

    # The extra message is only a lookahead; it is processed on the next page.
    has_more = (
        not reached_start and len(batch) > page_size
        and batch[page_size].date.astimezone(timezone.utc) >= start
    )
    return {
        "messages": matches,
        "scanned_count": scanned,
        "has_more": has_more,
        "next_offset_id": last_id if has_more else None,
    }


async def get_folders():
    from telethon.tl.functions.messages import GetDialogFiltersRequest
    async with telegram() as client:
        result = await client(GetDialogFiltersRequest())
        return [{'id': f.id, 'name': getattr(getattr(f, 'title', None), 'text', getattr(f, 'title', 'Все чаты'))}
                for f in result.filters if getattr(f, 'id', 0) != 0]


async def get_folder_chats(folder_id: int):
    from telethon.tl.functions.messages import GetDialogFiltersRequest
    from telethon.utils import get_peer_id
    from datetime import datetime, timezone
    async with telegram() as client:
        filters = (await client(GetDialogFiltersRequest())).filters
        folder = next((f for f in filters if getattr(f, 'id', None) == folder_id), None)
        if folder is None:
            raise ValueError('Unknown Telegram folder')
        if not hasattr(folder, 'include_peers'):
            raise ValueError('Unsupported Telegram folder type')
        included = {get_peer_id(p) for p in folder.include_peers + folder.pinned_peers}
        excluded = {get_peer_id(p) for p in folder.exclude_peers}
        dialogs = await client.get_dialogs(limit=None)
        matches = []
        for d in dialogs:
            if d.id in excluded:
                continue
            selected = d.id in included
            if not selected:
                e = d.entity
                bot = bool(getattr(e, 'bot', False))
                contact = bool(getattr(e, 'contact', False))
                selected = bool(
                    (d.is_user and bot and folder.bots)
                    or (d.is_user and not bot and contact and folder.contacts)
                    or (d.is_user and not bot and not contact and folder.non_contacts)
                    or (d.is_group and folder.groups)
                    or (d.is_channel and not d.is_group and folder.broadcasts))
                mute = getattr(d.dialog.notify_settings, 'mute_until', None)
                if folder.exclude_muted and mute and mute > datetime.now(timezone.utc):
                    selected = False
                if folder.exclude_read and not d.unread_count and not getattr(d.dialog, 'unread_mark', False):
                    selected = False
                if folder.exclude_archived and d.archived:
                    selected = False
            if selected:
                matches.append({'id': d.id, 'name': d.name, 'unread': d.unread_count})
        return matches
