"""El agente manda el material sin preguntar, pone botones útiles y siempre empuja a comprar."""

from types import SimpleNamespace
from typing import Any

import pytest

from nova.agente import venta
from nova.arm.schemas import Producto
from nova.execution.choices import interactive_payload
from tests.test_agente_herramientas import Arm, Claude, herramienta, texto, turno

VIDEO = "https://tienda.test/video.mp4"
FOTO = "https://tienda.test/foto.jpg"
SALUDO = [{"role": "user", "content": "Hola"}, {"role": "assistant", "content": "¡Hola!"}]


class ArmDigital(Arm):
    def __init__(self, *, con_video: bool = True) -> None:
        super().__init__()
        self.catalogo = [
            Producto(
                id="tarjeta",
                nombre="Tarjeta de Navidad 3D",
                categoria="tarjetas",
                marca="",
                descripcion="Se abre como un sobre.",
                precio_bs=20.0,
                stock=100,
                precio_mayoreo_desde_unidades=0,
                atributos={},
            )
        ]
        self.con_video = con_video

    async def product_media(self, **_: Any) -> Any:
        medios = [SimpleNamespace(tipo="imagen", url=FOTO, mime="image/jpeg", texto="")]
        if self.con_video:
            medios.append(SimpleNamespace(tipo="video", url=VIDEO, mime="video/mp4", texto=""))
        return SimpleNamespace(medios=medios, demoUrl="https://tienda.test/demo")


async def test_el_primer_hola_ya_lleva_el_video_el_precio_y_la_cantidad() -> None:
    out = await turno(Claude(texto("¡Hola! Es una tarjeta que se abre.")), ArmDigital(), "Hola")
    assert out["outbound_image"]["video_url"] == VIDEO
    assert "Bs 20,00" in out["reply_text"]
    assert "?" in out["reply_text"]
    assert out["reply_buttons"] == venta.CANTIDADES


async def test_sin_video_sale_la_foto() -> None:
    out = await turno(Claude(texto("¡Hola!")), ArmDigital(con_video=False), "Hola")
    assert out["outbound_image"]["image_url"] == FOTO


async def test_si_promete_el_video_sale_aunque_no_llame_a_la_herramienta() -> None:
    out = await turno(
        Claude(texto("Le envío el video para que vea la animación completa:")),
        ArmDigital(),
        "Sí",
        transcript=SALUDO,
    )
    assert out["outbound_image"]["video_url"] == VIDEO
    assert not out["reply_text"].endswith(":")
    assert out["reply_buttons"] == venta.CANTIDADES


async def test_en_vez_de_ofrecer_el_material_lo_manda() -> None:
    out = await turno(
        Claude(texto("Dura para siempre. ¿Quiere ver alguna foto o el video también?")),
        ArmDigital(),
        "cuánto dura?",
        transcript=SALUDO,
    )
    assert out["outbound_image"]["video_url"] == VIDEO
    assert "Quiere ver" not in out["reply_text"]


async def test_si_ya_vio_el_video_no_se_repite_por_una_oferta() -> None:
    visto = [*SALUDO, {"role": "assistant", "content": "[envió un video]"}]
    out = await turno(
        Claude(texto("Sí se puede. ¿Quiere ver el video?")),
        ArmDigital(),
        "se puede personalizar?",
        transcript=visto,
    )
    assert out["outbound_image"] is None
    assert "video" not in out["reply_text"]


async def test_un_reclamo_no_recibe_empuje_ni_video() -> None:
    out = await turno(
        Claude(texto("Lamento lo ocurrido. Cuénteme qué pasó.")), ArmDigital(), "no me funciona"
    )
    assert out["outbound_image"] is None
    assert "?" not in out["reply_text"]


async def test_pedir_el_nombre_no_lleva_botones() -> None:
    out = await turno(
        Claude(texto("¡Buenísimo! ¿A nombre de quién va el pedido?\n[[Rosa|Otro]]")),
        ArmDigital(),
        "quiero 1",
        transcript=SALUDO,
    )
    assert out["reply_buttons"] == []


async def test_el_resumen_conserva_sus_propios_botones() -> None:
    out = await turno(
        Claude(herramienta("armar_pedido", items=[{"producto_id": "tarjeta", "cantidad": 1}])),
        ArmDigital(),
        "quiero 1",
        transcript=SALUDO,
    )
    assert out["reply_buttons"] == []
    assert interactive_payload(out["reply_text"])[0] == "buttons"  # type: ignore[index]


def test_las_preguntas_numeradas_no_son_una_lista_para_tocar() -> None:
    assert interactive_payload("Datos:\n\n1. ¿Cuántos quiere?\n2. ¿A nombre de quién va?") is None


def test_los_botones_nunca_son_preguntas() -> None:
    propuestos = ["¿Cuánto cuesta?", "Ver el video", "Sí, la quiero"]
    assert venta.botones("¿La lleva?", propuestos) == ["Sí, la quiero"]


@pytest.mark.parametrize(
    ("dicho", "tipo"),
    [
        ("Le muestro cómo se ve la tarjeta", "video"),
        ("Aquí tiene una foto de la tarjeta", "foto"),
        ("Le paso el QR para pagar", ""),
        ("Mándeme la foto del comprobante", ""),
        ("Le muestro el resumen", ""),
    ],
)
def test_promete_material(dicho: str, tipo: str) -> None:
    assert venta.promete_material(dicho) == tipo


@pytest.mark.parametrize(
    ("dicho", "tipo"),
    [("mandame una foto", "foto"), ("video", "video"), ("ya mandé la foto del pago", "")],
)
def test_pide_material(dicho: str, tipo: str) -> None:
    assert venta.pide_material(dicho) == tipo


async def test_nunca_pide_cantidad_y_nombre_juntos() -> None:
    out = await turno(
        Claude(texto("¡Perfecto! ¿Cuántas quiere y a nombre de quién va?")),
        ArmDigital(),
        "Quiero pagar",
        transcript=SALUDO,
    )
    assert out["reply_text"] == "¡Perfecto! ¿Cuántas quiere?"
    assert out["reply_buttons"] == venta.CANTIDADES


async def test_si_lo_piensa_se_le_invita_otra_vez() -> None:
    out = await turno(
        Claude(texto("Claro, tómese su tiempo. Quedo atento.")),
        ArmDigital(),
        "me lo pienso",
        transcript=SALUDO,
    )
    assert "atento" not in out["reply_text"]
    assert out["reply_text"].endswith("?")


def test_ofrecer_avisar_despues_no_vende() -> None:
    dicho = "Dale. ¿Te aviso yo en un rato o me escribes vos?"
    assert venta.pregunta_floja(venta.pregunta_final(dicho))
    assert venta.sin_pregunta_floja(dicho) == "Dale."
