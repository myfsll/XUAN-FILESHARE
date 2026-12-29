import hashlib
import hmac
import json
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from aiohttp import web

from payment.webhook import webhook_handler


class FakeWebhookRequest:
    content_type = "application/json"

    def __init__(self, payload, event="transaction.paid", delivery="delivery-test"):
        self.raw = json.dumps(payload, separators=(",", ":")).encode()
        timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        self.headers = {
            "X-Webhook-Event": event,
            "X-Webhook-Delivery": delivery,
            "X-Webhook-Timestamp": timestamp,
        }
        signed = timestamp.encode() + b"." + delivery.encode() + b"." + self.raw
        digest = hmac.new(b"test-secret", signed, hashlib.sha256).hexdigest()
        self.headers["X-Webhook-Signature"] = "sha256=" + digest

    async def read(self):
        return self.raw


class KipayWebhookValidationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.payload = {
            "event": "transaction.paid",
            "transaction": {"trx_id": "SBX-TEST-001", "status": "paid"},
        }
        self.local = {
            "trx_id": "SBX-TEST-001",
            "order_ref": "ORDER-001",
            "amount": 10123,
        }

    async def test_webhook_requires_gateway_order_reference_match(self):
        request = FakeWebhookRequest(self.payload)
        gateway = type("Gateway", (), {
            "get_transaction": AsyncMock(return_value={
                "trx_id": "SBX-TEST-001",
                "amount": 10123,
                "note": "OTHER-ORDER",
                "status": "paid",
            })
        })()
        with patch.dict(os.environ, {"KIPAY_WEBHOOK_SECRET": "test-secret"}), \
             patch("payment.webhook.store.get_payment_by_trx", return_value=self.local), \
             patch("payment.webhook.get_gateway", return_value=gateway), \
             patch("payment.webhook.store.update_payment_status") as apply_status:
            with self.assertRaises(web.HTTPConflict):
                await webhook_handler(request)
        apply_status.assert_not_called()

    async def test_webhook_updates_only_matching_verified_paid_transaction(self):
        request = FakeWebhookRequest(self.payload)
        gateway = type("Gateway", (), {
            "get_transaction": AsyncMock(return_value={
                "trx_id": "SBX-TEST-001",
                "amount": 10123,
                "note": "ORDER-001",
                "status": "paid",
            })
        })()
        with patch.dict(os.environ, {"KIPAY_WEBHOOK_SECRET": "test-secret"}), \
             patch("payment.webhook.store.get_payment_by_trx", return_value=self.local), \
             patch("payment.webhook.get_gateway", return_value=gateway), \
             patch("payment.webhook.store.update_payment_status", return_value=True) as apply_status, \
             patch("sin_district.get_order", return_value=None):
            response = await webhook_handler(request)
        self.assertEqual(response.status, 200)
        apply_status.assert_called_once()
        self.assertEqual(apply_status.call_args.args[0], "SBX-TEST-001")


if __name__ == "__main__":
    unittest.main()
