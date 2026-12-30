"""KiPay webhook receiver with signature, replay, and server-side status checks."""
import asyncio
import hashlib
import hmac
import json
import logging
import os
from datetime import datetime, timezone

from aiohttp import web

from payment.kipay import KipayError
from payment.factory import get_gateway
from payment import store

logger = logging.getLogger("sin-kipay-webhook")
_runner = None
_application = None
_testimonial_retry_task = None


async def _testimonial_retry_loop(application):
    """Retry durable FAILED publications after restart, with bounded attempts."""
    while True:
        try:
            from payment import testimonials
            for item in testimonials.list_retryable_publications():
                try:
                    await testimonials.publish_testimonial(application, item["order_ref"])
                except Exception:
                    logger.exception("Automatic testimonial retry failed for %s", item["order_ref"])
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Testimonial retry worker failed")
        await asyncio.sleep(60)


def verify_signature(raw_body, headers, secret, now=None, tolerance_seconds=300):
    if not secret:
        return False
    timestamp = headers.get("X-Webhook-Timestamp", "")
    delivery_id = headers.get("X-Webhook-Delivery", "")
    signature = headers.get("X-Webhook-Signature", "")
    if not timestamp or not delivery_id or not signature:
        return False
    try:
        sent_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if sent_at.tzinfo is None:
            sent_at = sent_at.replace(tzinfo=timezone.utc)
        current = now or datetime.now(timezone.utc)
        if abs((current - sent_at).total_seconds()) > tolerance_seconds:
            return False
    except (TypeError, ValueError):
        return False
    message = timestamp.encode() + b"." + delivery_id.encode() + b"." + raw_body
    digest = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    expected = "sha256=" + digest
    return hmac.compare_digest(expected, signature)


def _status_payload(response):
    if isinstance(response, dict) and isinstance(response.get("transaction"), dict):
        return response["transaction"]
    return response


async def webhook_handler(request):
    method = getattr(request, "method", "POST")
    path = getattr(request, "path", "/kipay/webhook")
    logger.info("[KIPAY] WEBHOOK_RECEIVED method=%s path=%s", method, path)
    if method != "POST":
        raise web.HTTPMethodNotAllowed(method, ["POST"])
    if request.content_type.lower() != "application/json":
        raise web.HTTPUnsupportedMediaType(text="webhook must use application/json")
    secret = os.getenv("KIPAY_WEBHOOK_SECRET", "").strip()
    raw_body = await request.read()
    if len(raw_body) > 65536:
        raise web.HTTPRequestEntityTooLarge(max_size=65536, actual_size=len(raw_body))
    if not verify_signature(raw_body, request.headers, secret):
        raise web.HTTPUnauthorized(text="invalid webhook signature")
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise web.HTTPBadRequest(text="invalid JSON")
    if not isinstance(payload, dict):
        raise web.HTTPBadRequest(text="invalid webhook payload")
    logger.info("[KIPAY] PAYLOAD_PARSED")
    event = payload.get("event")
    if request.headers.get("X-Webhook-Event") != event:
        raise web.HTTPBadRequest(text="event header mismatch")
    if event == "webhook.test":
        return web.json_response({"ok": True, "event": event})
    if event not in {"transaction.paid", "transaction.expired"}:
        return web.json_response({"ok": True, "ignored": True})
    transaction = payload.get("transaction")
    if not isinstance(transaction, dict):
        raise web.HTTPBadRequest(text="missing transaction payload")
    trx_id = transaction.get("trx_id")
    delivery_id = request.headers.get("X-Webhook-Delivery")
    if not trx_id or not delivery_id:
        raise web.HTTPBadRequest(text="missing transaction or delivery id")
    local_order = store.get_payment_by_trx(trx_id)
    if not local_order:
        logger.warning("KiPay webhook references unknown transaction %s", trx_id)
        return web.json_response({"ok": True, "ignored": True})

    logger.info("[KIPAY] ORDER_ID_MATCHED order_id=%s", local_order["order_ref"])
    logger.info("[PAYMENT] Payment verification started trx_id=%s order_ref=%s", trx_id, local_order["order_ref"])
    try:
        latest = _status_payload(await get_gateway().get_transaction(trx_id))
    except KipayError:
        logger.exception("Could not verify KiPay transaction %s", trx_id)
        raise web.HTTPServiceUnavailable(text="gateway status verification failed")
    if not isinstance(latest, dict) or str(latest.get("trx_id") or "") != str(trx_id):
        raise web.HTTPConflict(text="gateway transaction reference mismatch")
    if int(latest.get("amount") or 0) != int(local_order["amount"]):
        logger.error("Amount mismatch for KiPay transaction %s", trx_id)
        raise web.HTTPConflict(text="transaction amount mismatch")
    expected_note = str(local_order["order_ref"])
    if str(latest.get("note") or "") != expected_note:
        logger.error("Order reference mismatch for KiPay transaction %s", trx_id)
        raise web.HTTPConflict(text="transaction order reference mismatch")

    verified_status = str(latest.get("status") or "").lower()
    logger.info("[KIPAY] PAYMENT_VERIFIED order_id=%s status=%s", local_order["order_ref"], verified_status)
    if event == "transaction.paid" and verified_status != "paid":
        return web.json_response({"ok": True, "pending_verification": True})
    if event == "transaction.expired" and verified_status not in {"expired", "paid"}:
        return web.json_response({"ok": True, "pending_verification": True})

    latest["event"] = event
    changed = store.update_payment_status(trx_id, latest, delivery_id=delivery_id)
    if verified_status == "paid":
        logger.info("[KIPAY] PAYMENT_STATUS_SAVED=PAID order_id=%s", local_order["order_ref"])
        logger.info("[PAYMENT] Payment successfully confirmed trx_id=%s order_ref=%s changed=%s",
                    trx_id, local_order["order_ref"], changed)
    if verified_status in {"paid", "expired"}:
        try:
            import sin_district
            district_order = sin_district.get_order(local_order["order_ref"])
            if district_order and verified_status == "paid":
                if district_order["status"] in {"cancelled", "expired"}:
                    if changed:
                        await sin_district._notify_admins(
                            _application,
                            f"⚠️ Pembayaran masuk setelah order {local_order['order_ref']} berstatus {district_order['status']}. Perlu pemeriksaan manual."
                        )
                else:
                    # Payment is gateway-verified, with matching trx_id, amount and
                    # order note, before local PAID transition or product fulfilment.
                    sin_district.mark_paid(local_order["order_ref"])
                    try:
                        import cashback
                        await cashback.notify_order(_application, local_order["order_ref"])
                    except Exception:
                        logger.exception("Cashback notification failed for %s", local_order["order_ref"])
                    logger.info("[KIPAY] TESTIMONIAL_TRIGGER_REQUESTED order_id=%s", local_order["order_ref"])
                    try:
                        from payment.testimonials import publish_testimonial
                        await publish_testimonial(_application, local_order["order_ref"])
                    except Exception:
                        logger.exception(
                            "SIN DISTRICT testimonial publication failed for %s",
                            local_order["order_ref"],
                        )
                    if district_order["status"] != "completed":
                        await sin_district.deliver_paid_order(_application, local_order["order_ref"])
            elif district_order and verified_status == "expired" and changed:
                sin_district.mark_expired(local_order["order_ref"])
        except Exception:
            logger.exception("SIN DISTRICT payment status handling failed for %s", local_order["order_ref"])
    return web.json_response({"ok": True, "updated": bool(changed)})


async def start_webhook_server(application):
    global _runner, _application, _testimonial_retry_task
    _application = application
    # Retry durable testimonial failures even when the optional HTTP webhook
    # listener is disabled; payment refresh/callback paths can still confirm PAID.
    if _testimonial_retry_task is None or _testimonial_retry_task.done():
        _testimonial_retry_task = asyncio.create_task(
            _testimonial_retry_loop(application),
            name="sin-district-testimonial-retry",
        )
        logger.info("[TESTIMONIAL] Automatic retry worker started")
    api_key = os.getenv("KIPAY_API_KEY", "").strip()
    secret = os.getenv("KIPAY_WEBHOOK_SECRET", "").strip()
    if not api_key or not secret:
        logger.info("KiPay webhook server disabled: API key or webhook secret missing.")
        return
    app = web.Application(client_max_size=65536)
    app.router.add_post("/kipay/webhook", webhook_handler)
    _runner = web.AppRunner(app, access_log=None)
    await _runner.setup()
    host = os.getenv("KIPAY_WEBHOOK_HOST", "0.0.0.0")
    port = int(os.getenv("KIPAY_WEBHOOK_PORT", "8080"))
    site = web.TCPSite(_runner, host, port)
    await site.start()
    logger.info("KiPay webhook listening on %s:%s/kipay/webhook", host, port)


async def stop_webhook_server(application):
    global _runner, _application, _testimonial_retry_task
    if _testimonial_retry_task is not None:
        _testimonial_retry_task.cancel()
        try:
            await _testimonial_retry_task
        except asyncio.CancelledError:
            pass
        _testimonial_retry_task = None
    if _runner is not None:
        await _runner.cleanup()
        _runner = None
    _application = None
