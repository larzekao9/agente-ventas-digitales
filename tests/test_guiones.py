"""Los cinco puntos de PROPUESTA-VENTAS.md, con frases de clientes reales (24-dic)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from nova.agente import guiones, venta
from nova.arm.client import ArmApiError
from nova.arm.schemas import Hallazgo
from nova.channel import arm_events_router, repository
from nova.infra.db import get_db_connection
from tests.test_agente_herramientas import AJUSTES as AJUSTES_TURNO
from tests.test_agente_herramientas import Claude, texto, turno
from tests.test_caidas import AJUSTES, Cliente, ana  # noqa: F401
from tests.test_cobro_de_una import ArmConQr, charla
from tests.test_cobro_qr import ArmPorPagar
from tests.test_venta_insistente import VIDEO, ArmDigital

DEVUELVE = "Si el acceso todavía no se usó, se devuelve el total. Si ya se usó, lo revisamos."
APERTURA = charla("Hola", "¡Hola! Bienvenido a *Cerquita* 🎄\n\n¿Cuántas le preparo?")


class ArmTienda(ArmConQr):
    """Como en la tienda de verdad: el QR con su titular y la política publicada."""

    def __init__(self, politica: str = DEVUELVE) -> None:
        super().__init__()
        self.politica = politica
        self.info = {
            **self.info,
            "nombre": "Cerquita",
            "metodosPago": [
                {"tipo": "qr", "nombre": "Pago con QR", "detalle": "QR a nombre de ANA PRUEBA"}
            ],
        }

    async def search_policies(self, **_: Any) -> list[Hallazgo]:
        return (
            [Hallazgo(id=1, fuenteId=1, titulo="Reembolsos", texto=self.politica, puntaje=1)]
            if self.politica
            else []
        )


# --- 1. Apertura única ---


@pytest.mark.parametrize(
    "dicho",
    [
        "¡Hola! Quiero más información",
        "¡Hola! Me gustaría conseguir más información sobre esto.",
        "¡Hola! Quiero. más información",
        "Hola, quiero comprar la Tarjeta de Navidad 3D",
        "buenos dias",
        "Me interesa",
        "Precio",
        ".",
    ],
)
async def test_la_apertura_es_siempre_la_misma_y_no_usa_la_ia(dicho: str) -> None:
    claude = Claude()
    out = await turno(claude, ArmTienda(), dicho)
    assert claude.vueltas == 0
    assert out["outbound_image"]["video_url"] == VIDEO
    assert out["reply_text"] == (
        "¡Hola! Bienvenido a *Cerquita* 🎄\n\n"
        "Esta es la *Tarjeta de Navidad 3D*: se abre como un sobre, con música, sus fotos y su "
        "carta 💌\n\n💰 *Bs 20*, pago único. Quien la recibe solo toca un enlace.\n"
        "👀 Ver la demo: https://tienda.test/demo\n\n¿Cuántas le preparo?"
    )
    assert out["reply_buttons"] == venta.CANTIDADES


@pytest.mark.parametrize(
    "dicho",
    ["¿Hacen envíos a Tarija?", "Hola cuánto demora", "quiero algo para mi mamá", "Que vendes"],
)
def test_si_pregunta_algo_no_se_le_responde_con_la_apertura(dicho: str) -> None:
    assert not guiones.es_entrada_generica(dicho)


# --- 2. Sin preguntar el nombre ---


async def con_perfil(arm: Any, dicho: str, perfil: str | None, antes: Any) -> dict[str, Any]:
    from nova.agente import turno_con_herramientas

    return await turno_con_herramientas(
        gateway=Claude(),
        arm=arm,
        settings=AJUSTES_TURNO,
        tenant_id="t",
        resource_id="wa:+591",
        message_id="m1",
        user_input=dicho,
        transcript=antes,
        related_past=[],
        customer_context="",
        topic_state=None,
        nombre_perfil=perfil,
    )


async def test_quiero_uno_sale_con_el_qr_y_el_nombre_de_su_whatsapp() -> None:
    arm = ArmTienda()
    out = await con_perfil(arm, "Quiero 1", "✨ mariela 🌸", APERTURA)
    assert [(c["items"], c["nombre_cliente"]) for c in arm.creados] == [
        ([("tarjeta", 1)], "Mariela")
    ]
    assert out["outbound_image"]["image_base64"] == "QUJD"
    assert "👤 Mariela" in out["reply_text"]


async def test_sin_nombre_en_el_perfil_igual_se_cobra() -> None:
    arm = ArmTienda()
    out = await con_perfil(arm, "Quiero 2", '"_"', APERTURA)
    assert arm.creados[0]["items"] == [("tarjeta", 2)]
    assert "👤" not in out["reply_text"] and out["outbound_image"]["image_base64"] == "QUJD"


async def test_quien_entra_diciendo_cuantas_tambien_recibe_su_qr() -> None:
    arm = ArmTienda()
    out = await con_perfil(arm, "Quiero 1", "Iván", [])
    assert out["reply_text"].startswith("¡Hola! Bienvenido a *Cerquita* 🎄 ¡Listo!")
    assert arm.creados


@pytest.mark.parametrize(
    ("crudo", "limpio"),
    [
        ("💚 F U L 🤍", "F U L"),
        ("jailmito360", "Jailmito"),
        ("Lili M.Pereira A.🐾", "Lili M.Pereira A"),
        ('"_"', ""),
        ("JR", ""),
        ("+591 70000000", ""),
        (None, ""),
    ],
)
def test_nombre_de_perfil(crudo: str | None, limpio: str) -> None:
    assert guiones.nombre_de_perfil(crudo) == limpio


async def test_pide_el_qr_sin_haber_dicho_cuantas() -> None:
    arm = ArmTienda()
    out = await turno(Claude(), arm, "Aceptan pagos x QR ?", transcript=APERTURA)
    assert not arm.creados
    assert out["reply_text"].endswith("¿Cuántas le preparo?")
    # Ya las había dicho (caso real: «Quiero 1» → «QR»): sale con su pedido.
    antes = [*APERTURA, *charla("Quiero 2", "¡Perfecto!\n\n¿A nombre de quién va el pedido?")]
    out = await turno(Claude(), arm, "QR", transcript=antes)
    assert arm.creados[0]["items"] == [("tarjeta", 2)]


async def test_volver_a_tocar_el_boton_no_duplica_el_pedido() -> None:
    out = await turno(Claude(), ArmPorPagar(), "Quiero 1", transcript=APERTURA)
    assert out["outbound_image"]["image_base64"] == "QUJD" and "P-0002" in out["reply_text"]
    assert out["commerce_action"] == ""


class ArmCambia(ArmPorPagar):
    """Un pedido P-0002 de una tarjeta, sin pagar, que se puede cambiar."""

    def __init__(self, *, falla: bool = False) -> None:
        super().__init__(pago="pendiente")
        self.falla, self.cambios = falla, []

    async def modify_order(self, **kw: Any) -> Any:
        if self.falla:
            raise ArmApiError(status_code=409, codigo="conflicto", message="no se pudo")
        self.cambios.append((kw["order_code"], kw["set_quantities"]))
        n = kw["set_quantities"][0][1]
        item = SimpleNamespace(nombre="Tarjeta de Navidad 3D", cantidad=n)
        pedido = SimpleNamespace(
            codigo="P-0002", items=[item], total_bs=20.0 * n, subtotal_bs=20.0 * n
        )
        return SimpleNamespace(pedido=pedido, cambios=[])


@pytest.mark.parametrize(
    "dicho", ["Quiero 3", "mejor 3", "mejor que sean 3", "ponle 3", "agrégale dos más", "2 más"]
)
async def test_cambiar_de_1_a_3_cambia_el_pedido_y_el_total(dicho: str) -> None:
    # Caso real (P-0021, 24-dic): «3 tarjetas quedan listas» y el pedido seguía en Bs 20.
    arm, claude = ArmCambia(), Claude()
    out = await turno(claude, arm, dicho, transcript=APERTURA)
    assert arm.cambios == [("P-0002", [("tarjeta", 3)])] and claude.vueltas == 0
    assert "3 × Tarjeta" in out["reply_text"] and "Bs 60,00" in out["reply_text"]
    assert "Bs 20,00" not in out["reply_text"]
    assert out["outbound_image"]["image_base64"] == "QUJD"


async def test_si_no_se_pudo_cambiar_no_se_dice_que_si() -> None:
    malo = texto("¡Claro! 3 tarjetas quedan listas para Familia Chino.")
    out = await turno(Claude(malo, malo), ArmCambia(falla=True), "Quiero 3", transcript=APERTURA)
    assert "quedan listas" not in out["reply_text"]
    assert "todavía no cambié su pedido" in out["reply_text"]


@pytest.mark.parametrize(
    ("dicho", "queda"),
    [
        ("mejor ponle 2", 2),
        ("agrégale una más", 4),
        ("ponme 2 más", 5),
        ("cámbialo a 5", 5),
        ("solo una", 1),
        ("Quiero 1", 1),
        ("ok", 0),
        ("está más caro", 0),
        ("en 2 horas pago", 0),
    ],
)
def test_cuantas_quedan_en_su_pedido(dicho: str, queda: int) -> None:
    assert venta.cantidad_nueva(dicho, 3) == queda


@pytest.mark.parametrize(
    ("dicho", "n"),
    [
        ("¡Claro! 3 tarjetas quedan listas", 3),
        ("Listo, ahora son *dos tarjetas*", 2),
        ("¿Le preparo 3 tarjetas?", 0),
        ("Cada tarjeta lleva 3 fotos", 0),
    ],
)
def test_dice_que_quedan(dicho: str, n: int) -> None:
    assert venta.dice_que_quedan(dicho) == n


@pytest.mark.parametrize("dicho", ["5", "Quiero 1"])
async def test_con_el_pago_en_revision_un_numero_no_arma_otro_pedido(dicho: str) -> None:
    arm = ArmPorPagar(pago="por_validar")
    await turno(Claude(texto("Lo estamos revisando.")), arm, dicho, transcript=APERTURA)
    assert not arm.creados


# --- 3. Confianza junto al QR ---


async def test_junto_al_qr_dice_a_nombre_de_quien_sale_y_que_se_devuelve() -> None:
    out = await turno(Claude(), ArmTienda(), "Quiero 1", transcript=APERTURA)
    assert out["reply_text"].endswith(
        "🔒 El QR sale a nombre de *ANA PRUEBA*, de Cerquita: verifíquelo antes de pagar. "
        "Si todavía no usó su tarjeta, le devolvemos el total."
    )


@pytest.mark.parametrize("politica", ["", "No hay devoluciones."])
async def test_no_promete_devolver_si_la_politica_no_lo_dice(politica: str) -> None:
    out = await turno(Claude(), ArmTienda(politica), "Quiero 1", transcript=APERTURA)
    assert out["reply_text"].count("ANA PRUEBA") == 1 and "devolvemos" not in out["reply_text"]


# --- 4. Dudas ---


@pytest.mark.parametrize(
    ("dicho", "clave"),
    [
        ("Es confiable disculpe", "confianza"),
        ("Es k no confío", "confianza"),
        ("no es estafa? es seguro?", "confianza"),
        ("esto es una estafa", ""),
        ("está caro", "caro"),
        ("me manda la carta?", ""),
        ("No tengo saldo pues que hago", "saldo"),
        ("lo hare mas tarde", "saldo"),
        ("me llega mañana?", ""),
        ("Lo voy a pensar", "pensarlo"),
        ("Para mí enamorada", "persona"),
        ("Mi esposo", "persona"),
        ("para mi mamá que falleció", ""),
        ("Quiero 1", ""),
        ("para mi mamá quiero 2", ""),
    ],
)
def test_reconoce_la_duda(dicho: str, clave: str) -> None:
    assert guiones.que_duda(dicho) == clave


async def test_es_confiable_se_contesta_con_razones_y_una_sola_vez() -> None:
    claude = Claude()
    out = await turno(claude, ArmTienda(), "Es confiable disculpe", transcript=APERTURA)
    assert claude.vueltas == 0
    assert "ANA PRUEBA" in out["reply_text"] and "devuelve el total" in out["reply_text"]
    assert out["reply_buttons"] == ["Quiero 1", "Quiero 2"]
    antes = [*APERTURA, *charla("Es confiable?", out["reply_text"])]
    out = await turno(claude, ArmTienda(), "Es k no confío", transcript=antes)
    assert claude.vueltas == 0 and "una persona del equipo" in out["reply_text"]
    # Y si dice que sí, se le avisa a alguien de verdad.
    antes += charla("Es k no confío", out["reply_text"])
    assert (await turno(claude, ArmTienda(), "Sí", transcript=antes))["handoff_requested"]
    # La tercera vez conversa la IA.
    claude = Claude(texto("Con gusto le aclaro lo que necesite."))
    await turno(claude, ArmTienda(), "no confio", transcript=antes)
    assert claude.vueltas == 1


@pytest.mark.parametrize("trato", [True, False])
@pytest.mark.parametrize("pedido", [True, False])
@pytest.mark.parametrize(
    ("clave", "dicho"),
    [("confianza", ""), ("caro", ""), ("saldo", ""), ("pensarlo", ""), ("persona", "Mi mamá")],
)
def test_las_respuestas_son_cortas_y_los_botones_caben(
    clave: str, dicho: str, trato: bool, pedido: bool
) -> None:
    dicho_, botones = guiones.resolver_duda(
        clave,
        dicho,
        usted=trato,
        monto=20,
        titular="ANA PRUEBA",
        devuelve=True,
        con_pedido=pedido,
    )
    assert len(dicho_) <= 230 and dicho_.count("?") <= 1
    assert len(botones) <= 3 and all(len(b) <= 20 for b in botones)
    assert not venta.promete_fiado(dicho_)


async def test_no_tengo_saldo_y_despues_dice_que_si() -> None:
    arm = ArmTienda()
    out = await turno(Claude(), arm, "no tengo saldo", transcript=APERTURA)
    assert "3 días" in out["reply_text"] and not arm.creados
    antes = [*APERTURA, *charla("no tengo saldo", out["reply_text"])]
    await turno(Claude(), arm, "Sí, guárdemela", transcript=antes)
    assert arm.creados[0]["items"] == [("tarjeta", 1)]


@pytest.mark.parametrize("dicho", ["Bueno es para mariela", "La targeta es para mariela"])
async def test_decir_para_quien_con_el_pedido_hecho_no_termina_en_no_pude(dicho: str) -> None:
    out = await turno(Claude(), ArmPorPagar(), dicho, transcript=APERTURA)
    assert "no pude revisar" not in out["reply_text"] and "Solo falta el pago" in out["reply_text"]


async def test_si_la_ia_no_da_una_respuesta_valida_a_un_comentario_sigue_la_venta() -> None:
    malo = texto("Cuesta Bs 7,00 en total.")
    out = await turno(Claude(malo, malo), ArmTienda(), "Tarjetas 3D", transcript=APERTURA)
    assert "no pude revisar" not in out["reply_text"] and out["reply_text"].endswith("?")


@pytest.mark.parametrize("dicho", ["nada gracias", "no, muchas gracias", "Nada", "No me gusta"])
async def test_a_quien_dice_que_no_no_se_le_pregunta_cuantas(dicho: str) -> None:
    for respuesta in ("Gracias por escribirnos.\n\n¿Cuántas le preparo?", "¡Feliz Navidad!"):
        claude = Claude(texto(respuesta))
        out = await turno(claude, ArmTienda(), dicho, transcript=APERTURA)
        assert "?" not in out["reply_text"]


async def test_si_entra_preguntando_se_le_contesta_y_no_se_le_pregunta_que_busca() -> None:
    claude = Claude(
        texto("Llega por un enlace, a cualquier país.\n\n¿Qué producto tiene en mente?")
    )
    out = await turno(claude, ArmTienda(), "¿Cómo le llega a mi mamá en España?")
    assert "a cualquier país" in out["reply_text"] and "en mente" not in out["reply_text"]
    assert out["reply_text"].endswith("¿Cuántas le preparo?")


async def test_a_quien_sigue_sin_confiar_no_se_le_cobra_otra_vez() -> None:
    dicho = guiones.resolver_duda(
        "confianza", "", usted=True, monto=20, titular="X", devuelve=False, con_pedido=True
    )[0]
    antes = [*APERTURA, *charla("Es confiable?", dicho)]
    out = await turno(Claude(), ArmPorPagar(), "Es k no confío", transcript=antes)
    assert "pendiente de pago" not in out["reply_text"] and "persona" in out["reply_text"]
    antes += charla("Es k no confío", out["reply_text"])
    claude = Claude(texto("Puede ver la demo con calma."))
    out = await turno(claude, ArmPorPagar(), "no confio igual", transcript=antes)
    assert out["reply_text"] == "Puede ver la demo con calma."


async def test_si_acepta_hablar_con_una_persona_se_le_avisa_a_alguien() -> None:
    antes = [
        *APERTURA,
        *charla("no confío", "Le paso con una persona del equipo.\n\n¿La pongo en contacto?"),
    ]
    out = await turno(Claude(), ArmPorPagar(), "Sí", transcript=antes)
    assert out["handoff_requested"] and "comprobante" not in out["reply_text"]


# --- 5. Otra, una sola vez y con todo entregado ---


@pytest.mark.integration
async def test_ofrece_otra_solo_con_todo_entregado_y_una_vez(ana: Cliente) -> None:  # noqa: F811
    await ana.escribe("listo")
    arm, ahora = ArmDigital(), datetime(2026, 12, 24, 20, 0, tzinfo=UTC)

    async def ofrecer(cuando: datetime = ahora) -> int | None:
        async with get_db_connection(AJUSTES, register_pgvector=False) as conn:
            nuevo = await arm_events_router.ofrecer_otra(
                conn,
                tenant_id=ana.tenant,
                conversation_id=ana.conv,
                codigo="P-0001",
                arm=arm,
                ahora=cuando,
            )
            await conn.commit()
            return nuevo

    assert await ofrecer() is None  # no hay nada entregado
    async with get_db_connection(AJUSTES, register_pgvector=False) as conn:
        for n in (1, 2):
            await repository.enqueue_outbox_message(
                conn,
                tenant_id=ana.tenant,
                conversation_db_id=ana.conv,
                idempotency_key=f"entrega:{ana.tenant}:{n}",
                delivery_mode="entrega",
                payload={"pedido_codigo": "P-0001"},
            )
        await conn.commit()
    await ana.sql(
        "UPDATE outbox_messages SET status = 'sent' WHERE tenant_id = %s "
        "AND idempotency_key LIKE '%%:1'"
    )
    assert await ofrecer() is None  # falta el segundo enlace
    await ana.sql("UPDATE outbox_messages SET status = 'sent' WHERE tenant_id = %s")
    assert await ofrecer(ahora + timedelta(days=2)) is None  # ya pasó Navidad
    assert await ofrecer() is not None
    fila = (await ana.salida())[-1]
    assert "alguien más" in fila["payload_json"]["text"]
    assert await ofrecer() is None  # una sola vez por chat


def test_decir_que_si_a_otra_es_una_mas() -> None:
    dicho = guiones.otra_mas(20, usted=True)
    assert "Bs 20" in dicho
    assert venta.datos_del_pedido(charla("ok", dicho, "Sí")) == (1, "")


def test_el_titular_sale_de_los_datos_de_la_tienda() -> None:
    metodos = [SimpleNamespace(detalle="QR a nombre de ANA PRUEBA")]
    assert guiones.titular_del_qr(metodos) == "ANA PRUEBA"
    assert guiones.titular_del_qr([SimpleNamespace(detalle="Efectivo")]) == ""
