"""Bounded multi-source collection, independent of MCP and UI."""

import asyncio

from history_store import HistoryStore
import telegram_service as telegram

# One owner process, as with the Telegram session. Database transactions never
# span network calls. This lock prevents overlapping collectors in that process.
collection_lock = asyncio.Lock()


def create_collection(chat_ids: list[int], date_from: str, date_to: str,
                      keywords: list[str] | None = None,
                      *, store: HistoryStore | None = None) -> dict:
    if (not isinstance(chat_ids, list) or not 1 <= len(chat_ids) <= 100
            or any(type(chat_id) is not int or chat_id == 0 for chat_id in chat_ids)):
        raise ValueError('chat_ids must contain 1..100 nonzero integer IDs')
    start, end, terms = telegram.normalize_history_filters(date_from, date_to, keywords)
    store = store if store is not None else HistoryStore()
    return store.create(list(dict.fromkeys(chat_ids)), start.isoformat(), end.isoformat(), terms)


async def collect_history(collection_id: str, pages_per_source: int = 1,
                          page_size: int = 100, *, store: HistoryStore | None = None) -> dict:
    if not 1 <= pages_per_source <= 10:
        raise ValueError('pages_per_source must be between 1 and 10')
    if not 1 <= page_size <= 100:
        raise ValueError('page_size must be between 1 and 100')
    store = store if store is not None else HistoryStore()
    async with collection_lock:
        collection = store.get(collection_id)
        # Each source gets a bounded budget; errors do not block other sources.
        for source in collection['sources']:
            if source['status'] == 'completed':
                continue
            cursor = source['offset_id']
            for _ in range(pages_per_source):
                try:
                    page = await telegram.get_history_page(
                        source['chat_id'], collection['date_from'], collection['date_to'],
                        collection['keywords'], page_size, cursor,
                    )
                except Exception as exc:
                    store.record_error(collection_id, source['chat_id'],
                                       f'{type(exc).__name__}: {exc}')
                    break
                store.save_page(collection_id, source['chat_id'], cursor, page)
                if not page['has_more']:
                    break
                cursor = page['next_offset_id']
        return store.get(collection_id)
