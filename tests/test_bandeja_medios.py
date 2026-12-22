"""El panel recibe las fotos, videos y el QR que mandó el agente, en el orden en que salieron."""

import base64
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nova.channel import arm_inbox_router
from nova.config import get_settings
from tests.test_bandeja_arm import SECRET, _signed_headers
from tests.test_caidas import Cliente

pytestmark = pytest.mark.integration
VIDEO = "https://t.test/api/publico/medios/v"
QR = base64.b64encode(b"imagen del qr").decode()


@pytest.fixture
async def ana(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Cliente]:
    monkeypatch.setenv("ARM_EVENTS_SECRET", SECRET)
    get_settings.cache_clear()
    cliente = Cliente()
    await cliente.sql("INSERT INTO tenants (tenant_id, name) VALUES (%s, 'Prueba')")
    await cliente.escribe("hola")
    for modo, payload in (
        ("video", {"video_url": VIDEO}),
        ("text", {"text": "¡Hola!"}),
        ("image", {"image_base64": QR, "mime_type": "image/png", "caption": "Su QR"}),
    ):
        # Misma hora para todos, como cuando salen del mismo turno.
        await cliente.sql(
            "INSERT INTO outbox_messages (tenant_id, conversation_id, idempotency_key, "
            "delivery_mode, payload_json, created_at) "
            "VALUES (%s, %s, %s, %s, %s::jsonb, '2100-01-01')",
            cliente.conv,
            uuid.uuid4().hex,
            modo,
            json.dumps(payload),
        )
    yield cliente
    for tabla in ("outbox_messages", "inbox_messages"):
        await cliente.sql(f"DELETE FROM {tabla} WHERE tenant_id = %s")
    get_settings.cache_clear()


def pedir(ruta: str, tenant: str) -> Any:
    app = FastAPI()
    app.include_router(arm_inbox_router.router)
    return TestClient(app).get(ruta, headers=_signed_headers("GET", ruta, tenant_id=tenant))


async def test_las_fotos_y_videos_llegan_al_panel_en_orden(ana: Cliente) -> None:
    r = pedir(f"/arm/bandeja/conversaciones/{ana.conv}/mensajes", ana.tenant)
    enviados = r.json()["mensajes"][1:]
    assert [m["tipo"] for m in enviados] == ["video", "text", "image"]
    assert enviados[0]["mediaUrl"] == VIDEO
    assert QR not in r.text

    medio = f"/arm/bandeja/media/{enviados[2]['mediaId']}"
    foto = pedir(medio, ana.tenant)
    assert foto.content == b"imagen del qr" and foto.headers["content-type"] == "image/png"
    assert pedir(medio, "otro-negocio").status_code == 404
    assert pedir("/arm/bandeja/media/salida/x", ana.tenant).status_code == 404
