import asyncio
import json
import os
import unittest
from unittest.mock import patch

from payment.kipay import KipayClient, KipayError, DEFAULT_BASE_URL


class FakeResponse:
    def __init__(self, status=201, content_type="application/json", body=None):
        self.status = status
        self.headers = {"Content-Type": content_type}
        self.body = body if body is not None else json.dumps({
            "trx_id": "SBX-TEST-001",
            "mode": "sandbox",
            "requested_amount": 10000,
            "amount": 10123,
            "status": "pending",
            "note": "ORDER-001",
            "qr_payload": "000201",
        })

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def text(self):
        return self.body


class FakeSession:
    response = None
    last_request = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def request(self, method, url, **kwargs):
        type(self).last_request = (method, url, kwargs)
        return type(self).response


class KipayEndpointContractTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FakeSession.last_request = None
        FakeSession.response = FakeResponse()

    def test_empty_environment_base_url_uses_official_default(self):
        with patch.dict(os.environ, {"KIPAY_BASE_URL": ""}, clear=False):
            client = KipayClient(api_key="sandbox-key")
        self.assertEqual(client.base_url, DEFAULT_BASE_URL)
        self.assertEqual(
            client._url(""),
            "https://api.kipay.biz.id/api/pay/sandbox-key/transactions",
        )

    def test_official_create_endpoint_and_api_key_path_auth(self):
        client = KipayClient(api_key="sandbox-key")
        self.assertEqual(
            client._url(""),
            "https://api.kipay.biz.id/api/pay/sandbox-key/transactions",
        )

    def test_invalid_base_url_is_rejected(self):
        with self.assertRaises(KipayError):
            KipayClient(api_key="sandbox-key", base_url="")
        with self.assertRaises(KipayError):
            KipayClient(api_key="sandbox-key", base_url="https://host.invalid/wrong/path")

    async def test_create_transaction_uses_post_json_contract(self):
        client = KipayClient(api_key="sandbox-key")
        with patch("payment.kipay.aiohttp.ClientSession", FakeSession):
            result = await client.create_transaction(10000, "ORDER-001")
        method, url, kwargs = FakeSession.last_request
        self.assertEqual(method, "POST")
        self.assertEqual(url, "https://api.kipay.biz.id/api/pay/sandbox-key/transactions")
        self.assertEqual(kwargs["json"], {"amount": 10000, "note": "ORDER-001"})
        self.assertEqual(kwargs["headers"]["Accept"], "application/json")
        self.assertEqual(kwargs["headers"]["Content-Type"], "application/json")
        self.assertEqual(result["status"], "pending")

    async def test_html_hosting_page_is_rejected_as_non_json(self):
        FakeSession.response = FakeResponse(
            status=404, content_type="text/html", body="<html>Nothing here yet</html>"
        )
        client = KipayClient(api_key="sandbox-key")
        with patch("payment.kipay.aiohttp.ClientSession", FakeSession):
            with self.assertRaisesRegex(KipayError, "Content-Type text/html"):
                await client.create_transaction(10000, "ORDER-001")

    async def test_non_pending_create_response_is_rejected(self):
        FakeSession.response = FakeResponse(body=json.dumps({
            "trx_id": "SBX-TEST-001", "amount": 10123, "status": "paid"
        }))
        client = KipayClient(api_key="sandbox-key")
        with patch("payment.kipay.aiohttp.ClientSession", FakeSession):
            with self.assertRaisesRegex(KipayError, "pending"):
                await client.create_transaction(10000, "ORDER-001")

    async def test_wrong_order_note_is_rejected(self):
        FakeSession.response = FakeResponse(body=json.dumps({
            "trx_id": "SBX-TEST-001", "amount": 10123,
            "status": "pending", "note": "OTHER-ORDER"
        }))
        client = KipayClient(api_key="sandbox-key")
        with patch("payment.kipay.aiohttp.ClientSession", FakeSession):
            with self.assertRaisesRegex(KipayError, "Referensi order"):
                await client.create_transaction(10000, "ORDER-001")


if __name__ == "__main__":
    unittest.main()
