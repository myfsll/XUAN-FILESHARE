import hashlib
import hmac
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import sin_fileshare_db as db
from payment import store
from payment.kipay import KipayClient, KipayError
from payment.webhook import verify_signature


class KipaySignatureTests(unittest.TestCase):
    def _headers(self, raw, timestamp=None, delivery="delivery-001", secret="test-secret"):
        timestamp = timestamp or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        signed = timestamp.encode() + b"." + delivery.encode() + b"." + raw
        signature = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
        return {
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Delivery": delivery,
            "X-Webhook-Signature": "sha256=" + signature,
        }

    def test_valid_signature_is_accepted(self):
        raw = b'{"event":"transaction.paid"}'
        headers = self._headers(raw)
        self.assertTrue(verify_signature(raw, headers, "test-secret"))

    def test_tampered_body_is_rejected(self):
        raw = b'{"event":"transaction.paid"}'
        headers = self._headers(raw)
        self.assertFalse(verify_signature(raw + b" ", headers, "test-secret"))

    def test_stale_timestamp_is_rejected(self):
        raw = b'{"event":"transaction.paid"}'
        old = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        headers = self._headers(raw, timestamp=old)
        self.assertFalse(verify_signature(raw, headers, "test-secret"))

    def test_missing_secret_or_headers_is_rejected(self):
        self.assertFalse(verify_signature(b"{}", {}, ""))
        self.assertFalse(verify_signature(b"{}", {}, "test-secret"))


class KipayClientSafetyTests(unittest.TestCase):
    def test_api_key_is_required(self):
        with self.assertRaises(KipayError):
            KipayClient(api_key="")

    def test_api_key_is_only_used_in_server_api_url(self):
        client = KipayClient(api_key="sandbox-key")
        self.assertEqual(
            client._url(""),
            "https://api.kipay.biz.id/api/pay/sandbox-key/transactions",
        )

    def test_simulation_rejects_non_sandbox_transaction(self):
        client = KipayClient(api_key="sandbox-key")
        with self.assertRaises(KipayError):
            import asyncio
            asyncio.run(client.simulate_transaction("QRIS-LIVE-001"))


class KipayPaymentStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "kipay-test.sqlite3")
        db.init_db()
        store.init_payment_db()

    def tearDown(self):
        self.tmp.cleanup()

    def _gateway_response(self):
        return {
            "trx_id": "SBX-TEST-001",
            "mode": "sandbox",
            "requested_amount": 10000,
            "unique_code": 123,
            "amount": 10123,
            "fee_amount": 321,
            "fee_bearer": "merchant",
            "status": "pending",
            "expires_at": "2026-12-02 12:00:00",
            "qr_payload": "000201",
        }

    def test_payment_is_persisted_and_retrievable(self):
        store.create_payment_order("SINTEST-001", 42, 10000, self._gateway_response())
        row = store.get_payment_by_trx("SBX-TEST-001")
        self.assertEqual(row["order_ref"], "SINTEST-001")
        self.assertEqual(row["amount"], 10123)
        self.assertEqual(row["status"], "pending")

    def test_paid_status_is_idempotent_and_cannot_be_downgraded(self):
        store.create_payment_order("SINTEST-002", 42, 10000, self._gateway_response())
        paid = {"status": "paid", "amount": 10123, "provider": "gopay"}
        self.assertTrue(store.update_payment_status("SBX-TEST-001", paid, "delivery-1"))
        self.assertFalse(store.update_payment_status("SBX-TEST-001", paid, "delivery-1"))
        self.assertFalse(store.update_payment_status(
            "SBX-TEST-001", {"status": "pending", "amount": 10123}
        ))
        self.assertEqual(store.get_payment_by_trx("SBX-TEST-001")["status"], "paid")

    def test_verified_failure_statuses_are_persisted(self):
        store.create_payment_order("SINTEST-FAIL", 42, 10000, self._gateway_response())
        self.assertTrue(store.update_payment_status(
            "SBX-TEST-001", {"status": "failed", "amount": 10123}
        ))
        self.assertEqual(store.get_payment_by_trx("SBX-TEST-001")["status"], "failed")

    def test_unknown_transaction_is_not_updated(self):
        self.assertFalse(store.update_payment_status(
            "SBX-UNKNOWN", {"status": "paid", "amount": 100}
        ))


if __name__ == "__main__":
    unittest.main()
