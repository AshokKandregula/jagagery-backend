"""Razorpay's HMAC-SHA256 signatures. Pure functions: no settings, no network."""

import hashlib
import hmac


def _matches(message: bytes, signature: str, secret: str) -> bool:
    if not secret:
        return False
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    # Compared as bytes: compare_digest raises on a str that is not ASCII.
    return hmac.compare_digest(expected.encode(), signature.encode())


def checkout_signature_ok(
    *, razorpay_order_id: str, razorpay_payment_id: str, signature: str, secret: str,
) -> bool:
    """True if Razorpay signed this payment for this order (the checkout window's proof)."""
    return _matches(f'{razorpay_order_id}|{razorpay_payment_id}'.encode(), signature, secret)


def webhook_signature_ok(raw_body: bytes, signature: str, secrets: list[str]) -> bool:
    """True if any of the secrets signed exactly these bytes (two during a rotation)."""
    return any(_matches(raw_body, signature, secret) for secret in secrets)
