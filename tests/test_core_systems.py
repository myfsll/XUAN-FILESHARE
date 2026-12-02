import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock, SimpleNamespace

import sin_fileshare_db as db
from force_subscribe import check_all_subscriptions


class PersistentLinkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "test.sqlite3")
        db.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    def test_same_link_is_reusable_and_survives_reopen(self):
        db.save_file("shared-code", "telegram-file-id", "document", "caption")
        first = db.get_file("shared-code")
        second = db.get_file("shared-code")
        self.assertEqual(first, second)
        self.assertEqual(first["file_id"], "telegram-file-id")
        self.assertIsNotNone(db.get_file("shared-code"))

    def test_concurrent_users_can_resolve_the_same_link(self):
        db.save_file("shared-concurrent", "stable-file-id", "video", "parallel")
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda _: db.get_file("shared-concurrent"), range(48)))
        self.assertEqual(len(results), 48)
        self.assertTrue(all(item["file_id"] == "stable-file-id" for item in results))

    def test_multiple_distinct_links_and_channel_config(self):
        db.save_file("code-a", "file-a", "document", None)
        db.save_file("code-b", "file-b", "video", "clip")
        self.assertEqual(db.get_file("code-a")["file_id"], "file-a")
        self.assertEqual(db.get_file("code-b")["file_id"], "file-b")
        db.add_required_channel("-1001", "Channel One", "https://t.me/channelone")
        db.add_required_channel("-1002", "Channel Two", "https://t.me/+invite")
        self.assertEqual(len(db.list_required_channels()), 2)
        self.assertTrue(db.remove_required_channel("-1001"))
        self.assertEqual(len(db.list_required_channels()), 1)


class ForceSubscribeTests(unittest.IsolatedAsyncioTestCase):
    async def test_member_and_non_member_statuses(self):
        bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=[
            SimpleNamespace(status="member"),
            SimpleNamespace(status="left"),
        ]))
        channels = [
            {"chat_id": "-1001", "title": "A", "join_url": "https://t.me/a"},
            {"chat_id": "-1002", "title": "B", "join_url": "https://t.me/b"},
        ]
        result = await check_all_subscriptions(bot, 42, channels)
        self.assertEqual([joined for _, joined in result], [True, False])

    async def test_membership_is_rechecked_on_each_access(self):
        bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=[
            SimpleNamespace(status="member"),
            SimpleNamespace(status="left"),
        ]))
        channel = {"chat_id": "-1001", "title": "A", "join_url": "https://t.me/a"}
        first = await check_all_subscriptions(bot, 42, [channel])
        second = await check_all_subscriptions(bot, 42, [channel])
        self.assertTrue(first[0][1])
        self.assertFalse(second[0][1])
        self.assertEqual(bot.get_chat_member.await_count, 2)

    async def test_restricted_user_only_passes_when_is_member_is_true(self):
        bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=[
            SimpleNamespace(status="restricted", is_member=True),
            SimpleNamespace(status="restricted", is_member=False),
        ]))
        channel = {"chat_id": "-1001", "title": "A", "join_url": "https://t.me/a"}
        first = await check_all_subscriptions(bot, 42, [channel])
        second = await check_all_subscriptions(bot, 42, [channel])
        self.assertTrue(first[0][1])
        self.assertFalse(second[0][1])

    async def test_api_error_is_not_treated_as_joined(self):
        from telegram.error import TimedOut
        bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=TimedOut("timeout")))
        channels = [{"chat_id": "-1001", "title": "A", "join_url": "https://t.me/a"}]
        with self.assertRaises(TimedOut):
            await check_all_subscriptions(bot, 42, channels)


if __name__ == "__main__":
    unittest.main()
