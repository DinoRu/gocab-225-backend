"""Envoi des codes par Orange SMS Côte d'Ivoire : requêtes, jeton et refus (sans appel réseau)."""
import base64
import json
import logging

import httpx
import pytest

from app.core.config import settings
from app.services.otp_senders import OrangeSender, SendFailed, get_sender


class FakeOrange:
    """Répond comme api.orange.com ; `valid` : jetons encore acceptés."""

    def __init__(self, send=(201, {"outboundSMSMessageRequest": {}}), token_status=200):
        self.send, self.token_status = send, token_status
        self.tokens = 0
        self.valid: set[str] = set()
        self.requests: list[httpx.Request] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if req.url.path == "/oauth/v3/token":
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "invalid_client"})
            self.tokens += 1
            self.valid.add(f"t{self.tokens}")
            return httpx.Response(200, json={"access_token": f"t{self.tokens}", "expires_in": "3600"})
        if req.headers["Authorization"].removeprefix("Bearer ") not in self.valid:
            return httpx.Response(401, json={"code": 42, "message": "Expired credentials"})
        if req.url.path == "/sms/admin/v1/contracts":
            return httpx.Response(200, json=[{"country": "CIV", "availableUnits": 120}])
        return httpx.Response(self.send[0], json=self.send[1])

    @property
    def sent(self):
        return [r for r in self.requests if r.url.path.endswith("/requests")]


@pytest.fixture(autouse=True)
def orange(monkeypatch):
    monkeypatch.setattr(settings, "OTP_PROVIDER", "orange")
    monkeypatch.setattr(settings, "ORANGE_SMS_CLIENT_ID", "id")
    monkeypatch.setattr(settings, "ORANGE_SMS_CLIENT_SECRET", "secret")
    monkeypatch.setattr(settings, "ORANGE_SMS_SENDER", "Kickas")
    monkeypatch.setattr(OrangeSender, "_token", None)
    monkeypatch.setattr(OrangeSender, "_token_until", 0.0)


def sender(fake):
    return OrangeSender(transport=httpx.MockTransport(fake))


@pytest.mark.asyncio
async def test_sms_request():
    fake = FakeOrange()
    await sender(fake).send("+2250758123456", "482013", "sms")
    token, sms = fake.requests
    assert token.headers["Authorization"] == "Basic " + base64.b64encode(b"id:secret").decode()
    assert token.content == b"grant_type=client_credentials"
    assert str(sms.url) == "https://api.orange.com/smsmessaging/v1/outbound/tel%3A%2B2250000/requests"
    body = json.loads(sms.content)["outboundSMSMessageRequest"]
    assert body["address"] == "tel:+2250758123456"
    assert body["senderAddress"] == "tel:+2250000"
    assert body["senderName"] == "Kickas"
    text = body["outboundSMSTextMessage"]["message"]
    assert text.startswith("482013 est votre code Kickas")
    assert len(text) <= 160 and text.isascii()  # un seul SMS facturé


@pytest.mark.asyncio
async def test_default_sender_until_the_name_is_approved(monkeypatch):
    monkeypatch.setattr(settings, "ORANGE_SMS_SENDER", "")
    fake = FakeOrange()
    await sender(fake).send("+2250758123456", "1", "sms")
    assert "senderName" not in json.loads(fake.sent[0].content)["outboundSMSMessageRequest"]


@pytest.mark.asyncio
async def test_token_is_reused_then_renewed_when_refused():
    fake = FakeOrange()
    await sender(fake).send("+2250758123456", "1", "sms")
    await sender(fake).send("+2250758123456", "2", "sms")
    assert fake.tokens == 1
    fake.valid.clear()  # expiré côté Orange
    await sender(fake).send("+2250758123456", "3", "sms")
    assert fake.tokens == 2 and len(fake.sent) == 4  # refusé puis renvoyé une fois


@pytest.mark.asyncio
async def test_refusals_are_simple_for_the_client_and_detailed_in_logs(caplog):
    body = {"requestError": {"policyException": {"messageId": "POL0001", "text": "Not enough credit"}}}
    with caplog.at_level(logging.ERROR), pytest.raises(SendFailed) as e:
        await sender(FakeOrange(send=(403, body))).send("+2250758123456", "482013", "sms")
    assert "credit" not in str(e.value) and "WhatsApp" not in str(e.value)
    assert "Not enough credit" in caplog.text
    assert "0758123456" not in caplog.text and "482013" not in caplog.text and "secret" not in caplog.text


@pytest.mark.asyncio
async def test_bad_keys_and_network_failure():
    with pytest.raises(SendFailed):
        await sender(FakeOrange(token_status=401)).send("+2250758123456", "1", "sms")

    def down(_):
        raise httpx.ConnectError("down")
    with pytest.raises(SendFailed):
        await sender(down).send("+2250758123456", "1", "sms")


@pytest.mark.asyncio
async def test_whatsapp_is_not_offered():
    fake = FakeOrange()
    with pytest.raises(Exception, match="Choisissez SMS"):
        await sender(fake).send("+2250758123456", "1", "whatsapp")
    assert not fake.requests


@pytest.mark.asyncio
async def test_balance():
    assert (await sender(FakeOrange()).contracts())[0]["availableUnits"] == 120


def test_provider_selection(monkeypatch):
    assert get_sender().name == "orange"
    monkeypatch.setattr(settings, "ORANGE_SMS_CLIENT_SECRET", None)
    with pytest.raises(Exception, match="pas encore configuré"):
        get_sender()
