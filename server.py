"""MCP adapter. Telegram behavior lives in telegram_service."""

from fastmcp import FastMCP
import telegram_service as service
import history_collector as collector
from history_store import HistoryStore

mcp = FastMCP("Telegram MCP")


@mcp.tool()
async def get_chats(limit: int = 20) -> list[dict]:
    """Get Telegram chats and channels."""
    return await service.get_chats(limit)


@mcp.tool()
async def read_messages(chat_id: int, limit: int = 20) -> list[dict]:
    """Read recent messages from a Telegram chat."""
    return await service.read_messages(chat_id, limit)


@mcp.tool()
async def search_messages(chat_id: int, query: str, limit: int = 20) -> list[dict]:
    """Search messages in a Telegram chat."""
    return await service.search_messages(chat_id, query, limit)


@mcp.tool()
async def send_message(chat_id: int, text: str) -> dict:
    """Send a message after explicit user approval."""
    return await service.send_message(chat_id, text)


@mcp.tool()
async def get_history_page(
    chat_id: int,
    date_from: str,
    date_to: str,
    keywords: list[str] | None = None,
    page_size: int = 100,
    offset_id: int = 0,
) -> dict:
    """Scan history newest first in [date_from, date_to), ISO dates with timezone.

    Match ANY keyword or phrase, case-insensitive substring. Empty list matches
    all. page_size (1..100) limits scanned messages, not matches. While has_more,
    pass next_offset_id as offset_id with the same filters, even for empty pages.
    """
    return await service.get_history_page(
        chat_id, date_from, date_to, keywords, page_size, offset_id
    )


@mcp.tool()
async def create_collection(
    chat_ids: list[int], date_from: str, date_to: str,
    keywords: list[str] | None = None,
) -> dict:
    """Create a saved search across 1..100 Telegram sources. No network calls.

    Dates are ISO 8601 with timezone, [date_from, date_to). Keywords match ANY
    substring, case-insensitive. Save the returned id for subsequent calls.
    """
    return collector.create_collection(chat_ids, date_from, date_to, keywords)


@mcp.tool()
async def collect_history(
    collection_id: str, pages_per_source: int = 1, page_size: int = 100,
) -> dict:
    """Collect and persist up to 1..10 pages per source, resuming saved cursors.

    Repeated calls skip completed sources and retry failed sources. Individual
    source failures are returned in sources[].error; other sources continue.
    One process must own the Telegram session. Does not send any messages.
    """
    return await collector.collect_history(collection_id, pages_per_source, page_size)


@mcp.tool()
async def get_collection(collection_id: str) -> dict:
    """Get saved filters, source cursors, counts, completion status and errors."""
    return HistoryStore().get(collection_id)


@mcp.tool()
async def list_saved_messages(
    collection_id: str, limit: int = 50, offset: int = 0,
) -> dict:
    """Read saved matches newest first, without Telegram access.

    limit is 1..100. Use next_offset to continue. Offset pagination is stable
    after collection completes; while collection runs new rows may shift pages.
    """
    return HistoryStore().list_messages(collection_id, limit, offset)


if __name__ == "__main__":
    mcp.run()
