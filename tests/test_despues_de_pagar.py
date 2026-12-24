"""Chats reales de la tarde del 24-dic: qué pasa al pagar, «ya pagué» y cambios de cantidad."""

from types import SimpleNamespace
from typing import Any

import pytest

from nova.agente import guiones, venta
from tests.test_agente_herramientas import Claude, texto, turno
from tests.test_cobro_de_una import charla
from tests.test_cobro_qr import ArmPorPagar
from tests.test_guiones import APERTURA, ArmCambia, ArmTienda

PANEL = "https://tienda.test/panel.jpg"
CON_QR = charla("Quiero 1", "¡Listo! Con esto ya puede pagar:\n\n💳 *CÓMO PAGAR*")


class ArmConPasos(ArmCambia):
    async def product_media(self, **_: Any) -> Any:
        foto = SimpleNamespace(
            tipo="imagen", url=PANEL, mime="image/jpeg", texto="Panel: Así la armas tú"
        )
        return SimpleNamespace(medios=[foto], demoUrl="https://tienda.test/demo")


class ArmSinPedido(ArmTienda):
    product_media = ArmConPasos.product_media


@pytest.mark.parametrize(
    "dicho",
    [
        "Luego de pagar cuál es el siguiente paso",
        "Después de pagar qué pasa?",
        "y cuando pague que hago",
        "que sigue despues de que pague",
        "Una vez pagado cómo recibo la tarjeta",
        "¿Cuál es el siguiente paso?",
    ],
)
async def test_explica_que_pasa_despues_de_pagar_con_la_foto(dicho: str) -> None:
    claude = Claude()
    out = await turno(claude, ArmConPasos(), dicho, transcript=CON_QR)
    assert claude.vueltas == 0
    assert "su enlace y su PIN" in out["reply_text"]
    assert "escriba el PIN" in out["reply_text"] and "sus fotos" in out["reply_text"]
    assert "3 días" not in out["reply_text"] and "uántas" not in out["reply_text"]
    assert PANEL in str(out["outbound_image"])


async def test_sin_pedido_tambien_lo_explica_y_pregunta_cuantas() -> None:
    out = await turno(
        Claude(), ArmSinPedido(), "¿Y después de pagar qué pasa?", transcript=APERTURA
    )
    assert "su enlace y su PIN" in out["reply_text"]
    assert out["reply_text"].endswith("¿Cuántas le preparo?")
    assert out["reply_buttons"] == venta.CANTIDADES


@pytest.mark.parametrize(
    "dicho",
    [
        "Luego le pago",
        "mañana le pago",
        "cuando pague le mando el comprobante",
        "Después de pagar cuánto tarda",
        "¿Cómo pago?",
        "Quiero 1",
    ],
)
def test_no_confunde_otras_frases_con_que_sigue(dicho: str) -> None:
    assert not guiones.pregunta_que_sigue(dicho)


def test_luego_le_pago_sigue_guardando_el_pedido() -> None:
    assert guiones.que_duda("Luego le pago") == "saldo"


async def test_para_otra_persona_no_vuelve_a_preguntar_cuantas() -> None:
    dicho = "Pero quiero para otra persona, no para mamá"
    out = await turno(Claude(), ArmConPasos(), dicho, transcript=CON_QR)
    assert "es solo un ejemplo" in out["reply_text"]
    assert "uántas" not in out["reply_text"] and "solo falta el pago" in out["reply_text"]


@pytest.mark.parametrize("dicho", ["Ya lo ise", "Seguro ya te llego", "¡Que ya pague!"])
async def test_ya_pague_pide_el_comprobante_y_no_manda_otro_qr(dicho: str) -> None:
    claude = Claude()
    out = await turno(claude, ArmConPasos(), dicho, transcript=CON_QR)
    assert claude.vueltas == 0
    assert "foto del comprobante" in out["reply_text"] and "historial" in out["reply_text"]
    assert not out["outbound_image"]
    antes = [*CON_QR, *charla(dicho, out["reply_text"])]
    otra = await turno(Claude(), ArmConPasos(), "¡Que ya pague!", transcript=antes)
    assert "una persona del equipo" in otra["reply_text"]
    assert not otra["outbound_image"]


@pytest.mark.parametrize("dicho", ["todavia no pague", "cuando ya pague le aviso", "¿ya le llego?"])
def test_no_da_por_dicho_que_pago(dicho: str) -> None:
    assert not guiones.dice_que_ya_pago(dicho)


async def test_si_lo_llaman_estafa_con_numeros_no_le_cobra() -> None:
    respuesta = "Entiendo su preocupación. Puede ver la demo antes de pagar."
    out = await turno(
        Claude(texto(respuesta)), ArmConPasos(), "Seguro eres una 3st4f4", transcript=CON_QR
    )
    assert "QR para pagarlo" not in out["reply_text"]


async def test_un_numero_suelto_pregunta_antes_de_cambiar() -> None:
    arm = ArmConPasos()
    out = await turno(Claude(), arm, "3", transcript=CON_QR)
    assert "¿Lo dejo en 1 o lo cambio a 3?" in out["reply_text"]
    assert out["reply_buttons"] == ["Quiero 3", "Quiero 1"]
    assert not out["outbound_image"]
    antes = [*CON_QR, *charla("3", out["reply_text"])]
    for dicho in ("Quiero 3", "3"):
        hecho = await turno(Claude(), ArmConPasos(), dicho, transcript=antes)
        assert "*Cambié su pedido*: antes 1, ahora *3*" in hecho["reply_text"]
        assert "Total nuevo: *Bs 60,00*" in hecho["reply_text"]
    igual = await turno(Claude(), ArmConPasos(), "Quiero 1", transcript=antes)
    assert "Cambié" not in igual["reply_text"] and "CÓMO PAGAR" in igual["reply_text"]


@pytest.mark.parametrize("dicho", ["A q hora pues", "¿Cuánto tarda?", "cuando me llega"])
async def test_con_el_comprobante_en_revision_la_espera_se_contesta_con_calidez(dicho: str) -> None:
    claude = Claude()
    antes = charla("", "📩 *COMPROBANTE RECIBIDO*\n\nRecibí su comprobante de su pedido P-0002.")
    out = await turno(claude, ArmPorPagar(pago="por_validar"), dicho, transcript=antes)
    assert claude.vueltas == 0
    assert "El equipo ya tiene su comprobante" in out["reply_text"]


async def test_dice_que_pago_y_acusa_lo_ve_una_persona() -> None:
    antes = [*CON_QR, *charla("Ya lo ise", "Gracias por avisar 🙏")]
    out = await turno(Claude(), ArmConPasos(), "Seguro eres una 3st4f4", transcript=antes)
    assert "Ya le avisé a una persona del equipo" in out["reply_text"]
    assert "QR" not in out["reply_text"]
