"""El último mensaje de Navidad: a quién, a qué hora y una sola vez."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from nova.agente import venta
from nova.channel import saludo
from nova.channel.saludo import dar_saludo, redactar
from nova.channel.seguimiento import Lead
from tests.test_agente_herramientas import Claude, turno
from tests.test_caidas import AJUSTES, Cliente, Kapso, ana  # noqa: F401
from tests.test_cobro_qr import ArmPorPagar, lleva_qr
from tests.test_fotos_por_tema import ArmConTemas, ArmPorPagarConTemas
from tests.test_seguimiento import TARJETA, Lector, dijo, eva, ultimo_lead  # noqa: F401

LA_HORA = datetime(2026, 12, 25, 3, 40, tzinfo=UTC)  # 23:40 del 24 en Bolivia
PREVIA = LA_HORA - timedelta(hours=3, minutes=10)  # 20:30


async def callada_desde(c: Cliente, cuando: datetime) -> None:
    v = "FROM (SELECT %s::text AS negocio, %s::timestamptz AS cuando) v WHERE tenant_id = v.negocio"
    await c.sql(f"UPDATE conversations SET last_inbound_at = v.cuando {v}", cuando)
    await c.sql(f"UPDATE outbox_messages SET created_at = v.cuando {v}", cuando)


async def vuelta(
    c: Cliente,
    kapso: Kapso,
    ahora: datetime,
    *,
    ia: Any = None,
    arm: Any = None,
    vistos: set[tuple[int, int]] | None = None,
    en_kapso: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    def responder(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": en_kapso or [], "paging": {}})

    original = saludo.calladas

    async def suyas(*a: Any, **k: Any) -> list[dict[str, Any]]:
        return [f for f in await original(*a, **k) if f["tenant_id"] == c.tenant]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(saludo, "calladas", suyas)
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as http:
            return dict(
                await dar_saludo(
                    AJUSTES,
                    http=http,
                    vistos=set() if vistos is None else vistos,
                    gateway=ia or Lector(),
                    arm=arm or ArmConTemas(),
                    adapter=kapso,
                    ahora=ahora,
                )
            )


def test_el_texto_es_el_aprobado() -> None:
    texto, opciones = redactar(Lead("tibio", ""), producto=TARJETA, usted=True, con_qr=True)
    assert texto == (
        "🎄 ¡Feliz Navidad! Todavía está a tiempo de sorprender a alguien: la *Tarjeta de Navidad "
        "3D* cuesta Bs 20 y le llega por este chat.\n\n¿Le preparo una?"
    )
    assert [venta.cantidad_dicha(o) for o in opciones] == [1, 2, 3]
    debe = Lead("caliente", "", "por_pagar", codigo="P-0002", total="Bs 20,00")
    texto, opciones = redactar(debe, producto=TARJETA, usted=True, con_qr=True)
    assert "P-0002" in texto and "solo falta el pago" in texto and opciones == []


async def test_si_no_hay_qr_cargado_se_ofrece_y_decir_que_si_lo_manda() -> None:
    debe = Lead("caliente", "", "por_pagar", codigo="P-0002", total="Bs 20,00")
    texto, opciones = redactar(debe, producto=TARJETA, usted=True, con_qr=False)
    for respuesta in ("Sí", opciones[0]):
        assert lleva_qr(
            await turno(Claude(), ArmPorPagar(), respuesta, transcript=dijo("hola", texto))
        )


@pytest.mark.integration
async def test_a_las_2340_y_una_sola_vez(eva: Cliente) -> None:  # noqa: F811
    kapso = Kapso()
    await callada_desde(eva, LA_HORA - timedelta(hours=10))
    for temprano in (PREVIA, LA_HORA - timedelta(minutes=1)):
        assert await vuelta(eva, kapso, temprano) == {}  # todavía se le puede escribir a la hora
    assert await vuelta(eva, kapso, LA_HORA) == {"enviado": 1}
    assert "Feliz Navidad" in kapso.enviados[0]
    fila = (await eva.salida())[-1]
    assert (fila["status"], fila["delivery_mode"]) == ("sent", "buttons")
    assert (await ultimo_lead(eva))["seguimiento"] == "enviado"
    assert await vuelta(eva, kapso, LA_HORA + timedelta(minutes=1)) == {}
    assert len(kapso.enviados) == 1


@pytest.mark.integration
async def test_a_quien_se_le_vence_antes_se_le_escribe_a_las_2030(eva: Cliente) -> None:  # noqa: F811
    kapso = Kapso()
    vence = LA_HORA - timedelta(minutes=30) - timedelta(hours=24)  # 23:10
    await callada_desde(eva, vence)
    assert await vuelta(eva, kapso, PREVIA - timedelta(minutes=1)) == {}
    assert await vuelta(eva, kapso, PREVIA) == {"enviado": 1}
    assert await vuelta(eva, kapso, LA_HORA) == {}
    assert len(kapso.enviados) == 1


@pytest.mark.integration
async def test_despues_de_medianoche_ya_no(eva: Cliente) -> None:  # noqa: F811
    kapso = Kapso()
    await callada_desde(eva, LA_HORA - timedelta(hours=5))
    assert await vuelta(eva, kapso, LA_HORA + timedelta(minutes=20)) == {}
    assert kapso.enviados == []


@pytest.mark.integration
async def test_con_pedido_sin_pagar_va_su_qr(eva: Cliente) -> None:  # noqa: F811
    kapso = Kapso()
    await callada_desde(eva, LA_HORA - timedelta(hours=5))
    arm = ArmPorPagarConTemas(pago="pendiente")
    assert await vuelta(eva, kapso, LA_HORA, arm=arm, ia=Lector("caliente")) == {"enviado": 1}
    assert "P-0002" in kapso.enviados[0]
    assert (await eva.salida())[-1]["payload_json"]["image_base64"] == "QUJD"


@pytest.mark.integration
@pytest.mark.parametrize("caso", ["frio", "rechazado"])
async def test_a_estos_no(eva: Cliente, caso: str) -> None:  # noqa: F811
    kapso, vistos = Kapso(), set()
    await callada_desde(eva, LA_HORA - timedelta(hours=5))
    es_pago = caso != "frio"
    ia = Lector("caliente" if es_pago else caso)
    arm = ArmPorPagarConTemas(pago=caso) if es_pago else None
    assert await vuelta(eva, kapso, LA_HORA, ia=ia, arm=arm, vistos=vistos) == {"no": 1}
    assert await vuelta(eva, kapso, LA_HORA, ia=ia, arm=arm, vistos=vistos) == {}
    assert kapso.enviados == []


@pytest.mark.integration
@pytest.mark.parametrize(
    ("caso", "dice"),
    [
        ("caliente", "Todavía est"),
        ("pagado", "Gracias por"),
        ("por_validar", "Ya recibimos"),
    ],
)
async def test_calientes_y_quienes_ya_compraron(eva: Cliente, caso: str, dice: str) -> None:  # noqa: F811
    kapso = Kapso()
    await callada_desde(eva, LA_HORA - timedelta(hours=5))
    arm = None if caso == "caliente" else ArmPorPagarConTemas(pago=caso)
    ia = Lector("caliente")
    assert await vuelta(eva, kapso, LA_HORA, ia=ia, arm=arm) == {"enviado": 1}
    assert dice in kapso.enviados[0]
    fila = (await eva.salida())[-1]
    assert fila["delivery_mode"] == "buttons" and "image_base64" not in fila["payload_json"]
    assert await vuelta(eva, kapso, LA_HORA + timedelta(minutes=1), ia=ia, arm=arm) == {}


def test_al_que_reclama_no_se_le_ofrece_otra() -> None:
    pagado = [SimpleNamespace(codigo="P-1", pagoEstado="pagado", pedidoEstado="completado")]
    assert saludo.compra_de(Lead("frio", "", etapa="cerrado"), pagado) == ""
    assert saludo.compra_de(Lead("caliente", "", etapa="cerrado"), pagado) == "compro"


@pytest.mark.integration
async def test_pago_despues_de_clasificado_ya_no_se_le_cobra(eva: Cliente) -> None:  # noqa: F811
    """La etiqueta vieja decía «sin pagar», pero los pedidos se miran en el momento."""
    kapso, ia = Kapso(), Lector()
    ultimo = (await eva.sql("SELECT max(id) AS m FROM inbox_messages WHERE tenant_id = %s"))[0]["m"]
    await eva.sql(
        "INSERT INTO conversation_events (tenant_id, conversation_id, kind, payload) "
        "SELECT c.tenant_id, c.id, 'lead', jsonb_build_object('nivel', 'caliente', 'etapa', "
        "'por_pagar', 'motivo', '', 'seguimiento', 'enviado', 'ultimo', v.ultimo) "
        "FROM conversations c, (SELECT %s::text AS negocio, %s::bigint AS ultimo) v "
        "WHERE c.tenant_id = v.negocio",
        ultimo,
    )
    await callada_desde(eva, LA_HORA - timedelta(hours=5))
    pagado = ArmPorPagarConTemas(pago="pagado")
    assert await vuelta(eva, kapso, LA_HORA, ia=ia, arm=pagado) == {"enviado": 1}
    assert "Gracias por" in kapso.enviados[0] and "falta el pago" not in kapso.enviados[0]
    assert ia.veces == 0  # no hizo falta volver a leer la charla


@pytest.mark.integration
async def test_no_se_mete_donde_no_debe(eva: Cliente) -> None:  # noqa: F811
    kapso = Kapso()
    await callada_desde(eva, LA_HORA - timedelta(minutes=10))
    assert await vuelta(eva, kapso, LA_HORA) == {}  # está conversando
    await callada_desde(eva, LA_HORA - timedelta(hours=5))
    await eva.sql("UPDATE conversations SET status = 'handoff' WHERE tenant_id = %s")
    assert await vuelta(eva, kapso, LA_HORA) == {}  # espera a una persona
    await eva.sql("UPDATE conversations SET status = 'open' WHERE tenant_id = %s")
    ajeno = {
        "id": "wamid.persona",
        "timestamp": str(int((LA_HORA - timedelta(hours=1)).timestamp())),
        "kapso": {"whatsapp_conversation_id": eva.chat},
    }
    assert await vuelta(eva, kapso, LA_HORA, en_kapso=[ajeno]) == {}  # le contestaron desde Kapso
    ia = Lector()
    ia.al_leer = lambda: eva.escribe("hola, sigo aquí")
    assert await vuelta(eva, kapso, LA_HORA, ia=ia) == {"ocupado": 1}
    assert kapso.enviados == []


@pytest.mark.integration
async def test_no_se_pega_al_recordatorio_de_hace_un_rato(eva: Cliente) -> None:  # noqa: F811
    kapso = Kapso()
    await callada_desde(eva, LA_HORA - timedelta(hours=5))
    await eva.sql(
        "UPDATE outbox_messages SET idempotency_key = 'seguimiento:x', created_at = v.cuando "
        "FROM (SELECT %s::text AS negocio, %s::timestamptz AS cuando) v "
        "WHERE tenant_id = v.negocio",
        LA_HORA - timedelta(minutes=50),
    )
    assert await vuelta(eva, kapso, LA_HORA) == {}
    assert await vuelta(eva, kapso, LA_HORA + timedelta(minutes=11)) == {"enviado": 1}


def test_el_panel_sabe_a_que_hora_sale() -> None:
    def hora(
        escribio: datetime, *, ahora: datetime = PREVIA + timedelta(hours=1), **k: Any
    ) -> datetime | None:
        datos: dict[str, Any] = {"lead": None, "ultimo": 7, "ultimo_aviso": None, **k}
        return saludo.hora_del_saludo(AJUSTES, ultimo_cliente=escribio, ahora=ahora, **datos)

    minutos = timedelta(minutes=1)
    assert hora(LA_HORA - timedelta(hours=10)) == LA_HORA
    assert hora(LA_HORA - 20 * minutos) == LA_HORA + 10 * minutos  # entró a las 23:20
    assert hora(LA_HORA - 5 * minutos) is None  # no llega antes de la medianoche
    assert hora(LA_HORA - timedelta(hours=24, minutes=30), ahora=PREVIA) == PREVIA
    assert hora(LA_HORA - timedelta(hours=30)) is None  # WhatsApp ya no deja escribirle
    assert hora(LA_HORA - timedelta(hours=10), ahora=LA_HORA + 20 * minutos) is None
    aviso = LA_HORA - 50 * minutos
    assert hora(LA_HORA - timedelta(hours=10), ultimo_aviso=aviso) == LA_HORA + 10 * minutos
    cerrado = {"nivel": "frio", "etapa": "cerrado", "ultimo": 7}
    assert hora(LA_HORA - timedelta(hours=10), lead=cerrado) is None
    assert hora(LA_HORA - timedelta(hours=10), lead={**cerrado, "ultimo": 6}) == LA_HORA
    assert hora(LA_HORA - timedelta(hours=10), lead={**cerrado, "nivel": "caliente"}) == LA_HORA
