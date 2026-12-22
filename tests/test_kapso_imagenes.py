"""Imágenes por WhatsApp: lo que WhatsApp no puede descargar se sube antes y se manda por id."""

import base64
import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from nova.channel.kapso_adapter import KapsoAdapter
from nova.channel.models import ChannelSendError
from nova.config import Settings

PNG = b"\x89PNG\r\n\x1a\nfalso"


def _adaptador(base: str) -> tuple[KapsoAdapter, list[httpx.Request]]:
    vistas: list[httpx.Request] = []

    def responder(req: httpx.Request) -> httpx.Response:
        vistas.append(req)
        if req.url.path.endswith("/media"):
            return httpx.Response(200, json={"id": "MEDIA-1"})
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})

    ajustes = Settings(
        kapso_api_base_url=base,
        kapso_phone_number_id="PN1",
        kapso_api_key=SecretStr("clave"),
    )
    cliente = httpx.AsyncClient(transport=httpx.MockTransport(responder))
    return KapsoAdapter(ajustes, client=cliente), vistas


def _imagen_enviada(req: httpx.Request) -> dict[str, Any]:
    return dict(json.loads(req.content)["image"])


async def test_el_qr_en_base64_se_sube_y_se_manda_por_id() -> None:
    kapso, vistas = _adaptador("https://api.kapso.test")
    await kapso.send_image(
        "591700", image_base64=base64.b64encode(PNG).decode(), caption="Pague aquí"
    )
    subida, mensaje = vistas
    assert subida.url.path == "/meta/whatsapp/v21.0/PN1/media"
    assert PNG in subida.content and b"messaging_product" in subida.content
    assert _imagen_enviada(mensaje) == {"id": "MEDIA-1", "caption": "Pague aquí"}


async def test_una_foto_en_localhost_se_descarga_y_se_sube(monkeypatch: pytest.MonkeyPatch) -> None:
    kapso, vistas = _adaptador("https://api.kapso.test")

    async def bajar(url: str) -> tuple[bytes, str]:
        assert url == "http://localhost:3000/tienda/x/foto/a.png"
        return PNG, "image/png"

    monkeypatch.setattr(kapso, "_bajar_imagen", bajar)
    await kapso.send_image("591700", image_url="http://localhost:3000/tienda/x/foto/a.png")
    assert [r.url.path.rsplit("/", 1)[-1] for r in vistas] == ["media", "messages"]
    assert _imagen_enviada(vistas[1]) == {"id": "MEDIA-1"}


async def test_una_url_publica_va_como_link() -> None:
    kapso, vistas = _adaptador("https://api.kapso.test")
    await kapso.send_image("591700", image_url="https://tienda.ejemplo.com/foto/a.png")
    (mensaje,) = vistas
    assert _imagen_enviada(mensaje) == {"link": "https://tienda.ejemplo.com/foto/a.png"}


async def test_el_simulador_recibe_la_imagen_sin_subirla() -> None:
    kapso, vistas = _adaptador("http://localhost:8000/sim/kapso")
    await kapso.send_image("591700", image_base64="QUJD", mime_type="image/png")
    (mensaje,) = vistas
    assert _imagen_enviada(mensaje) == {"base64": "QUJD", "mime_type": "image/png"}


async def test_marcar_leido_muestra_escribiendo() -> None:
    """Al recibir un mensaje, el cliente ve ✓✓ azul y «escribiendo…» mientras se responde."""
    import json as _json

    import httpx as _httpx
    from pydantic import SecretStr as _SecretStr

    from nova.channel.kapso_adapter import KapsoAdapter as _KapsoAdapter
    from nova.config import Settings as _Settings

    enviados: list[dict] = []

    def responder(req: _httpx.Request) -> _httpx.Response:
        enviados.append(_json.loads(req.content))
        return _httpx.Response(200, json={"success": True})

    cliente = _httpx.AsyncClient(transport=_httpx.MockTransport(responder))
    ajustes = _Settings(
        kapso_api_key=_SecretStr("k"),
        kapso_phone_number_id="123",
        kapso_api_base_url="https://api.kapso.ai",
    )
    await _KapsoAdapter(ajustes, client=cliente).marcar_leido_y_escribiendo("wamid.ABC")
    assert enviados == [
        {
            "messaging_product": "whatsapp",
            "status": "read",
            "message_id": "wamid.ABC",
            "typing_indicator": {"type": "text"},
        }
    ]


async def test_el_video_publico_se_sube_una_vez_y_se_reutiliza(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kapso, vistas = _adaptador("https://api.kapso.test")

    async def bajar(url: str) -> tuple[bytes, str]:
        return b"mp4", "video/mp4"

    monkeypatch.setattr(kapso, "_bajar_video", bajar)
    for _ in range(2):
        await kapso.send_video("591700", video_url="https://tienda.test/subido-una-vez.mp4")
    assert [r.url.path.rsplit("/", 1)[-1] for r in vistas] == ["media", "messages", "messages"]
    assert json.loads(vistas[2].content)["video"] == {"id": "MEDIA-1"}


async def test_si_el_video_no_se_puede_subir_va_por_link(monkeypatch: pytest.MonkeyPatch) -> None:
    kapso, vistas = _adaptador("https://api.kapso.test")

    async def bajar(url: str) -> tuple[bytes, str]:
        raise ChannelSendError("no se pudo")

    monkeypatch.setattr(kapso, "_bajar_video", bajar)
    await kapso.send_video("591700", video_url="https://tienda.test/otro.mp4")
    assert json.loads(vistas[0].content)["video"] == {"link": "https://tienda.test/otro.mp4"}
