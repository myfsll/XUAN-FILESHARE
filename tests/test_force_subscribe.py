import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from telegram.error import BadRequest, TimedOut

from force_subscribe import check_all_subscriptions, subscription_keyboard


def channel(index):
    return {
        "chat_id": f"-100{index}",
        "title": f"CHANNEL {index}",
        "join_url": f"https://t.me/channel{index}",
    }


class ForceSubscribeDynamicKeyboardTests(unittest.IsolatedAsyncioTestCase):
    async def test_membership_statuses_are_checked_individually(self):
        statuses = [
            "member", "administrator", "creator", "left", "kicked", "restricted",
        ]
        bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=[
            SimpleNamespace(status=status, is_member=(status == "restricted"))
            for status in statuses
        ]))
        results = await check_all_subscriptions(bot, 101, [channel(i) for i in range(6)])
        self.assertEqual([joined for _, joined in results],
                         [True, True, True, False, False, True])

    async def test_api_error_for_one_channel_does_not_hide_other_results(self):
        bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=[
            SimpleNamespace(status="member"),
            TimedOut("temporary"),
            SimpleNamespace(status="left"),
        ]))
        results = await check_all_subscriptions(bot, 101, [channel(i) for i in range(3)])
        self.assertEqual([joined for _, joined in results], [True, False, False])
        self.assertEqual([item[0].get("_check_error", False) for item in results],
                         [False, True, False])

    async def test_results_are_scoped_to_each_user(self):
        async def membership(chat_id, user_id):
            if user_id == 1:
                return SimpleNamespace(status="member" if chat_id == "-1001" else "left")
            return SimpleNamespace(status="left" if chat_id == "-1001" else "member")
        bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=membership))
        channels = [channel(1), channel(2)]
        a = await check_all_subscriptions(bot, 1, channels)
        b = await check_all_subscriptions(bot, 2, channels)
        self.assertEqual([joined for _, joined in a], [True, False])
        self.assertEqual([joined for _, joined in b], [False, True])

    def test_check_button_is_always_green_and_channels_are_dynamic(self):
        results = [(channel(1), False), (channel(2), True), (channel(3), False)]
        keyboard = subscription_keyboard(results)
        rows = keyboard.inline_keyboard
        self.assertEqual([len(row) for row in rows], [2, 1, 1])
        self.assertEqual([button.style for button in rows[0]], ["primary", "success"])
        self.assertEqual(rows[-1][0].text, "CHECK SUBSCRIPTION")
        self.assertEqual(rows[-1][0].style, "success")
        self.assertEqual(rows[-1][0].callback_data, "sin_check_subscription")

    def test_two_column_layout_for_one_to_six_channels(self):
        for count in range(1, 7):
            with self.subTest(count=count):
                results = [(channel(i), False) for i in range(count)]
                rows = subscription_keyboard(results).inline_keyboard
                channel_rows = rows[:-1]
                self.assertTrue(all(1 <= len(row) <= 2 for row in channel_rows))
                self.assertEqual(sum(map(len, channel_rows)), count)
                self.assertEqual(len(rows[-1]), 1)
                self.assertEqual(rows[-1][0].text, "CHECK SUBSCRIPTION")
                self.assertEqual([len(row) for row in channel_rows],
                                 [2] * (count // 2) + ([1] if count % 2 else []))

    def test_long_channel_titles_are_truncated_for_compact_buttons(self):
        long_channel = {
            "chat_id": "-100999", "title": "A VERY LONG CHANNEL NAME THAT WOULD STRETCH THE KEYBOARD",
            "join_url": "https://t.me/longchannel",
        }
        rows = subscription_keyboard([(long_channel, False), (long_channel, True)]).inline_keyboard
        self.assertEqual([len(row) for row in rows], [2, 1])
        self.assertTrue(all(len(button.text) <= 20 for button in rows[0]))

    def test_all_joined_channels_are_green(self):
        results = [(channel(i), True) for i in range(1, 5)]
        rows = subscription_keyboard(results).inline_keyboard
        self.assertEqual([button.style for row in rows[:-1] for button in row],
                         ["success"] * 4)
        self.assertEqual(rows[-1][0].style, "success")


if __name__ == "__main__":
    unittest.main()
