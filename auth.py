"""Interactive account authorization. Run separately from the web application."""

import asyncio
from telegram_config import create_client, session_guard


async def main():
    with session_guard():
        client = create_client()
        try:
            await client.start()
            print("Telegram authorization complete.")
        finally:
            await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
