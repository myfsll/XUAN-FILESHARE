"""KiPay QRIS API adapter based on the published KiPay REST contract.

The API key is carried in the URL path by KiPay. Requests must remain
server-to-server; never log complete request URLs or expose them to clients.
"""
import asyncio
import json
import os
from urllib.parse import quote, urlsplit

import aiohttp


DEFAULT_BASE_URL = "https://api.kipay.biz.id"
TRANSACTIONS_PATH = "/api/pay/{api_key}/transactions"


class KipayError(RuntimeError):
    """Raised when KiPay rejects a request or returns an invalid response."""


class KipayClient:
    def __init__(self, api_key=None, base_url=None, timeout=20):
        self.api_key = (api_key if api_key is not None else os.getenv("KIPAY_API_KEY", "")).strip()
        configured_base = base_url if base_url is not None else os.getenv("KIPAY_BASE_URL", "")
        # An explicitly present but empty hosting ENV must not turn the API URL
        # into a relative path (which was routed to the hosting control panel).
        self.base_url = (str(configured_base).strip() or DEFAULT_BASE_URL).rstrip("/")
        parsed = urlsplit(self.base_url)
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.query
            or parsed.fragment
            or parsed.path not in ("", "/")
        ):
            raise KipayError(
                "KIPAY_BASE_URL tidak valid. Gunakan base URL HTTPS KiPay, "
                "misalnya https://api.kipay.biz.id (tanpa path endpoint)."
            )
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        if not self.api_key:
            raise KipayError("KIPAY_API_KEY belum dikonfigurasi.")

    def _url(self, suffix=""):
        suffix = str(suffix or "")
        if suffix and not suffix.startswith("/"):
            raise ValueError("Path endpoint KiPay harus diawali '/'.")
        key = quote(self.api_key, safe="")
        return f"{self.base_url}{TRANSACTIONS_PATH.format(api_key=key)}{suffix}"

    @staticmethod
    def _is_json_content_type(content_type):
        media_type = (content_type or "").split(";", 1)[0].strip().lower()
        return media_type == "application/json" or (
            media_type.startswith("application/") and media_type.endswith("+json")
        )

    async def _request_json(self, method, suffix="", payload=None):
        url = self._url(suffix)
        headers = {"Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        try:
            async with aiohttp.ClientSession(timeout=self.timeout) as session:
                async with session.request(
                    method, url, json=payload, headers=headers, allow_redirects=False
                ) as response:
                    content_type = response.headers.get("Content-Type", "")
                    raw = await response.text()
                    if not self._is_json_content_type(content_type):
                        media_type = content_type.split(";", 1)[0].strip() or "tidak diketahui"
                        if response.status < 200 or response.status >= 300:
                            raise KipayError(
                                f"KiPay mengembalikan HTTP {response.status} dengan "
                                f"Content-Type {media_type}, bukan JSON. Periksa "
                                "KIPAY_BASE_URL dan endpoint API."
                            )
                        raise KipayError(
                            f"Respons KiPay bukan JSON (Content-Type: {media_type}). "
                            "Periksa KIPAY_BASE_URL; halaman HTML hosting bukan respons pembayaran."
                        )
                    try:
                        body = json.loads(raw)
                    except (TypeError, ValueError) as exc:
                        raise KipayError("KiPay mengembalikan JSON yang tidak valid.") from exc
                    if not isinstance(body, dict):
                        raise KipayError("Respons KiPay bukan objek JSON.")
                    if response.status < 200 or response.status >= 300:
                        raise KipayError(f"KiPay API menolak request (HTTP {response.status}).")
                    return body
        except asyncio.TimeoutError as exc:
            raise KipayError(
                "Request ke KiPay timeout. Periksa status transaksi sebelum mengulang checkout."
            ) from exc
        except aiohttp.ClientError as exc:
            raise KipayError("Tidak dapat terhubung ke KiPay. Periksa koneksi server.") from exc

    async def create_transaction(self, amount, note):
        try:
            amount = int(amount)
        except (TypeError, ValueError) as exc:
            raise ValueError("Nominal transaksi harus berupa angka bulat.") from exc
        if amount < 1:
            raise ValueError("Nominal transaksi minimal Rp1.")
        order_note = str(note or "").strip()
        if not order_note:
            raise ValueError("Referensi order KiPay wajib diisi.")
        result = await self._request_json(
            "POST", "", {"amount": amount, "note": order_note[:100]}
        )
        trx_id = result.get("trx_id")
        final_amount = result.get("amount")
        status = str(result.get("status") or "").lower()
        if not trx_id or type(final_amount) is not int or final_amount < amount:
            raise KipayError("Respons create transaction KiPay tidak lengkap atau nominal tidak valid.")
        if status != "pending":
            raise KipayError(
                f"Invoice baru KiPay seharusnya berstatus pending, tetapi menerima '{status or 'kosong'}'."
            )
        if result.get("note") not in (None, order_note[:100]):
            raise KipayError("Referensi order pada respons KiPay tidak cocok.")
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
                async with session.get(url, headers={"Accept": "image/png"}, allow_redirects=False) as response:
                    if response.status != 200:
                        raise KipayError(f"KiPay gagal mengambil QRIS (HTTP {response.status}).")
                    content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                    if content_type != "image/png":
                        raise KipayError("Endpoint QRIS tidak mengembalikan image/png.")
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        if len(data) + len(chunk) > 2 * 1024 * 1024:
                            raise KipayError("Gambar QRIS terlalu besar.")
                        data.extend(chunk)
                    if not data:
                        raise KipayError("Gambar QRIS kosong.")
                    return bytes(data)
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
