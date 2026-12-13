"""Offline message links for Telegram channels and supergroups."""


def message_url(chat_id: int, message_id: int) -> str | None:
    # Telethon's marked channel IDs contain the 10**12 channel offset.
    # Basic groups and private dialogs do not have these message permalinks.
    if chat_id >= -10**12 or message_id <= 0:
        return None
    return f'https://t.me/c/{-chat_id - 10**12}/{message_id}'
