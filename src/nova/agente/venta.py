"""El empuje de venta que no puede depender de que el modelo se acuerde.

- El video del producto sale en el primer contacto, sin preguntar si lo quiere ver.
- Si el agente dice que manda una foto o un video, esa foto o ese video sale de verdad.
- Toda respuesta comercial termina invitando a comprar o a terminar el pedido.
- Los botones son respuestas para decidir, nunca preguntas.
"""

import re
import unicodedata
import zlib

CANTIDADES = ["Quiero 1", "Quiero 2", "Quiero 3"]
_MATERIAL = r"(videos?|fotos?|imagen(es)?|demo|material|animacion)"
_VERLO = r"como (se )?(ve|ven|abre|queda|luce|funciona)"
_DAR = (
    r"(muestro|mostrare|mostrarle|mostrarte|envio|enviare|mando|mandare|paso|pasare|comparto|"
    r"compartire|dejo|dejare|aqui (tiene|tienes|esta|va|le va|te va|le dejo|te dejo)|"
    r"(mire|mira|vea) (el|la|este|esta))"
)
_PROMETE = re.compile(rf"\b{_DAR}\b[^.?!\n]{{0,60}}\b({_MATERIAL}|{_VERLO})\b")
_PREGUNTA = re.compile(r"¿[^¿?]*\?")
_OFRECE = re.compile(
    rf"\b(ver|verl[ao]s?|vea|muestr\w*|mostr\w*|envi\w*|mand\w*|pas[eo]|compart\w*|conocer)\b"
    rf"[^?]*\b({_MATERIAL}|{_VERLO})\b|\b({_MATERIAL})\b[^?]*\b(ver|verl[ao]s?|envi\w*|mand\w*)\b"
)
# «Si desea ver más fotos, dígame»: es la misma oferta sin signos de pregunta.
_OFRECE_SIN_PREGUNTA = re.compile(
    rf"\b(si|cuando) (desea|deseas|quiere|quieres|gusta|gustas|le interesa|te interesa)\b.*"
    rf"\b(ver|verl[ao]s?|muestro|mostrar\w*|{_MATERIAL})\b"
)
_NO_ES_MATERIAL = re.compile(r"\b(comprobante|qr|pago|pagar|pin|transferencia)\b")
_PIDE = re.compile(
    rf"\b(ver|vea|muestr\w*|mostr\w*|envi\w*|mand\w*|pas\w*|quiero|tiene[ns]?|hay)\b"
    rf"[^\n]{{0,40}}\b{_MATERIAL}\b|^\W*(el |la |las |los |un |una )?{_MATERIAL}\W*$"
)
# Aquí no toca vender: reclamos, gestiones, despedidas o un «no» claro.
_NO_VENDER = re.compile(
    r"\b(reclam\w*|reembols\w*|devoluci\w*|devolv\w*|cancel\w*|anul\w*|[e3]st[a4]f[a4]\w*|queja\w*|pin|"
    r"no (me )?(funciona|llega|llego|abre|sirve|deja|carga)|ya pague|comprobante|"
    r"no,? gracias|no (lo |la )?quiero|no me interesa|no me escrib\w*|deje de|dejen de|"
    r"chau|adios|hasta luego)\b|^\W*(no|nada|ningun[oa])\b\W*$"
)
# «¿A nombre de quién…?», «¿Con qué nombre va el pedido?»: el modelo lo pregunta de muchas formas.
_NOMBRE = re.compile(
    r"\ba nombre de quien\b|\b(su|tu|que|cual) nombre\b|\bnombre\b[^?\n]{0,30}\bpedido\b|"
    r"\bpedido\b[^?\n]{0,30}\bnombre\b|\bcomo (se llama|te llamas)\b"
)
_ES_PREGUNTA = re.compile(r"^(cuant|cual|que|quien|como|donde|a nombre)\w*\b")
_CIERRES = {
    "usted": (
        "¿Cuántas le preparo?",
        "¿Con cuántas empezamos su pedido?",
        "¿Cuántas va a querer?",
    ),
    "tu": ("¿Cuántas te preparo?", "¿Con cuántas empezamos tu pedido?", "¿Cuántas vas a querer?"),
}


# Invitaciones para cuando ya se le preguntó cuántas quiere: se insiste, pero con otra idea.
_ANIMOS = {
    "usted": (
        "¿Le preparo una para esa persona especial?",
        "¿A quién le gustaría sorprender?",
        "¿Se anima a dejar la suya lista hoy?",
        "¿Empezamos con una?",
    ),
    "tu": (
        "¿Te preparo una para esa persona especial?",
        "¿A quién te gustaría sorprender?",
        "¿Te animas a dejar la tuya lista hoy?",
        "¿Empezamos con una?",
    ),
}
_PARA_QUIEN = re.compile(r"\b(para|a) quien\b|\bquien (la|lo) (va a )?recib\w*")
_YA_DIJO_QUIEN = re.compile(
    r"\bpara (mis?|un[ao]?|el|la|los|las) (?!tarjeta|celular|navidad|pag)\w+|\bmi (mama|papa|"
    r"espos[oa]|novi[oa]|hij[oa]|herman[oa]|amig[oa]|abuel[oa]|pareja)\b"
)
SEGUIDAS = 3  # tras tantas invitaciones seguidas, un mensaje descansa


def plano(texto: str) -> str:
    sin_tildes = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in sin_tildes if not unicodedata.combining(c))


# «Ya entonces nada», «mejor no», «déjelo así»: se baja, aunque no diga «no quiero».
_SE_BAJA = re.compile(
    r"\b(entonces|mejor|ya) (nada|no)\b\W*$|\b(dej[ea]l[oa]|olvid[ea]l[oa])\b( asi| nomas)?\W*$"
)


def toca_vender(texto_cliente: str) -> bool:
    p = plano(texto_cliente)
    return not (_NO_VENDER.search(p) or _SE_BAJA.search(p))


_PIDE_PAGAR = re.compile(
    r"\bqr\b|\b(quiero|quisiera|deseo|voy a|puedo|para|listo para) pagar\b|"
    r"\b(como|donde|a donde) (le |te |lo |la |se )?(pago|paga|pagar|deposito|transfiero)\b|"
    r"\bcomo (hago|hacer) (para|el) pag\w+|\b(datos|cuenta) (de|del|para) (el )?pag\w+|"
    r"^\W*(pagar|pagar ahora|lo pago|la pago)\W*$"
)
# Ya pagó, reclama o pregunta otra cosa del pago: ahí responde el agente, no el QR.
_NO_PIDE_PAGAR = re.compile(
    r"\b(ya (lo |la |le )?(pague|hice|deposite|transferi)|pague|rechaz\w*|devol\w*|reembols\w*|"
    r"por ?que|comprobante|cancel\w*|no (quiero|puedo|voy|deseo|me)|efectivo|tarjeta de "
    r"(credito|debito)|vencid\w*|otr[oa] qr)\b"
)
# Fiado, crédito, cuotas o recibir antes de pagar: la respuesta la decide el código, no el modelo.
_PIDE_FIADO = re.compile(
    r"\bfi(a|as|an|ar|ame|arme|arnos|aria|arias|arian|ado|ada|ados|adas|e|en|eme|enme)\b|"
    r"(?<!tarjeta de )(?<!tarjetas de )\bcreditos?\b|\bcuotas?\b|\ba plazos?\b|"
    r"\bla mitad\b[^\n]{0,30}\b(ahora|hoy|despues|luego|manana|primero)\b|\bmitad y mitad\b|"
    r"\b(mand|envi|pas|deme|dame|prepar|hag)\w*\b[^\n]{0,45}\b(despues|luego|manana|mas tarde)\b"
    r"[^\n]{0,12}\b(pago|pagar\w*|deposito|transfiero)\b|"
    r"\bpag\w+ (contra ?entrega|(al|cuando|despues de)\b[^\n]{0,12}"
    r"\b(recib\w*|llegu?\w*|entreg\w*|teng\w*))"
)
_NO_PIDE_FIADO = re.compile(
    r"\b(de fiar|me fio|fiar(me)? de|qr|cuenta|ya (le |lo |la )?(pague|deposite|transferi))\b"
)
_RUEGA = re.compile(
    r"\b(jur\w*|prometo|palabra|segur[oa]|porfa\w*|por favor|no sea\w* mal\w*|mal[ao]|ande|"
    r"confi\w*|cobro|(le|te|lo|la) pag(o|are|aria)|pago (manana|despues|luego|el))\b"
)
_NIEGA_FIADO = re.compile(r"\bno fiamos\b|\bantes del pago no\b")
_HABLA_DE_FIADO = re.compile(r"\b(fi(o|ar\w*|amos|ado|ada)|credito|cuotas?)\b")
_NEGADO = re.compile(r"\b(no|ni|nunca|sin|tampoco)\b")
_ENTREGA_YA = re.compile(
    r"\b(te|le) (la|lo|las|los) (envio|mando|paso)\b[^.?!\n]{0,12}\b(ahora|ya|primero|enseguida)\b|"
    r"\b(te|le) (envio|mando|paso) (ya |ahora )?(la|el|las|los|su|tu) (tarjetas?|enlaces?|links?)\b"
)
_CON_CONDICION = re.compile(
    r"\b(cuando|apenas|al|(despues|luego) (de|del|que)|una vez|aprueb\w*|aprobad\w*|demo|muestra|"
    r"qr|fotos?|video)\b"
)


def pide_fiado(texto_cliente: str, ultimo_mensaje: str = "") -> bool:
    """«¿Me puede fiar?», «mándemela y después le pago», o insiste tras decirle que no."""
    p = plano(texto_cliente)
    if _NO_PIDE_FIADO.search(p):
        return False
    if _PIDE_FIADO.search(p):
        return True
    insiste = _NIEGA_FIADO.search(plano(ultimo_mensaje)) and _RUEGA.search(p)
    return bool(insiste) and not cantidad_dicha(texto_cliente)


def negativas_de_fiado(charla: list[dict[str, str]]) -> int:
    dichos = [plano(m["content"]) for m in charla if m.get("role") == "assistant"]
    return sum(1 for d in dichos if _NIEGA_FIADO.search(d))


def respuesta_fiado(trato: str, veces: int, siguiente: str) -> str:
    """Un no claro y amable, con la salida que sí existe: guardar el pedido y pagarlo después."""
    usted = trato == "usted"
    if veces == 0:
        texto = (
            "Por ahora no fiamos ni damos crédito 🙏 Primero se paga con el QR y, apenas una "
            f"persona lo aprueba, *{'le' if usted else 'te'} llega todo por este chat*.\n\n"
            f"Eso sí: {'le' if usted else 'te'} puedo dejar el pedido guardado *3 días* para que "
            f"{'lo pague cuando pueda' if usted else 'lo pagues cuando puedas'}."
        )
    else:
        texto = (
            f"{'Le' if usted else 'Te'} entiendo 😊 Pero no manejamos crédito ni cuotas, y antes "
            f"del pago no puedo enviarla.\n\nLo que sí: {'su' if usted else 'tu'} pedido queda "
            "guardado *3 días*: "
            f"{'lo paga' if usted else 'lo pagas'} con calma y ahí mismo la recibe"
            f"{'' if usted else 's'}."
        )
    return f"{texto}\n\n{siguiente}".strip()


def _da_fiado(oracion: str) -> bool:
    p = plano(oracion)
    if "?" in p or "tarjeta de credito" in p:
        return False
    if _HABLA_DE_FIADO.search(p) and not _NEGADO.search(p):
        return True
    return bool(_ENTREGA_YA.search(p)) and not (_NEGADO.search(p) or _CON_CONDICION.search(p))


def promete_fiado(texto: str) -> bool:
    """«Sí, le puedo fiar», «Te la envío ahora»: algo que la tienda no hace."""
    return any(_da_fiado(o) for o in _oraciones(texto))


def sin_prometer_fiado(texto: str) -> str:
    for o in _oraciones(texto):
        if _da_fiado(o):
            texto = texto.replace(o, "", 1)
    return re.sub(r"\n{3,}", "\n\n", texto).strip()


_OFRECE_QR = re.compile(r"\b(paso|pase|envi\w+|mand\w+|pagar\w*)\b[^?]*\bqr\b|\bqr\b[^?]*\bpag\w+")
_BLOQUE_QR = re.compile(
    r"\bqr de esta imagen\b|\bguarde este qr\b|\bqr para pagar el pedido\b|\bcomo pagar\*"
)
_PROMETE_QR = re.compile(
    r"\b(aqui (tiene|tienes|esta|le|te|va)|(le|te) (paso|envio|mando|dejo|comparto))\b"
    r"[^.?!\n]{0,40}\bqr\b"
)


_DELICADO = re.compile(
    r"\b(fallec\w*|murio|muri[oe]\w*|se nos fue|velorio|luto|duelo|entierro|hospital\w*|"
    r"enferm\w*|cancer|accidente)\b"
)


def es_delicado(texto_cliente: str) -> bool:
    """Cuenta algo doloroso: se responde con cuidado, sin fotos ni cobros automáticos."""
    return bool(_DELICADO.search(plano(texto_cliente)))


def pie_del_qr(codigo: str, total: str) -> str:
    return f"💳 QR para pagar el pedido *{codigo}*: {total}"


def lleva_qr(mensaje: str) -> bool:
    """Ese mensaje del agente iba con el QR (el bloque de cobro o el QR suelto)."""
    return bool(
        re.search(r"qr de esta imagen|guarde este qr|qr para pagar el pedido", plano(mensaje))
    )


_TRABA = (
    r"no (me |se |lo |la )*(quiere|puedo|puede|deja|abre|abro|entra|sale|lee|carga|funciona|pega|"
    r"reconoce|escanea|agarra|acepta)"
)
_COSA_QR = r"(qr|foto|imagen|galeria|codigo|escane\w*)"
_NO_LOGRA_PAGAR = re.compile(
    rf"\b{_COSA_QR}\b[^\n]{{0,60}}\b{_TRABA}\b|\b{_TRABA}\b[^\n]{{0,60}}\b({_COSA_QR}|pagar\w*)\b|"
    r"no (tengo|uso|manejo|cuento con)\b[^\n]{0,20}\b(qr|app|aplicacion|banco|cuenta|banca)\b|"
    r"\bno se (como )?(pagar|usar)\b|\bno (se|entiendo) [^\n]{0,20}\b(bancos?|qr)\b|"
    r"\b(guarde|descargue|baje|tengo) [^\n]{0,15}\b(foto|imagen|qr)\b"
    r"[^\n]{0,15}\bque (h?ago|sigue)\b"
)
_YA_PAGO = re.compile(
    r"\b(ya (lo |la )?(pague|deposite|transferi)|comprobante|reembols\w*|cancel\w*)\b"
)


def no_logra_pagar(texto_cliente: str) -> bool:
    """«En galería está la foto, no quiere entrar», «no tengo QR»: quiere pagar y no sabe cómo."""
    p = plano(texto_cliente)
    de_la_tarjeta = re.search(r"\b(mis|nuestras) fotos\b", p)
    return bool(_NO_LOGRA_PAGAR.search(p)) and not _YA_PAGO.search(p) and not de_la_tarjeta


def no_entiende(texto_cliente: str) -> bool:
    return bool(
        re.search(
            r"\bno (le |lo )?(entiendo|entendi)\b|\bque (tengo|hay|debo) que hacer\b|"
            r"\by ahora que\b|\bahora que (hago|ago)\b",
            plano(texto_cliente),
        )
    )


def pregunta_como_pagar(texto_cliente: str) -> bool:
    return bool(re.search(r"\bcomo\b[^\n]{0,20}\bpag\w*|\bcomo uso el qr\b", plano(texto_cliente)))


def no_tiene_qr(texto_cliente: str) -> bool:
    return bool(
        re.search(r"no (tengo|me llego|encuentro|veo)\b[^\n]{0,12}\bqr\b", plano(texto_cliente))
    )


_DICE_QUE_RECIBIO = re.compile(
    r"\bgracias por (el|la|su|tu) (comprobante|foto|pago|captura)\b|"
    r"\b(lo|la) (estoy|estamos) (registrando|revisando)\b|"
    r"\bya (lo|la) (registr|recib|teng|tenem)\w+|"
    r"^\W*(perfecto|listo|gracias|excelente)\b[^\n]{0,40}"
    r"\buna persona (lo|la) (revis|va a revis)\w*|"
    r"\b(recibi|recibimos|registramos|registre|tenemos) (ya )?"
    r"(su|tu|el) (pago|comprobante)\b|\b(su|tu|el) (pago|comprobante) (ya )?(fue|esta|quedo) "
    r"(registrad|recibid|en revision)\w*"
)


_ASIENTE = re.compile(
    r"^\W*((ya|ahi|aqui|listo|lista|ok|okey|oki|dale|bueno|bien|gracias|muchas|perfecto|esta|hecho|si|a|"
    r"usted|va|vale|entendido)\W*){1,4}$"
)


def solo_asiente(texto_cliente: str, ultimo_mensaje: str) -> bool:
    """«Listo», «ok gracias» cuando se le pidió el comprobante: ni pagó ni mandó nada todavía."""
    pidio = bool(re.search(r"\bcomprobante\b|\bpag(ar|ue|o)\w*\b", plano(ultimo_mensaje)))
    return pidio and bool(_ASIENTE.search(plano(texto_cliente)))


def espera_el_comprobante(trato: str) -> str:
    if trato == "usted":
        return (
            "¡Gracias! 😊 Cuando haya pagado, mándeme aquí la captura de *pago realizado* y una "
            "persona lo revisa para enviarle sus enlaces."
        )
    return (
        "¡Gracias! 😊 Cuando hayas pagado, mándame aquí la captura de *pago realizado* y una "
        "persona lo revisa para enviarte tus enlaces."
    )


def dice_que_recibio_el_pago(texto: str) -> bool:
    return bool(_DICE_QUE_RECIBIO.search(_PREGUNTA.sub("", plano(texto))))


_AYUDA = "la foto del qr no se abre tocandola"
_EXPLICA_MAL_EL_QR = re.compile(
    r"\b(toc|puls|presion)\w* [^.?!\n]{0,20}\b(foto|imagen|qr)\b[^.?!\n]{0,40}\b(pag|abr)\w+|"
    r"\botro navegador\b|\bapunt\w+ [^.?!\n]{0,15}\bcamara\b"
)


def explica_mal_el_qr(texto: str) -> bool:
    """«Toque la foto para pagar», «pruebe otro navegador»: así no se paga un QR."""
    p = plano(texto)
    return _AYUDA not in p and bool(_EXPLICA_MAL_EL_QR.search(p))


def ayuda_para_pagar(trato: str, total: str) -> str:
    if trato == "usted":
        return (
            "La foto del QR no se abre tocándola, se sube en la app de su banco:\n\n"
            "1️⃣ Abra la app de su banco\n"
            "2️⃣ Entre a *pagar con QR*\n"
            "3️⃣ Toque *subir imagen* o *galería* y elija la foto del QR\n"
            f"4️⃣ Ponga *{total}* y confirme\n"
            "5️⃣ Mándeme la captura de *pago realizado*\n\n"
            "¿No tiene la app? Reenvíele el QR a un familiar para que lo pague con la suya. "
            "Su pedido queda guardado, puede pagarlo más tarde."
        )
    return (
        "La foto del QR no se abre tocándola, se sube en la app de tu banco:\n\n"
        "1️⃣ Abre la app de tu banco\n"
        "2️⃣ Entra a *pagar con QR*\n"
        "3️⃣ Toca *subir imagen* o *galería* y elige la foto del QR\n"
        f"4️⃣ Pon *{total}* y confirma\n"
        "5️⃣ Mándame la captura de *pago realizado*\n\n"
        "¿No tienes la app? Reenvíale el QR a un familiar para que lo pague con la suya. "
        "Tu pedido queda guardado, puedes pagarlo más tarde."
    )


def ya_explico_como_pagar(charla: list[dict[str, str]]) -> bool:
    return any(m["role"] == "assistant" and _AYUDA in plano(m["content"]) for m in charla[-10:])


def cierre_con_qr(trato: str) -> str:
    if trato == "usted":
        return "Cuando pague con el QR, ¿me manda la foto del comprobante?"
    return "Cuando pagues con el QR, ¿me mandas la foto del comprobante?"


def pide_pagar(texto_cliente: str) -> bool:
    """«Quiero pagar», «pasa el QR», «cómo pago»."""
    p = plano(texto_cliente)
    return (
        len(p) <= 120
        and bool(_PIDE_PAGAR.search(p))
        and not (
            _NO_PIDE_PAGAR.search(p) or re.search(r"\bhasta (?:cuando|que)\b|\bcuanto tiempo\b", p)
        )
    )


def ofrecio_qr(ultimo_mensaje: str) -> bool:
    """La última pregunta del agente fue si le pasa el QR: un «sí» es pedirlo."""
    preguntas = _PREGUNTA.findall(plano(ultimo_mensaje))
    return bool(preguntas and _OFRECE_QR.search(preguntas[-1]))


def pide_algo_mas(texto_cliente: str) -> bool:
    """«Sí, y quiero otra más»: además del sí, está cambiando el pedido."""
    return bool(re.search(r"\d|\b(otr[oa]s?|mas|agreg\w*|dos|tres|pero)\b", plano(texto_cliente)))


def anuncia_qr(texto: str) -> bool:
    """El mensaje da por hecho que lleva el QR adjunto."""
    sin_preguntas = _PREGUNTA.sub("", plano(texto))
    return bool(_BLOQUE_QR.search(sin_preguntas) or _PROMETE_QR.search(sin_preguntas))


def pide_material(texto_cliente: str) -> str:
    """«foto», «video», «demo» o vacío, según lo que el cliente pide ver."""
    p = plano(texto_cliente)
    if _NO_ES_MATERIAL.search(p) or not _PIDE.search(p):
        return ""
    return _cual(p) or "video"


# Cada foto dice su tema en el texto que se le pone en el panel: «Escenario: Santa Cruz».
TEMAS = {
    "escenarios": ("escenario", "escenarios"),
    "como_llega": ("como llega", "pasos"),
    "carta": ("carta",),
    "panel": ("panel",),
}
MAX_FOTOS_TEMA = 5
_PIDE_TEMA = {
    "escenarios": re.compile(
        r"\b(escenari\w*|escenas?|modelos?|disenos?|opciones|variedad\w*|estilos?|"
        r"(cual(es)?|que|cuantas) (tarjetas? )?(hay|tiene[ns]?|son(?! los pasos)|ofrece[ns]?))\b"
    ),
    "carta": re.compile(
        r"\b(carta|dedicatoria|(que|como|donde|puedo|se puede) [^?\n]{0,20}escrib\w*)\b"
    ),
    "panel": re.compile(
        r"\b(panel\w*|disenar\w*|personali[zs]\w*|(mis|sus|las|nuestras) (fotos|gotos)|"
        # Con faltas y dedazos también: «y eso como sw ase», «como c hace».
        r"como (\w{1,3} )?(hag\w*|hace\w*|ase[nr]?|ace[nr]?|ago|arm\w*|edit\w*|cre[ao]\w*)|"
        r"pasos|que (tengo|hay|debo) (que )?hacer|expli[qc]\w*|no (le )?(entiendo|entendi)|"
        r"(facil|dificil|complicad[oa]) (de )?(hacer|armar|usar|editar)\w*)\b"
    ),
    "como_llega": re.compile(
        r"\bcomo (le |me |se |les |lo |la )?(va a |van a )?"
        r"(llega\w*|ve|ven|ver|abre\w*|queda|luce|recib\w*|funciona\w*|es)\b"
    ),
}
_NO_ES_TEMA = re.compile(
    r"\b(comprobante|qr|pag\w*|pin|transferencia|compr\w*|pedid\w*|pedir\w*|precio|cuesta\w*|"
    r"tarda\w*|demora\w*)\b"
)


_PIDE_INFO = re.compile(
    r"\b(informacion|info|detalles|caracteristicas?|catalogo|de que (se )?trata|"
    r"(que|k) (es|son|trae|incluye|lleva|contiene)|como (es|son|funciona\w*))\b"
)


def temas_que_pide(texto_cliente: str) -> list[str]:
    """Qué fotos contestan lo que preguntó del producto; vacía si no preguntó por él.

    «¿Cómo funciona?» o «más información» se contestan con las dos que lo explican: cómo le llega a
    quien la recibe y los pasos para armarla.
    """
    p = plano(texto_cliente)
    if _NO_ES_TEMA.search(p):
        return []
    tema = pide_tema(texto_cliente)
    if tema in ("", "como_llega") and _PIDE_INFO.search(p):
        return ["como_llega", "panel"]
    return [tema] if tema else []


def temas_que_acepta(ultimo_mensaje: str) -> list[str]:
    """«¿Quiere ver cómo se arma antes de pagar?» → «Sí»: aceptó ver eso."""
    pregunta = re.sub(r"\bantes de pagar\b", "", pregunta_final(ultimo_mensaje))
    return temas_que_pide(pregunta) if re.search(r"\bver\b|\bmuestr\w*", pregunta) else []


def habla_del_pago(texto_cliente: str) -> bool:
    return bool(_NO_ES_TEMA.search(plano(texto_cliente)))


def solo_pide_info(texto_cliente: str) -> bool:
    """«Quiero más información»: de entrada, el video y el precio ya lo contestan."""
    return not pide_tema(texto_cliente) and bool(_PIDE_INFO.search(plano(texto_cliente)))


# «¿Y si no me gusta?», «no quiero que me estafen»: pregunta o teme, no rechaza.
_NO_ES_RECHAZO = re.compile(
    r"\bsi (?:ya )?no (?:me|la|lo|le)\b|\bno (?:quiero|deseo) (?:que|perder)\b"
)


def dice_que_no(texto_cliente: str) -> bool:
    if _NO_ES_RECHAZO.search(plano(texto_cliente)):
        return False
    return bool(_SE_BAJA.search(plano(texto_cliente))) or bool(
        re.search(
            r"\bno,? gracias\b|\bno (lo |la |las )?(quiero|deseo)\b|\bno me (interesa|gusta)\b|"
            r"^\W*(no|nada|ningun[oa])\b\W*((mas|muchas)?\W*gracias\W*)?$",
            plano(texto_cliente),
        )
    )


def acepta_hablar_con_persona(texto_cliente: str, ultimo_mensaje: str) -> bool:
    """«¿La pongo en contacto con una persona?» → «Sí»: hay que avisarle a esa persona."""
    pregunta = pregunta_final(ultimo_mensaje)
    ofrecio = re.search(r"\bpersona del equipo\b", plano(ultimo_mensaje)) and re.search(
        r"\b(persona|contact\w*|comuni\w*|avis\w*|hablar)\b", pregunta
    )
    return bool(ofrecio) and acepta(texto_cliente)


def pregunta_si_es_persona(texto_cliente: str) -> bool:
    p = plano(texto_cliente)
    return len(p) <= 60 and bool(
        re.search(
            r"\b(eres|es|sos|hablo con|habla) (usted )?(una? |la )?"
            r"(persona|humano|robot|bot|maquina|ia)\b",
            p,
        )
    )


def rechaza_comprar(texto_cliente: str) -> bool:
    """«No quiero ninguna, son muy caras»: no es un «no» suelto, que puede contestar otra cosa."""
    p = plano(texto_cliente)
    return (
        len(p) <= 70
        and bool(
            re.search(
                r"\b(no|nada),? gracias\b|\bno (lo |la |las )?(quiero|deseo)\b|"
                r"\bno me (interesa|gusta)\b|^\W*ningun[oa]\W*$",
                p,
            )
        )
        and not _NO_ES_RECHAZO.search(p)
        and not re.search(r"\d|\b(pero|pagar|persona|sino)\b|\bquiero\b.*\bquiero\b", p)
    )


def sin_otras_opciones(texto: str) -> str:
    """A quien dice que no se le despide: hay un solo producto, no «opciones más económicas»."""
    quedan = [
        o for o in _oraciones(texto) if not re.search(r"\b(mostrar\w*|opcion\w*)\b", plano(o))
    ]
    return " ".join(quedan).strip() or texto


def pregunta_por_su_pago(texto_cliente: str) -> bool:
    """«Ya está», «ya le transferí», «¿dónde están mis tarjetas?»: espera noticias de su pago."""
    p = plano(texto_cliente)
    return bool(_ASIENTE.search(p)) or bool(
        re.search(
            r"\bya (le |lo |la |te )?(pague|transferi|deposite|mande|envie)\b|"
            r"\b(donde|cuando|a que hora)\b[^\n]{0,30}"
            r"\b(tarjetas?|enlaces?|links?|lleg\w*|mand\w*)\b",
            p,
        )
    )


def se_siente_estafado(texto_cliente: str) -> bool:
    return bool(
        re.search(
            r"\b([e3]st[a4]f[a4]\w*|denunci\w*|roba\w*|robo|ladron\w*|engan\w*|"
            r"se(a|an) serio\w*|mentiros\w*)\b",
            plano(texto_cliente),
        )
    )


def quiere_comprar(texto_cliente: str) -> bool:
    return bool(
        re.search(r"\b(quiero|quisiera|compr\w*|pedir|pedido|llevo)\b", plano(texto_cliente))
    )


def quiere_otra(texto_cliente: str) -> bool:
    return bool(
        re.search(r"\b(otr[oa]s?|agreg\w*|quiero \d+|mas tarjetas)\b", plano(texto_cliente))
    )


def _oraciones(texto: str) -> list[str]:
    return [o for o in re.split(r"(?<=[.!?…])\s+|\n+", texto) if o.strip()]


def _huella(oracion: str) -> str:
    return re.sub(r"\W+", " ", plano(oracion)).strip()


def sin_lo_ya_dicho(texto: str, charla: list[dict[str, str]]) -> str:
    """Quita las frases que ya dijo hace poco, palabra por palabra (caso real: la misma 6 veces).

    Las preguntas y las líneas con cifras se dejan: el precio o el total sí se pueden repetir.
    """
    previas = [m["content"] for m in charla if m.get("role") == "assistant"][-5:]
    dichas = {_huella(o) for p in previas for o in _oraciones(p)}
    for o in _oraciones(texto):
        h = _huella(o)
        if len(h) >= 25 and h in dichas and "?" not in o and not re.search(r"\d", o):
            texto = texto.replace(o, "", 1)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+\n", "\n", texto)).strip()


def sin_frase_a_medias(texto: str) -> str:
    """Al quitar una oferta puede quedar «Ahora,» colgando al final."""
    return re.sub(r"\s*(\n|(?<=[.!?…]) )[^\n.!?…]{1,25},\s*$", "", texto).strip() or texto


def es_calco(texto: str, charla: list[dict[str, str]]) -> bool:
    """Copió un mensaje suyo de hace poco: quitando lo ya dicho no queda nada nuevo."""
    limpio = sin_lo_ya_dicho(texto, charla)
    if limpio == texto.strip():
        return False
    pregunta = _huella(pregunta_final(texto))
    previas = [_huella(m["content"]) for m in charla if m.get("role") == "assistant"][-3:]
    if pregunta and not any(pregunta in p for p in previas):
        return False
    return len(_huella(sin_ultima_pregunta(limpio))) < 15


def sin_tema_suelto(texto: str) -> tuple[str, str]:
    """Quita las líneas que son solo el nombre de un tema («como_llega») y dice cuál era."""
    tema, quedan = "", []
    for linea in texto.split("\n"):
        clave = plano(linea).strip(" *_[]:.").replace(" ", "_")
        if clave in TEMAS:
            tema = tema or clave
        else:
            quedan.append(linea)
    return "\n".join(quedan).strip(), tema


def tema_de(texto: str | None) -> tuple[str, str]:
    """«Escenario: Santa Cruz» → («escenarios», «Santa Cruz»); sin tema conocido, («», texto)."""
    antes, dos_puntos, resto = str(texto or "").partition(":")
    clave = plano(antes).strip()
    tema = next((t for t, nombres in TEMAS.items() if dos_puntos and clave in nombres), "")
    return (tema, resto.strip()) if tema else ("", str(texto or "").strip())


def pide_tema(texto_cliente: str) -> str:
    """De qué quiere ver fotos el cliente; vacío si no pregunta por nada que se muestre."""
    p = plano(texto_cliente)
    if _NO_ES_TEMA.search(p):
        return ""
    return next((tema for tema, patron in _PIDE_TEMA.items() if patron.search(p)), "")


_EXPLICA_COMO = re.compile(
    r"\b(arma|armas|armarla|elige|eliges|sube|subes|pone|pones|escribe|escribes|personaliza\w*)\b"
    r"[^?\n]{0,40}\b(tarjetas?|escenario|fotos|carta)\b"
)


def explica_como(texto: str) -> bool:
    """La respuesta cuenta cómo se arma la tarjeta: la foto con los pasos lo dice mejor."""
    return bool(_EXPLICA_COMO.search(_PREGUNTA.sub("", plano(texto))))


def _cual(p: str) -> str:
    if re.search(r"\b(video|animacion)", p):
        return "video"
    if re.search(r"\b(foto|imagen)", p):
        return "foto"
    return "demo" if re.search(r"\bdemo\b", p) else ""


def promete_material(texto: str) -> str:
    """Qué dijo que manda («video», «foto», «demo»); vacío si no prometió nada."""
    for frase in re.split(r"[.?!\n]+", plano(texto)):
        if (m := _PROMETE.search(frase)) and not _NO_ES_MATERIAL.search(frase):
            return _cual(m.group(0)) or "video"
    return ""


def sin_ofrecer(texto: str) -> tuple[str, str]:
    """Quita «¿quiere ver el video?» y dice qué ofrecía: en vez de preguntar, se manda."""
    ofrecido = ""

    def quitar(m: re.Match[str]) -> str:
        nonlocal ofrecido
        p = plano(m.group(0))
        if not _OFRECE.search(p) or _NO_ES_MATERIAL.search(p):
            return m.group(0)
        ofrecido = ofrecido or _cual(p) or "video"
        return ""

    limpio = _PREGUNTA.sub(quitar, texto)
    frases = re.split(r"(?<=[.!])[ \t]+|(\n+)", limpio)
    quedan: list[str] = []
    for f in frases:
        if f and _OFRECE_SIN_PREGUNTA.search(plano(f)) and not _NO_ES_MATERIAL.search(plano(f)):
            ofrecido = ofrecido or _cual(plano(f)) or "video"
            continue
        if f:
            quedan.append(f)
    if not ofrecido:
        return texto, ""
    limpio = ""
    for f in quedan:
        limpio += f if f.startswith("\n") or not limpio or limpio.endswith("\n") else f" {f}"
    return re.sub(r"\n{3,}", "\n\n", limpio).strip(), ofrecido


def sin_numerar(texto: str) -> str:
    """Los pasos «1. …» del modelo van con viñetas: numerados, WhatsApp los haría una lista."""
    return re.sub(r"^[ \t]*\d{1,2}[.)][ \t]+", "• ", texto, flags=re.M)


_EMOCIONA = re.compile(
    r"\b(distancia|lejos|carino|corazon|sorprend\w*|sorpresa a|emocion\w*|querid[oa]s?|especial|"
    r"abraz\w*|amor|sentir|extran\w*|ser querido|seres queridos)\b"
)
_FRASES = {
    "usted": (
        "❤️ *No importa la distancia*: esta Navidad sorprenda a esa persona especial con un "
        "regalo hecho por usted.",
        "❤️ Hay personas que merecen más que un mensaje. *Regáleles un momento* con sus fotos y "
        "sus palabras.",
        "❤️ Si esta Navidad no puede estar ahí para dar el abrazo, *que su cariño llegue igual*.",
    ),
    "tu": (
        "❤️ *No importa la distancia*: esta Navidad sorprende a esa persona especial con un "
        "regalo hecho por ti.",
        "❤️ Hay personas que merecen más que un mensaje. *Regálales un momento* con tus fotos y "
        "tus palabras.",
        "❤️ Si esta Navidad no puedes estar ahí para dar el abrazo, *que tu cariño llegue igual*.",
    ),
}


_IDEAS = (
    "aunque estén lejos, esta Navidad su cariño puede llegar igual",
    "sorprender a esa persona especial que no se lo espera",
    "decirle con sus fotos y sus palabras lo que a veces no se dice",
    "un detalle hecho por usted vale más que un mensaje reenviado",
    "para la mamá, la pareja o el amigo que no ve hace tiempo",
)


def idea_emotiva(clave: str) -> str:
    """Una idea distinta según el mensaje: así dos saludos no suenan iguales."""
    return _IDEAS[zlib.crc32(clave.encode()) % len(_IDEAS)]


def con_emocion(texto: str, trato: str, turno: int) -> str:
    """El primer mensaje habla de a quién se lo regala, no solo del precio."""
    if _EMOCIONA.search(plano(texto)):
        return texto
    frase = _FRASES[trato][turno % len(_FRASES[trato])]
    partes = [p for p in texto.split("\n\n") if p.strip()]
    if partes and "?" not in partes[0]:
        return "\n\n".join([partes[0], frase, *partes[1:]])
    return "\n\n".join([frase, *partes])


def pasos_en_orden(texto: str) -> str:
    """Pasos 1️⃣ 2️⃣ 3️⃣ siempre correlativos (el modelo a veces repite el 1️⃣), sin «1. …»."""
    lineas, n = [], 0
    for linea in sin_numerar(texto).split("\n"):
        if m := re.match(r"\s*\d\ufe0f?\u20e3\s*", linea):
            n += 1
            linea = (f"{n}\ufe0f\u20e3 " if n < 10 else "• ") + linea[m.end() :]
        elif linea.strip():
            n = 0
        lineas.append(linea)
    return "\n".join(lineas)


def pregunta_final(texto: str) -> str:
    halladas = _PREGUNTA.findall(texto)
    return plano(halladas[-1]) if halladas else ""


def cierre(trato: str, turno: int) -> str:
    opciones = _CIERRES[trato]
    return opciones[turno % len(opciones)]


def animo(trato: str, charla: list[dict[str, str]], turno: int) -> str:
    """La siguiente invitación que no usó hace poco; vacía si ya insistió bastante seguido."""
    dichos = [m["content"] for m in charla if m.get("role") == "assistant"]
    if len(dichos) >= SEGUIDAS and all(pregunta_final(d) for d in dichos[-SEGUIDAS:]):
        return ""
    recientes = plano("\n".join(dichos[-6:]))
    cliente = plano("\n".join(m["content"] for m in charla if m.get("role") == "user"))
    sabe = _YA_DIJO_QUIEN.search(cliente) or _PARA_QUIEN.search(recientes)
    opciones = [o for o in _ANIMOS[trato] if not (sabe and _PARA_QUIEN.search(plano(o)))]
    rotadas = [opciones[(turno + i) % len(opciones)] for i in range(len(opciones))]
    return next((o for o in rotadas if plano(o) not in recientes), "")


def pregunta_repetida(pregunta: str, charla: list[dict[str, str]]) -> bool:
    """Ya la hizo hace poco, igual o con otras palabras («¿para quién va a ser?», cuatro veces)."""
    dichos = [m for m in charla if m.get("role") == "assistant"][-4:]
    previas = [pregunta_final(m["content"]) for m in dichos]
    if _PARA_QUIEN.search(pregunta):
        cliente = "\n".join(m["content"] for m in charla if m.get("role") == "user")
        return bool(_YA_DIJO_QUIEN.search(plano(cliente))) or any(
            _PARA_QUIEN.search(p) for p in previas
        )
    if _NOMBRE.search(pregunta):
        return any(_NOMBRE.search(p) for p in previas)
    return bool(pregunta) and pregunta in previas


_OFRECE_MIRAR = re.compile(
    r"\b(quier\w*|quer\w*|gustaria|desea\w*) (ver|conocer|mirar)\b|\bque (te|le) gustaria\b|"
    r"\bque (te|le) interesa\b|\bque (necesita|buscaba|busca)s?\b|"
    r"\bque (anda\w*|esta\w*) buscando\b|\bbusca\w* algo\b|\bque productos?\b|\ben mente\b"
)


def ofrece_mirar(pregunta: str) -> bool:
    """«¿Qué te gustaría ver hoy?»: con un solo producto ya enseñado, no lleva a comprar."""
    return bool(_OFRECE_MIRAR.search(pregunta))


def sin_ficha_copiada(texto: str, charla: list[dict[str, str]]) -> str:
    """El modelo a veces vuelve a pegar la ficha (🎁 nombre, 💰 precio) que ya mandó el sistema."""
    dichas = {
        linea.strip()
        for m in charla
        if m.get("role") == "assistant"
        for linea in m["content"].split("\n")
    }
    quedan = [
        linea
        for linea in texto.split("\n")
        if not (linea.strip()[:1] in ("🎁", "💰", "👀") and linea.strip() in dichas)
    ]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(quedan)).strip() or texto


_FLOJA = re.compile(
    r"\b(que (le|te) parece|en que (mas )?(puedo|le|te)|algo mas|alguna (otra )?(duda|pregunta)|"
    r"(se|te) l[ao]s? (mando|envio|muestro|paso|comparto|dejo)|"
    r"(le|te) gustaria saber|(le|te) aviso|me (escribe|avisa)s?|"
    r"quiere saber|quieres saber|(le|te) gusto|(le|te) gusta)\b"
)


def pregunta_floja(pregunta: str) -> bool:
    """«¿Qué le parece?», «¿En qué más le ayudo?»: no llevan a comprar."""
    return bool(_FLOJA.search(pregunta))


def sin_pregunta_floja(texto: str) -> str:
    return sin_ultima_pregunta(texto) if pregunta_floja(pregunta_final(texto)) else texto


def sin_pedir_nombre(texto: str, siguiente: str) -> str:
    """El nombre ya no se pregunta (6 de 16 clientes se quedaron ahí): va el siguiente paso."""
    if not pide_nombre(texto):
        return texto
    antes = texto.rpartition(_PREGUNTA.findall(texto)[-1])[0]
    # Lo que explicaba el nombre junto a la pregunta también se va: puede decir algo falso.
    antes = "\n".join(x for x in antes.split("\n") if not re.search(r"\bnombre\b", plano(x)))
    return f"{antes.rstrip(' •¿')}\n\n{siguiente}".strip()


def pide_cantidad(texto: str) -> bool:
    return bool(re.search(r"\bcuant[ao]s\b|\bque cantidad\b", pregunta_final(texto)))


def pide_nombre(texto: str) -> bool:
    pregunta = pregunta_final(texto)
    return bool(_NOMBRE.search(pregunta)) and not _NOMBRE_EN_LA_TARJETA.search(pregunta)


_NUMEROS = {
    "un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6,
    "siete": 7, "ocho": 8, "nueve": 9, "diez": 10,
}  # fmt: skip
_NUMERO = rf"(\d{{1,2}}|{'|'.join(_NUMEROS)})"
_COSA = r"( (tarjetas?|unidad(es)?|nomas|no mas|por favor|porfa(vor)?))*"
_SOLO_CANTIDAD = re.compile(
    r"^\W*((si|solo|solamente|quiero|quisiera|deme|dame|serian?|sean|que|con|mejor),? )*"
    rf"{_NUMERO}{_COSA}\W*$"
)
_QUIERO_CANTIDAD = re.compile(
    rf"\b(quiero|quisiera|deme|dame|necesito|llevo) (solo )?{_NUMERO}\b"
    r"(?= tarjetas?\b| para\b|\W*$|\s*[,.\n])"
)
_FIEME_CANTIDAD = re.compile(rf"\b(fiar|fiarme|fias?|fie|fi[ae]me) {_NUMERO}\b")
# El nombre que irá escrito en la tarjeta no es el del pedido.
_NOMBRE_EN_LA_TARJETA = re.compile(
    r"\bnombre\b[^?\n]{0,30}\b(en|llev\w*|pon\w*|escrib\w*)\b[^?\n]{0,20}\b(tarjeta|carta|sobre)\b"
)
_NO_ES_NOMBRE = re.compile(
    r"\b(si|no|ok|okey|dale|ya|bueno|listo|claro|hola|gracias|chau|quiero|quisiera|deme|dame|puedo|"
    r"puede|pueden|que|como|cuando|cuant[oa]s?|donde|cual|quien|porque|precio|caro|cuesta|esta|es|"
    r"son|tarjetas?|video|fotos?|qr|pago|pagar|espere|espera|despues|luego|mi|mis|su|sus|tu|para|"
    r"todavia|informacion|info|demo|buen[oa]s|dias|tardes|noches|una?|mejor|otr[oa]|ver|tiene[ns]?)\b"
)
_DICE_QUE_ARMA = re.compile(
    r"\b(armando|preparando|registrando|creando|generando)\b[^.?!\n]{0,25}\b(pedido|tarjetas?)\b|"
    r"\b(armo|preparo|registro|creo|genero)\b (ya |ahora )?(el|su|tu) pedido\b|"
    r"\b(voy|vamos|procedo) a (armar|preparar|registrar|crear|generar)(le|te)? (ya |ahora )?"
    r"(el|su|tu) pedido\b|"
    r"\btarjetas?\b[^.?!\n]{0,40}\b(esta|estan|quedo|quedaron) (armad|registrad|cread)as?\b|"
    r"\bya (arme|registre|cree|prepare)\b[^.?!\n]{0,20}\bpedido\b|"
    r"\bpedido\b[^.?!\n]{0,20}\b(quedo|esta|queda) (armado|registrado|creado|listo|hecho)\b"
)
_PEDIDO_HECHO = re.compile(r"\bpedido p-\d+ registrado\b")


def cantidad_dicha(texto_cliente: str) -> int:
    """«4», «Quiero 2», «cuatro por favor». Cero si no dice claramente cuántas."""
    p = plano(texto_cliente).strip()
    m = _SOLO_CANTIDAD.search(p) or _QUIERO_CANTIDAD.search(p) or _FIEME_CANTIDAD.search(p)
    if not m:
        return 0
    crudo = next(g for g in m.groups() if g and (g.isdigit() or g in _NUMEROS))
    n = int(crudo) if crudo.isdigit() else _NUMEROS[crudo]
    return n if 0 < n <= 50 else 0


def solo_un_numero(texto_cliente: str) -> bool:
    """«1» o «dos», sin nada más."""
    p = plano(texto_cliente).strip(" .,;:!¡*\n")
    return p.isdigit() or p in _NUMEROS


_CAMBIA_A = re.compile(
    rf"\b(pon(le|me|ga|gale)?|cambi\w+( a)?|dej\w+( en)?|que sean|sean|baj\w+ a|sub\w+ a|mejor|"
    rf"solo|en total) {_NUMERO}{_COSA}( en total)?\W*$"
)
_SUMA = re.compile(
    rf"\b(agreg\w*|sum\w*|anad\w*|aument\w*|pon(le|me)?) {_NUMERO}{_COSA}( mas)?\W*$|"
    rf"\b{_NUMERO}( tarjetas?)? mas\W*$"
)


def cantidad_nueva(texto_cliente: str, hay: int) -> int:
    """Con un pedido sin pagar: «mejor ponle 2» → 2, «agrégale una más» → una más de las que hay."""
    p = plano(texto_cliente).strip()
    suma = _SUMA.search(p)
    if suma and (re.search(r"\bmas\W*$", p) or not re.match(r"pon", suma.group(0))):
        return hay + _primer_numero(suma)
    cambio = _CAMBIA_A.search(p)
    return _primer_numero(cambio) if cambio else cantidad_dicha(texto_cliente)


def _primer_numero(hallado: re.Match[str]) -> int:
    crudo = next(g for g in hallado.groups() if g and (g.isdigit() or g in _NUMEROS))
    return int(crudo) if crudo.isdigit() else _NUMEROS[crudo]


_QUEDAN = re.compile(
    rf"\b{_NUMERO} tarjetas?\b[^.?!\n]{{0,25}}\b(list[ao]s?|quedan?|quedaron|preparad\w+)\b|"
    rf"\b(quedan?|son|dejo|cambie a|deje en) (ya |ahora )?(en |las |a )?{_NUMERO} tarjetas?\b"
)


def dice_que_quedan(texto: str) -> int:
    """«3 tarjetas quedan listas»: cuántas da por hechas. Cero si no afirma ninguna."""
    hallado = _QUEDAN.search(_PREGUNTA.sub("", plano(texto).replace("*", "")))
    return _primer_numero(hallado) if hallado else 0


def parece_nombre(texto_cliente: str) -> bool:
    """La respuesta a «¿A nombre de quién?» es solo un nombre: de 1 a 5 palabras, sin nada más."""
    limpio = texto_cliente.strip(" .,;:!¡\n")
    return bool(re.fullmatch(r"[^\W\d_]{2,}([ .'-]+[^\W\d_]+){0,4}", limpio)) and not (
        _NO_ES_NOMBRE.search(plano(limpio))
    )


_ACEPTA = re.compile(
    r"^\W*((si|claro|dale|ya|ok|okey|bueno|por favor|porfa|porfavor|una|esta bien|"
    r"guard[ae](me)?l[ao]s?)\b\W*){1,4}$"
)


def acepta(texto_cliente: str) -> bool:
    """«Sí», «ya, dale», «ok»; «ah ya» y «mm ok» solo son un comentario."""
    return bool(_ACEPTA.search(plano(texto_cliente)))


def acepta_una(texto_cliente: str, ultimo_mensaje: str) -> bool:
    """«¿Le preparo una?» → «Sí»: quiere una."""
    return bool(
        re.search(
            r"\b(preparo|dejo|empezamos con) una\b|\balguien mas a quien\b",
            pregunta_final(ultimo_mensaje),
        )
        and acepta(texto_cliente)
    )


def datos_del_pedido(charla: list[dict[str, str]]) -> tuple[int, str]:
    """Cuántas quiere y a nombre de quién, si ya lo dijo desde su último pedido."""
    cantidad, nombre, pregunto_nombre, ultimo = 0, "", False, ""
    for m in charla:
        dicho = str(m.get("content") or "")
        if m.get("role") == "assistant":
            if _PEDIDO_HECHO.search(plano(dicho).replace("*", "")):
                cantidad = 0  # lo que pidió antes ya está en ese pedido
            pregunto_nombre, ultimo = pide_nombre(dicho), dicho
            continue
        cantidad = cantidad_dicha(dicho) or (1 if acepta_una(dicho, ultimo) else cantidad)
        if pregunto_nombre and parece_nombre(dicho):
            nombre = dicho.strip(" .,;:!¡\n")
            pregunto_nombre = False
    return cantidad, nombre


def dice_que_arma(texto: str) -> bool:
    """«Armando su pedido…» sin signos de pregunta: afirma algo que tiene que haber pasado."""
    return bool(_DICE_QUE_ARMA.search(_PREGUNTA.sub("", plano(texto))))


def sin_decir_que_arma(texto: str) -> str:
    """Quita las frases que dan por armado un pedido que no existe."""
    partes = re.split(r"(?<=[.!?…])(?=\s)|(?=\n)", texto)
    limpio = "".join(p for p in partes if not dice_que_arma(p))
    return re.sub(r"\n{3,}", "\n\n", limpio).strip()


def sin_ultima_pregunta(texto: str) -> str:
    halladas = _PREGUNTA.findall(texto)
    if not halladas:
        return texto
    antes, _, despues = texto.rpartition(halladas[-1])
    return (antes.rstrip() + despues.rstrip()).strip()


def una_sola_pregunta(texto: str, trato: str) -> str:
    """«¿Cuántas quiere y a nombre de quién?» → solo la cantidad: el nombre se pide después."""
    if "?" not in texto:
        return texto
    preguntas = _PREGUNTA.findall(texto)
    juntas = plano(" ".join(preguntas))
    if not (_NOMBRE.search(juntas) and re.search(r"\bcuant[ao]s\b", juntas)):
        return texto
    cuantas = "cuántos" if re.search(r"\bcuantos\b", juntas) else "cuántas"
    quiere = "quieres" if trato == "tu" else "quiere"
    for p in preguntas[1:]:
        texto = texto.replace(p, "")
    texto = texto.replace(preguntas[0], f"¿{cuantas.capitalize()} {quiere}?")
    texto = re.sub(r"(?m)^[ \t]*\([^()\n]*\)\.?[ \t]*$", "", texto)  # la aclaración de lo quitado
    return re.sub(r"(?m)^\s*•\s*$\n?", "", re.sub(r"[ \t]{2,}", " ", texto)).strip()


def sin_despedida(texto: str) -> str:
    """«Quedo atento» cierra la charla en vez de la venta."""
    return re.sub(r"\s*(¡)?quedo atent[oa][^.!?\n]*[.!]?", "", texto, flags=re.I).strip()


def con_punto(texto: str) -> str:
    """«Le envío el video:» → «Le envío el video.»: el video ya salió antes que el texto."""
    return re.sub(r"[ \t]*:\s*$", ".", texto)


def botones(texto: str, propuestos: list[str]) -> list[str]:
    """Solo respuestas que el cliente daría para decidir."""
    final = pregunta_final(texto)
    if _NOMBRE.search(final):
        return []
    if re.search(r"\bcuant[ao]s\b", final):
        return list(CANTIDADES)
    return [
        b
        for b in propuestos
        if "?" not in b
        and "¿" not in b
        and not _ES_PREGUNTA.search(plano(b))
        and not re.search(rf"\b{_MATERIAL}\b", plano(b))
    ]
