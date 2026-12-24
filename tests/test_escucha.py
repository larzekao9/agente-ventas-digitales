"""Responde a lo que le dicen: fotos solo del producto, pagos en texto y sin repetirse.

Los mensajes de los clientes salen de charlas reales del 22 y 23 de diciembre de 2026.
"""

from typing import Any

import pytest

from nova.agente import venta
from nova.agente.cerebro import _mensajes
from tests.test_agente_herramientas import Claude, texto, turno
from tests.test_cobro_qr import ArmPorPagar, charla
from tests.test_fotos_por_tema import ArmConTemas, ArmPorPagarConTemas
from tests.test_venta_insistente import SALUDO, VIDEO

CON_QR = "1️⃣ Guarde este QR en su celular\n4️⃣ Mándeme aquí la foto del comprobante"
FOTOS_COMO_ES = ["del sobre a la tarjeta abierta", "así la arma desde su celular"]


def fotos(out: dict[str, Any]) -> list[str]:
    return [f["caption"] for f in (out["outbound_image"] or {}).get("fotos", [])]


@pytest.mark.parametrize(
    "dicho",
    [
        "cuánto cuesta?",
        "es seguro?",
        "Hay Promo por navidad?",
        "me lo pienso",
        "qué horario tienen?",
    ],
)
async def test_lo_que_no_es_del_producto_va_solo_en_texto(dicho: str) -> None:
    out = await turno(Claude(texto("Claro que sí.")), ArmConTemas(), dicho, transcript=SALUDO)
    assert out["outbound_image"] is None


@pytest.mark.parametrize(
    "dicho",
    ["Más información por favor", "Dame características", "cómo funciona?", "de qué se trata"],
)
async def test_como_es_y_como_funciona_llevan_las_dos_fotos(dicho: str) -> None:
    out = await turno(Claude(texto("Así es.")), ArmConTemas(), dicho, transcript=SALUDO)
    assert fotos(out) == FOTOS_COMO_ES


async def test_si_ya_vio_esas_fotos_se_le_explica_en_texto() -> None:
    visto = charla("\n".join(f"[envió una foto: {f}]" for f in FOTOS_COMO_ES))
    out = await turno(Claude(texto("Se arma así.")), ArmConTemas(), "cómo es?", transcript=visto)
    assert out["outbound_image"] is None


async def test_pedir_informacion_de_entrada_sigue_llevando_el_video() -> None:
    out = await turno(Claude(texto("¡Hola!")), ArmConTemas(), "¡Hola! Quiero más información")
    assert out["outbound_image"]["video_url"] == VIDEO


@pytest.mark.parametrize("dicho", ["y cuánto demora?", "me lo pienso", "es difícil?"])
async def test_con_un_pedido_sin_pagar_no_se_le_pega_el_qr_a_todo(dicho: str) -> None:
    out = await turno(
        Claude(texto("Claro que sí.")), ArmPorPagar(), dicho, transcript=charla("¡Hola!")
    )
    assert not any("image_base64" in f for f in (out["outbound_image"] or {}).get("fotos", []))
    assert out["reply_text"].endswith("¿Le paso el QR para pagarlo ahora?")


async def test_el_recordatorio_de_pago_no_va_en_mensajes_seguidos() -> None:
    antes = charla("Sí. Su pedido P-0002 por Bs 20,00 sigue pendiente de pago. ¿Le paso el QR?")
    out = await turno(Claude(texto("Es fácil.")), ArmPorPagar(), "es difícil?", transcript=antes)
    assert out["reply_text"] == "Es fácil."


@pytest.mark.parametrize(
    "dicho", ["cómo pago?", "y cómo se paga", "no entiendo", "y ahora que ago"]
)
async def test_con_el_qr_ya_enviado_como_pagar_se_explica_en_texto(dicho: str) -> None:
    out = await turno(Claude(), ArmPorPagarConTemas(), dicho, transcript=charla(CON_QR))
    assert out["outbound_image"] is None
    assert "subir imagen" in out["reply_text"]


async def test_si_pide_el_qr_se_le_manda_aunque_ya_lo_tenga() -> None:
    out = await turno(Claude(), ArmPorPagar(), "pásame el QR", transcript=charla(CON_QR))
    assert out["outbound_image"]["image_base64"] == "QUJD"


@pytest.mark.parametrize("dicho", ["Nose", "5", "ya le dije 5"])
async def test_a_quien_espera_su_pago_no_se_le_vende(dicho: str) -> None:
    out = await turno(
        Claude(texto("Una persona está revisando su pago.\n\n¿Cuántas va a querer?")),
        ArmPorPagar(pago="por_validar"),
        dicho,
        transcript=charla("¡Hola!"),
    )
    assert out["reply_text"] == "Una persona está revisando su pago."


async def test_con_un_pago_en_revision_puede_comprar_otra() -> None:
    out = await turno(
        Claude(texto("¡Buenísimo!")),
        ArmPorPagar(pago="por_validar"),
        "quiero otra tarjeta",
        transcript=charla("¡Hola!"),
    )
    assert "uántas" in out["reply_text"]


async def test_al_que_dice_que_no_no_se_le_pregunta_cuantas() -> None:
    out = await turno(
        Claude(texto("Entendido, ¡felices fiestas!\n\n¿Cuántas le preparo?")),
        ArmConTemas(),
        "No",
        transcript=SALUDO,
    )
    assert "uántas" not in out["reply_text"]


async def test_no_pregunta_cuantas_dos_mensajes_seguidos_pero_invita_con_otra_idea() -> None:
    out = await turno(
        Claude(texto("Sí, le llega por aquí.")),
        ArmConTemas(),
        "me llega por aquí?",
        transcript=charla("Cuesta Bs 20,00. ¿Cuántas le preparo?"),
    )
    assert out["reply_text"].startswith("Sí, le llega por aquí.\n\n¿")
    assert "uántas" not in out["reply_text"]


async def test_no_repite_la_misma_frase_bonita() -> None:
    frase = "*Cada tarjeta es un abrazo que llega aunque estén lejos*."
    out = await turno(
        Claude(texto(f"¡Perfecto! {frase}\n\n¿A nombre de quién va el pedido?")),
        ArmConTemas(),
        "qué bonito",
        transcript=charla(f"¡Qué lindo! {frase}\n\n¿Cuántas quiere?"),
    )
    assert "abrazo" not in out["reply_text"] and "nombre" not in out["reply_text"]
    assert out["reply_text"].endswith("?")


async def test_si_copia_su_mensaje_anterior_se_le_pide_otro() -> None:
    # «Eres una persona» → el saludo inicial completo otra vez.
    saludo = "Para la mamá o el amigo que no ve hace tiempo, es ese detalle con cariño.\n\n¿Qué ve?"
    claude = Claude(texto(saludo), texto("Soy el asistente de la tienda 😊"))
    out = await turno(claude, ArmConTemas(), "y ustedes quiénes son?", transcript=charla(saludo))
    assert claude.vueltas == 2
    assert out["reply_text"].startswith("Soy el asistente")


def test_el_precio_si_se_puede_repetir() -> None:
    dicho = "La tarjeta cuesta Bs 20,00 cada una, sin costos extra."
    assert venta.sin_lo_ya_dicho(dicho, charla(dicho)) == dicho


async def test_donde_mando_las_fotos_no_es_pagar() -> None:
    out = await turno(
        Claude(texto("Las pone usted en su tarjeta.")),
        ArmPorPagarConTemas(),
        "Y donde envío las gotos",
        transcript=charla("¡Listo!"),
    )
    assert fotos(out) == ["así la arma desde su celular"]


async def test_no_insiste_con_cuantas_si_el_modelo_tambien_lo_repite() -> None:
    antes = charla("Tiene 4 diseños.\n\n¿Cuántas va a querer?")
    out = await turno(
        Claude(texto("Es bien sencillo.\n\n¿Cuántas quiere?")),
        ArmConTemas(),
        "es muy dificil?",
        transcript=antes,
    )
    assert out["reply_text"].startswith("Es bien sencillo.\n\n¿")
    assert "uántas" not in out["reply_text"]


async def test_quien_se_siente_estafado_pasa_a_una_persona() -> None:
    arm = ArmPorPagar(pago="por_validar")
    out = await turno(
        Claude(),
        arm,
        "yo ya le pagué y dónde están mis tarjetas, sea serio",
        transcript=charla("¡Hola!"),
    )
    assert out["handoff_requested"] and len(arm.personas) == 1
    assert "P-0002" in out["reply_text"] and "Entiendo su preocupación" in out["reply_text"]


async def test_un_no_se_despide_sin_preguntas() -> None:
    out = await turno(
        Claude(texto("Entiendo, felices fiestas. ¿Para quién lo quiere?")),
        ArmConTemas(),
        "no",
        transcript=SALUDO,
    )
    assert out["reply_text"] == "Entiendo, felices fiestas."


@pytest.mark.parametrize("dicho", ["Ya está", "yo ya le transferí", "dónde están mis tarjetas"])
async def test_se_le_dice_en_que_va_su_pago(dicho: str) -> None:
    out = await turno(Claude(), ArmPorPagar(pago="por_validar"), dicho, transcript=charla("¡Hola!"))
    assert "comprobante del pedido P-0002 y está en revisión" in out["reply_text"]
    assert not out["handoff_requested"]


async def test_si_lo_piensa_no_se_le_manda_otra_vez_el_video() -> None:
    visto = charla("[envió un video]\n¡Hola!")
    respuesta = texto("Claro, tómese su tiempo. Si quiere, le muestro cómo queda.")
    out = await turno(Claude(respuesta), ArmConTemas(), "me lo pienso", transcript=visto)
    assert out["outbound_image"] is None and "muestro" not in out["reply_text"]


async def test_no_se_ve_la_nota_interna_de_la_foto() -> None:
    sucia = texto("[envióuna foto: del sobre a la tarjeta abierta")
    out = await turno(
        Claude(sucia, texto("Así le llega.")), ArmConTemas(), "cómo le llega?", transcript=SALUDO
    )
    assert "[envi" not in out["reply_text"] and "Así le llega." in out["reply_text"]


async def test_al_que_no_quiere_no_se_le_ofrecen_otras_opciones() -> None:
    out = await turno(
        Claude(texto("Entiendo, no hay problema. Le puedo mostrar opciones más económicas.")),
        ArmConTemas(),
        "no",
        transcript=SALUDO,
    )
    assert out["reply_text"] == "Entiendo, no hay problema."


@pytest.mark.parametrize("dicho", ["No quiero ninguna son muy caras", "no gracias", "Ninguna"])
async def test_a_quien_no_quiere_se_le_despide_con_carino(dicho: str) -> None:
    claude = Claude()
    out = await turno(claude, ArmConTemas(), dicho, transcript=SALUDO)
    assert claude.vueltas == 0 and "?" not in out["reply_text"]
    assert out["reply_text"].startswith("Entiendo, no hay problema")


@pytest.mark.parametrize("dicho", ["no quiero 2, quiero 3", "No", "no quiero pagar ahora"])
def test_otros_no_los_atiende_el_agente(dicho: str) -> None:
    assert not venta.rechaza_comprar(dicho)


def test_las_fotos_enviadas_no_parecen_texto_del_agente() -> None:
    antes = charla("[envió una foto: Santa Cruz]\nAsí se ve.")
    mensajes = _mensajes(antes, "y la carta?")
    propios = [m["content"] for m in mensajes if m["role"] == "assistant"]
    assert propios == ["Así se ve."]
    assert "Santa Cruz" in mensajes[0]["content"]


@pytest.mark.parametrize("dicho", ["Eres una persona", "eres un robot?", "hablo con una persona?"])
async def test_dice_con_claridad_que_es_un_asistente(dicho: str) -> None:
    out = await turno(Claude(), ArmConTemas(), dicho, transcript=SALUDO)
    assert out["reply_text"].startswith("Soy el asistente virtual")
    assert not out["handoff_requested"]


def test_no_deja_una_frase_a_medias() -> None:
    assert venta.sin_frase_a_medias("¡Claro que sí! 💌\n\nAhora,") == "¡Claro que sí! 💌"
    assert venta.sin_frase_a_medias("Hola, Ana.") == "Hola, Ana."


async def test_gracias_despues_de_hablar_del_pago_no_da_error() -> None:
    ultimo = "Su pedido queda guardado, puede pagarlo mañana.\n\n¿Con qué banco va a pagar?"
    out = await turno(Claude(), ArmPorPagar(), "ok gracias", transcript=charla(ultimo))
    assert out["reply_text"].startswith("¡Gracias! 😊")


async def test_repetirse_dos_veces_no_termina_en_no_pude_revisar() -> None:
    dicho = "Se lo envío por este mismo chat apenas esté."
    claude = Claude(texto(dicho), texto(dicho))
    out = await turno(claude, ArmConTemas(), "aja", transcript=charla(dicho))
    assert "no pude revisar" not in out["reply_text"]
