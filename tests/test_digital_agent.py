"""Pruebas de F4: agente digital (cerebro con herramientas, sin delivery/recojo/stock,
entregas sin guardar secretos, video, Claude Vision y fallo de Claude)."""

from __future__ import annotations

from typing import Any

import pytest

from nova.agente import vistas
from nova.agente.herramientas import TOOLS
from nova.arm.schemas import EntregaReclamada, SalidaConfirmarEntrega, SalidaReclamarEntrega
from nova.channel.dispatcher import _send_in_window
from nova.channel.kapso_adapter import KapsoAdapter
from nova.config import Settings
from nova.execution.receipt_extractor import ClaudeVisionReceiptExtractor
from nova.main import create_app


def test_defaults_y_produccion_exigen_cerebro_nuevo_anthropic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # conftest elige el cerebro anterior para las pruebas heredadas: aquí se mira lo de fábrica.
    monkeypatch.delenv("AGENT_MODE", raising=False)
    monkeypatch.delenv("MODEL_PROVIDER", raising=False)
    cfg = Settings(_env_file=None)  # type: ignore[call-arg]
    assert cfg.agent_mode == "herramientas"
    assert cfg.model_provider == "anthropic"
    assert cfg.memoria_vectorial is False

    cfg_viejo = Settings(
        _env_file=None,  # type: ignore[call-arg]
        nova_env="production",
        agent_mode="actual",
        model_provider="anthropic",
    )
    with pytest.raises(RuntimeError, match="AGENT_MODE=herramientas"):
        create_app(cfg_viejo)


def test_herramientas_y_vistas_sin_delivery_recojo_ni_stock() -> None:
    nombres = {t["name"] for t in TOOLS}
    assert "mostrar_material" in nombres
    assert "datos_de_envio" not in nombres
    assert "pago_del_envio" not in nombres
    assert "pasar_a_recojo" not in nombres
    assert "ver_ofertas" not in nombres

    resumen = vistas.resumen_carrito(
        [{"nombre": "Tarjeta de Navidad 3D", "cantidad": 2, "precio": 25.0}],
        "recojo",
        50.0,
        False,
        nombre="Ana",
    )
    assert "Recibirá 2 enlaces, cada uno con su PIN" in resumen
    plano = resumen.lower()
    assert "delivery" not in plano
    assert "recojo" not in plano
    assert "stock" not in plano


async def test_entrega_en_memoria_no_guarda_secretos_y_confirma() -> None:
    enviados: list[str] = []
    confirmados: list[tuple[str, str, str | None]] = []

    class _AdapterFake:
        async def send_text(self, recipient: str, text: str) -> str:
            enviados.append(text)
            return "wamid-entrega-1"

        async def send_video(
            self,
            recipient: str,
            *,
            video_url: str | None = None,
            mime_type: str = "video/mp4",
            caption: str | None = None,
        ) -> str:
            enviados.append(f"VIDEO:{video_url}:{caption}")
            return "wamid-video-1"

    class _ArmFake:
        async def claim_delivery(
            self,
            *,
            tenant_id: str,
            resource_id: str,
            order_code: str,
            delivery_id: str | None = None,
        ) -> SalidaReclamarEntrega:
            return SalidaReclamarEntrega(
                entregas=[
                    EntregaReclamada(
                        id="00000000-0000-4000-8000-000000000001",
                        producto="Tarjeta de Navidad 3D",
                        unidad=1,
                        de=2,
                        enlace="https://tarjetas.test/acceso/token-secreto-de-prueba",  # type: ignore[arg-type]
                        pin="654321",
                    )
                ]
            )

        async def confirm_delivery(
            self,
            *,
            tenant_id: str,
            delivery_id: str,
            status: str,
            message_id: str | None = None,
            idempotency_key: str,
        ) -> SalidaConfirmarEntrega:
            confirmados.append((delivery_id, status, message_id))
            return SalidaConfirmarEntrega(
                ok=True,
                entregaId=delivery_id,
                estado="enviada",
                pedidoCompletado=False,
            )

    payload_sin_secretos: dict[str, Any] = {
        "pedido_codigo": "P-0001",
        "resource_id": "wa:59170000000",
        "entrega_id": "00000000-0000-4000-8000-000000000001",
        "text": "Acceso del pedido P-0001",
    }
    assert "654321" not in str(payload_sin_secretos)
    assert "token-secreto" not in str(payload_sin_secretos)

    msg_id = await _send_in_window(
        _AdapterFake(),  # type: ignore[arg-type]
        "59170000000",
        "entrega",
        payload_sin_secretos,
        arm=_ArmFake(),
        tenant_id="kaxor",
    )
    assert msg_id == "wamid-entrega-1"
    assert len(enviados) == 1
    assert "654321" in enviados[0]
    assert "https://tarjetas.test/acceso/token-secreto-de-prueba" in enviados[0]
    assert confirmados == [("00000000-0000-4000-8000-000000000001", "enviada", "wamid-entrega-1")]

    # Modo video en dispatcher
    vid_id = await _send_in_window(
        _AdapterFake(),  # type: ignore[arg-type]
        "59170000000",
        "video",
        {"video_url": "https://gestion.test/api/publico/medios/1", "caption": "Demo"},
    )
    assert vid_id == "wamid-video-1"


async def test_claude_receipt_extractor_sin_clave_devuelve_no_legible() -> None:
    cfg = Settings(_env_file=None, anthropic_api_key="")  # type: ignore[call-arg]
    ext = ClaudeVisionReceiptExtractor(cfg)
    r = await ext.extract(b"\x89PNG\r\n\x1a\n")
    assert r.is_readable is False


def test_kapso_adapter_tiene_send_video() -> None:
    assert hasattr(KapsoAdapter, "send_video")
    assert hasattr(KapsoAdapter, "_subir_medio")
