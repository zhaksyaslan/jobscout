from contextlib import asynccontextmanager
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, patch
import unittest
from telethon.tl.types import InputPeerUser
import telegram_service as service


class FolderTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_members_and_exclusions(self):
        folder=N(id=2,include_peers=[InputPeerUser(10,1)],pinned_peers=[],exclude_peers=[InputPeerUser(20,1)],bots=False,contacts=False,non_contacts=True,groups=False,broadcasts=False,exclude_muted=False,exclude_read=False,exclude_archived=True)
        def dialog(mid, archived=False):
            return N(id=mid,name=str(mid),unread_count=0,is_user=True,is_group=False,is_channel=False,entity=N(bot=False,contact=False),archived=archived,dialog=N(notify_settings=N(mute_until=None)))
        client=N(get_dialogs=AsyncMock(return_value=[dialog(10,True),dialog(20),dialog(30),dialog(40,True)]))
        async def request(_): return N(filters=[folder])
        class Fake:
            get_dialogs=client.get_dialogs
            __call__=lambda self,req:request(req)
        @asynccontextmanager
        async def connection(): yield Fake()
        with patch.object(service,'telegram',connection):
            result=await service.get_folder_chats(2)
            self.assertEqual([r['id'] for r in result],[10,30])
            with self.assertRaises(ValueError): await service.get_folder_chats(99)
