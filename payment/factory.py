"""Payment gateway factory. Add future providers here without changing order logic."""
import os

from payment.kipay import KipayClient, KipayError


def get_gateway(name=None):
    provider = (name or os.getenv("PAYMENT_GATEWAY", "kipay")).strip().lower()
    if provider == "kipay":
        return KipayClient()
    raise KipayError(f"Payment gateway belum didukung: {provider}")
