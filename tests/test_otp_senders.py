"""Envoi des codes par Infobip : format des requêtes et gestion des refus (sans appel réseau)."""
import json

import httpx
import pytest

from app.core.config import settings
from app.services.otp_senders import InfobipSender, SendFailed, get_sender


@pytest.fixture
def infobip(monkeypatch):
    for k, v in {
        "OTP_PROVIDER": "infobip",
        "INFOBIP_BASE_URL": "abcd.api.infobip.com",
        "INFOBIP_API_KEY": "test-key",
        "INFOBIP_SMS_SENDER": "Kickas",
        "INFOBIP_WHATSAPP_SENDER": "2250700000000",
        "INFOBIP_WHATSAPP_TEMPLATE": "kickas_code",
        "INFOBIP_WHATSAPP_COPY_BUTTON": True,
    }.items():
        monkeypatch.setattr(settings, k, v)


def fake(status=200, body=None, calls=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(request)
        return httpx.Response(status, json=body if body is not None else {
            "messages": [{"messageId": "m1", "status": {"groupName": "PENDING", "name": "PENDING_ACCEPTED"}}]
        })
    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_sms_request(infobip):
    calls = []
    await InfobipSender(transport=fake(calls=calls)).send("+2250758123456", "482013", "sms")
    req = calls[0]
    assert str(req.url) == "https://abcd.api.infobip.com/sms/2/text/advanced"
    assert req.headers["Authorization"] == "App test-key"
    msg = json.loads(req.content)["messages"][0]
    assert msg["destinations"] == [{"to": "2250758123456"}]
    assert msg["from"] == "Kickas"
    assert msg["text"].startswith("482013 est votre code Kickas")
    assert msg["validityPeriod"] == settings.OTP_TTL_SECONDS // 60


@pytest.mark.asyncio
async def test_whatsapp_template_request(infobip):
    calls = []
    await InfobipSender(transport=fake(calls=calls)).send("+2250758123456", "482013", "whatsapp")
    req = calls[0]
    assert req.url.path == "/whatsapp/1/message/template"
    msg = json.loads(req.content)["messages"][0]
    assert msg["from"] == "2250700000000" and msg["to"] == "2250758123456"
    assert msg["content"] == {
        "templateName": "kickas_code",
        "templateData": {"body": {"placeholders": ["482013"]}, "buttons": [{"type": "URL", "parameter": "482013"}]},
        "language": "fr",
    }


@pytest.mark.asyncio
async def test_rejected_message_is_an_error_with_a_way_out(infobip):
    body = {"messages": [{"status": {"groupName": "REJECTED", "description": "Destination not registered"}}]}
    with pytest.raises(SendFailed) as e:
        await InfobipSender(transport=fake(body=body)).send("+2250758123456", "1", "sms")
    assert e.value.status_code == 502
    assert "choisissez WhatsApp" in str(e.value.detail if hasattr(e.value, "detail") else e.value)


@pytest.mark.asyncio
async def test_http_error_and_network_failure(infobip):
    body = {"requestError": {"serviceException": {"messageId": "UNAUTHORIZED", "text": "Invalid login details"}}}
    with pytest.raises(SendFailed):
        await InfobipSender(transport=fake(401, body)).send("+2250758123456", "1", "whatsapp")

    def boom(_):
        raise httpx.ConnectError("down")
    with pytest.raises(SendFailed):
        await InfobipSender(transport=httpx.MockTransport(boom)).send("+2250758123456", "1", "sms")


@pytest.mark.asyncio
async def test_whatsapp_not_configured(infobip, monkeypatch):
    monkeypatch.setattr(settings, "INFOBIP_WHATSAPP_TEMPLATE", None)
    with pytest.raises(Exception, match="Choisissez SMS"):
        await InfobipSender(transport=fake()).send("+2250758123456", "1", "whatsapp")


def test_provider_selection(infobip, monkeypatch):
    assert get_sender().name == "infobip"
    monkeypatch.setattr(settings, "INFOBIP_API_KEY", None)
    with pytest.raises(Exception, match="pas encore configuré"):
        get_sender()
    monkeypatch.setattr(settings, "OTP_PROVIDER", "console")
    monkeypatch.setattr(settings, "DEBUG", False)
    with pytest.raises(Exception, match="pas encore configuré"):
        get_sender()
