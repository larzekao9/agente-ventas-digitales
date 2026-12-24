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
    # «¿Cuándo me llega, mañana?» pregunta otra cosa: la contesta la IA.
    return "" if clave in ("saldo", "pensarlo") and "?" in texto else clave


def dice_para_quien(texto: str) -> bool:
    """«Bueno, es para Mariela», ya con el pedido hecho."""
    return bool(_DICE_PARA_QUIEN.search(plano(texto).strip()))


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
