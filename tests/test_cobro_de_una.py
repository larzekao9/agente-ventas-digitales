"""Con la cantidad y el nombre dichos, el pedido se crea y el QR sale en ese mismo mensaje."""

from typing import Any

import pytest

from nova.agente import venta
from nova.orchestration.turn_service import reply_payload
from tests.test_agente_herramientas import Claude, herramienta, texto, turno
from tests.test_venta_insistente import ArmDigital

Charla = list[dict[str, str]]


def charla(*mensajes: str) -> Charla:
    """Alterna cliente y agente, empezando por el cliente."""
    return [
        {"role": "assistant" if i % 2 else "user", "content": m} for i, m in enumerate(mensajes)
    ]


class ArmConQr(ArmDigital):
    def __init__(self) -> None:
        super().__init__()
        self.info = {
            "metodosPago": [{"tipo": "qr", "nombre": "Pago con QR", "detalle": "A nombre de X"}],
            "qr": {"mime": "image/png", "base64": "QUJD", "vigenteHasta": "2027-12-22"},
        }


CLIENTA = charla(
    "¡Hola! Quiero más información",
    "¿Para quién estás pensando en crear esta tarjeta especial?",
    "Para mi hermana y mis tres amigas",
    "¡Qué lindos detalles!\n\n¿Cuántas quieres preparar para cada una?",
    "4",
    "¡Perfecto!\n\n¿A nombre de quién va el pedido?",
)
ARMANDO = (
    "¡Listo, Lucia! *Cada tarjeta es un abrazo que llega aunque estén lejos*.\n\n"
    "Armando tu pedido de 4 tarjetas para tu hermana y tus amigas..."
)


def cobrado(out: dict[str, Any], arm: ArmDigital, cantidad: int, nombre: str) -> None:
    assert [(c["items"], c["nombre_cliente"]) for c in arm.creados] == [
        ([("tarjeta", cantidad)], nombre)
    ]
    salida = reply_payload(out["reply_text"], out)
    assert salida["payload"]["image_base64"] == "QUJD"
    assert "P-0100" in out["reply_text"] and "CÓMO PAGAR" in out["reply_text"]
    assert "uántas" not in out["reply_text"] and "Confirma" not in out["reply_text"]
    assert out["pending_cart"] is None
    assert out["commerce_action"] == "order_created"


async def test_la_clienta_recibe_el_qr_aunque_el_modelo_no_arme_nada() -> None:
    arm = ArmConQr()
    out = await turno(Claude(texto(ARMANDO)), arm, "Lucia  Prueba", transcript=CLIENTA)
    cobrado(out, arm, 4, "Lucia Prueba")


async def test_si_el_modelo_arma_el_pedido_tambien_se_cobra_de_una() -> None:
    arm = ArmConQr()
    items = [{"producto_id": "tarjeta", "cantidad": 4}]
    claude = Claude(herramienta("armar_pedido", items=items, nombre="Lucia Prueba"))
    out = await turno(claude, arm, "Lucia Prueba", transcript=CLIENTA)
    assert claude.vueltas == 1
    cobrado(out, arm, 4, "Lucia Prueba")


async def test_quien_ya_estaba_dando_vueltas_sale_con_la_ultima_cantidad() -> None:
    arm = ArmConQr()
    antes = [*CLIENTA, *charla("Lucia Prueba", ARMANDO + "\n\n¿Con cuántas empezamos?")]
    out = await turno(
        Claude(texto("Armando su pedido de 1 tarjeta...\n\n¿Cuántas quiere?")),
        arm,
        "1",
        transcript=antes,
    )
    cobrado(out, arm, 1, "Lucia Prueba")


async def test_si_falta_el_nombre_se_pide_y_no_se_dice_que_se_arma() -> None:
    arm = ArmConQr()
    falso = texto("¡Genial! Armando su pedido de 2 tarjetas...\n\n¿Cuántas quiere?")
    out = await turno(Claude(falso, falso), arm, "2", transcript=charla("Hola", "¿Cuántas quiere?"))
    assert not arm.creados
    assert "rmando" not in out["reply_text"]
    assert out["reply_text"].endswith("¿A nombre de quién va el pedido?")
    assert out["reply_text"].count("?") == 1


async def test_una_cantidad_que_puso_el_modelo_pide_confirmar() -> None:
    arm = ArmConQr()
    items = [{"producto_id": "tarjeta", "cantidad": 3}]
    claude = Claude(herramienta("armar_pedido", items=items, nombre="Rosa"))
    out = await turno(
        claude, arm, "Rosa", transcript=charla("Hola", "¿A nombre de quién va el pedido?")
    )
    assert not arm.creados
    assert "¿Confirma el pedido?" in out["reply_text"]


@pytest.mark.parametrize("dicho", ["está caro", "cuánto dura?", "no", "mejor después", "gracias"])
async def test_una_duda_en_vez_del_nombre_no_crea_pedido(dicho: str) -> None:
    arm = ArmConQr()
    respuesta = texto("Entiendo. Lleva sus fotos.\n\n¿A nombre de quién va el pedido?")
    await turno(Claude(respuesta), arm, dicho, transcript=CLIENTA)
    assert not arm.creados


async def test_despues_de_un_pedido_no_se_repite_con_la_cantidad_vieja() -> None:
    antes = [
        *CLIENTA,
        *charla("Lucia Prueba", "✅ *PEDIDO P-0100 REGISTRADO*\n\n🎁 4 × Tarjeta"),
    ]
    assert venta.datos_del_pedido(antes) == (0, "Lucia Prueba")
    assert venta.datos_del_pedido([*antes, *charla("Quiero 2")]) == (2, "Lucia Prueba")


async def test_si_el_sistema_falla_no_dice_que_hay_pedido() -> None:
    class Caido(ArmConQr):
        async def create_order(self, **_: Any) -> Any:
            from nova.arm.client import ArmUnavailableError

            raise ArmUnavailableError("sin respuesta")

    falso = texto(ARMANDO)
    out = await turno(Claude(falso, falso), Caido(), "Lucia Prueba", transcript=CLIENTA)
    assert "no pude registrar" in out["reply_text"]
    assert "rmando" not in out["reply_text"] and "REGISTRADO" not in out["reply_text"]
    assert out["pending_cart"] is None


@pytest.mark.parametrize(
    ("dicho", "n"),
    [
        ("4", 4),
        ("Quiero 2", 2),
        ("cuatro por favor", 4),
        ("solo una", 1),
        ("quiero 3 tarjetas para mis hijas", 3),
        ("Quiero 1, a nombre de Rosa", 1),
        ("quiero una información", 0),
        ("dame 5 minutos", 0),
        ("Para mi tia y mi mamá", 0),
        ("a las 4 le aviso", 0),
        ("0", 0),
    ],
)
def test_cantidad_dicha(dicho: str, n: int) -> None:
    assert venta.cantidad_dicha(dicho) == n


@pytest.mark.parametrize(
    ("dicho", "es"),
    [
        ("Lucia  Prueba", True),
        ("José Luis", True),
        ("rosa", True),
        ("mi mamá", False),
        ("esta caro", False),
        ("quiero ver", False),
        ("sí", False),
        ("Luis?", False),
        ("71234567", False),
    ],
)
def test_parece_nombre(dicho: str, es: bool) -> None:
    assert venta.parece_nombre(dicho) is es


@pytest.mark.parametrize(
    ("dicho", "arma"),
    [
        ("Armando su pedido de 1 tarjeta...", True),
        ("Su pedido ya está listo.", True),
        ("Su pedido está listo.", True),
        ("¿Le armo el pedido?", False),
        ("¿Cuántas le preparo?", False),
    ],
)
def test_dice_que_arma(dicho: str, arma: bool) -> None:
    assert venta.dice_que_arma(dicho) is arma


# Caso real (23-12-2026): dio el nombre, no se tomó, y se lo volvieron a pedir dos mensajes después.
CON_QUE_NOMBRE = charla(
    "Para mi hermana",
    "¿Cuántas tarjetas le preparo?",
    "Quiero 1",
    "¡Listo!\n\n¿Con qué nombre va el pedido? (Así queda registrado para quien la va a recibir.)",
)
VOY_A_ARMAR = (
    "¡Listo! Con 1 tarjeta para Lucia Prueba, voy a armar su pedido ahora 🎄\n\n"
    "¿Quiere ver el paso a paso de cómo se arma desde el celular antes de pagar?"
)


async def test_con_que_nombre_va_tambien_es_pedir_el_nombre() -> None:
    arm = ArmConQr()
    out = await turno(Claude(texto(VOY_A_ARMAR)), arm, "Lucia Prueba", transcript=CON_QUE_NOMBRE)
    cobrado(out, arm, 1, "Lucia Prueba")


async def test_si_anuncia_el_qr_con_todo_dicho_lo_manda() -> None:
    arm = ArmConQr()
    antes = [*CON_QUE_NOMBRE, *charla("Lucia Prueba", VOY_A_ARMAR)]
    anuncio = "Ahora le paso el QR para pagar los Bs 20,00.\n\n¿A nombre de quién va el pedido?"
    out = await turno(Claude(texto(anuncio)), arm, "Sí", transcript=antes)
    cobrado(out, arm, 1, "Lucia Prueba")


@pytest.mark.parametrize(
    ("pregunta", "pide"),
    [
        ("¿Con qué nombre va el pedido?", True),
        ("¿Qué nombre pongo en el pedido?", True),
        ("¿Me da su nombre?", True),
        ("¿Cómo te llamas?", True),
        ("¿A nombre de quién lo registro?", True),
        ("¿Qué nombre quiere que lleve la tarjeta?", False),
        ("¿Para quién la quiere preparar?", False),
    ],
)
def test_pide_nombre(pregunta: str, pide: bool) -> None:
    assert venta.pide_nombre(f"¡Perfecto!\n\n{pregunta}") is pide
