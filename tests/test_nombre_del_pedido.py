"""El pedido se crea con el nombre que el cliente vio en el último resumen."""

from typing import Any

import pytest

from tests.test_agente_herramientas import herramienta, texto
from tests.test_caidas import IA, Cliente, Kapso
from tests.test_corte_trolls import ana as ana  # noqa: PLC0414
from tests.test_fotos_por_tema import ArmConTemas

pytestmark = pytest.mark.integration
UNA = [{"producto_id": "tarjeta", "cantidad": 1}]


class ArmQueAnota(ArmConTemas):
    async def create_order(self, **kw: Any) -> Any:
        self.nombre = kw["nombre_cliente"]
        return await super().create_order(**kw)


async def _comprar(ana: Cliente, *correccion: Any) -> tuple[ArmQueAnota, Kapso]:
    arm, kapso = ArmQueAnota(), Kapso()
    for dicho, respuestas in (
        ("Quiero 1 para su mamá", [herramienta("armar_pedido", items=UNA, nombre="su mamá")]),
        ("Rosa Pérez", list(correccion)),
        ("Sí, confirmo", [herramienta("confirmar_pedido"), texto("¡Listo!")]),
    ):
        await ana.escribe(dicho)
        await ana.turno(IA(*respuestas), kapso, arm)
    return arm, kapso


async def test_corregir_el_nombre_vale_para_el_pedido(ana: Cliente) -> None:
    arm, _ = await _comprar(ana, herramienta("armar_pedido", items=UNA, nombre="Rosa Pérez"))
    assert arm.nombre == "Rosa Pérez"


async def test_un_resumen_copiado_por_el_modelo_no_vale(ana: Cliente) -> None:
    # Caso real: cambió el nombre en el texto, sin armar el pedido, y se creó con el anterior.
    copia = texto(
        "Perfecto, esto es lo que armé.\n\n🧾 *RESUMEN DE SU PEDIDO*\n\n👤 Rosa Pérez\n\n"
        "¿Confirma el pedido?"
    )
    arm, _ = await _comprar(ana, copia, herramienta("armar_pedido", items=UNA, nombre="Rosa Pérez"))
    assert arm.nombre == "Rosa Pérez"
