"""Quien quiere pagar y no sabe cómo recibe los pasos correctos; el QR devuelto no es un pago."""

from typing import Any

import pytest

from nova.agente import venta
from nova.execution.receipt_extractor import ExtractedReceipt
from tests.test_agente_herramientas import Claude, texto, turno
from tests.test_cobro_qr import ArmPorPagar, charla
from tests.test_fotos_nuevo_cerebro import FOTO_JPG, ExtractorFalso

QR_LEIDO = ExtractedReceipt(is_readable=True, amount_cents=0, recipient_name="X")
PAGO_LEIDO = ExtractedReceipt(is_readable=True, amount_cents=2000, operation_number="123")
AYUDA = venta.ayuda_para_pagar("usted", "Bs 20,00")


@pytest.mark.parametrize(
    "dicho",
    [
        "Ya pero en galería esta ese foto no quiere entrar",
        "Ya entre a galería no quiere abrir ni pegarlo",
        "Osea yono tengo QR",
        "no puedo escanear",
        "no tengo la app del banco",
        "no sé cómo pagar",
        "Ya guarde la foto y ahora que ago",
        "yo no se de esas cosas de banco",
    ],
)
async def test_si_no_logra_pagar_van_los_pasos_de_la_app(dicho: str) -> None:
    claude = Claude()
    out = await turno(claude, ArmPorPagar(), dicho, transcript=charla("¡Listo!"))
    assert claude.vueltas == 0
    assert "subir imagen" in out["reply_text"] and "Bs 20,00" in out["reply_text"]
    assert "familiar" in out["reply_text"]


async def test_a_quien_no_tiene_el_qr_se_le_manda_otra_vez() -> None:
    out = await turno(Claude(), ArmPorPagar(), "no tengo el QR", transcript=charla("¡Listo!"))
    assert out["outbound_image"]["image_base64"] == "QUJD"


async def test_si_con_los_pasos_tampoco_puede_lo_atiende_una_persona() -> None:
    arm = ArmPorPagar()
    out = await turno(Claude(), arm, "la foto no quiere entrar", transcript=charla(AYUDA))
    assert out["handoff_requested"] and len(arm.personas) == 1
    assert "persona del equipo" in out["reply_text"]


async def test_no_se_dice_que_toque_la_foto_para_pagar() -> None:
    mal = texto("*Solo toca la foto para abrirlo y pagar*. Si no, intente con otro navegador.")
    out = await turno(Claude(mal, mal), ArmPorPagar(), "y qué hago", transcript=charla("¡Listo!"))
    assert "navegador" not in out["reply_text"] and "subir imagen" in out["reply_text"]


@pytest.mark.parametrize(
    "dicho", ["ya pagué, no me llega", "cuánto demora?", "gracias", "quiero otra", "puedo mañana?"]
)
def test_otras_cosas_no_son_problemas_para_pagar(dicho: str) -> None:
    assert not venta.no_logra_pagar(dicho)


@pytest.mark.parametrize("tipo", ["qr", "comprobante"])
async def test_devolver_el_qr_no_es_un_comprobante(tipo: str) -> None:
    # Caso real: reenvió nuestro QR y quedó como pago por revisar.
    arm = ArmPorPagar()
    out = await turno(
        Claude(),
        arm,
        "",
        transcript=charla("¡Listo!"),
        foto=FOTO_JPG,
        extractor=ExtractorFalso(clasificacion=(tipo, ""), extraccion=QR_LEIDO),
    )
    assert not arm.comprobantes
    assert "todavía no es el comprobante" in out["reply_text"]
    assert "COMPROBANTE RECIBIDO" not in out["reply_text"]


async def test_un_pago_de_verdad_se_registra_igual() -> None:
    arm = ArmPorPagar()
    extractor: Any = ExtractorFalso(clasificacion=("comprobante", ""), extraccion=PAGO_LEIDO)
    out = await turno(
        Claude(), arm, "", transcript=charla("¡Listo!"), foto=FOTO_JPG, extractor=extractor
    )
    assert len(arm.comprobantes) == 1
    assert "COMPROBANTE RECIBIDO" in out["reply_text"]


@pytest.mark.parametrize("trato", ["usted", "tu"])
def test_la_ayuda_no_se_acusa_a_si_misma(trato: str) -> None:
    assert not venta.explica_mal_el_qr(venta.ayuda_para_pagar(trato, "Bs 80,00"))
    assert not venta.explica_mal_el_qr("En la app de su banco toque subir imagen y elija el QR.")


async def test_no_dice_que_recibio_un_pago_que_no_llego() -> None:
    # Con la IA real: «ya lo registramos, una persona lo va a revisar», sin comprobante.
    mal = texto("Perfecto, ya lo registramos. Una persona lo va a revisar.")
    out = await turno(Claude(mal, mal), ArmPorPagar(), "ahí está", transcript=charla("¡Listo!"))
    assert "registramos" not in out["reply_text"] and "subir imagen" in out["reply_text"]


@pytest.mark.parametrize(
    ("dicho", "es"),
    [
        ("¡Perfecto! Ya lo tengo. Una persona lo revisará y le confirmamos.", True),
        ("Recibimos su pago.", True),
        ("¡Gracias por el comprobante! Lo estoy registrando ahora mismo.", True),
        ("Cuando mande el comprobante, una persona lo revisa.", False),
        ("Su pedido ya está guardado y puede pagarlo más tarde.", False),
        ("¿Me manda la foto del comprobante?", False),
    ],
)
def test_dice_que_recibio_el_pago(dicho: str, es: bool) -> None:
    assert venta.dice_que_recibio_el_pago(dicho) is es


@pytest.mark.parametrize(
    "dicho", ["listo", "ya listo", "Ya", "ok gracias", "ahi esta", "Listo ya 👍"]
)
async def test_un_listo_no_es_un_pago(dicho: str) -> None:
    claude = Claude()
    out = await turno(claude, ArmPorPagar(), dicho, transcript=charla("¿Me manda el comprobante?"))
    assert claude.vueltas == 0
    assert out["reply_text"].startswith("¡Gracias! 😊 Cuando haya pagado")
    assert out["outbound_image"] is None


async def test_un_si_que_acepta_el_qr_lo_sigue_mandando() -> None:
    ultimo = "Mándeme el comprobante cuando pague. ¿Le paso el QR para pagarlo ahora?"
    out = await turno(Claude(), ArmPorPagar(), "ya", transcript=charla(ultimo))
    assert out["outbound_image"]["image_base64"] == "QUJD"


@pytest.mark.parametrize("dicho", ["ya pagué", "ok, y cuánto demora?", "quiero otra", "no"])
def test_lo_demas_no_es_solo_asentir(dicho: str) -> None:
    assert not venta.solo_asiente(dicho, "¿Me manda el comprobante?")
