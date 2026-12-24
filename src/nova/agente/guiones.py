"""Lo que el agente dice siempre igual: la apertura, la garantía junto al QR y cada duda.

Los textos los aprobó el dueño (PROPUESTA-VENTAS.md, 24-dic-2026). Van por código porque en los
chats reales la IA inventó unas 40 aperturas distintas. Lo que se afirma (precio, titular del QR y
devolución) sale siempre de la plataforma.
"""

from __future__ import annotations

import re
from typing import Any

from nova.agente.venta import cantidad_dicha, es_delicado, plano, se_siente_estafado
from nova.agente.vistas import bs

_GENERICO = re.compile(
    r"\b(info|informacion|interesa\w*|precios?|comprar la tarjeta|hola+|buen[oa]s|que tal|"
    r"saludos)\b"
)
_PREGUNTA_ALGO = re.compile(
    r"\b(como|cuando|donde|cuant[oa]s?|cual(es)?|quien|por ?que|que (es|son|trae|incluye|venden?)|"
    r"puedo|se puede|para (mi|mis|un|una|el|la))\b"
)


def precio(monto: float) -> str:
    """«Bs 20»: sin los decimales cuando no hacen falta."""
    return bs(monto).removesuffix(",00")


def es_entrada_generica(texto: str) -> bool:
    """El mensaje del anuncio, un saludo o «info»: no pregunta nada que haya que contestar."""
    p = plano(texto).strip()
    if "?" in p or cantidad_dicha(texto) or es_delicado(texto) or _PREGUNTA_ALGO.search(p):
        return False
    return len(p.split()) <= 1 or (len(p.split()) <= 16 and bool(_GENERICO.search(p)))


def apertura(producto: Any, *, tienda: str, demo: str, usted: bool) -> str:
    """El primer mensaje, siempre el mismo. El video sale justo antes."""
    sus, su, le = ("sus", "su", "le") if usted else ("tus", "tu", "te")
    filas = [
        f"¡Hola! Bienvenido a *{tienda}* 🎄",
        "",
        f"Esta es la *{producto.nombre}*: se abre como un sobre, con música, {sus} fotos y "
        f"{su} carta 💌",
        "",
        f"💰 *{precio(producto.precio_bs)}*, pago único. Quien la recibe solo toca un enlace.",
    ]
    if demo:
        filas.append(f"👀 Ver la demo: {demo}")
    return "\n".join([*filas, "", f"¿Cuántas {le} preparo?"])


def retomar(cantidad: int, *, usted: bool, guardada: bool = False) -> str:
    """Ya dijo cuántas: se le ofrece dejarlas listas, sin pedirle nada más."""
    le = "Le" if usted else "Te"
    if guardada:
        return f"¿{le} dejo una guardada?" if cantidad == 1 else f"¿{le} dejo las {cantidad}?"
    return f"¿{le} preparo una?" if cantidad == 1 else f"¿{le} preparo las {cantidad}?"


def nombre_de_perfil(crudo: str | None) -> str:
    """El nombre de WhatsApp sin emojis ni adornos; vacío si no queda uno legible."""
    limpio = re.sub(r"[^\w .'-]|[\d_]", " ", crudo or "", flags=re.UNICODE)
    limpio = " ".join(p for p in limpio.split() if re.search(r"[^\W\d_]", p))[:60].strip(" .'-")
    if len(re.sub(r"[^a-z]", "", plano(limpio))) < 3 or plano(limpio) in ("cliente", "eliminado"):
        return ""
    return " ".join(p[:1].upper() + p[1:] for p in limpio.split())


# --- Confianza ---


def titular_del_qr(metodos: Any) -> str:
    """El nombre que el cliente va a ver en la app de su banco."""
    for m in metodos or []:
        if hallado := re.search(r"a nombre de\s+(.+)", str(getattr(m, "detalle", "")), re.I):
            return hallado.group(1).strip(" .*")
    return ""


async def devuelve_si_no_se_uso(arm: Any, tenant_id: str) -> bool:
    """Solo se promete si la política publicada lo dice; si la cambian, deja de decirse."""
    try:
        halladas = await arm.search_policies(tenant_id=tenant_id, query="reembolso", k=3)
        dicho = plano(" ".join(str(h.texto) for h in halladas))
    except Exception:  # sin la política no se afirma nada
        return False
    return "no se uso" in dicho and "devuelve el total" in dicho


def junto_al_qr(titular: str, tienda: str, *, devuelve: bool, usted: bool) -> str:
    partes = []
    if titular:
        de = f", de {tienda}" if tienda else ""
        verifica = "verifíquelo" if usted else "verifícalo"
        partes.append(f"El QR sale a nombre de *{titular}*{de}: {verifica} antes de pagar.")
    if devuelve:
        partes.append(
            "Si todavía no usó su tarjeta, le devolvemos el total."
            if usted
            else "Si todavía no usaste tu tarjeta, te devolvemos el total."
        )
    return f"🔒 {' '.join(partes)}" if partes else ""


# --- Dudas ---

_DUDAS = {
    "confianza": re.compile(
        r"\b(confiable|confianza|no (me )?(confi\w*|fio)|desconfi\w*|(es|sera|esto es) "
        r"(seguro|real|verdad|legal)|de verdad (llega|funciona))\b"
    ),
    "caro": re.compile(r"\b(car[oa]s?|carisim[oa]s?|mucha plata|muy alto)\b"),
    "saldo": re.compile(
        r"\bno (tengo|cuento con) (\w+ )?(saldo|plata|dinero|efectivo)\b|\bsin saldo\b|"
        r"\b(mas tarde|luego|despues|al rato|manana|en la noche)\b"
    ),
    "pensarlo": re.compile(
        r"\b(lo|la|voy a|dejeme|dejame|tengo que) (voy a )?"
        r"(pens\w+|piens\w+|consult\w+|analiz\w+)\b"
    ),
}
_FAMILIA = {
    "mama": "mamá", "madre": "mamá", "papa": "papá", "padre": "papá", "esposo": "esposo",
    "esposa": "esposa", "novio": "novio", "novia": "novia", "enamorado": "enamorado",
    "enamorada": "enamorada", "pareja": "pareja", "hijo": "hijo", "hija": "hija",
    "hermano": "hermano", "hermana": "hermana", "abuelo": "abuelo", "abuela": "abuela",
    "amigo": "amigo", "amiga": "amiga", "tio": "tío", "tia": "tía",
}  # fmt: skip
_PARA_ALGUIEN = re.compile(
    r"^\W*((es|seria|sera|quiero|la quiero|lo quiero)\W+)?(para\W+)?mi\W+"
    rf"({'|'.join(_FAMILIA)})\b\W*(\w+\W*){{0,2}}$"
)
_DICE_PARA_QUIEN = re.compile(r"^\W*(\w+\W+){0,3}(es|va|seria|sera)\W+para\b[^?]{1,40}$")


def que_duda(texto: str) -> str:
    """«confianza», «caro», «saldo», «pensarlo», «persona» o vacío. Solo mensajes cortos."""
    p = plano(texto).strip()
    if len(p.split()) > 14 or cantidad_dicha(texto) or es_delicado(texto):
        return ""
    if se_siente_estafado(texto) and "?" not in texto:
        return ""  # acusa: eso no es una duda, es un reclamo
    if _PARA_ALGUIEN.search(p):
        return "persona"
    clave = next((k for k, patron in _DUDAS.items() if patron.search(p)), "")
    if clave == "saldo" and pregunta_que_sigue(texto):
        return ""
    # «¿Cuándo me llega, mañana?» pregunta otra cosa: la contesta la IA.
    return "" if clave in ("saldo", "pensarlo") and "?" in texto else clave


def dice_para_quien(texto: str) -> bool:
    """«Bueno, es para Mariela», ya con el pedido hecho."""
    return bool(_DICE_PARA_QUIEN.search(plano(texto).strip()))


_NO_ES_PARA_MAMA = re.compile(
    r"\bpara otra persona\b|\bno (es |seria |la quiero |lo quiero )?para (mi )?(mama|madre)\b"
)


def no_es_para_mama(texto: str) -> bool:
    """Vio «Mamá» en las fotos de ejemplo y cree que la tarjeta es solo para ella."""
    p = plano(texto)
    return len(p.split()) <= 16 and bool(_NO_ES_PARA_MAMA.search(p))


def sirve_para_quien_sea(*, usted: bool, con_pedido: bool) -> tuple[str, list[str]]:
    quiera, escribe, sus = ("usted quiera", "usted escribe", "sus") if usted else (
        "tú quieras", "tú escribes", "tus",
    )  # fmt: skip
    dicho = (
        f"Sí, sirve para quien {quiera} 😊 Lo de «Mamá» es solo un ejemplo: {escribe} el nombre, "
        f"la carta y pone{'' if usted else 's'} {sus} fotos."
    )
    if con_pedido:
        su = "Su" if usted else "Tu"
        return f"{dicho}\n\n{su} pedido ya está hecho: solo falta el pago.", []
    return f"{dicho}\n\n¿Cuántas {'le' if usted else 'te'} preparo?", []


# --- Qué pasa después de pagar ---

_TRAS_PAGAR = (
    r"(luego|despues) (de |que )?(ya )?(yo )?(pag\w+|cancel\w+|deposit\w+|transf\w+)|"
    r"(cuando|una vez|al) (que )?(ya )?(yo )?(pag\w+|cancel\w+|deposit\w+|transf\w+)|"
    r"ya pagad[oa]"
)
_INTERROGA = (
    r"cual(es)?|como|donde|que (pasa|sigue|hago|hacemos|viene|hay|tengo|debo|me|recibo|mas|es)"
)
_QUE_SIGUE = re.compile(
    rf"\b({_TRAS_PAGAR})\b.*\b({_INTERROGA})\b|\b({_INTERROGA})\b.*\b({_TRAS_PAGAR})\b|"
    r"\b(siguiente|proximo) paso\b|\bque sigue\b|\b(que|y) (pasa|hago) (luego|despues)\b|"
    r"\bcual es el (proceso|procedimiento)\b"
)
_ANUNCIA_PAGO = re.compile(r"\b(aviso|escribo|mando|envio|confirmo)\b")
_CUANTO_TARDA = re.compile(r"\b(cuando (me )?(llega|mandan|envian)|cuanto|tarda\w*|demora\w*)\b")


def pregunta_que_sigue(texto: str) -> bool:
    """Caso real: «Luego de pagar cuál es el siguiente paso» se entendió como «pago luego»."""
    p = plano(texto)
    return (
        len(p.split()) <= 20
        and bool(_QUE_SIGUE.search(p))
        and not _ANUNCIA_PAGO.search(p)
        and not _CUANTO_TARDA.search(p)
    )


def como_se_usa(*, usted: bool) -> str:
    """Los pasos desde que recibe su acceso hasta que manda la tarjeta."""
    if usted:
        return (
            "1️⃣ Abra el enlace y escriba el PIN\n"
            "2️⃣ Elija el escenario, ponga sus fotos y escriba su carta\n"
            "3️⃣ Toque *Obtener el enlace* y mándela por WhatsApp"
        )
    return (
        "1️⃣ Abre el enlace y escribe el PIN\n"
        "2️⃣ Elige el escenario, pon tus fotos y escribe tu carta\n"
        "3️⃣ Toca *Obtener el enlace* y mándala por WhatsApp"
    )


def que_sigue(*, usted: bool, con_pedido: bool, en_revision: bool) -> str:
    su, le = ("su", "le") if usted else ("tu", "te")
    if en_revision:
        antes = f"Ya tenemos {su} comprobante. Cuando una persona lo confirme"
    elif usted:
        antes = (
            "Después de pagar, mándeme aquí la foto del comprobante. Cuando una persona lo confirme"
        )
    else:
        antes = (
            "Después de pagar, mándame aquí la foto del comprobante. Cuando una persona lo confirme"
        )
    cierre = "Quien la recibe solo la abre, sin PIN 💌"
    if not con_pedido and not en_revision:
        cierre += f"\n\n¿Cuántas {le} preparo?"
    return (
        f"{antes}, {le} llegan por este chat *{su} enlace y {su} PIN* 🔐\n\n"
        f"{como_se_usa(usted=usted)}\n\n{cierre}"
    )


# --- Dice que ya pagó y no manda la foto ---

_YA_PAGO = re.compile(
    r"\bya ((se )?(lo|la|le|les|te) )?(hice|ise|ice|hize|pague|transferi|deposite|yapee)\b|"
    r"\bya (te|le|les) (llego|pague)\b|\bpago (hecho|realizado)\b|\bacabo de (pagar|transferir)\b"
)
_AUN_NO_PAGO = re.compile(r"\b(no|cuando|si|luego|despues|una vez|apenas)\b")


def dice_que_ya_pago(texto: str) -> bool:
    p = plano(texto)
    return (
        "?" not in p
        and len(p.split()) <= 14
        and bool(_YA_PAGO.search(p))
        and not _AUN_NO_PAGO.search(p)
    )


def falta_el_comprobante(total: str, *, usted: bool) -> str:
    if usted:
        return (
            "Gracias por avisar 🙏 Para ubicar su pago solo me falta la *foto del comprobante*:\n\n"
            "1️⃣ Entre a la app de su banco, a *movimientos* o *historial*\n"
            f"2️⃣ Abra el pago de {total} y haga una captura\n"
            "3️⃣ Mándemela por aquí\n\n"
            "Con eso una persona lo confirma y le llega su enlace."
        )
    return (
        "Gracias por avisar 🙏 Para ubicar tu pago solo me falta la *foto del comprobante*:\n\n"
        "1️⃣ Entra a la app de tu banco, a *movimientos* o *historial*\n"
        f"2️⃣ Abre el pago de {total} y haz una captura\n"
        "3️⃣ Mándamela por aquí\n\n"
        "Con eso una persona lo confirma y te llega tu enlace."
    )


_CUANDO = re.compile(
    r"\ba (q|k|que|ke) hora\b|\bcuanto (falta|tarda\w*|demora\w*|tiempo|mas)\b|"
    r"\b(tarda|demora)n? mucho\b|\bcuando (me )?(llega|mandan|envian|aprueban|confirman|estara)\b"
)


def pregunta_cuando(texto: str) -> bool:
    p = plano(texto)
    return len(p.split()) <= 12 and bool(_CUANDO.search(p))


def ya_lo_revisan(*, usted: bool) -> str:
    """«A q hora pues»: sin prometer una hora, pero sin sonar a que nadie lo mira."""
    su, le = ("su", "le") if usted else ("tu", "te")
    return (
        f"El equipo ya tiene {su} comprobante 😊 Apenas lo confirmen, {le} llegan aquí mismo "
        f"{su} enlace y {su} PIN. No hace falta que mande{'' if usted else 's'} nada más."
    )


# --- Cambio de cantidad ---


def confirmar_cambio(hay: int, nueva: int, total: str, *, usted: bool) -> str:
    """Un «1» suelto puede ser un dedazo o el paso 1 del pago: se pregunta antes de cambiar."""
    su = "Su" if usted else "Tu"
    return f"{su} pedido es de *{hay}* ({total}).\n\n¿Lo dejo en {hay} o lo cambio a {nueva}?"


def cambio_hecho(antes: int, ahora: int, total: str, *, usted: bool) -> str:
    """Va dentro del bloque de cobro: antes cuántas, ahora cuántas y el total nuevo."""
    return (
        f"✏️ *Cambié {'su' if usted else 'tu'} pedido*: antes {antes}, ahora *{ahora}*. "
        f"Total nuevo: *{total}*"
    )


def resolver_duda(
    clave: str,
    texto: str,
    *,
    usted: bool,
    monto: float,
    titular: str,
    devuelve: bool,
    con_pedido: bool,
) -> tuple[str, list[str]]:
    """La respuesta aprobada para cada duda y los botones que la acompañan."""
    su, le, sus = ("su", "le", "sus") if usted else ("tu", "te", "tus")
    if clave == "confianza":
        razones = ["puede ver la demo antes de pagar" if usted else "puedes ver la demo antes"]
        if titular:
            razones.append(f"el QR sale a nombre de *{titular}*")
        if devuelve:
            razones.append(
                "si no usó la tarjeta, se le devuelve el total"
                if usted
                else "si no usaste la tarjeta, se te devuelve el total"
            )
        lista = f"{', '.join(razones[:-1])} y {razones[-1]}" if len(razones) > 1 else razones[0]
        bueno = "Es bueno que pregunte" if usted else "Es bueno que preguntes"
        if con_pedido:
            return f"{bueno} 😊 {lista[:1].upper()}{lista[1:]}.", []
        return (
            f"{bueno} 😊 {lista[:1].upper()}{lista[1:]}.\n\n¿{le.capitalize()} preparo una?",
            ["Quiero 1", "Quiero 2"],
        )
    if clave == "pensarlo":
        falta = "¿Qué le falta saber" if usted else "¿Qué te falta saber"
        return (
            f"Claro 😊\n\n{falta}: cómo se arma, cómo {le} llega o cómo se paga?",
            ["Cómo se arma", f"Cómo {le} llega", "Cómo se paga"],
        )
    if clave == "caro":
        dicho = f"Son *{precio(monto)}* una sola vez, con {sus} fotos, {su} carta y música 💌"
        if con_pedido:
            return dicho, []
        return f"{dicho}\n\n¿Empezamos con una?", ["Quiero 1", "Quiero 2"]
    if clave == "saldo":
        cuando = "pague, mándeme" if usted else "pagues, mándame"
        if con_pedido:
            return (
                f"Sin problema 😊 {su.capitalize()} pedido queda guardado *3 días*. Cuando "
                f"{cuando} aquí la foto del comprobante.",
                [],
            )
        paga = "paga cuando pueda" if usted else "pagas cuando puedas"
        return (
            f"Sin problema 😊 {le.capitalize()} puedo dejar el pedido guardado *3 días* y {paga}."
            f"\n\n¿{le.capitalize()} dejo una guardada?",
            ["Sí, guárdemela" if usted else "Sí, guárdamela"],
        )
    hallado = _PARA_ALGUIEN.search(plano(texto).strip())
    quien = _FAMILIA[next(g for g in (hallado.groups() if hallado else ()) if g in _FAMILIA)]
    imagina = "Imagínese" if usted else "Imagínate"
    return (
        f"Qué lindo 🥰 {imagina} cuando abra el sobre y vea {sus} fotos.\n\n"
        f"¿{le.capitalize()} preparo una para {su} {quien}?",
        ["Quiero 1", "Quiero 2"],
    )


def ofrecer_persona(*, usted: bool) -> str:
    """Le dieron las razones y sigue sin confiar: lo que falta es hablar con alguien."""
    le, prefiere, quiere = ("Le", "prefiere", "Quiere") if usted else ("Te", "prefieres", "Quieres")
    return (
        f"{le} entiendo 😊 Si {prefiere}, una persona del equipo {le.lower()} escribe por este "
        f"mismo chat.\n\n¿{quiere} que le avise?"
    )


def ya_se_lo_dijo(respuesta: str, charla: list[dict[str, str]]) -> bool:
    """Cada respuesta sale una sola vez por chat: la segunda vez conversa la IA."""
    primera = plano(respuesta.split("\n")[0])
    return any(primera in plano(m["content"]) for m in charla if m.get("role") == "assistant")


def otra_mas(monto: float, *, usted: bool) -> str:
    """Una sola vez, cuando ya tiene sus accesos."""
    quiera, le = ("quiera", "Le") if usted else ("quieras", "Te")
    return (
        f"{le} preparo otra por {precio(monto)} 🎄\n\n"
        f"¿Hay alguien más a quien {quiera} sorprender esta Navidad?"
    )
