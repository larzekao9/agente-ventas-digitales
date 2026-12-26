"""La IA escribió una llamada a herramienta como texto y le llegó a un cliente (caso real)."""

import uuid
from typing import Any

import pytest

from nova.agente.cerebro import RESPALDO
from nova.channel import repository
from nova.channel.dispatcher import dispatch_outbox_batch
from nova.channel.models import CustomerIdentity
from nova.config import get_settings
from nova.context.transcript import load_transcript
from nova.infra.db import get_db_connection
from nova.security.fugas import (
    mensaje_para_enviar,
    sin_orden_interna,
    texto_para_enviar,
    tiene_orden_interna,
)
from tests.test_agente_herramientas import Arm, Claude, herramienta, texto, turno

FUGA = (
    "<｜DSML｜ calls>\n"
    '<｜DSML｜ invoke name="fuera_de_tema">\n'
    '<｜DSML｜ parameter name="tipo" string="true">otro_tema</｜DSML｜ parameter>\n'
    "</｜DSML｜ invoke>\n"
    "</｜DSML｜ calls>"
)
AUDIO = (
    "No sé, depende de su cariño de usted, señora, señorita, señor, no sé. "
    "Depende de su cariño de usted, señora."
)


@pytest.mark.parametrize(
    "fuga",
    [
        FUGA,
        FUGA.replace("｜", "|"),
        FUGA[:60],  # se cortó a la mitad
        '<｜DSML｜ parameter name="tipo">otro_tema',
        "<｜DS",
        "<｜tool▁calls▁begin｜>fuera_de_tema",
        '<function_calls><invoke name="x"><parameter name="a">1</parameter></invoke>'
        "</function_calls>",
        '<tool_call>{"name": "x"}</tool_call>',
    ],
)
def test_reconoce_y_quita_la_orden_entera(fuga: str) -> None:
    assert tiene_orden_interna(fuga)
    assert sin_orden_interna(fuga) == ""
    assert texto_para_enviar(fuga) == RESPALDO
    assert texto_para_enviar(f"Claro 😊\n{fuga}") == "Claro 😊"


@pytest.mark.parametrize(
    "normal",
    ["Le quiero <3", "Sí | No", "menos de < 20 Bs", "¿Cuántas le preparo?", "", "a < b | c | d"],
)
def test_no_toca_un_mensaje_normal(normal: str) -> None:
    assert not tiene_orden_interna(normal)
    assert texto_para_enviar(normal) == normal


def test_conserva_lo_que_escribio_el_codigo_alrededor() -> None:
    assert sin_orden_interna(f"Antes.\n\n{FUGA}\n\n¿Cuántas?") == "Antes.\n\n¿Cuántas?"


def test_limpia_tambien_lo_que_va_despues_de_un_video() -> None:
    payload = {
        "video_url": "https://x/v.mp4",
        "text": FUGA,
        "despues": {"modo": "buttons", "payload": {"body_text": FUGA, "buttons": [{"id": "a"}]}},
    }
    assert mensaje_para_enviar(payload) == {
        "video_url": "https://x/v.mp4",
        "text": RESPALDO,
        "despues": {
            "modo": "buttons",
            "payload": {"body_text": RESPALDO, "buttons": [{"id": "a"}]},
        },
    }


async def test_reintenta_y_ejecuta_la_herramienta_de_verdad() -> None:
    claude = Claude(
        texto(FUGA), herramienta("fuera_de_tema", tipo="otro_tema"), texto("¿Qué llave busca?")
    )
    out = await turno(claude, Arm(), AUDIO)
    assert out["reply_text"].endswith("¿Qué llave busca?")
    assert not out["used_fallback"]
    assert "fuera_de_tema" in out["arm_calls"]
    assert "DSML" not in str(claude.mensajes)  # no se le devuelve: lo copiaría


async def test_si_insiste_sale_la_respuesta_de_respaldo() -> None:
    claude = Claude(texto(FUGA), texto(FUGA))
    out = await turno(claude, Arm(), AUDIO)
    assert out["reply_text"] == RESPALDO
    assert out["used_fallback"]
    assert claude.vueltas == 2


class _Adaptador:
    def __init__(self) -> None:
        self.enviados: list[str] = []

    async def send_text(self, recipient: str, text: str) -> str:
        self.enviados.append(text)
        return f"wamid.{uuid.uuid4().hex}"


async def test_no_sale_por_la_cola_ni_vuelve_en_el_historial() -> None:
    settings = get_settings()
    tenant = settings.nova_default_tenant_id
    async with get_db_connection(settings, register_pgvector=False) as conn:
        cliente = await repository.upsert_customer(
            conn,
            tenant_id=tenant,
            identity=CustomerIdentity(phone_number="59170009998", business_scoped_user_id=None),
        )
        charla = await repository.upsert_conversation(
            conn,
            tenant_id=tenant,
            customer_id=cliente,
            channel="whatsapp",
            external_conversation_id=f"test-{uuid.uuid4().hex}",
            last_inbound_at=None,
        )

        async def encolar(cuerpo: str) -> int:
            fila = await repository.enqueue_outbox_message(
                conn,
                tenant_id=tenant,
                conversation_db_id=charla,
                idempotency_key=uuid.uuid4().hex,
                delivery_mode="text",
                payload={"text": cuerpo},
                fallback_template_name="nova_seguimiento_general",
                fallback_template_params=[cuerpo[:100]],
            )
            assert fila is not None
            return fila

        async def historial() -> list[dict[str, Any]]:
            return await load_transcript(
                conn, tenant_id=tenant, conversation_db_id=charla, exclude_inbox_ids=[]
            )

        nuevo = await encolar(FUGA)
        viejo = await encolar("Hola")
        async with conn.cursor() as cur:
            await cur.execute(
                "UPDATE conversations SET last_inbound_at = now() WHERE id = %s", (charla,)
            )
            await cur.execute(
                "SELECT payload_json, fallback_template_params FROM outbox_messages WHERE id = %s",
                (nuevo,),
            )
            guardado = dict(await cur.fetchone() or {})
            # Uno que ya estaba guardado con la orden, como el del caso real.
            await cur.execute(
                "UPDATE outbox_messages SET payload_json = jsonb_build_object('text', %s::text) "
                "WHERE id = %s",
                (FUGA, viejo),
            )
        assert guardado["payload_json"] == {"text": RESPALDO}
        assert guardado["fallback_template_params"] == [RESPALDO]
        assert [m["content"] for m in await historial()] == [RESPALDO]

        adaptador = _Adaptador()
        await dispatch_outbox_batch(
            conn,
            tenant_id=tenant,
            adapter=adaptador,  # type: ignore[arg-type]
            only_ids=[nuevo, viejo],
        )
        assert adaptador.enviados == [RESPALDO, RESPALDO]
        await conn.rollback()
