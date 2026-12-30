import asyncio
import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from telegram.error import BadRequest, Forbidden, TimedOut

import sin_fileshare_db as db
import sin_district
from payment import store as payment_store
from payment import testimonials
from payment import webhook


class TestimonialPublicationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "testimonial.sqlite3")
        db.init_db()
        payment_store.init_payment_db()
        sin_district.init_db()
        testimonials.init_db()
        self.user_id = 8480712672
        db.register_user(SimpleNamespace(
            id=self.user_id, username="konsuke2", first_name="Rama"
        ))
        self.product_a = sin_district.add_product(
            "VIP KOLPRI", "Produk A", 20000, "-100123456789", stock=10
        )
        self.product_b = sin_district.add_product(
            "VIP INDO", "Produk B", 40000, "-100123456788", stock=10
        )
        self.channel_id = "-100987654321"
        db.set_setting(testimonials.CHANNEL_SETTING, self.channel_id)

    def tearDown(self):
        self.tmp.cleanup()

    def _paid_order(self, cart=None, order_ref=None):
        order = sin_district.create_order(
            self.user_id,
            cart or {str(self.product_a): 1},
        )
        trx_id = "SBX-" + (order_ref or order["order_ref"])
        sin_district.attach_payment(order["order_ref"], {
            "trx_id": trx_id,
            "amount": order["total"],
            "status": "pending",
            "provider": "qris",
            "mode": "sandbox",
        })
        payment_store.update_payment_status(trx_id, {
            "status": "paid",
            "amount": order["total"],
            "provider": "qris",
        })
        sin_district.mark_paid(order["order_ref"])
        return sin_district.get_order(order["order_ref"])

    def _application(self, send_message=None):
        return SimpleNamespace(bot=SimpleNamespace(
            username="sin_district_bot",
            send_message=send_message or AsyncMock(return_value=SimpleNamespace(message_id=777, chat=SimpleNamespace(id=self.channel_id)))
        ))

    async def test_pending_payment_never_publishes(self):
        order = sin_district.create_order(self.user_id, {str(self.product_a): 1})
        trx_id = "SBX-PENDING-" + order["order_ref"]
        sin_district.attach_payment(order["order_ref"], {
            "trx_id": trx_id, "amount": order["total"], "status": "pending"
        })
        send = AsyncMock()
        self.assertFalse(await testimonials.publish_testimonial(
            self._application(send), order["order_ref"]
        ))
        send.assert_not_awaited()
        self.assertIsNone(testimonials.get_publication(order["order_ref"]))

    async def test_paid_order_publishes_with_verified_data_and_wib_time(self):
        order = self._paid_order()
        send = AsyncMock(return_value=SimpleNamespace(message_id=101, chat=SimpleNamespace(id=self.channel_id)))
        self.assertTrue(await testimonials.publish_testimonial(
            self._application(send), order["order_ref"]
        ))
        send.assert_awaited_once()
        text = send.await_args.kwargs["text"]
        self.assertIn("SIN DISTRICT", text)
        self.assertIn("VIP KOLPRI", text)
        self.assertIn("Rp20.000", text)
        self.assertIn("QRIS", text)
        self.assertIn(order["order_ref"], text)
        self.assertIn("🟩 <b>Pembayaran diterima</b>", text)
        self.assertIn("📝 <b>Detail Pembayaran</b>", text)
        self.assertIn("<pre>", text)
        self.assertIn("Pengen Order Cepat?", text)
        self.assertEqual(send.await_args.kwargs["parse_mode"], "HTML")
        publication = testimonials.get_publication(order["order_ref"])
        self.assertEqual(publication["status"], "PUBLISHED")
        self.assertEqual(publication["telegram_message_id"], 101)
        self.assertEqual(publication["channel_id"], self.channel_id)

    async def test_duplicate_webhook_attempt_does_not_duplicate_post(self):
        order = self._paid_order()
        send = AsyncMock(return_value=SimpleNamespace(message_id=102, chat=SimpleNamespace(id=self.channel_id)))
        app = self._application(send)
        self.assertTrue(await testimonials.publish_testimonial(app, order["order_ref"]))
        self.assertTrue(await testimonials.publish_testimonial(app, order["order_ref"]))
        send.assert_awaited_once()

    async def test_bulk_vip_is_one_post_with_distinct_product_count(self):
        order = self._paid_order({
            str(self.product_a): 1,
            str(self.product_b): 1,
        })
        send = AsyncMock(return_value=SimpleNamespace(message_id=103, chat=SimpleNamespace(id=self.channel_id)))
        self.assertTrue(await testimonials.publish_testimonial(
            self._application(send), order["order_ref"]
        ))
        send.assert_awaited_once()
        text = send.await_args.kwargs["text"]
        self.assertIn("VIP KOLPRI", text)
        self.assertIn("VIP INDO", text)
        self.assertIn("Jumlah Produk  : 2", text)
        self.assertIn("Rp60.000", text)

    async def test_failed_publication_can_be_retried_without_duplicate_after_success(self):
        order = self._paid_order()
        send = AsyncMock(side_effect=[
            RuntimeError("temporary Telegram failure"),
            SimpleNamespace(message_id=104, chat=SimpleNamespace(id=self.channel_id)),
        ])
        app = self._application(send)
        self.assertFalse(await testimonials.publish_testimonial(app, order["order_ref"]))
        self.assertEqual(testimonials.get_publication(order["order_ref"])["status"], "FAILED")
        self.assertTrue(await testimonials.publish_testimonial(app, order["order_ref"]))
        self.assertEqual(testimonials.get_publication(order["order_ref"])["status"], "PUBLISHED")
        self.assertEqual(send.await_count, 2)
        self.assertTrue(await testimonials.publish_testimonial(app, order["order_ref"]))
        self.assertEqual(send.await_count, 2)

    async def test_expired_failed_and_cancelled_payment_never_publish(self):
        for status in ("expired", "failed", "cancelled"):
            with self.subTest(status=status):
                order = sin_district.create_order(
                    self.user_id, {str(self.product_a): 1}
                )
                trx_id = "SBX-" + status.upper() + "-" + order["order_ref"]
                sin_district.attach_payment(order["order_ref"], {
                    "trx_id": trx_id,
                    "amount": order["total"],
                    "status": "pending",
                })
                with db.connection() as conn:
                    conn.execute(
                        "UPDATE payment_orders SET status=? WHERE trx_id=?",
                        (status, trx_id),
                    )
                send = AsyncMock()
                self.assertFalse(await testimonials.publish_testimonial(
                    self._application(send), order["order_ref"]
                ))
                send.assert_not_awaited()

    async def test_paid_order_waits_for_channel_then_auto_retry_can_publish(self):
        order = self._paid_order()
        db.set_setting(testimonials.CHANNEL_SETTING, "")
        send = AsyncMock(return_value=SimpleNamespace(message_id=105, chat=SimpleNamespace(id=self.channel_id)))
        app = self._application(send)
        self.assertFalse(await testimonials.publish_testimonial(app, order["order_ref"]))
        self.assertEqual(testimonials.get_publication(order["order_ref"])["status"], "PENDING")
        send.assert_not_awaited()
        db.set_setting(testimonials.CHANNEL_SETTING, self.channel_id)
        self.assertEqual(
            [row["order_ref"] for row in testimonials.list_retryable_publications()],
            [order["order_ref"]],
        )
        self.assertTrue(await testimonials.publish_testimonial(app, order["order_ref"]))
        send.assert_awaited_once()


    async def test_payment_refresh_path_also_publishes_testimonial(self):
        order = sin_district.create_order(self.user_id, {str(self.product_a): 1})
        trx_id = "SBX-REFRESH-" + order["order_ref"]
        sin_district.attach_payment(order["order_ref"], {
            "trx_id": trx_id,
            "amount": order["total"],
            "status": "pending",
            "provider": "qris",
        })
        gateway = SimpleNamespace(get_transaction=AsyncMock(return_value={
            "trx_id": trx_id,
            "amount": order["total"],
            "note": order["order_ref"],
            "status": "paid",
            "provider": "qris",
        }))
        send = AsyncMock(return_value=SimpleNamespace(message_id=801, chat=SimpleNamespace(id=self.channel_id)))
        app = self._application(send)
        with patch("sin_district.get_gateway", return_value=gateway), \
             patch("sin_district.deliver_paid_order", new=AsyncMock()):
            refreshed = await sin_district.refresh_order_payment(app, order["order_ref"])
        self.assertIn(refreshed["status"], {"preparing", "paid"})
        send.assert_awaited_once()
        self.assertEqual(
            testimonials.get_publication(order["order_ref"])["status"], "PUBLISHED"
        )

    async def test_ch_testimonial_environment_variable_is_used_as_fallback(self):
        order = self._paid_order()
        db.set_setting(testimonials.CHANNEL_SETTING, "")
        send = AsyncMock(return_value=SimpleNamespace(message_id=802, chat=SimpleNamespace(id=self.channel_id)))
        app = self._application(send)
        with patch.dict(os.environ, {"CH_TESTIMONIAL": self.channel_id}):
            self.assertTrue(await testimonials.publish_testimonial(app, order["order_ref"]))
        self.assertEqual(send.await_args.kwargs["chat_id"], self.channel_id)
        self.assertEqual(
            testimonials.get_publication(order["order_ref"])["channel_id"], self.channel_id
        )


    async def test_environment_channel_takes_precedence_and_retry_worker_sees_it(self):
        order = self._paid_order()
        db.set_setting(testimonials.CHANNEL_SETTING, "-1001111111111")
        send = AsyncMock(side_effect=[
            RuntimeError("temporary Telegram failure"),
            SimpleNamespace(message_id=803, chat=SimpleNamespace(id=self.channel_id)),
        ])
        app = self._application(send)
        with patch.dict(os.environ, {"CH_TESTIMONIAL": self.channel_id}):
            self.assertFalse(await testimonials.publish_testimonial(app, order["order_ref"]))
            with db.connection() as conn:
                conn.execute(
                    "UPDATE district_testimonial_publications SET updated_at=datetime('now','-2 minutes') WHERE order_ref=?",
                    (order["order_ref"],),
                )
            self.assertEqual(
                [row["order_ref"] for row in testimonials.list_retryable_publications()],
                [order["order_ref"]],
            )
            self.assertTrue(await testimonials.publish_testimonial(app, order["order_ref"]))
        self.assertEqual(send.await_args.kwargs["chat_id"], self.channel_id)


    async def test_missing_channel_post_permission_is_recorded_as_failed(self):
        order = self._paid_order()
        send = AsyncMock(side_effect=Forbidden("bot is not an administrator"))
        self.assertFalse(await testimonials.publish_testimonial(
            self._application(send), order["order_ref"]
        ))
        send.assert_awaited_once()
        publication = testimonials.get_publication(order["order_ref"])
        self.assertEqual(publication["status"], "FAILED")
        self.assertIn("not an administrator", publication["last_error"])

    async def test_invalid_channel_id_is_logged_and_not_sent(self):
        order = self._paid_order()
        db.set_setting(testimonials.CHANNEL_SETTING, "not-a-channel")
        send = AsyncMock()
        self.assertFalse(await testimonials.publish_testimonial(
            self._application(send), order["order_ref"]
        ))
        send.assert_not_awaited()
        publication = testimonials.get_publication(order["order_ref"])
        self.assertEqual(publication["status"], "FAILED")
        self.assertIn("numeric Telegram channel ID", publication["last_error"])


    async def test_verified_paid_webhook_publishes_to_configured_channel_once(self):
        order = sin_district.create_order(self.user_id, {str(self.product_a): 1})
        trx_id = "SBX-WEBHOOK-" + order["order_ref"]
        sin_district.attach_payment(order["order_ref"], {
            "trx_id": trx_id,
            "amount": order["total"],
            "status": "pending",
            "provider": "qris",
        })
        gateway = SimpleNamespace(get_transaction=AsyncMock(return_value={
            "trx_id": trx_id,
            "amount": order["total"],
            "note": order["order_ref"],
            "status": "paid",
            "provider": "qris",
        }))
        send = AsyncMock(return_value=SimpleNamespace(message_id=804, chat=SimpleNamespace(id=self.channel_id)))
        app = self._application(send)

        async def signed_request(delivery_id):
            payload = {
                "event": "transaction.paid",
                "transaction": {"trx_id": trx_id},
            }
            raw = json.dumps(payload, separators=(",", ":")).encode()
            timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            signed = timestamp.encode() + b"." + delivery_id.encode() + b"." + raw
            signature = hmac.new(b"test-secret", signed, hashlib.sha256).hexdigest()
            request = SimpleNamespace(
                content_type="application/json",
                headers={
                    "X-Webhook-Event": "transaction.paid",
                    "X-Webhook-Delivery": delivery_id,
                    "X-Webhook-Timestamp": timestamp,
                    "X-Webhook-Signature": "sha256=" + signature,
                },
                read=AsyncMock(return_value=raw),
            )
            return await webhook.webhook_handler(request)

        with patch.dict(os.environ, {"KIPAY_WEBHOOK_SECRET": "test-secret"}), \
             patch("payment.webhook._application", app), \
             patch("payment.webhook.get_gateway", return_value=gateway), \
             patch("sin_district.deliver_paid_order", new=AsyncMock()):
            first = await signed_request("delivery-paid-1")
            second = await signed_request("delivery-paid-2")

        self.assertEqual(first.status, 200)
        self.assertEqual(second.status, 200)
        self.assertEqual(payment_store.get_payment_by_ref(order["order_ref"])["status"], "paid")
        self.assertEqual(sin_district.get_order(order["order_ref"])["status"], "preparing")
        send.assert_awaited_once()
        self.assertEqual(send.await_args.kwargs["chat_id"], self.channel_id)
        publication = testimonials.get_publication(order["order_ref"])
        self.assertEqual(publication["status"], "PUBLISHED")
        self.assertEqual(publication["telegram_message_id"], 804)

    async def test_paid_webhook_with_gateway_still_pending_does_not_publish(self):
        order = sin_district.create_order(self.user_id, {str(self.product_a): 1})
        trx_id = "SBX-WEBHOOK-PENDING-" + order["order_ref"]
        sin_district.attach_payment(order["order_ref"], {
            "trx_id": trx_id, "amount": order["total"], "status": "pending"
        })
        gateway = SimpleNamespace(get_transaction=AsyncMock(return_value={
            "trx_id": trx_id,
            "amount": order["total"],
            "note": order["order_ref"],
            "status": "pending",
        }))
        send = AsyncMock()
        payload = {"event": "transaction.paid", "transaction": {"trx_id": trx_id}}
        raw = json.dumps(payload, separators=(",", ":")).encode()
        timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        delivery = "delivery-pending-1"
        signed = timestamp.encode() + b"." + delivery.encode() + b"." + raw
        signature = hmac.new(b"test-secret", signed, hashlib.sha256).hexdigest()
        request = SimpleNamespace(
            content_type="application/json",
            headers={
                "X-Webhook-Event": "transaction.paid",
                "X-Webhook-Delivery": delivery,
                "X-Webhook-Timestamp": timestamp,
                "X-Webhook-Signature": "sha256=" + signature,
            },
            read=AsyncMock(return_value=raw),
        )
        with patch.dict(os.environ, {"KIPAY_WEBHOOK_SECRET": "test-secret"}), \
             patch("payment.webhook.get_gateway", return_value=gateway), \
             patch("payment.webhook._application", self._application(send)):
            response = await webhook.webhook_handler(request)
        self.assertEqual(response.status, 200)
        self.assertEqual(payment_store.get_payment_by_ref(order["order_ref"])["status"], "pending")
        send.assert_not_awaited()
        self.assertIsNone(testimonials.get_publication(order["order_ref"]))

    async def test_callback_ignores_only_message_not_modified_bad_request(self):
        message = SimpleNamespace(
            text="same content",
            caption=None,
            photo=None,
            video=None,
            document=None,
            message_id=900,
            chat_id=901,
            edit_text=AsyncMock(side_effect=BadRequest("Message is not modified")),
        )
        query = SimpleNamespace(message=message, get_bot=AsyncMock())
        result = await sin_district._edit_message(query, "same content")
        self.assertIs(result, message)
        message.edit_text.assert_awaited_once()
        query.get_bot.assert_not_awaited()


    async def test_telegram_response_must_confirm_configured_channel(self):
        order = self._paid_order()
        send = AsyncMock(return_value=SimpleNamespace(
            message_id=899, chat=SimpleNamespace(id="-1000000000000")
        ))
        self.assertFalse(await testimonials.publish_testimonial(
            self._application(send), order["order_ref"]
        ))
        send.assert_awaited_once()
        publication = testimonials.get_publication(order["order_ref"])
        self.assertEqual(publication["status"], "FAILED")
        self.assertIsNone(publication["telegram_message_id"])
        self.assertIn("chat ID mismatch", publication["last_error"])

    async def test_ambiguous_telegram_timeout_is_not_retried_to_avoid_duplicate(self):
        order = self._paid_order()
        send = AsyncMock(side_effect=TimedOut("request timed out"))
        app = self._application(send)
        self.assertFalse(await testimonials.publish_testimonial(app, order["order_ref"]))
        self.assertEqual(testimonials.get_publication(order["order_ref"])["status"], "UNKNOWN")
        self.assertFalse(await testimonials.publish_testimonial(app, order["order_ref"]))
        send.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
