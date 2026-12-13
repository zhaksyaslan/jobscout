"""Shared client configuration; credentials are loaded only when needed."""

import os
from pathlib import Path
from contextlib import contextmanager
import fcntl

from dotenv import load_dotenv
from telethon import TelegramClient

BASE_DIR = Path(__file__).resolve().parent


def create_client() -> TelegramClient:
    load_dotenv(Path(os.environ.get('TELEGRAM_CREDENTIALS_FILE', BASE_DIR / '.env')))
    api_id = os.environ.get("TELEGRAM_API_ID")
    api_hash = os.environ.get("TELEGRAM_API_HASH")
    if not api_id or not api_hash:
        raise RuntimeError("Set TELEGRAM_API_ID and TELEGRAM_API_HASH in .env")
    try:
        numeric_api_id = int(api_id)
    except ValueError:
        raise RuntimeError("TELEGRAM_API_ID must be a positive integer") from None
    if numeric_api_id <= 0:
        raise RuntimeError("TELEGRAM_API_ID must be a positive integer")
    state_dir = telegram_state_dir()
    return TelegramClient(str(state_dir / 'telegram'), numeric_api_id, api_hash)


def telegram_state_dir():
    path = Path(os.environ.get('TELEGRAM_STATE_DIR', BASE_DIR))
    path.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def session_guard():
    """Prevent backend, MCP and auth processes from using the session together."""
    with (telegram_state_dir() / '.telegram.lock').open('a') as guard:
        try:
            fcntl.flock(guard.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Telegram session is busy in another process; retry later') from None
        try:
            yield
        finally:
            fcntl.flock(guard.fileno(), fcntl.LOCK_UN)
