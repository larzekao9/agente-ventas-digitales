"""Cuando preguntan por los escenarios, la carta o cómo se arma, salen las fotos de ese tema."""

from types import SimpleNamespace
from typing import Any

import pytest

from nova.agente import venta
from nova.channel.splitting import split_payload
from nova.orchestration.turn_service import reply_payload
from tests.test_agente_herramientas import Claude, herramienta, texto, turno
from tests.test_venta_insistente import SALUDO, VIDEO, ArmDigital

TEXTOS = [
    "Todas las tarjetas",
    "Escenario: Santa Cruz",
    "Escenario: Casita de jengibre",
    "Escenario: Papá Noel",
    "Escenario: Pesebre",
    "Cómo llega: del sobre a la tarjeta abierta",
    "Panel: así la arma desde su celular",
    "Carta: usted la escribe y así la lee",
]


class ArmConTemas(ArmDigital):
    async def product_media(self, **_: Any) -> Any:
        medios = [
            SimpleNamespace(tipo="imagen", url=f"https://t.test/{n}.png", mime="image/png", texto=x)
            for n, x in enumerate(TEXTOS)
        ]
        medios.append(SimpleNamespace(tipo="video", url=VIDEO, mime="video/mp4", texto="Video"))
        return SimpleNamespace(medios=medios, demoUrl=None)


@pytest.mark.parametrize(
    ("dicho", "tema"),
    [
        ("qué escenarios son?", "escenarios"),
        ("cuáles hay", "escenarios"),
        ("Qué modelos tienen?", "escenarios"),
        ("cómo es la carta?", "carta"),
        ("dónde escribo el mensaje?", "carta"),
        ("cómo la armo?", "panel"),
        ("puedo poner mis fotos?", "panel"),
        ("se puede personalizar?", "panel"),
        ("cómo le llega?", "como_llega"),
        ("y cómo funciona", "como_llega"),
        ("cómo hago para pagar?", ""),
        ("cómo hago mi pedido", ""),
        ("Hola, quiero comprar la Tarjeta de Navidad 3D", ""),
        ("cuánto cuesta?", ""),
        ("quiero 2", ""),
        ("sí", ""),
    ],
)
def test_reconoce_de_que_quiere_ver_fotos(dicho: str, tema: str) -> None:
    assert venta.pide_tema(dicho) == tema


async def test_pregunta_por_los_escenarios_y_salen_los_cuatro() -> None:
    out = await turno(
        Claude(texto("Son cuatro. ¿Cuántas le preparo?")),
        ArmConTemas(),
        "qué escenarios son?",
        transcript=SALUDO,
    )
    nombres = [f["caption"] for f in out["outbound_image"]["fotos"]]
    assert nombres == ["Santa Cruz", "Casita de jengibre", "Papá Noel", "Pesebre"]
    salida = reply_payload(out["reply_text"], out)
    partes = split_payload(salida["delivery_mode"], salida["payload"])
    assert [m for m, _ in partes] == ["image"] * 4 + ["buttons"]
    assert partes[0][1]["image_url"] == "https://t.test/1.png"


async def test_tambien_en_el_primer_mensaje() -> None:
    out = await turno(Claude(texto("¡Hola!")), ArmConTemas(), "Hola, qué modelos tienen?")
    assert len(out["outbound_image"]["fotos"]) == 4


async def test_el_modelo_puede_pedir_el_tema() -> None:
    out = await turno(
        Claude(
            herramienta("mostrar_material", producto_id="tarjeta", tipo="foto", tema="panel"),
            texto("Se arma en minutos. ¿Cuántas le preparo?"),
        ),
        ArmConTemas(),
        "es difícil?",
        transcript=SALUDO,
    )
    assert [f["image_url"] for f in out["outbound_image"]["fotos"]] == ["https://t.test/6.png"]


async def test_sin_fotos_de_ese_tema_no_se_manda_cualquiera() -> None:
    out = await turno(
        Claude(texto("Son cuatro. ¿Cuántas le preparo?")),
        ArmDigital(),
        "qué escenarios son?",
        transcript=SALUDO,
    )
    assert "fotos" not in (out["outbound_image"] or {})


async def test_un_reclamo_no_recibe_fotos() -> None:
    out = await turno(Claude(texto("Lamento eso.")), ArmConTemas(), "no me funciona, cómo se abre?")
    assert out["outbound_image"] is None
