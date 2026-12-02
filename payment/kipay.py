"""KiPay QRIS API adapter.

The API key is sent only from the server. Never log request URLs because the
current KiPay API contract places the key in the URL path.
"""
import asyncio
import os
from urllib.parse import quote

import aiohttp


class KipayError(RuntimeError):
    """Raised when KiPay rejects a request or returns an invalid response."""


class KipayClient:
    def __init__(self, api_key=None, base_url=None, timeout=20):
        self.api_key = (api_key or os.getenv("KIPAY_API_KEY", "")).strip()
        self.base_url = (base_url or os.getenv(
            "KIPAY_BASE_URL", "https://api.kipay.biz.id"
        )).rstrip("/")
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        if not self.api_key:
            raise KipayError("KIPAY_API_KEY belum dikonfigurasi.")

    def _url(self, suffix):
        key = quote(self.api_key, safe="")
        return f"{self.base_url}/api/pay/{key}/transactions{suffix}"

    async def _request_json(self, method, suffix, payload=None):
        url = self._url(suffix)
        try:
            async with aiohttp.ClientSession(timeout=self.timeout) as session:
                async with session.request(
                    method,
                    url,
                    json=payload,
                    headers={"Accept": "application/json"},
                ) as response:
                    try:
                        body = await response.json(content_type=None)
                    except (ValueError, aiohttp.ContentTypeError):
                        body = {"message": (await response.text())[:500]}
                    if response.status < 200 or response.status >= 300:
                        message = body.get("message") or body.get("error") or f"HTTP {response.status}"
                        raise KipayError(f"KiPay API menolak request: {message}")
                    if not isinstance(body, dict):
                        raise KipayError("Respons KiPay bukan objek JSON.")
                    return body
        except asyncio.TimeoutError as exc:
            raise KipayError("Request ke KiPay timeout. Periksa status transaksi sebelum mengulang.") from exc
        except aiohttp.ClientError as exc:
            raise KipayError("Tidak dapat terhubung ke KiPay.") from exc

    async def create_transaction(self, amount, note):
        amount = int(amount)
        if amount < 1:
            raise ValueError("Nominal transaksi minimal Rp1.")
        result = await self._request_json(
            "POST", "", {"amount": amount, "note": str(note)[:100]}
        )
        required = ("trx_id", "amount", "status")
        if any(not result.get(key) for key in required):
            raise KipayError("Respons create transaction KiPay tidak lengkap.")
        return result

    async def get_transaction(self, trx_id):
        if not trx_id or "/" in str(trx_id):
            raise ValueError("trx_id tidak valid.")
        return await self._request_json("GET", f"/{quote(str(trx_id), safe='')}")

    async def get_qr_png(self, trx_id):
        if not trx_id or "/" in str(trx_id):
            raise ValueError("trx_id tidak valid.")
        url = self._url(f"/{quote(str(trx_id), safe='')}/qr.png")
        try:
            async with aiohttp.ClientSession(timeout=self.timeout) as session:
                async with session.get(url, headers={"Accept": "image/png"}) as response:
                    if response.status != 200:
                        raise KipayError(f"KiPay gagal mengambil QRIS (HTTP {response.status}).")
                    content_type = response.headers.get("Content-Type", "").split(";")[0].lower()
                    if content_type != "image/png":
                        raise KipayError("Endpoint QRIS tidak mengembalikan image/png.")
                    data = await response.read()
                    if not data:
                        raise KipayError("Gambar QRIS kosong.")
                    return data
        except asyncio.TimeoutError as exc:
            raise KipayError("Request gambar QRIS timeout.") from exc
        except aiohttp.ClientError as exc:
            raise KipayError("Tidak dapat mengambil gambar QRIS dari KiPay.") from exc

    async def simulate_transaction(self, trx_id, provider="gopay"):
        if not str(trx_id).startswith("SBX-"):
            raise KipayError("Simulasi hanya boleh dilakukan untuk transaksi sandbox (SBX-).")
        return await self._request_json(
            "POST", f"/{quote(str(trx_id), safe='')}/simulate", {"provider": provider}
        )
