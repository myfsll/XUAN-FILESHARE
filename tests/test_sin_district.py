import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import sin_fileshare_db as db
import sin_district
from payment import store as payment_store


class DistrictStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "district.sqlite3")
        db.init_db()
        sin_district.init_db()
        payment_store.init_payment_db()
        self.product_id = sin_district.add_product(
            "VIP INDO", "Konten komunitas digital", 50000, "-100123456789", stock=5
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_main_menu_message_ids_are_persisted_per_user_and_chat(self):
        sin_district.save_menu_message(1001, 1001, 501, False)
        sin_district.save_menu_message(1002, 1002, 601, True)
        sin_district.save_menu_message(1001, -10055, 701, False)
        self.assertEqual(sin_district.get_menu_message(1001, 1001), {
            "message_id": 501, "is_photo": 0,
        })
        self.assertEqual(sin_district.get_menu_message(1002, 1002), {
            "message_id": 601, "is_photo": 1,
        })
        self.assertEqual(sin_district.get_menu_message(1001, -10055), {
            "message_id": 701, "is_photo": 0,
        })
        self.assertIsNone(sin_district.get_menu_message(1002, 1001))

    def test_order_qr_message_ids_are_persisted(self):
        order = sin_district.create_order(12345, {str(self.product_id): 1})
        sin_district.set_order_messages(order["order_ref"], 12345, 456, 789)
        record = sin_district.get_order(order["order_ref"], 12345)
        self.assertEqual(record["qris_chat_id"], 12345)
        self.assertEqual(record["qris_message_id"], 456)
        self.assertEqual(record["payment_message_id"], 789)

    def test_qris_message_lookup_is_scoped_to_owner_and_chat_message(self):
        order = sin_district.create_order(12345, {str(self.product_id): 1})
        sin_district.set_order_messages(order["order_ref"], 12345, 456, 789)
        found = sin_district.get_order_by_qris_message(12345, 12345, 456)
        self.assertEqual(found["order_ref"], order["order_ref"])
        self.assertIsNone(sin_district.get_order_by_qris_message(99999, 12345, 456))
        self.assertIsNone(sin_district.get_order_by_qris_message(12345, 12345, 457))

    def test_main_shop_menu_uses_required_button_styles(self):
        rows = sin_district._main_keyboard().inline_keyboard
        # The long HELP / CUSTOMER SERVICE label is isolated to keep the
        # inline keyboard visually compact on narrow Telegram clients.
        self.assertEqual([len(row) for row in rows], [2, 1, 1])
        buttons = [button for row in rows for button in row]
        self.assertEqual([button.style for button in buttons], [
            "success", "success", "success", "success"
        ])
        self.assertEqual([button.callback_data for button in buttons], [
            "district:listvip", "district:bulk_vip", "district:history",
            "district:help"
        ])
        self.assertEqual(rows[1][0].text, "RIWAYAT ORDER")
        self.assertEqual(rows[2][0].text, "HELP / CUSTOMER SERVICE")

    def test_bulk_vip_keyboard_is_single_column_and_preserves_multiselect_actions(self):
        products = [
            {"product_id": 1, "name": "VIP A", "price": 10000},
            {"product_id": 2, "name": "VIP B", "price": 20000},
            {"product_id": 3, "name": "VIP C", "price": 30000},
        ]
        rows = sin_district._bulk_keyboard(products, {"2"}).inline_keyboard
        self.assertEqual([len(row) for row in rows], [1, 1, 1, 1, 1, 1])
        self.assertEqual([row[0].callback_data for row in rows], [
            "bulk:toggle:1", "bulk:toggle:2", "bulk:toggle:3",
            "bulk:clear", "bulk:checkout", "bulk:back",
        ])
        self.assertEqual([row[0].style for row in rows[:3]], [
            "primary", "success", "primary"
        ])

    def test_product_catalogue_and_stock(self):
        product = sin_district.get_product(self.product_id)
        self.assertEqual(product["name"], "VIP INDO")
        self.assertEqual(product["stock"], 5)
        self.assertTrue(sin_district.set_stock(self.product_id, 8))
        self.assertEqual(sin_district.get_product(self.product_id)["stock"], 8)

    def test_single_and_multi_product_order_tracker(self):
        second = sin_district.add_product("GUDANG VIP", "Produk populer", 10000, "-100123456788")
        order = sin_district.create_order(12345, {str(self.product_id): 1, str(second): 2})
        record = sin_district.get_order(order["order_ref"], 12345)
        self.assertEqual(record["subtotal"], 70000)
        self.assertEqual(len(record["items"]), 2)
        self.assertEqual(record["status"], "creating_payment")
        self.assertIn("PROGRES", sin_district.format_order(record))

    def test_stock_is_released_only_after_gateway_confirms_expiry(self):
        order = sin_district.create_order(12345, {str(self.product_id): 2})
        self.assertEqual(sin_district.get_product(self.product_id)["stock"], 3)
        self.assertTrue(sin_district.cancel_order(order["order_ref"], 12345))
        self.assertEqual(sin_district.get_product(self.product_id)["stock"], 3)
        self.assertTrue(sin_district.mark_expired(order["order_ref"]))
        self.assertEqual(sin_district.get_product(self.product_id)["stock"], 5)

    def test_payment_failed_tracker_and_stock_release(self):
        order = sin_district.create_order(12345, {str(self.product_id): 1})
        self.assertEqual(sin_district.get_product(self.product_id)["stock"], 4)
        self.assertTrue(sin_district.mark_payment_failed(order["order_ref"], "KiPay unavailable"))
        self.assertEqual(sin_district.get_product(self.product_id)["stock"], 5)
        record = sin_district.get_order(order["order_ref"], 12345)
        rendered = sin_district.format_order(record)
        self.assertIn("INVOICE GAGAL DIBUAT", rendered)
        self.assertIn("❌ Membuat invoice", rendered)
        self.assertEqual(record["status"], "payment_failed")
        self.assertFalse(sin_district.mark_payment_failed(order["order_ref"], "duplicate"))

    def test_expired_order_has_terminal_progress(self):
        order = sin_district.create_order(12345, {str(self.product_id): 1})
        with db.connection() as conn:
            conn.execute(
                "UPDATE district_orders SET status='awaiting_payment' WHERE order_ref=?",
                (order["order_ref"],),
            )
        self.assertTrue(sin_district.mark_expired(order["order_ref"]))
        record = sin_district.get_order(order["order_ref"], 12345)
        rendered = sin_district.format_order(record)
        self.assertIn("INVOICE KEDALUWARSA", rendered)
        self.assertIn("⌛ Menunggu pembayaran", rendered)
        self.assertEqual(sin_district.get_product(self.product_id)["stock"], 5)

    def test_cancellation_requested_order_is_visible_in_tracker(self):
        order = sin_district.create_order(12345, {str(self.product_id): 1})
        self.assertTrue(sin_district.cancel_order(order["order_ref"], 12345))
        rendered = sin_district.format_order(sin_district.get_order(order["order_ref"], 12345))
        self.assertIn("PEMBATALAN DIMINTA", rendered)
        self.assertIn("⚠️ Menunggu pembayaran", rendered)

    def test_tracker_refreshes_gateway_and_starts_paid_fulfillment(self):
        order = sin_district.create_order(12345, {str(self.product_id): 1})
        sin_district.attach_payment(order["order_ref"], {
            "trx_id": "SBX-DISTRICT-001",
            "amount": 50000,
            "status": "pending",
            "mode": "sandbox",
        })
        gateway = SimpleNamespace(get_transaction=AsyncMock(return_value={
            "trx_id": "SBX-DISTRICT-001",
            "amount": 50000,
            "note": order["order_ref"],
            "status": "paid",
        }))
        application = SimpleNamespace(bot=SimpleNamespace())
        with patch.object(sin_district, "get_gateway", return_value=gateway), \
             patch.object(sin_district, "deliver_paid_order", new=AsyncMock()) as deliver:
            refreshed = asyncio.run(
                sin_district.refresh_order_payment(application, order["order_ref"])
            )
        self.assertEqual(refreshed["status"], "preparing")
        self.assertEqual(payment_store.get_payment_by_trx("SBX-DISTRICT-001")["status"], "paid")
        deliver.assert_awaited_once_with(application, order["order_ref"])

    def test_product_confirmation_is_persisted_scoped_and_expires(self):
        token = sin_district.create_product_confirmation(12345, self.product_id, 50000)
        session = sin_district.get_product_confirmation(token, 12345)
        self.assertEqual(session["product_id"], self.product_id)
        self.assertEqual(session["quoted_price"], 50000)
        self.assertEqual(session["status"], "pending")
        self.assertIsNone(sin_district.get_product_confirmation(token, 99999))
        self.assertTrue(sin_district.confirm_product_session(token, 12345))
        self.assertEqual(sin_district.get_product_confirmation(token, 12345)["status"], "confirmed")
        self.assertFalse(sin_district.cancel_product_session(token, 12345))
        cancelled = sin_district.create_product_confirmation(12345, self.product_id, 50000)
        self.assertTrue(sin_district.cancel_product_session(cancelled, 12345))
        self.assertFalse(sin_district.confirm_product_session(cancelled, 12345))

    def test_product_confirmation_rechecks_price_against_catalog(self):
        token = sin_district.create_product_confirmation(12345, self.product_id, 50000)
        with db.connection() as conn:
            conn.execute("UPDATE district_products SET price=60000 WHERE product_id=?", (self.product_id,))
        session = sin_district.get_product_confirmation(token, 12345)
        product = sin_district.get_product(self.product_id)
        self.assertNotEqual(session["quoted_price"], product["price"])
        self.assertFalse(sin_district.confirm_product_session("invalid-token", 12345))

    def test_create_order_rejects_price_change_inside_database_transaction(self):
        token = sin_district.create_product_confirmation(12345, self.product_id, 50000)
        with db.connection() as conn:
            conn.execute("UPDATE district_products SET price=60000 WHERE product_id=?", (self.product_id,))
        with self.assertRaisesRegex(ValueError, "Harga produk"):
            sin_district.create_order(
                12345, {str(self.product_id): 1},
                idempotency_key=f"listvip:12345:{token}",
                expected_prices={str(self.product_id): 50000},
            )
        self.assertEqual(sin_district.get_product(self.product_id)["stock"], 5)

    def test_voucher_fixed_discount(self):
        sin_district.create_voucher("HEMAT5", "fixed", 5000, min_total=30000)
        order = sin_district.create_order(12345, {str(self.product_id): 1}, "HEMAT5")
        self.assertEqual(order["discount"], 5000)
        self.assertEqual(order["total"], 45000)

    def test_invalid_voucher_is_rejected(self):
        with self.assertRaises(ValueError):
            sin_district.create_order(12345, {str(self.product_id): 1}, "NOTFOUND")

    def test_cancel_order_waits_for_gateway_expiry(self):
        order = sin_district.create_order(12345, {str(self.product_id): 1})
        self.assertTrue(sin_district.cancel_order(order["order_ref"], 12345))
        record = sin_district.get_order(order["order_ref"], 12345)
        self.assertEqual(record["status"], "cancellation_requested")
        self.assertFalse(sin_district.cancel_order(order["order_ref"], 12345))
        self.assertTrue(sin_district.mark_expired(order["order_ref"]))
        self.assertEqual(sin_district.get_order(order["order_ref"], 12345)["status"], "expired")

    def test_order_idempotency_prevents_duplicate_callback_orders(self):
        key = f"listvip:12345:888:{self.product_id}"
        first = sin_district.create_order(12345, {str(self.product_id): 1}, idempotency_key=key)
        second = sin_district.create_order(12345, {str(self.product_id): 1}, idempotency_key=key)
        self.assertFalse(first["reused"])
        self.assertTrue(second["reused"])
        self.assertEqual(first["order_ref"], second["order_ref"])
        self.assertEqual(sin_district.get_product(self.product_id)["stock"], 4)

    def test_paid_payment_wins_after_cancel_request(self):
        order = sin_district.create_order(12345, {str(self.product_id): 1})
        sin_district.attach_payment(order["order_ref"], {
            "trx_id": "SBX-CANCEL-RACE-001", "amount": 50000,
            "status": "pending", "mode": "sandbox",
        })
        self.assertTrue(sin_district.cancel_order(order["order_ref"], 12345))
        self.assertTrue(sin_district.mark_paid(order["order_ref"]))
        self.assertEqual(sin_district.get_order(order["order_ref"], 12345)["status"], "preparing")



    def test_listvip_selection_is_unique_and_user_isolated(self):
        added, message = sin_district.toggle_cart_item(1001, "listvip", self.product_id)
        self.assertTrue(added)
        self.assertEqual(sin_district.get_cart_items(1001, "listvip"), {str(self.product_id): 1})
        # A repeated tap cannot add a duplicate product.
        added_again, duplicate_message = sin_district.toggle_cart_item(1001, "listvip", self.product_id)
        self.assertTrue(added_again)
        self.assertIn("sudah ada", duplicate_message.lower())
        self.assertEqual(len(sin_district.get_cart_items(1001, "listvip")), 1)
        # A different user and the BORONG cart remain isolated.
        self.assertEqual(sin_district.get_cart_items(1002, "listvip"), {})
        self.assertEqual(sin_district.get_cart_items(1001, "bulk"), {})

    def test_persistent_cart_requires_explicit_removal_after_seven_days(self):
        sin_district.toggle_cart_item(3001, "bulk", self.product_id)
        with db.connection() as conn:
            conn.execute(
                """UPDATE district_cart_items
                   SET updated_at=datetime('now','-8 days')
                   WHERE user_id=? AND mode='bulk'""",
                (3001,),
            )
        sin_district.init_db()
        self.assertEqual(sin_district.get_cart_items(3001,"bulk"),{str(self.product_id):1})
        self.assertFalse(sin_district.toggle_cart_item(3001,"bulk",self.product_id)[0])
        self.assertEqual(sin_district.get_cart_items(3001,"bulk"),{})
        # Only an explicit removal starts a fresh cart session.
        added, _ = sin_district.toggle_cart_item(3001, "bulk", self.product_id)
        self.assertTrue(added)
        self.assertEqual(
            sin_district.get_cart_items(3001, "bulk"),
            {str(self.product_id): 1},
        )

    def test_listvip_catalog_has_no_inline_product_listing(self):
        product = sin_district.get_product(self.product_id)
        rendered = sin_district._listvip_text([product])
        self.assertIn("foto sampel dan konfirmasi", rendered)
        self.assertNotIn("KERANJANG LIST VIP", rendered)
        self.assertNotIn("LANJUT CHECKOUT", rendered)
        self.assertNotIn(product["name"], rendered)
        self.assertNotIn(product["description"], rendered)
        self.assertNotIn(f"Rp{product['price']:,}", rendered)

    def test_listvip_and_bulk_keyboard_styles_and_actions(self):
        product = sin_district.get_product(self.product_id)
        list_rows = sin_district._listvip_keyboard([product], {})
        list_callbacks = [
            button.callback_data
            for row in list_rows.inline_keyboard
            for button in row
        ]
        self.assertEqual(list_rows.inline_keyboard[0][0].style, "success")
        self.assertEqual(list_rows.inline_keyboard[-1][0].style, "danger")
        self.assertNotIn("listvip:checkout", list_callbacks)
        self.assertNotIn("bulk:clear", list_callbacks)
        self.assertNotIn("district:clear", list_callbacks)
        bulk_rows = sin_district._bulk_keyboard([product], {str(self.product_id): 1})
        bulk_callbacks = [
            button.callback_data
            for row in bulk_rows.inline_keyboard
            for button in row
        ]
        self.assertEqual(bulk_rows.inline_keyboard[0][0].style, "success")
        self.assertEqual(bulk_rows.inline_keyboard[-1][0].style, "danger")
        self.assertEqual(bulk_rows.inline_keyboard[-2][0].style, "success")
        clear_button = next(
            button for row in bulk_rows.inline_keyboard for button in row
            if button.callback_data == "bulk:clear"
        )
        self.assertEqual(clear_button.style, "danger")
        self.assertIn("bulk:checkout", bulk_callbacks)

    def test_bulk_vip_toggle_and_clear_are_separate_from_listvip(self):
        second = sin_district.add_product("VIP KEDUA", "Produk kedua", 25000, "-100123456788")
        sin_district.toggle_cart_item(2001, "listvip", self.product_id)
        sin_district.toggle_cart_item(2001, "bulk", self.product_id)
        sin_district.toggle_cart_item(2001, "bulk", second)
        self.assertEqual(
            sin_district.get_cart_items(2001, "bulk"),
            {str(self.product_id): 1, str(second): 1},
        )
        # Pressing a selected BORONG product again removes it.
        sin_district.toggle_cart_item(2001, "bulk", second)
        self.assertEqual(sin_district.get_cart_items(2001, "bulk"), {str(self.product_id): 1})
        sin_district.clear_cart(2001, "bulk")
        self.assertEqual(sin_district.get_cart_items(2001, "bulk"), {})
        # Clearing BORONG must not clear LIST VIP.
        self.assertEqual(sin_district.get_cart_items(2001, "listvip"), {str(self.product_id): 1})


class DistrictStartupMenuTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_start_sends_existing_district_menu(self):
        user_data = {}
        rendered = SimpleNamespace(message_id=321, photo=None)
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=12345),
            effective_user=SimpleNamespace(id=12345),
        )
        bot = SimpleNamespace(send_message=AsyncMock(return_value=rendered))
        context = SimpleNamespace(user_data=user_data, bot=bot)
        import sin_banners
        with patch.object(sin_banners, "send_page", new=AsyncMock(return_value=rendered)) as send:
            result = await sin_district.show_shop_menu(update, context)
        send.assert_awaited_once()
        self.assertEqual(result.message_id, 321)
        self.assertEqual(user_data["sin_district_menu"]["message_id"], 321)

    async def test_repeated_start_reuses_existing_menu_message(self):
        sin_district.save_menu_message(12345, 12345, 654, False)
        user_data = {}
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=12345),
            effective_user=SimpleNamespace(id=12345),
        )
        bot = SimpleNamespace(
            edit_message_text=AsyncMock(return_value=SimpleNamespace(message_id=654, photo=None)),
            send_message=AsyncMock(),
        )
        context = SimpleNamespace(user_data=user_data, bot=bot)
        import sin_banners
        with patch.object(sin_banners, "send_page", new=AsyncMock()) as send:
            await sin_district.show_shop_menu(update, context)
        bot.edit_message_text.assert_awaited_once()
        send.assert_not_awaited()

    async def test_repeated_start_after_edit_400_sends_fresh_menu(self):
        from telegram.error import BadRequest
        sin_district.save_menu_message(12345, 12345, 654, False)
        user_data = {}
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=12345),
            effective_user=SimpleNamespace(id=12345),
        )
        rendered = SimpleNamespace(message_id=777, photo=None)
        bot = SimpleNamespace(
            edit_message_text=AsyncMock(side_effect=BadRequest("Message to edit not found")),
            send_message=AsyncMock(),
        )
        context = SimpleNamespace(user_data=user_data, bot=bot)
        import sin_banners
        with patch.object(sin_banners, "send_page", new=AsyncMock(return_value=rendered)) as send:
            result = await sin_district.show_shop_menu(update, context)
        send.assert_awaited_once()
        self.assertEqual(result.message_id, 777)
        self.assertEqual(user_data["sin_district_menu"]["message_id"], 777)

    async def test_unchanged_menu_is_not_treated_as_fatal(self):
        from telegram.error import BadRequest
        sin_district.save_menu_message(12345, 12345, 654, False)
        user_data = {}
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=12345),
            effective_user=SimpleNamespace(id=12345),
        )
        bot = SimpleNamespace(
            edit_message_text=AsyncMock(side_effect=BadRequest("Message is not modified")),
            send_message=AsyncMock(),
        )
        context = SimpleNamespace(user_data=user_data, bot=bot)
        import sin_banners
        with patch.object(sin_banners, "send_page", new=AsyncMock()) as send:
            result = await sin_district.show_shop_menu(update, context)
        self.assertEqual(result.message_id, 654)
        send.assert_not_awaited()

    async def test_welcome_text_uses_real_newlines_and_telegram_first_name(self):
        user_data = {}
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=12345),
            effective_user=SimpleNamespace(id=12345, first_name="Ayu"),
        )
        rendered = SimpleNamespace(message_id=901, photo=None)
        context = SimpleNamespace(
            user_data=user_data,
            bot=SimpleNamespace(send_message=AsyncMock(return_value=rendered)),
        )
        import sin_banners
        with patch.object(sin_district, "get_menu_message", return_value=None), \
             patch.object(sin_banners, "send_page", new=AsyncMock(return_value=rendered)) as send:
            await sin_district.show_shop_menu(update, context)
        message_text = send.await_args.args[3]
        self.assertIn("Halo, Ayu! ✨", message_text)
        self.assertIn("USER ID", message_text)
        self.assertIn("12345", message_text)
        self.assertIn("STATUS", message_text)
        self.assertIn("SALDO", message_text)
        self.assertIn("┌", message_text)
        self.assertIn("│", message_text)
        self.assertIn("0 VIP", message_text)
        self.assertIn("Rp0", message_text)
        self.assertNotIn("/n", message_text)
        self.assertNotIn("\\n", message_text)
        self.assertNotIn("{NAME}", message_text)

    async def test_menu_message_is_protected_from_auto_delete_lookup(self):
        sin_district.save_menu_message(12345, 12345, 990, False)
        self.assertTrue(sin_district.is_menu_message(12345, 990))
        self.assertFalse(sin_district.is_menu_message(12345, 991))
        self.assertFalse(sin_district.is_menu_message(54321, 990))

    async def test_submenu_edit_error_sends_replacement_message(self):
        from telegram.error import BadRequest
        message = SimpleNamespace(
            text="SUBMENU", caption=None, photo=None, video=None, document=None,
            chat_id=12345, message_id=654,
            edit_text=AsyncMock(side_effect=BadRequest("Message can't be edited")),
        )
        replacement = SimpleNamespace(message_id=777)
        bot = SimpleNamespace(send_message=AsyncMock(return_value=replacement))
        query = SimpleNamespace(message=message, get_bot=lambda: bot)
        result = await sin_district._edit_message(
            query, "<b>SIN DISTRICT</b>", reply_markup=sin_district._main_keyboard()
        )
        self.assertEqual(result.message_id, 777)
        bot.send_message.assert_awaited_once()

class DistrictCancellationCallbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "cancel.sqlite3")
        db.init_db()
        sin_district.init_db()
        payment_store.init_payment_db()
        self.product_id = sin_district.add_product(
            "VIP CANCEL", "Cancellation test", 50000, "-100123456789", stock=3
        )

    def tearDown(self):
        self.tmp.cleanup()

    async def _invoke_cancel(self, race_paid=False):
        order = sin_district.create_order(12345, {str(self.product_id): 1})
        order_ref = order["order_ref"]
        sin_district.attach_payment(order_ref, {
            "trx_id": "SBX-CANCEL-" + order_ref,
            "amount": 50000, "status": "pending", "mode": "sandbox",
        })
        sin_district.set_order_messages(order_ref, 12345, 456, 789)

        response = {
            "trx_id": "SBX-CANCEL-" + order_ref,
            "amount": 50000, "status": "pending",
        }

        async def gateway_status(*args, **kwargs):
            if race_paid:
                # Simulate a verified webhook winning while the cancellation
                # callback is waiting for the gateway response.
                sin_district.mark_paid(order_ref)
            return response

        gateway = SimpleNamespace(get_transaction=AsyncMock(side_effect=gateway_status))
        bot = SimpleNamespace(delete_message=AsyncMock(), send_message=AsyncMock())
        query = SimpleNamespace(
            data=f"district:cancel:{order_ref}",
            from_user=SimpleNamespace(id=12345),
            message=SimpleNamespace(
                chat_id=12345, message_id=456, photo=[object()],
            ),
            answer=AsyncMock(),
        )
        update = SimpleNamespace(callback_query=query, effective_user=query.from_user)
        context = SimpleNamespace(
            bot=bot, application=SimpleNamespace(bot=bot), user_data={},
        )
        import sin_banners
        with (
            patch.object(sin_district, "get_gateway", return_value=gateway),
            patch.object(sin_banners, "send_page", new=AsyncMock()) as send_page,
            patch.object(sin_district, "deliver_paid_order", new=AsyncMock()) as deliver,
        ):
            await sin_district.callback(update, context)

        query.answer.assert_awaited_once()
        bot.delete_message.assert_any_await(chat_id=12345, message_id=456)
        bot.delete_message.assert_any_await(chat_id=12345, message_id=789)
        send_page.assert_awaited_once()
        self.assertEqual(send_page.await_args.args[2], "district")
        return sin_district.get_order(order_ref, 12345), deliver

    async def test_cancel_removes_qris_and_returns_to_district_menu(self):
        order, deliver = await self._invoke_cancel(race_paid=False)
        self.assertEqual(order["status"], "cancellation_requested")
        deliver.assert_not_awaited()

    async def test_verified_payment_wins_during_cancel_callback_race(self):
        order, deliver = await self._invoke_cancel(race_paid=True)
        self.assertEqual(order["status"], "preparing")
        deliver.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
