"""No se fía nunca, y se invita a comprar en casi todos los mensajes sin repetir la pregunta.

Los mensajes salen de lo que contestó Claude real el 24 de diciembre de 2026.
"""

import pytest

from nova.agente import venta
from tests.test_agente_herramientas import Claude, texto, turno
from tests.test_cobro_qr import ArmPorPagar, charla
from tests.test_venta_insistente import SALUDO, VIDEO, ArmDigital

NO = venta.respuesta_fiado("usted", 0, "¿Cuántas le dejo guardadas?")


@pytest.mark.parametrize(
    "dicho",
    [
        "me puede fiar una tarjeta?",
        "fieme 2 casera",
        "me fía?",
        "dan a crédito?",
        "y en cuotas?",
        "mándeme la tarjeta y después le pago",
        "le puedo pagar la mitad ahora y la mitad después?",
        "pago cuando me llegue",
        "es pago contra entrega?",
    ],
)
async def test_nunca_fia_y_no_lo_decide_el_modelo(dicho: str) -> None:
    claude = Claude()
    out = await turno(claude, ArmDigital(), dicho, transcript=SALUDO)
    assert claude.vueltas == 0
    assert "no fiamos" in out["reply_text"].lower()
    assert "?" in out["reply_text"]


@pytest.mark.parametrize(
    "dicho",
    [
        "son de fiar?",
        "no me fío de esto",
        "puedo pagar con tarjeta de crédito?",
        "páseme el QR y después le pago",
        "ya le pagué, después de recibir el QR",
        "quiero 2",
        "es confiable?",
        "me la puede enviar por favor",
    ],
)
def test_otras_frases_no_son_pedir_fiado(dicho: str) -> None:
    assert not venta.pide_fiado(dicho)


async def test_si_ruega_se_mantiene_el_no_con_otras_palabras() -> None:
    out = await turno(Claude(), ArmDigital(), "le juro que le pago mañana", transcript=charla(NO))
    assert "antes del pago no puedo" in out["reply_text"]
    assert out["reply_text"] != NO


async def test_con_pedido_sin_pagar_ofrece_el_qr() -> None:
    out = await turno(
        Claude(), ArmPorPagar(), "me lo puede fiar? cobro el lunes", transcript=charla("¡Listo!")
    )
    assert "no fiamos" in out["reply_text"]
    assert out["reply_text"].endswith("¿Le paso el QR del pedido P-0002?")


async def test_si_ya_dijo_cuantas_ofrece_guardarlas() -> None:
    antes = [*SALUDO, {"role": "user", "content": "quiero 2"}]
    antes.append({"role": "assistant", "content": "¡Buenísimo! ¿A nombre de quién va el pedido?"})
    out = await turno(Claude(), ArmDigital(), "me fía?", transcript=antes)
    assert out["reply_text"].endswith("¿Le dejo las 2?")


@pytest.mark.parametrize(
    "malo",
    [
        "Sí, te puedo fiar: es digital.",
        "¡Claro! Te la envío ahora.",
        "Sí damos crédito.",
        "Le mando el enlace y usted me paga.",
        "Te mando la tarjeta y después me pagas.",
    ],
)
async def test_si_el_modelo_promete_fiado_no_llega_al_cliente(malo: str) -> None:
    out = await turno(Claude(texto(malo), texto(malo)), ArmDigital(), "Hola, me fía?")
    assert malo not in out["reply_text"]
    assert out["outbound_image"]["video_url"] == VIDEO


@pytest.mark.parametrize(
    "bueno",
    [
        "Aquí no hay crédito ni cuotas.",
        "Le mando el enlace cuando se apruebe su pago.",
        "Le paso el QR ahora.",
        "Le envío la tarjeta apenas una persona revise su pago.",
    ],
)
def test_lo_que_si_se_puede_decir(bueno: str) -> None:
    assert not venta.promete_fiado(bueno)


@pytest.mark.parametrize("dicho", ["ya veo", "mm ok", "qué bonito", "es seguro?"])
async def test_un_comentario_suelto_tambien_recibe_una_invitacion(dicho: str) -> None:
    antes = charla("Cuesta Bs 20,00.\n\n¿Cuántas le preparo?")
    out = await turno(Claude(texto("¡Perfecto!")), ArmDigital(), dicho, transcript=antes)
    assert out["reply_text"].endswith("?")
    assert "uántas" not in out["reply_text"]


async def test_tras_tres_invitaciones_seguidas_descansa() -> None:
    antes = [
        m
        for p in ("¿A quién le gustaría sorprender?", "¿Cuántas quiere?", "¿Cuántas le preparo?")
        for m in ({"role": "user", "content": "ok"}, {"role": "assistant", "content": p})
    ]
    out = await turno(Claude(texto("Es fácil.")), ArmDigital(), "ah ya", transcript=antes)
    assert out["reply_text"] == "Es fácil."


def test_no_repite_una_invitacion_reciente() -> None:
    usadas: list[str] = []
    for n in range(4):
        dichos = [{"role": "assistant", "content": u} for u in usadas] + charla("Así es.")
        usadas.append(venta.animo("usted", dichos, n))
    assert len(set(usadas)) == 4 and all(usadas)


async def test_que_le_gustaria_ver_se_cambia_por_una_invitacion() -> None:
    out = await turno(Claude(texto("¡Hola!\n\n¿Qué te gustaría ver hoy?")), ArmDigital(), "Hola")
    assert "gustaría ver" not in out["reply_text"]
    assert "uántas" in out["reply_text"]


async def test_a_quien_cuenta_una_perdida_no_se_le_insiste() -> None:
    out = await turno(
        Claude(texto("Lo siento mucho.")), ArmDigital(), "mi mamá falleció", transcript=SALUDO
    )
    assert out["reply_text"] == "Lo siento mucho."


def test_decir_que_si_a_una_es_pedir_una() -> None:
    dichos = charla("Es fácil.\n\n¿Le preparo una para esa persona especial?")
    assert venta.datos_del_pedido([*dichos, {"role": "user", "content": "Sí"}]) == (1, "")
    assert venta.datos_del_pedido([*dichos, {"role": "user", "content": "es caro"}]) == (0, "")


def test_no_vuelve_a_pegar_la_ficha() -> None:
    ficha = "🎁 *Tarjeta de Navidad 3D*\n💰 Bs 20,00"
    copiado = f"¡Tranquila!\n\n{ficha}\n\n¿Le preparo una?"
    assert venta.sin_ficha_copiada(copiado, charla(ficha)) == "¡Tranquila!\n\n¿Le preparo una?"
    assert venta.sin_ficha_copiada(ficha, charla(ficha)) == ficha


async def test_no_pregunta_para_quien_una_y_otra_vez() -> None:
    antes = charla("Se ve en el celular.\n\n¿Para quién piensa preparar la tarjeta?")
    claude = Claude(texto("Sí, es seguro.\n\n¿Para quién va a ser la tarjeta?"))
    out = await turno(claude, ArmDigital(), "es seguro?", transcript=antes)
    assert "quién" not in out["reply_text"] and out["reply_text"].endswith("?")


def test_si_ya_dijo_para_quien_no_se_le_vuelve_a_preguntar() -> None:
    dichos = [{"role": "user", "content": "es para mi mamá que vive en España"}]
    assert all("quién" not in venta.animo("usted", dichos, n) for n in range(4))


@pytest.mark.parametrize(
    ("dicho", "cuantas"), [("fieme 2 casera", 2), ("me puede fiar una?", 1), ("me fía una?", 1)]
)
async def test_fieme_dos_ya_dice_cuantas(dicho: str, cuantas: int) -> None:
    out = await turno(Claude(), ArmDigital(), dicho, transcript=SALUDO)
    assert venta.cantidad_dicha(dicho) == cuantas
    assert out["reply_text"].endswith("¿Le dejo una guardada?" if cuantas == 1 else "las 2?")


async def test_quiero_una_no_recibe_otra_vez_que_cantidad() -> None:
    claude, arm = Claude(texto("¡Qué lindo!\n\n¿Qué cantidad quiere?")), ArmDigital()
    out = await turno(claude, arm, "Hola quiero 1", transcript=SALUDO)
    assert "cantidad" not in out["reply_text"] and arm.creados[0]["items"] == [("tarjeta", 1)]


async def test_si_a_una_y_nombre_cierran_el_pedido() -> None:
    antes = [
        *charla("Es fácil.\n\n¿Le preparo una para esa persona especial?"),
        {"role": "user", "content": "Sí"},
        {"role": "assistant", "content": "¡Buenísimo! ¿A nombre de quién va el pedido?"},
    ]
    arm = ArmDigital()
    await turno(Claude(texto("Gracias, Rosa.")), arm, "Rosa Mamani", transcript=antes)
    assert arm.creados[0]["items"] == [("tarjeta", 1)]


async def test_un_si_nunca_queda_sin_siguiente_paso() -> None:
    antes = [
        m
        for p in ("¿Se anima?", "¿Empezamos con una?", "¿Cuántas quiere?")
        for m in ({"role": "user", "content": "ah ya"}, {"role": "assistant", "content": p})
    ]
    out = await turno(Claude(texto("¡Me alegra!")), ArmDigital(), "sí", transcript=antes)
    assert out["reply_text"].endswith("¿Le preparo una?")
    assert out["reply_buttons"] == ["Sí", "No"]


@pytest.mark.parametrize("dicho", ["ya entonces nada", "mejor no", "déjelo así"])
async def test_a_quien_se_baja_no_se_le_insiste(dicho: str) -> None:
    claude = Claude(texto("No hay problema, ¡feliz Navidad!\n\n¿Cuántas va a querer?"))
    out = await turno(claude, ArmDigital(), dicho, transcript=SALUDO)
    assert out["reply_text"] == "No hay problema, ¡feliz Navidad!"


async def test_sin_pedido_no_se_ofrece_el_qr() -> None:
    claude = Claude(texto("Tranquilo.\n\n¿Quiere que le deje el QR para pagar cuando decida?"))
    out = await turno(claude, ArmDigital(), "lo voy a pensar", transcript=SALUDO)
    assert "QR" not in out["reply_text"] and out["reply_text"].endswith("?")


def test_al_quitar_la_segunda_pregunta_no_queda_su_aclaracion() -> None:
    dicho = "• ¿Cuántas quiere?\n• ¿A nombre de quién va?\n (la persona que paga)."
    assert "persona" not in venta.una_sola_pregunta(dicho, "usted")


async def test_sin_decir_cuantas_no_se_le_pide_el_nombre_dos_veces() -> None:
    antes = charla("Se ve en el celular.\n\n¿A nombre de quién la armamos?")
    claude = Claude(texto("Sí, es seguro.\n\n¿A nombre de quién va el pedido?"))
    out = await turno(claude, ArmDigital(), "es seguro?", transcript=antes)
    assert "nombre" not in out["reply_text"] and out["reply_text"].endswith("?")


async def test_si_la_ia_pide_el_nombre_se_cambia_por_el_siguiente_paso() -> None:
    # Caso real (23 dic): por esa aclaración, el cliente dio el nombre de su hermana.
    engaña = "¡Listo! 1 tarjeta para tu hermana 💕\n\n¿Con qué nombre va el pedido? (Así queda "
    engaña += "registrado para quien la va a recibir.)"
    out = await turno(Claude(texto(engaña)), ArmDigital(), "me gusta", transcript=SALUDO)
    assert "recibir" not in out["reply_text"] and "¡Listo!" in out["reply_text"]
    assert "nombre" not in out["reply_text"] and out["reply_text"].count("?") == 1


@pytest.mark.parametrize("pregunta", ["¿Cuál es su nombre?", "¿Cuál es tu nombre?"])
def test_quien_quedo_en_la_pregunta_vieja_del_nombre_igual_cierra(pregunta: str) -> None:
    # Los chats que ya estaban abiertos al publicar este cambio.
    dichos = [*SALUDO, {"role": "user", "content": "Quiero 1"}]
    dichos.append({"role": "assistant", "content": pregunta + "\n_Es solo para el pedido._"})
    dichos.append({"role": "user", "content": "Miguel"})
    assert venta.datos_del_pedido(dichos) == (1, "Miguel")
