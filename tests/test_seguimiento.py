"""Al cliente que se calla se le clasifica y se le escribe una sola vez más."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from nova.agente import venta
from nova.channel import arm_inbox_router, repository, seguimiento
from nova.channel.seguimiento import Lead, clasificar, dar_seguimiento, nota_del_lead, redactar
from nova.execution.choices import SAY_PREFIX
from nova.infra.db import get_db_connection
from nova.ops import salud_ia
from tests.test_agente_herramientas import Claude, turno
from tests.test_caidas import AJUSTES, Cliente, Kapso, ana  # noqa: F401
from tests.test_cobro_qr import ArmPorPagar, lleva_qr
from tests.test_fotos_por_tema import ArmConTemas, ArmPorPagarConTemas

TARJETA = SimpleNamespace(id="tarjeta", nombre="Tarjeta de Navidad 3D", precio_bs=20.0)
MEDIODIA = datetime(2026, 12, 23, 16, 0, tzinfo=UTC)  # 12:00 en Bolivia


class Lector:
    """La IA que clasifica, de mentira."""

    def __init__(self, nivel: str = "tibio", *, despues: bool = False) -> None:
        self.dice = {"nivel": nivel, "despues": despues, "motivo": "Pidió información"}
        self.veces = 0
        self.al_leer: Any = None

    async def chat(self, *_: Any, **__: Any) -> Any:
        self.veces += 1
        if self.al_leer:
            await self.al_leer()
        return SimpleNamespace(content=json.dumps(self.dice))


def dijo(*partes: str) -> list[dict[str, str]]:
    return [
        {"role": "user" if n % 2 == 0 else "assistant", "content": p} for n, p in enumerate(partes)
    ]


def pedido(pago: str) -> list[Any]:
    item = SimpleNamespace(productoId="tarjeta", nombre="Tarjeta", cantidad=1)
    return [
        SimpleNamespace(
            codigo="P-0002", total_bs=20.0, pedidoEstado="creado", pagoEstado=pago, items=[item]
        )
    ]


@pytest.mark.parametrize(
    ("charla", "pedidos", "puntos", "nivel"),
    [
        (dijo("Hola", "¿Cuántas?", "No quiero ninguna"), [], 0, "frio"),
        (dijo("esto es una estafa", "Lo revisamos", "Quiero 3"), [], 0, "frio"),
        (dijo("Hola"), [], 2, "frio"),
        (dijo("listo"), pedido("por_validar"), 0, "caliente"),
        (dijo("gracias"), pedido("pagado"), 0, "caliente"),
        (dijo("hola"), pedido("rechazado"), 0, "tibio"),
    ],
)
async def test_a_estos_no_se_les_escribe_y_no_hace_falta_la_ia(
    charla: Any, pedidos: Any, puntos: int, nivel: str
) -> None:
    ia = Lector("caliente")
    lead = await clasificar(ia, transcript=charla, pedidos=pedidos, puntos=puntos)
    assert (lead.nivel, lead.etapa, ia.veces) == (nivel, "cerrado", 0)


async def test_etapas_segun_donde_se_quedo() -> None:
    ia = Lector()
    assert (await clasificar(ia, transcript=dijo("info"), pedidos=[])).etapa == "interesado"
    medias = await clasificar(ia, transcript=dijo("Quiero 3"), pedidos=[])
    assert (medias.nivel, medias.etapa) == ("caliente", "a_medias")
    debe = await clasificar(ia, transcript=dijo("ok"), pedidos=pedido("pendiente"))
    assert (debe.nivel, debe.etapa, debe.codigo) == ("caliente", "por_pagar", "P-0002")


ANUNCIO = "Hola, quiero comprar la Tarjeta de Navidad 3D"


async def test_la_frase_del_anuncio_no_es_interes_del_cliente() -> None:
    ia = Lector("caliente")
    solo = await clasificar(ia, transcript=dijo(ANUNCIO), pedidos=[], anuncio={ANUNCIO})
    assert (solo.nivel, solo.etapa, ia.veces) == ("tibio", "interesado", 0)
    # Si además dijo algo suyo, eso sí cuenta.
    suyo = dijo(ANUNCIO, "¿Cuántas?", "Quiero 2")
    lead = await clasificar(ia, transcript=suyo, pedidos=[], anuncio={ANUNCIO})
    assert (lead.nivel, lead.etapa) == ("caliente", "a_medias")


async def test_una_clasificacion_rara_no_manda_nada() -> None:
    with pytest.raises(ValueError):
        await clasificar(Lector("quizas"), transcript=dijo("hola"), pedidos=[])


@pytest.mark.parametrize("trato", ["usted", "tu"])
async def test_decir_que_si_al_recordatorio_manda_el_qr(trato: str) -> None:
    lead = Lead("caliente", "", "por_pagar", codigo="P-0002", total="Bs 20,00")
    recordatorio, opciones = redactar(lead, transcript=[], producto=TARJETA, trato=trato)
    assert "Retomamos" in recordatorio and all(len(o) <= 20 for o in opciones)
    for respuesta in ("Sí", "si", "dale", opciones[0]):
        out = await turno(Claude(), ArmPorPagar(), respuesta, transcript=dijo("hola", recordatorio))
        assert lleva_qr(out), respuesta


def test_lo_que_falta_se_pregunta_y_se_entiende_la_respuesta() -> None:
    lead = Lead("caliente", "", "a_medias")
    charla = dijo("Quiero 3")
    texto, opciones = redactar(lead, transcript=charla, producto=TARJETA, trato="usted")
    assert opciones == []
    seguido = [*charla, {"role": "assistant", "content": texto}, *dijo("Lucia Prueba")]
    assert venta.datos_del_pedido(seguido) == (3, "Lucia Prueba")
    lead = Lead("tibio", "")
    texto, opciones = redactar(lead, transcript=dijo("info"), producto=TARJETA, trato="usted")
    assert "Bs 20,00" in texto and [venta.cantidad_dicha(o) for o in opciones] == [1, 2, 3]


# --- Con la base real ---


@pytest.fixture
async def eva(ana: Cliente) -> AsyncIterator[Cliente]:  # noqa: F811
    """Pidió información, el agente le contestó y se calló hace tres horas."""
    salud_ia.reiniciar()
    await ana.escribe("Quiero más información")
    async with get_db_connection(AJUSTES, register_pgvector=False) as conn:
        await repository.enqueue_outbox_message(
            conn,
            tenant_id=ana.tenant,
            conversation_db_id=ana.conv,
            idempotency_key="r1",
            delivery_mode="text",
            payload={"text": "¿Cuántas le preparo?"},
        )
        await conn.commit()
    await ana.sql("UPDATE inbox_messages SET status = 'processed' WHERE tenant_id = %s")
    await ana.sql(
        "UPDATE outbox_messages SET status = 'sent', external_message_id = 'nuestro' || id "
        "WHERE tenant_id = %s"
    )
    await callada(ana, 3)
    yield ana
    await ana.sql("DELETE FROM conversation_events WHERE tenant_id = %s")


async def callada(c: Cliente, horas: float) -> None:
    cuando = MEDIODIA - timedelta(hours=horas)
    await c.sql(
        "WITH t AS (SELECT %s::text AS t), a AS (UPDATE conversations SET last_inbound_at = %s "
        "WHERE tenant_id = (SELECT t FROM t)) UPDATE outbox_messages SET created_at = %s "
        "WHERE tenant_id = (SELECT t FROM t)",
        cuando,
        cuando + timedelta(seconds=20),
    )


async def vuelta(
    c: Cliente,
    ia: Any,
    kapso: Kapso,
    *,
    arm: Any = None,
    ahora: datetime = MEDIODIA,
    en_kapso: list[dict[str, Any]] | None = None,
    estado_http: int = 200,
) -> dict[str, int]:
    def responder(_: httpx.Request) -> httpx.Response:
        return httpx.Response(estado_http, json={"data": en_kapso or [], "paging": {}})

    # Solo este cliente: otras pruebas dejan sus conversaciones en la misma base.
    original = seguimiento.candidatos

    async def suyos(*a: Any, **k: Any) -> list[dict[str, Any]]:
        return [f for f in await original(*a, **k) if f["tenant_id"] == c.tenant]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(seguimiento, "candidatos", suyos)
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as http:
            return dict(
                await dar_seguimiento(
                    AJUSTES,
                    http=http,
                    gateway=ia,
                    arm=arm or ArmConTemas(),
                    adapter=kapso,
                    ahora=ahora,
                )
            )


async def ultimo_lead(c: Cliente) -> dict[str, Any]:
    filas = await c.sql(
        "SELECT payload FROM conversation_events WHERE tenant_id = %s AND kind = 'lead' "
        "ORDER BY id DESC"
    )
    return dict(filas[0]["payload"])


@pytest.mark.integration
async def test_se_le_escribe_una_vez_con_foto_y_opciones_y_nunca_mas(eva: Cliente) -> None:
    ia, kapso = Lector(), Kapso()
    assert await vuelta(eva, ia, kapso) == {"enviado": 1}
    assert len(kapso.enviados) == 1
    fila = (await eva.salida())[-1]
    assert (fila["status"], fila["delivery_mode"]) == ("sent", "buttons")
    assert fila["payload_json"]["header_image"]["image_url"].startswith("https://t.test/")
    assert fila["payload_json"]["buttons"][0]["id"] == f"{SAY_PREFIX}Quiero 1"
    # No contestó: ni la siguiente vuelta ni la de la tarde le insisten.
    assert await vuelta(eva, ia, kapso) == {}
    assert await vuelta(eva, ia, kapso, ahora=MEDIODIA + timedelta(hours=6)) == {}
    # Volvió, conversó y se calló otra vez: se clasifica de nuevo, pero sin otro recordatorio.
    await eva.escribe("y cómo es?")
    await eva.sql("UPDATE inbox_messages SET status = 'processed' WHERE tenant_id = %s")
    await callada(eva, 3)
    assert await vuelta(eva, ia, kapso) == {"ya_tuvo": 1}
    assert len(kapso.enviados) == 1


@pytest.mark.integration
async def test_reconoce_la_frase_del_anuncio(eva: Cliente) -> None:
    async def frases() -> set[str]:
        async with get_db_connection(AJUSTES, register_pgvector=False) as conn:
            return await seguimiento.frases_de_anuncio(
                conn, tenant_id=eva.tenant, conversation_id=eva.conv
            )

    assert await frases() == set()  # una sola persona: pudo escribirlo ella
    conv, chat = eva.conv, eva.chat
    for n in range(2):
        eva.chat, eva.telefono = f"{chat}-{n}", f"5916000000{n}"
        await eva.escribe("Quiero más información")
    eva.conv, eva.chat = conv, chat
    assert await frases() == {"Quiero más información"}
    await eva.sql("DELETE FROM inbox_messages WHERE tenant_id = %s AND conversation_id <> %s", conv)
    await eva.sql(
        'UPDATE inbox_messages SET raw_payload = \'{"message": {"referral": {}}}\' '
        "WHERE tenant_id = %s"
    )
    assert await frases() == {"Quiero más información"}  # trae la marca del anuncio


@pytest.mark.integration
async def test_con_pedido_sin_pagar_retoma_el_pedido(eva: Cliente) -> None:
    kapso = Kapso()
    arm = ArmPorPagarConTemas(pago="pendiente")
    assert await vuelta(eva, Lector("caliente"), kapso, arm=arm) == {"enviado": 1}
    assert "P-0002" in kapso.enviados[0] and "comprobante" in kapso.enviados[0]
    fila = (await eva.salida())[-1]
    assert fila["payload_json"]["image_base64"] == "QUJD"  # el QR va en el mismo mensaje


@pytest.mark.integration
async def test_el_pedido_sin_pagar_tiene_su_propio_recordatorio(eva: Cliente) -> None:
    kapso, arm = Kapso(), ArmPorPagarConTemas(pago="pendiente")

    async def vuelve() -> None:
        await eva.escribe("ok")
        await eva.sql("UPDATE inbox_messages SET status = 'processed' WHERE tenant_id = %s")
        await callada(eva, 3)

    assert await vuelta(eva, Lector(), kapso) == {"enviado": 1}  # preguntó y se fue
    await vuelve()  # armó su pedido y no pagó: aunque ya tuvo uno, este es otro asunto
    assert await vuelta(eva, Lector("caliente"), kapso, arm=arm) == {"enviado": 1}
    await vuelve()  # del mismo pedido no se le insiste
    assert await vuelta(eva, Lector("caliente"), kapso, arm=arm) == {"ya_tuvo": 1}
    assert await vuelta(eva, Lector("caliente"), kapso, arm=arm) == {}
    assert len(kapso.enviados) == 2
    # Lo anotó la versión anterior, que no miraba pedidos: se revisa una vez más y sale.
    await eva.sql(
        "DELETE FROM outbox_messages WHERE tenant_id = %s AND idempotency_key LIKE %s",
        "seguimiento:%:P-0002",
    )
    await eva.sql(
        "DELETE FROM conversation_events WHERE tenant_id = %s "
        "AND payload->>'seguimiento' = 'enviado'"
    )
    await eva.sql(
        "UPDATE conversation_events SET payload = payload - 'codigo' WHERE tenant_id = %s"
    )
    assert await vuelta(eva, Lector("caliente"), kapso, arm=arm) == {"enviado": 1}
    assert await vuelta(eva, Lector("caliente"), kapso, arm=arm) == {}


@pytest.mark.integration
async def test_cuando_no_toca(eva: Cliente) -> None:
    ia, kapso = Lector(), Kapso()
    await callada(eva, 1)
    assert await vuelta(eva, ia, kapso) == {}  # todavía es pronto
    await callada(eva, 23.5)
    assert await vuelta(eva, ia, kapso) == {}  # WhatsApp ya no deja
    noche = MEDIODIA + timedelta(hours=10)
    await callada(eva, -7)
    assert await vuelta(eva, ia, kapso, ahora=noche) == {}  # 22:00
    await callada(eva, 3)
    await eva.sql("UPDATE conversations SET status = 'handoff' WHERE tenant_id = %s")
    assert await vuelta(eva, ia, kapso) == {}  # la tiene una persona
    await eva.sql("UPDATE conversations SET status = 'open' WHERE tenant_id = %s")
    await eva.sql("UPDATE outbox_messages SET author_role = 'human' WHERE tenant_id = %s")
    assert await vuelta(eva, ia, kapso) == {}  # le contestó una persona desde el panel
    assert ia.veces == 0 and kapso.enviados == []


@pytest.mark.integration
async def test_si_contestaron_desde_kapso_no_se_mete(eva: Cliente) -> None:
    ia, kapso = Lector(), Kapso()
    cuando = str(int((MEDIODIA - timedelta(hours=2)).timestamp()))
    ajeno = {
        "id": "wamid.persona",
        "timestamp": cuando,
        "kapso": {"whatsapp_conversation_id": eva.chat},
    }
    assert await vuelta(eva, ia, kapso, en_kapso=[ajeno]) == {}
    with pytest.raises(httpx.HTTPStatusError):  # sin poder comprobarlo, tampoco
        await vuelta(eva, ia, kapso, estado_http=500)
    assert kapso.enviados == []
    propio = {**ajeno, "id": (await eva.salida())[0]["external_message_id"]}
    assert await vuelta(eva, ia, kapso, en_kapso=[propio]) == {"enviado": 1}


@pytest.mark.integration
async def test_si_escribe_justo_ahora_no_se_cruza(eva: Cliente) -> None:
    ia, kapso = Lector(), Kapso()
    ia.al_leer = lambda: eva.escribe("hola, sigo aquí")
    assert await vuelta(eva, ia, kapso) == {"ocupado": 1}
    assert kapso.enviados == []


@pytest.mark.integration
async def test_al_frio_no_y_al_que_paga_manana_mas_tarde(eva: Cliente) -> None:
    kapso = Kapso()
    assert await vuelta(eva, Lector(despues=True), kapso) == {"despues": 1}
    assert await vuelta(eva, Lector(despues=True), kapso) == {}
    assert kapso.enviados == []
    await callada(eva, 20.5)
    assert await vuelta(eva, Lector(despues=True), kapso) == {"enviado": 1}
    await eva.sql("DELETE FROM outbox_messages WHERE tenant_id = %s AND idempotency_key <> 'r1'")
    await eva.sql("DELETE FROM conversation_events WHERE tenant_id = %s")
    assert await vuelta(eva, Lector("frio"), kapso) == {"no": 1}
    assert len(kapso.enviados) == 1


@pytest.mark.integration
async def test_si_la_ia_falla_se_mira_despues(eva: Cliente) -> None:
    kapso = Kapso()
    assert await vuelta(eva, Lector("???"), kapso) == {"fallo": 1}
    assert await vuelta(eva, Lector(), kapso) == {"enviado": 1}


@pytest.mark.integration
async def test_el_panel_muestra_la_clasificacion(eva: Cliente) -> None:
    async with get_db_connection(AJUSTES, register_pgvector=False) as conn:
        assert await nota_del_lead(conn, tenant_id=eva.tenant, conversation_id=eva.conv) is None
        await vuelta(eva, Lector(), Kapso())
        nota = await nota_del_lead(conn, tenant_id=eva.tenant, conversation_id=eva.conv)
    assert nota is not None and nota["autor"] == "sistema"
    assert "Tibio" in nota["texto"] and "recordatorio" in nota["texto"]
    assert (await ultimo_lead(eva))["seguimiento"] == "enviado"


@pytest.mark.integration
async def test_la_lista_de_chats_dice_el_nivel(eva: Cliente, monkeypatch: Any) -> None:
    async def firmada(_: Any) -> tuple[str, bytes]:
        return eva.tenant, b""

    monkeypatch.setattr(arm_inbox_router, "_verificar_peticion", firmada)
    monkeypatch.setattr(arm_inbox_router, "get_settings", lambda: AJUSTES)
    pedir: Any = arm_inbox_router.listar_conversaciones
    antes = (await pedir(None, estado="", q="", limite=50))["conversaciones"][0]
    assert (antes["nivel"], antes["seguimiento"]) == (None, None)
    assert antes["recordatorio"]["enviadoEn"] is None and not antes["recordatorio"]["silenciado"]
    await vuelta(eva, Lector("caliente"), Kapso())
    chat = (await pedir(None, estado="", q="", limite=50))["conversaciones"][0]
    assert (chat["nivel"], chat["seguimiento"]) == ("caliente", "enviado")
    assert chat["recordatorio"]["enviadoEn"] and chat["recordatorio"]["proximoEn"] is None


@pytest.mark.parametrize(
    ("escribio", "lead", "sale"),
    [
        ("10:00", None, "24 12:00"),
        ("20:00", None, "25 08:00"),  # a las 22:00 ya no se escribe
        ("03:00", None, "24 08:00"),
        ("10:00", {"ultimo": 7, "seguimiento": "enviado"}, None),
        ("10:00", {"ultimo": 6, "seguimiento": "enviado"}, "24 12:00"),  # escribió después
        ("14:00", {"ultimo": 7, "seguimiento": "despues"}, "25 10:00"),
    ],
)
def test_el_panel_dice_a_que_hora_sale(escribio: str, lead: Any, sale: str | None) -> None:
    cuando = datetime.fromisoformat(f"2026-12-24T{escribio}:00-04:00")
    toca = seguimiento.proxima_hora(AJUSTES, ultimo_cliente=cuando, lead=lead, ultimo=7)
    assert (toca and f"{toca.astimezone(seguimiento.ZONA):%d %H:%M}") == sale


async def a_mano(c: Cliente, kapso: Kapso, clave: str, **k: Any) -> str:
    def nada(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [], "paging": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(nada)) as http:
        return await seguimiento.recordar_ahora(
            AJUSTES,
            tenant_id=k.pop("tenant", c.tenant),
            conversation_id=c.conv,
            idempotencia=clave,
            http=http,
            gateway=k.pop("ia", Lector()),
            arm=ArmConTemas(),
            adapter=kapso,
            ahora=MEDIODIA,
        )


@pytest.mark.integration
async def test_enviar_ahora_desde_el_panel(eva: Cliente) -> None:
    kapso = Kapso()
    await callada(eva, 0.2)
    assert await vuelta(eva, Lector(), kapso) == {}  # todavía no le tocaba
    assert await a_mano(eva, kapso, "a", tenant="otro-negocio") == "ocupado"
    assert await a_mano(eva, kapso, "a") == "enviado"
    assert await a_mano(eva, kapso, "a") == "enviado"  # doble toque: el mismo mensaje
    assert len(kapso.enviados) == 1
    assert await a_mano(eva, kapso, "b", ia=Lector("frio")) == "no"  # dijo que no: no se envía
    await eva.sql("UPDATE conversations SET status = 'handoff' WHERE tenant_id = %s")
    assert await a_mano(eva, kapso, "c") == "ocupado"
    assert len(kapso.enviados) == 1


@pytest.mark.integration
async def test_no_recordar_se_respeta_y_se_puede_volver_atras(eva: Cliente) -> None:
    kapso = Kapso()

    async def poner(silenciado: bool, tenant: str = "") -> bool:
        async with get_db_connection(AJUSTES, register_pgvector=False) as conn:
            hecho = await seguimiento.silenciar(
                conn,
                tenant_id=tenant or eva.tenant,
                conversation_id=eva.conv,
                silenciado=silenciado,
                usuario="Dueño",
            )
            await conn.commit()
            return hecho

    assert not await poner(True, "otro-negocio")
    assert await poner(True)
    assert await vuelta(eva, Lector(), kapso) == {}
    assert await poner(False)
    assert await vuelta(eva, Lector(), kapso) == {"enviado": 1}
