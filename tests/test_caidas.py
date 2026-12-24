"""Si se cae la IA o Kapso nadie se pierde: todo queda en cola y se atiende al volver."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import pytest
from pydantic import SecretStr

from nova.channel import outbox_worker, repository
from nova.channel.delivery import is_retryable
from nova.channel.entrada import guardar_entrantes
from nova.channel.kapso_parser import parse_kapso_webhook
from nova.channel.models import ChannelSendError
from nova.channel.recuperar import recuperar_entrantes
from nova.config import Settings
from nova.infra import models_gateway
from nova.infra.db import get_db_connection
from nova.infra.models_gateway import AnthropicGateway
from nova.ops import salud_ia
from nova.orchestration import turn_service
from nova.orchestration.turn_service import process_conversation_turn
from tests.test_agente_herramientas import herramienta, texto
from tests.test_cobro_qr import ArmPorPagar

pytestmark = pytest.mark.integration
AJUSTES = Settings(
    agent_mode="herramientas",
    model_provider="anthropic",
    kapso_api_key="",  # type: ignore[arg-type]
    kapso_phone_number_id="111",
)


@pytest.fixture(autouse=True)
def _ia_sana() -> Any:
    salud_ia.reiniciar()
    yield
    salud_ia.reiniciar()


class IA:
    """Claude de mentira que se puede apagar."""

    def __init__(self, *guion: Any) -> None:
        self.viva = True
        self.falla_el_turno = False
        self.guion = list(guion)

    async def tool_turn(self, **_: Any) -> Any:
        if not self.viva or self.falla_el_turno:
            raise RuntimeError("Claude no disponible")
        r = self.guion.pop(0) if self.guion else texto("Con gusto. ¿Cuántas le preparo?")
        if isinstance(r, Exception):
            raise r
        return r

    async def ping(self) -> bool:
        if self.viva:
            salud_ia.marcar_sana()
        else:
            salud_ia.marcar_caida()
        return self.viva


class Kapso:
    """Kapso de mentira: `error` es lo que contesta mientras está caído."""

    def __init__(self) -> None:
        self.error: Exception | None = None
        self.enviados: list[str] = []

    async def _enviar(self, texto: str) -> str:
        if self.error:
            raise self.error
        self.enviados.append(texto)
        return f"wamid.{uuid.uuid4().hex}"

    async def send_text(self, recipient: str, text: str) -> str:
        return await self._enviar(text)

    async def send_buttons(self, recipient: str, body_text: str, buttons: Any, **_: Any) -> str:
        return await self._enviar(body_text)

    async def send_image(self, recipient: str, **kw: Any) -> str:
        return await self._enviar(f"[imagen] {kw.get('caption') or ''}")

    async def send_video(self, recipient: str, **kw: Any) -> str:
        return await self._enviar("[video]")

    async def marcar_leido_y_escribiendo(self, message_id: str) -> None:
        return None


class Cliente:
    def __init__(self) -> None:
        self.tenant = f"t_{uuid.uuid4().hex[:10]}"
        self.chat = f"c_{uuid.uuid4().hex[:10]}"
        self.telefono = f"5917{str(uuid.uuid4().int)[:7]}"
        self.conv = 0

    def mensaje(self, dicho: str, *, cuando: datetime | None = None) -> dict[str, Any]:
        return {
            "id": f"wamid.{uuid.uuid4().hex}",
            "type": "text",
            "from": self.telefono,
            "timestamp": str(int((cuando or datetime.now(UTC)).timestamp())),
            "text": {"body": dicho},
            "kapso": {
                "direction": "inbound",
                "whatsapp_conversation_id": self.chat,
                "phone_number": self.telefono,
            },
        }

    async def escribe(self, dicho: str) -> None:
        payload = {"message": self.mensaje(dicho), "conversation": {"id": self.chat}}
        async with get_db_connection(AJUSTES, register_pgvector=False) as conn:
            normal = parse_kapso_webhook(
                payload, tenant_id=self.tenant, idempotency_key=uuid.uuid4().hex
            )
            _, convs, _ = await guardar_entrantes(
                conn, normal, tenant_id=self.tenant, payload=payload
            )
            await conn.commit()
        self.conv = convs[0]

    async def turno(self, ia: Any, kapso: Kapso, arm: Any = None) -> dict[str, Any]:
        return await process_conversation_turn(
            settings=AJUSTES,
            tenant_id=self.tenant,
            conversation_db_id=self.conv,
            gateway=ia,
            arm=arm or ArmPorPagar(),
            enable_rag=False,
            adapter=kapso,  # type: ignore[arg-type]
        )

    async def sql(self, consulta: str, *args: Any) -> list[dict[str, Any]]:
        async with get_db_connection(AJUSTES, register_pgvector=False) as conn:
            async with conn.cursor() as cur:
                await cur.execute(consulta, (self.tenant, *args))
                filas = list(await cur.fetchall()) if cur.description else []
            await conn.commit()
        return filas

    async def pendientes(self) -> int:
        return len(
            await self.sql(
                "SELECT id FROM inbox_messages WHERE tenant_id = %s AND status = 'pending'"
            )
        )

    async def salida(self) -> list[dict[str, Any]]:
        return await self.sql("SELECT * FROM outbox_messages WHERE tenant_id = %s ORDER BY id")

    async def ya_toca_reintentar(self) -> None:
        await self.sql("UPDATE outbox_messages SET next_attempt_at = NULL WHERE tenant_id = %s")


@pytest.fixture
async def ana() -> AsyncIterator[Cliente]:
    cliente = Cliente()
    await cliente.sql("INSERT INTO tenants (tenant_id, name) VALUES (%s, 'Prueba')")
    yield cliente
    for tabla in ("outbox_messages", "inbox_messages", "turn_traces"):
        await cliente.sql(f"DELETE FROM {tabla} WHERE tenant_id = %s")


async def test_ia_caida_avisa_una_vez_guarda_todo_y_contesta_al_volver(ana: Cliente) -> None:
    ia, kapso = IA(), Kapso()
    ia.viva = False
    await ana.escribe("hola, cuánto cuesta?")
    primero = await ana.turno(ia, kapso)
    assert primero["status"] == "en_espera"
    await ana.escribe("hola??")
    await ana.turno(ia, kapso)
    assert len(kapso.enviados) == 1 and "quedó anotado" in kapso.enviados[0]
    assert await ana.pendientes() == 2
    estado = await ana.sql("SELECT status FROM conversations WHERE tenant_id = %s")
    assert estado[0]["status"] == "open"  # no se pasó a una persona

    ia.viva = True
    assert await ia.ping()
    assert (await ana.turno(ia, kapso))["status"] == "processed"
    assert await ana.pendientes() == 0
    assert "¿Le paso el QR para pagarlo ahora?" in kapso.enviados[-1]


async def test_con_la_ia_caida_igual_se_cobra(ana: Cliente) -> None:
    ia, kapso = IA(), Kapso()
    ia.viva = False
    await ana.escribe("Quiero pagar")
    assert (await ana.turno(ia, kapso))["status"] == "processed"
    assert kapso.enviados[0].startswith("[imagen]") and "P-0002" in kapso.enviados[0]


async def test_el_aviso_no_tapa_la_pregunta_que_estaba_abierta(ana: Cliente) -> None:
    """Se le ofreció el QR, hubo una caída y dijo «sí»: ese sí sigue siendo para el QR."""
    ia, kapso = IA(), Kapso()
    ia.viva = False
    async with get_db_connection(AJUSTES, register_pgvector=False) as conn:
        await ana.escribe("hola")
        for clave, payload in (
            ("a", {"text": "Su pedido está pendiente. ¿Le paso el QR para pagarlo ahora?"}),
            ("b", {"text": "demora", "aviso": "espera"}),
        ):
            await repository.enqueue_outbox_message(
                conn,
                tenant_id=ana.tenant,
                conversation_db_id=ana.conv,
                idempotency_key=clave,
                delivery_mode="text",
                payload=payload,
            )
        await conn.commit()
    await ana.sql("UPDATE inbox_messages SET status = 'processed' WHERE tenant_id = %s")
    await ana.sql("UPDATE outbox_messages SET status = 'sent' WHERE tenant_id = %s")
    await ana.escribe("Sí")
    await ana.turno(ia, kapso)
    assert kapso.enviados[0].startswith("[imagen]")


async def test_falla_solo_de_una_charla_reintenta_y_luego_pasa_a_persona(ana: Cliente) -> None:
    ia, kapso = IA(), Kapso()
    ia.falla_el_turno = True
    await ana.escribe("hola, cuánto cuesta?")
    for _ in range(2):
        r = await ana.turno(ia, kapso)
        assert r["status"] == "en_espera" and not r["ia_caida"]
    assert kapso.enviados == []
    assert (await ana.turno(ia, kapso))["handoff_requested"]
    assert "avisé a una persona" in kapso.enviados[-1]


async def test_si_la_ia_cae_despues_de_cobrar_no_repite_el_turno(ana: Cliente) -> None:
    ia, kapso = (
        IA(herramienta("datos_de_pago"), RuntimeError("caída"), RuntimeError("caída")),
        Kapso(),
    )
    await ana.escribe("y ahora qué hago")
    assert (await ana.turno(ia, kapso))["status"] == "processed"
    assert "CÓMO PAGAR" in kapso.enviados[0]


async def test_el_rescate_espera_a_la_ia_y_despues_atiende(
    ana: Cliente, monkeypatch: pytest.MonkeyPatch
) -> None:
    ia, atendidas = IA(), []
    ia.viva = False
    salud_ia.marcar_caida()
    monkeypatch.setattr(turn_service, "get_model_gateway", lambda *_: ia)

    async def _turno(*, tenant_id: str, conversation_db_id: int, **_: Any) -> dict[str, Any]:
        atendidas.append((tenant_id, conversation_db_id))
        return {"status": "processed"}

    monkeypatch.setattr(turn_service, "process_webhook_turn", _turno)
    await ana.escribe("hola")
    await ana.sql(
        "UPDATE inbox_messages SET created_at = now() - interval '3 hours' WHERE tenant_id = %s"
    )
    intentos = {(ana.tenant, 1): 3}
    assert await turn_service.rescatar_pendientes(AJUSTES, intentos) == 0
    ia.viva = True
    assert await turn_service.rescatar_pendientes(AJUSTES, intentos) >= 1
    assert (ana.tenant, ana.conv) in atendidas


@pytest.mark.parametrize(
    "error",
    [
        ChannelSendError("plan agotado", status_code=402),
        ChannelSendError("límite", status_code=429),
        ChannelSendError("caído", status_code=503),
    ],
)
async def test_kapso_caido_no_pierde_la_respuesta_y_sale_en_orden(
    ana: Cliente, monkeypatch: pytest.MonkeyPatch, error: ChannelSendError
) -> None:
    ia, kapso = IA(), Kapso()
    kapso.error = error
    await ana.escribe("hola, cuánto cuesta?")
    assert (await ana.turno(ia, kapso))["status"] == "processed"
    await ana.escribe("y cómo le llega?")
    await ana.turno(ia, kapso)
    monkeypatch.setattr(outbox_worker, "KapsoAdapter", lambda *_: kapso)
    for _ in range(12):  # mucho más que los reintentos que había antes
        await ana.ya_toca_reintentar()
        await outbox_worker.flush_outbox(AJUSTES)
    en_cola = await ana.salida()
    assert en_cola and {f["status"] for f in en_cola} == {"pending"}

    kapso.error = None
    for _ in range(3):
        await ana.ya_toca_reintentar()
        await outbox_worker.flush_outbox(AJUSTES)
    salida = await ana.salida()
    assert {f["status"] for f in salida} == {"sent"}
    assert [f["sent_at"] for f in salida] == sorted(f["sent_at"] for f in salida)


async def test_el_aviso_que_no_salio_se_descarta_si_ya_hay_respuesta(ana: Cliente) -> None:
    ia, kapso = IA(), Kapso()
    ia.viva, kapso.error = False, ChannelSendError("caído", status_code=503)
    await ana.escribe("hola, cuánto cuesta?")
    await ana.turno(ia, kapso)
    ia.viva, kapso.error = True, None
    await ia.ping()
    await ana.turno(ia, kapso)
    assert kapso.enviados and not any("quedó anotado" in e for e in kapso.enviados)


def test_un_mensaje_mal_armado_no_se_reintenta() -> None:
    assert not is_retryable(ChannelSendError("x", status_code=400))


async def test_recupera_del_historial_solo_lo_que_no_llego(ana: Cliente) -> None:
    ahora = datetime.now(UTC)
    perdido = ana.mensaje("quiero una", cuando=ahora - timedelta(hours=1))
    reciente = ana.mensaje("recién", cuando=ahora)
    viejo = ana.mensaje("de ayer", cuando=ahora - timedelta(hours=30))
    propio = ana.mensaje("nuestro", cuando=ahora - timedelta(hours=1))
    propio["kapso"]["direction"] = "outbound"
    paginas = {None: ([perdido, reciente], "x"), "x": ([viejo, propio], None)}

    def responder(req: httpx.Request) -> httpx.Response:
        datos, sigue = paginas[req.url.params.get("after")]
        return httpx.Response(200, json={"data": datos, "paging": {"next": sigue}})

    ajustes = AJUSTES.model_copy(update={"nova_default_tenant_id": ana.tenant})
    async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as http:
        desde = ahora - timedelta(hours=23)
        assert await recuperar_entrantes(ajustes, desde=desde, http=http) == 1
        assert await recuperar_entrantes(ajustes, desde=desde, http=http) == 0
    filas = await ana.sql("SELECT text_body, status FROM inbox_messages WHERE tenant_id = %s")
    assert [(f["text_body"], f["status"]) for f in filas] == [("quiero una", "pending")]


async def test_el_gateway_se_corta_solo_y_vuelve() -> None:
    class Mensajes:
        viva = False

        async def create(self, **_: Any) -> Any:
            if not self.viva:
                raise anthropic.APIConnectionError(request=httpx.Request("POST", "http://x"))
            return SimpleNamespace()

    class Falso:
        messages = Mensajes()

        def with_options(self, **_: Any) -> Any:
            return self

    gateway = AnthropicGateway(AJUSTES, claude=Falso())  # type: ignore[arg-type]
    assert not await gateway.ping()
    Falso.messages.viva = True
    with pytest.raises(RuntimeError):  # todavía cortado: no se espera a la IA
        await gateway.tool_turn(system=[], messages=[], tools=[])
    assert await gateway.ping()
    await gateway.tool_turn(system=[], messages=[], tools=[])


class DosIAs:
    """Cuenta qué modelo se pidió; `malos` son los que no contestan."""

    def __init__(self, *malos: str) -> None:
        self.malos, self.pedidos = set(malos), list[str]()
        self.messages = self

    async def create(self, *, model: str, **_: Any) -> Any:
        self.pedidos.append(model)
        if model in self.malos:
            raise anthropic.APITimeoutError(request=httpx.Request("POST", "http://x"))
        return SimpleNamespace(de=model)

    def with_options(self, **_: Any) -> Any:
        return self


async def test_la_segunda_cuenta_contesta_en_su_direccion_y_con_su_clave() -> None:
    """Dos servidores de verdad: el principal sin saldo y el de respaldo en otra dirección."""
    pedidos: list[tuple[str, str, str]] = []

    async def atender(lector: asyncio.StreamReader, salida: asyncio.StreamWriter) -> None:
        cabeza = (await lector.readuntil(b"\r\n\r\n")).decode().lower()
        campos = dict(x.split(": ", 1) for x in cabeza.split("\r\n")[1:] if ": " in x)
        cuerpo = json.loads(await lector.readexactly(int(campos["content-length"])))
        pedidos.append((campos["host"], campos["authorization"], cuerpo["model"]))
        bien = campos["host"].endswith(str(puertos[1]))
        datos = json.dumps(
            {
                "id": "m",
                "type": "message",
                "role": "assistant",
                "model": cuerpo["model"],
                "content": [{"type": "text", "text": "hola"}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }
            if bien
            else {"type": "error", "error": {"type": "authentication_error", "message": "x"}}
        ).encode()
        estado = b"200 OK" if bien else b"401 Unauthorized"
        salida.write(
            b"HTTP/1.1 " + estado + b"\r\ncontent-type: application/json\r\nconnection: close"
            b"\r\ncontent-length: " + str(len(datos)).encode() + b"\r\n\r\n" + datos
        )
        await salida.drain()
        salida.close()

    servidores = [await asyncio.start_server(atender, "127.0.0.1", 0) for _ in range(2)]
    puertos = [s.sockets[0].getsockname()[1] for s in servidores]
    ajustes = AJUSTES.model_copy(
        update={
            "anthropic_api_key": SecretStr("clave-uno"),
            "anthropic_base_url": f"http://127.0.0.1:{puertos[0]}",
            "anthropic_api_key_respaldo": SecretStr("clave-dos"),
            "anthropic_base_url_respaldo": f"http://127.0.0.1:{puertos[1]}",
        }
    )
    models_gateway.principal_sana()
    try:
        turno = await AnthropicGateway(ajustes).tool_turn(
            system=[], messages=[{"role": "user", "content": "hola"}], tools=[]
        )
    finally:
        models_gateway.principal_sana()
        for s in servidores:
            s.close()
    assert turno.content[0].text == "hola"
    assert pedidos[0][0].endswith(str(puertos[0])) and pedidos[0][1] == "bearer clave-uno"
    assert pedidos[-1][1:] == ("bearer clave-dos", ajustes.anthropic_model_respaldo)


async def test_si_cae_la_ia_principal_contesta_la_de_respaldo() -> None:
    models_gateway.principal_sana()
    principal, otra = AJUSTES.anthropic_model, AJUSTES.anthropic_model_respaldo
    ias = DosIAs(principal)
    gateway = AnthropicGateway(AJUSTES, claude=ias)  # type: ignore[arg-type]
    pedir = {"system": [], "messages": [], "tools": []}
    assert (await gateway.tool_turn(**pedir)).de == otra
    assert (await gateway.tool_turn(**pedir)).de == otra
    assert ias.pedidos == [principal, otra, otra]  # la segunda vez no se espera a la caída
    assert await gateway.ping()  # hay quien conteste: nadie hace cola
    models_gateway.principal_sana()
    ias.malos.clear()
    assert (await gateway.tool_turn(**pedir)).de == principal
    ias.malos |= {principal, otra}
    assert not await gateway.ping()
    models_gateway.principal_sana()
