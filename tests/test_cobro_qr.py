"""Quien quiere pagar recibe el QR adjunto siempre, lo decida o no el modelo."""

from types import SimpleNamespace
from typing import Any

import pytest

from nova.agente import venta
from nova.orchestration.turn_service import reply_payload
from tests.test_agente_herramientas import Claude, herramienta, texto, turno
from tests.test_venta_insistente import ArmDigital

OFERTA = "Su pedido P-0002 por Bs 20,00 sigue pendiente de pago. ¿Le paso el QR para pagarlo ahora?"
COPIA = (
    "💳 *CÓMO PAGAR*\n\n1️⃣ Escanee el QR de esta imagen\n2️⃣ Escriba el total exacto de su pedido\n\n"
    + OFERTA
)


def charla(ultimo: str) -> list[dict[str, str]]:
    return [{"role": "user", "content": "Hola"}, {"role": "assistant", "content": ultimo}]


class ArmPorPagar(ArmDigital):
    def __init__(self, *, pago: str = "rechazado") -> None:
        super().__init__()
        self.pago = pago
        self.info = {
            "metodosPago": [{"tipo": "qr", "nombre": "Pago con QR", "detalle": "QR a nombre de X"}],
            "qr": {"mime": "image/png", "base64": "QUJD", "vigenteHasta": "2027-12-22"},
        }

    async def get_customer_order(self, **_: Any) -> Any:
        item = SimpleNamespace(productoId="tarjeta", nombre="Tarjeta de Navidad 3D", cantidad=1)
        return [
            SimpleNamespace(
                codigo="P-0002",
                total_bs=20.0,
                pedidoEstado="creado",
                pagoEstado=self.pago,
                situacion="",
                items=[item],
            )
        ]


def lleva_qr(out: dict[str, Any]) -> bool:
    salida = reply_payload(out["reply_text"], out)
    assert salida["delivery_mode"] == "image"
    return salida["payload"]["image_base64"] == "QUJD"


@pytest.mark.parametrize("dicho", ["Quiero pagar", "Si, pasa qr", "cómo pago?", "Pásame el QR"])
async def test_pedir_el_cobro_manda_el_qr_sin_el_modelo(dicho: str) -> None:
    claude = Claude()
    out = await turno(claude, ArmPorPagar(), dicho, transcript=charla("¡Hola!"))
    assert claude.vueltas == 0
    assert lleva_qr(out)
    assert "P-0002" in out["reply_text"] and "Bs 20,00" in out["reply_text"]
    assert "¿Le paso el QR" not in out["reply_text"]


@pytest.mark.parametrize("dicho", ["Sí", "Si", "dale", "ok"])
async def test_decir_que_si_al_qr_lo_manda(dicho: str) -> None:
    out = await turno(Claude(), ArmPorPagar(), dicho, transcript=charla(OFERTA))
    assert lleva_qr(out)


async def test_si_el_modelo_copia_el_cobro_el_qr_va_adjunto() -> None:
    out = await turno(
        Claude(texto(COPIA)), ArmPorPagar(), "y ahora qué hago", transcript=charla(OFERTA)
    )
    assert lleva_qr(out)
    assert out["reply_text"].count("CÓMO PAGAR") == 1
    assert "¿Le paso el QR" not in out["reply_text"]


async def test_si_el_modelo_pide_los_datos_no_se_duplican() -> None:
    out = await turno(
        Claude(herramienta("datos_de_pago"), texto("Aquí tiene el QR:")),
        ArmPorPagar(),
        "y ahora qué hago",
        transcript=charla("¡Hola!"),
    )
    assert lleva_qr(out)
    assert out["reply_text"].count("CÓMO PAGAR") == 1


async def test_un_si_a_otra_pregunta_no_manda_el_qr() -> None:
    claude = Claude(texto("¡Genial! Se arma en minutos."))
    out = await turno(
        claude, ArmPorPagar(), "sí", transcript=charla("¿Es para alguien de su familia?")
    )
    assert claude.vueltas == 1
    assert "image_base64" not in (out["outbound_image"] or {})


async def test_si_pero_quiere_otra_lo_atiende_el_modelo() -> None:
    claude = Claude(texto("¡Buenísimo! Le agrego otra."))
    await turno(claude, ArmPorPagar(), "sí, y quiero otra más", transcript=charla(OFERTA))
    assert claude.vueltas == 1


async def test_con_el_comprobante_en_revision_no_se_cobra_otra_vez() -> None:
    out = await turno(Claude(), ArmPorPagar(pago="por_validar"), "Sí", transcript=charla(OFERTA))
    assert out["outbound_image"] is None
    assert "está en revisión" in out["reply_text"]


@pytest.mark.parametrize(
    "dicho",
    ["ya pagué", "Porque me lo rechazas", "no quiero pagar", "cuánto cuesta?", "quiero 2"],
)
def test_no_todo_lo_del_pago_es_pedir_el_qr(dicho: str) -> None:
    assert not venta.pide_pagar(dicho)
