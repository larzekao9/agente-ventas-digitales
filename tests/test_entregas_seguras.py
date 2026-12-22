"""Un cliente que pagó recibe su acceso una vez, aunque algo falle en el camino."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from nova.agente.cerebro import _COMPARTE_PIN, _NO_COMPARTE_PIN, _mensajes, _plano
from nova.arm.client import ArmUnavailableError
from nova.arm.schemas import EntregaReclamada, SalidaReclamarEntrega
from nova.channel import repository
from nova.channel.delivery import is_retryable
from nova.channel.dispatcher import _send_in_window, dispatch_outbox_batch
from nova.channel.models import ChannelSendError
from nova.channel.splitting import split_payload
from nova.config import get_settings
from nova.infra.db import get_db_connection

ENTREGA = "00000000-0000-4000-8000-000000000001"
PAYLOAD = {"pedido_codigo": "P-0001", "resource_id": "wa:1", "entrega_id": ENTREGA, "text": "x"}


class _Canal:
    def __init__(self) -> None:
        self.enviados: list[str] = []

    async def send_text(self, recipient: str, text: str, **_: Any) -> str:
        self.enviados.append(text)
        return f"wamid-{uuid.uuid4()}"


class _Plataforma:
    def __init__(self, *, caida: bool = False, falla_confirmar: bool = False) -> None:
        self.caida, self.falla_confirmar = caida, falla_confirmar
        self.confirmadas: list[str] = []

    async def claim_delivery(self, **_: Any) -> SalidaReclamarEntrega:
        if self.caida:
            raise ArmUnavailableError("sin conexión")
        ent = EntregaReclamada(id=ENTREGA, producto="Tarjeta", unidad=1, de=1, pin="654321")
        return SalidaReclamarEntrega(entregas=[ent])

    async def confirm_delivery(self, *, status: str, **_: Any) -> None:
        if self.falla_confirmar:
            raise ArmUnavailableError("sin conexión")
        self.confirmadas.append(status)


async def test_si_la_plataforma_esta_caida_se_reintenta() -> None:
    canal = _Canal()
    with pytest.raises(ChannelSendError) as exc:
        await _send_in_window(canal, "1", "entrega", PAYLOAD, arm=_Plataforma(caida=True))  # type: ignore[arg-type]
    assert is_retryable(exc.value)
    assert canal.enviados == []


async def test_si_falla_la_confirmacion_no_se_envia_dos_veces() -> None:
    canal = _Canal()
    ext = await _send_in_window(
        canal,  # type: ignore[arg-type]
        "1",
        "entrega",
        PAYLOAD,
        arm=_Plataforma(falla_confirmar=True),
    )
    assert ext.startswith("wamid-") and len(canal.enviados) == 1


async def test_ventana_cerrada_espera_la_respuesta_y_luego_entrega() -> None:
    tenant, canal, plataforma = "fontaneria", _Canal(), _Plataforma()
    tel = f"+591{uuid.uuid4().int % 10**8:08d}"
    async with get_db_connection(get_settings(), register_pgvector=False) as conn:
        try:
            async with conn.cursor() as cur:
                await cur.execute(
                    "INSERT INTO tenants (tenant_id, name) VALUES (%s, 'x') ON CONFLICT DO NOTHING",
                    (tenant,),
                )
                await cur.execute(
                    "INSERT INTO customers (tenant_id, phone_number) VALUES (%s, %s) RETURNING id",
                    (tenant, tel),
                )
                cliente = (await cur.fetchone() or {})["id"]
                await cur.execute(
                    "INSERT INTO conversations (tenant_id, customer_id, external_conversation_id, "
                    "last_inbound_at) VALUES (%s, %s, %s, %s) RETURNING id",
                    (tenant, cliente, f"t-{tel}", datetime.now(UTC) - timedelta(days=2)),
                )
                conv = int((await cur.fetchone() or {})["id"])
            fila = await repository.enqueue_outbox_message(
                conn,
                tenant_id=tenant,
                conversation_db_id=conv,
                idempotency_key=f"entrega:{tel}",
                delivery_mode="entrega",
                payload=PAYLOAD,
                author_role="system",
            )
            assert fila is not None

            async def despachar() -> list[dict[str, Any]]:
                return await dispatch_outbox_batch(
                    conn,
                    tenant_id=tenant,
                    adapter=canal,  # type: ignore[arg-type]
                    arm=plataforma,
                    only_ids=[int(fila)],
                )

            assert (await despachar())[0]["status"] == "waiting"
            assert canal.enviados == [] and await despachar() == []
            async with conn.cursor() as cur:
                await cur.execute(
                    "UPDATE conversations SET last_inbound_at = now() WHERE id = %s", (conv,)
                )
            assert (
                await repository.release_waiting_outbox(
                    conn, tenant_id=tenant, conversation_id=conv
                )
                == 1
            )
            await despachar()
            assert len(canal.enviados) == 1 and "654321" in canal.enviados[0]
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT payload_json::text AS p, external_message_id AS e "
                    "FROM outbox_messages WHERE id = %s",
                    (fila,),
                )
                guardado = await cur.fetchone() or {}
            assert "654321" not in guardado["p"]
            assert (
                await repository.delivery_of_message(
                    conn, tenant_id=tenant, external_id=guardado["e"]
                )
                == ENTREGA
            )
        finally:
            await conn.rollback()


def test_el_video_sale_antes_que_su_texto() -> None:
    partes = split_payload(
        "video",
        {
            "video_url": "https://x.test/v",
            "mime_type": "video/mp4",
            "text": "Mire",
            "despues": {"modo": "text", "payload": {"text": "Mire"}},
        },
    )
    assert [m for m, _ in partes] == ["video", "text"]


def test_lo_que_escribio_una_persona_no_se_le_muestra_como_suyo() -> None:
    ms = _mensajes(
        [
            {"role": "user", "content": "hola"},
            {"role": "assistant", "content": "[Persona del equipo] Hola, soy Luis"},
        ],
        "y ahora?",
    )
    assert [m["role"] for m in ms] == ["user"]
    assert "Nota del sistema" in ms[0]["content"]


@pytest.mark.parametrize(
    ("texto", "mal"),
    [
        ("Puede compartirle el enlace y el PIN a su mamá por WhatsApp", True),
        ("Mándele el PIN", True),
        ("Al publicarla recibe otro enlace, sin PIN, para mandárselo a su mamá", False),
        ("No comparta su PIN con nadie", False),
        ("Le enviamos el enlace y el PIN por este chat", False),
        ("Recibirá 2 enlaces, cada uno con su PIN", False),
    ],
)
def test_nunca_aconseja_compartir_el_pin(texto: str, mal: bool) -> None:
    p = _plano(texto)
    assert bool(_COMPARTE_PIN.search(p) and not _NO_COMPARTE_PIN.search(p)) is mal
