# backend/tests/test_payment_provider_factory.py
"""
The demo payment provider must not depend on the encryption key.

`get_provider` used to call `decrypt_credentials` before looking at which provider the account
was for. That is fine for a real gateway, whose credentials it genuinely needs, but the demo
provider holds none: its `company_payment_accounts` row exists only so the account resolves and
`POST /bookings/{id}/pay` has something to route to.

The consequence showed up the moment a seeded database moved between environments. The seeder
encrypts with whatever `CREDENTIALS_ENCRYPTION_KEY` was set when it ran; a deployment has its
own. `decrypt_credentials` raises on a wrong key, so `get_provider` raised, so
pay -> confirm -> refund died — the exact path the demo exists to show. Same breakage from a
restored dump or a rotated key.
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from cryptography.fernet import Fernet

from app.models.company_payment_account import CompanyPaymentAccount
from app.services.payments.base import get_provider
from app.services.payments.demo import DemoProvider


class _Account:
    """Stands in for a CompanyPaymentAccount row without needing a database."""

    def __init__(self, provider: str, credentials_encrypted: bytes, is_sandbox: bool = True):
        self.provider = provider
        self.credentials_encrypted = credentials_encrypted
        self.is_sandbox = is_sandbox


def _ciphertext_from_another_key() -> bytes:
    """Bytes this process cannot decrypt: written under a key it does not hold."""
    return Fernet(Fernet.generate_key()).encrypt(b'{"note": "written elsewhere"}')


def test_demo_provider_resolves_when_the_credentials_cannot_be_decrypted():
    account = _Account("demo", _ciphertext_from_another_key())

    provider = get_provider(account)

    assert isinstance(provider, DemoProvider)
    assert provider.is_sandbox is True


def test_the_demo_payment_cycle_survives_an_unreadable_credential():
    """The whole point: a seeded demo keeps working after moving between environments."""
    provider = get_provider(_Account("demo", _ciphertext_from_another_key()))

    created = provider.create_payment(
        booking_id="b1",
        amount=Decimal("100000"),
        currency="CLP",
        return_url="/return",
        confirmation_url="/confirm",
    )
    assert created.redirect_url.startswith("/demo-checkout/")

    refunded = provider.refund(created.provider_ref, Decimal("100000"))
    assert refunded.success is True


def test_demo_provider_is_given_no_credentials():
    """It should not be handed secrets it has no use for, readable or not."""
    provider = get_provider(_Account("demo", _ciphertext_from_another_key()))
    assert provider.credentials == {}


def test_a_real_gateway_still_fails_loudly_on_an_unreadable_credential():
    """The leniency is scoped to the demo. Flow genuinely needs its keys, and silently handing it
    an empty dict would turn a key problem into a confusing API error later."""
    with pytest.raises(ValueError, match="decrypt"):
        get_provider(_Account("flow", _ciphertext_from_another_key()))


def test_an_unimplemented_provider_is_still_rejected():
    from app.core.crypto import encrypt_credentials

    account = _Account("transbank", encrypt_credentials({"api_key": "x"}))
    with pytest.raises(NotImplementedError):
        get_provider(account)
