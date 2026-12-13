import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import telegram_service as service


class TelegramServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_after_failed_connection(self):
        client = SimpleNamespace(
            connect=AsyncMock(side_effect=OSError('offline')),
            disconnect=AsyncMock(),
        )
        with patch.object(service, 'create_client', return_value=client):
            with self.assertRaises(OSError):
                async with service.telegram():
                    self.fail('connection must fail')
        client.disconnect.assert_awaited_once()

    async def test_unauthorized_disconnects_and_releases_lock(self):
        client = SimpleNamespace(
            connect=AsyncMock(), disconnect=AsyncMock(),
            is_user_authorized=AsyncMock(return_value=False),
        )
        with patch.object(service, 'create_client', return_value=client):
            with self.assertRaisesRegex(RuntimeError, 'auth.py'):
                async with service.telegram():
                    self.fail('unauthorized')
        client.disconnect.assert_awaited_once()
        self.assertFalse(service.lock.locked())

    async def test_chat_serialization(self):
        telegram = SimpleNamespace(
            connect=AsyncMock(), disconnect=AsyncMock(),
            is_user_authorized=AsyncMock(return_value=True),
            get_dialogs=AsyncMock(return_value=[
                SimpleNamespace(id=42, name='Jobs', unread_count=3)
            ]),
        )
        with patch.object(service, 'create_client', return_value=telegram):
            result = await service.get_chats(500)
            self.assertEqual(result, [{'id':42,'name':'Jobs','unread':3}])
        telegram.get_dialogs.assert_awaited_once_with(limit=100)
        telegram.disconnect.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
