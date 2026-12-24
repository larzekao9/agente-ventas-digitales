"""Cuando preguntan por los escenarios, la carta o cómo se arma, salen las fotos de ese tema."""

from types import SimpleNamespace
from typing import Any

import pytest

from nova.agente import venta
from nova.channel.splitting import split_payload
from nova.orchestration.turn_service import reply_payload
from tests.test_agente_herramientas import Claude, herramienta, texto, turno
from tests.test_cobro_qr import ArmPorPagar, charla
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
        ("Y eso como sw ase", "panel"),
        ("y eso cómo se hace?", "panel"),
        ("como c hace", "panel"),
        ("cuáles son los pasos?", "panel"),
        ("no entiendo", "panel"),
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


class ArmPorPagarConTemas(ArmPorPagar):
    product_media = ArmConTemas.product_media


PASOS = "https://t.test/6.png"


@pytest.mark.parametrize("dicho", ["Y eso como sw ase", "y eso cómo se hace?"])
async def test_como_se_hace_se_contesta_con_los_pasos_y_no_con_el_qr(dicho: str) -> None:
    # Caso real: con el pedido por pagar, la respuesta salió en texto y con el QR otra vez.
    out = await turno(
        Claude(texto("Lo hace desde su celular, en 4 pasos.")),
        ArmPorPagarConTemas(),
        dicho,
        transcript=charla("¡Listo!"),
    )
    assert [f.get("image_url") for f in out["outbound_image"]["fotos"]] == [PASOS]
    assert "¿Le paso el QR para pagarlo ahora?" in out["reply_text"]


async def test_si_la_respuesta_explica_como_se_arma_va_la_foto_de_los_pasos() -> None:
    explica = texto("Usted paga, recibe un enlace y arma su tarjeta con sus fotos y carta.")
    out = await turno(
        Claude(explica), ArmPorPagarConTemas(), "a ver, y qué sigue", transcript=charla("¡Listo!")
    )
    assert [f.get("image_url") for f in out["outbound_image"]["fotos"]] == [PASOS]


async def test_sin_foto_de_pasos_se_responde_en_texto() -> None:
    out = await turno(
        Claude(texto("Lo hace desde su celular.")),
        ArmPorPagar(),
        "y eso cómo se hace?",
        transcript=charla("¡Listo!"),
    )
    assert out["outbound_image"] is None


async def test_con_el_pedido_hecho_no_se_pide_el_nombre_otra_vez() -> None:
    out = await turno(
        Claude(texto("Es muy sencillo.\n\n¿A nombre de quién va el pedido?")),
        ArmPorPagarConTemas(),
        "y eso como sw ase",
        transcript=charla("¡Listo!"),
    )
    assert "nombre de quién" not in out["reply_text"]
    assert out["reply_text"].endswith("¿Le paso el QR para pagarlo ahora?")


async def test_si_acepta_ver_como_se_arma_sale_la_foto() -> None:
    oferta = "¿Quiere ver el paso a paso de cómo se arma desde el celular antes de pagar?"
    out = await turno(
        Claude(texto("Así la arma. ¿Cuántas le preparo?")),
        ArmConTemas(),
        "Sí",
        transcript=charla(oferta),
    )
    assert [f["image_url"] for f in out["outbound_image"]["fotos"]] == ["https://t.test/6.png"]
