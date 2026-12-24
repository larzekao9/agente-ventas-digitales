"""Cómo se ve lo que manda el agente por WhatsApp: productos, categorías, carrito, pedido y pagos.

Lo escribe el código con los datos del ARM (los mismos que muestra la tienda web). El modelo solo
elige qué mostrar y pone la frase de entrada y la de cierre: así no puede inventar nombres,
precios, características ni enlaces.

Formato de WhatsApp: *negrita*, _cursiva_ y listas numeradas «1. …». Las listas numeradas de 2 a
10 filas el canal las vuelve una lista que se toca (ver `execution/choices.py`).
"""

import re
from collections.abc import Iterable
from typing import Any

# Una sola línea por producto en las listas: «1. *Nombre*: Bs 420,00».
MAX_EN_LISTA = 10
MAX_ATRIBUTOS = 3
MAX_DESCRIPCION = 160

ICONO_TIENDA = "🛍️"


def bs(monto: float | int | None) -> str:
    """Monto en bolivianos con formato boliviano: «Bs 1.450,00»."""
    valor = float(monto or 0)
    texto = f"{valor:,.2f}".replace(",", "\u0000").replace(".", ",").replace("\u0000", ".")
    return f"Bs {texto}"


def url(valor: Any) -> str | None:
    texto = str(valor or "").strip()
    return texto or None


def _agotado(p: Any) -> bool:
    return float(getattr(p, "stock", 0) or 0) <= 0


def _hasta_fecha(iso: str | None) -> str:
    """Devuelve « · hasta el dd/mm» si la fecha ISO es válida, o cadena vacía."""
    if not iso or len(iso) < 10:
        return ""
    partes = iso[:10].split("-")
    if len(partes) != 3:
        return ""
    return f" · hasta el {partes[2]}/{partes[1]}"


def _precio_producto(p: Any, *, cursiva_agotado: bool) -> str:
    if _agotado(p):
        return "_Agotado por ahora_" if cursiva_agotado else "agotado por ahora"
    oferta = getattr(p, "oferta", None)
    if oferta is not None:
        precio_of = getattr(oferta, "precio_oferta_bs", None)
        etiqueta = getattr(oferta, "etiqueta", "")
        if precio_of is not None:
            return f"~{bs(p.precio_bs)}~ {bs(precio_of)} ({etiqueta})"
        if etiqueta:
            return f"{bs(p.precio_bs)} ({etiqueta})"
    return bs(p.precio_bs)


def _primera_frase(texto: str) -> str:
    limpio = re.sub(r"\s+", " ", texto or "").strip()
    if not limpio:
        return ""
    corte = re.split(r"(?<=[.!?])\s", limpio, maxsplit=1)[0]
    if len(corte) > MAX_DESCRIPCION:
        corte = corte[: MAX_DESCRIPCION - 1].rsplit(" ", 1)[0] + "…"
    return corte


def enlace_para(productos: list[Any], enlace_tienda: str | None) -> str | None:
    """Un producto: su ficha. Varios de una categoría: esa categoría. Si no: la portada."""
    if len(productos) == 1:
        return url(getattr(productos[0], "enlace", None)) or url(enlace_tienda)
    categorias = {url(getattr(p, "enlaceCategoria", None)) for p in productos}
    if len(categorias) == 1 and (unica := next(iter(categorias))):
        return unica
    return url(enlace_tienda)


def linea_enlace(enlace: str | None, *, uno: bool) -> str:
    if not enlace:
        return ""
    texto = "Fotos y detalles" if uno else "Véalos con fotos en nuestra tienda"
    return f"{ICONO_TIENDA} {texto}: {enlace}"


def ficha_producto(p: Any, *, enlace: str | None) -> str:
    """Un producto con lo mismo que muestra su ficha en la tienda web."""
    filas = [f"*{p.nombre}*"]
    precio = _precio_producto(p, cursiva_agotado=True)
    filas.append(f"{precio} · {p.marca}" if getattr(p, "marca", "") else precio)
    if descripcion := _primera_frase(getattr(p, "descripcion", "")):
        filas.append(descripcion)
    atributos = list((getattr(p, "atributos", None) or {}).items())[:MAX_ATRIBUTOS]
    filas.extend(f"• {clave.capitalize()}: {valor}" for clave, valor in atributos)
    if enlace:
        filas.append(linea_enlace(enlace, uno=True))
    return "\n".join(filas)


def lista_productos(productos: list[Any], *, enlace: str | None) -> str:
    """Varios productos, uno por línea y numerados para poder elegir con un toque o un número."""
    filas = []
    for i, p in enumerate(productos[:MAX_EN_LISTA], start=1):
        precio = _precio_producto(p, cursiva_agotado=False)
        filas.append(f"{i}. *{p.nombre}*: {precio}")
    texto = "\n".join(filas)
    if enlace:
        texto += "\n\n" + linea_enlace(enlace, uno=False)
    return texto


def ofertas(lista: list[Any], *, enlace_tienda: str | None, ya_enviados: set[str]) -> str:
    """Ofertas vigentes del negocio en formato WhatsApp (precio tachado, oferta y vigencia)."""
    filas: list[str] = ["🏷️ *Ofertas vigentes*", ""]
    for o in lista[:MAX_EN_LISTA]:
        hasta = _hasta_fecha(getattr(o, "termina", None))
        etiqueta = getattr(o, "etiqueta", "")
        prods = list(getattr(o, "productos", None) or [])
        if prods:
            for p in prods[:MAX_EN_LISTA]:
                if getattr(p, "precio_oferta_bs", None) is not None:
                    filas.append(
                        f"• *{p.nombre}* — ~{bs(p.precio_bs)}~ {bs(p.precio_oferta_bs)} "
                        f"({etiqueta}){hasta}"
                    )
                else:
                    filas.append(f"• *{p.nombre}* — {etiqueta}{hasta}")
        else:
            filas.append(f"• *{o.nombre}* — {etiqueta}{hasta}")
    texto = "\n".join(filas)
    enlace = url(enlace_tienda)
    if enlace and enlace not in ya_enviados:
        texto += f"\n\n{ICONO_TIENDA} Véalas en nuestra tienda: {enlace}"
    return texto


def mostrar(productos: list[Any], *, enlace_tienda: str | None, ya_enviados: set[str]) -> str:
    """La vista que corresponde: ficha si es uno, lista si son varios.

    El enlace de una ficha o de una categoría va siempre (si vuelven a preguntar, lo útil es
    tenerlo a mano); solo la portada de la tienda no se repite en la misma conversación.
    """
    enlace = enlace_para(productos, enlace_tienda)
    if enlace and enlace == url(enlace_tienda) and enlace in ya_enviados:
        enlace = None
    if len(productos) == 1:
        return ficha_producto(productos[0], enlace=enlace)
    return lista_productos(productos, enlace=enlace)


def lista_categorias(
    grupos: dict[str, list[Any]], *, enlace_tienda: str | None, ya_enviados: set[str]
) -> str:
    """Categorías con cuántos productos tiene cada una; numeradas para tocar."""
    filas = []
    for i, (nombre, productos) in enumerate(list(grupos.items())[:MAX_EN_LISTA], start=1):
        cuantos = len(productos)
        filas.append(
            f"{i}. *{nombre.capitalize()}*: {cuantos} producto{'s' if cuantos != 1 else ''}"
        )
    texto = "\n".join(filas)
    enlace = url(enlace_tienda)
    if enlace and enlace not in ya_enviados:
        texto += f"\n\n{ICONO_TIENDA} Vea todo con fotos en nuestra tienda: {enlace}"
    return texto


def ficha_digital(p: Any, *, enlace: str | None) -> str:
    """El producto digital de un vistazo; las ventajas las cuenta el agente en viñetas."""
    filas = [f"🎁 *{p.nombre}*", f"💰 {_precio_producto(p, cursiva_agotado=True)}"]
    if enlace:
        filas.append(f"👀 Ver la demo: {enlace}")
    return "\n".join(filas)


def _accesos(unidades: int) -> str:
    return (
        "🔗 1 enlace con su PIN" if unidades == 1 else f"🔗 {unidades} enlaces, cada uno con su PIN"
    )


def resumen_carrito(
    lineas: Iterable[dict[str, Any]],
    entrega: str,
    total: float,
    por_cotizar: bool,
    *,
    descuento: float = 0.0,
    nombre: str | None = None,
) -> str:
    """El resumen que el cliente confirma. Termina en «¿Confirma el pedido?» (botones Sí/No)."""
    filas = ["🧾 *RESUMEN DE SU PEDIDO*", ""]
    if nombre:
        filas.append(f"👤 {nombre}")
    lineas_lista = list(lineas)
    for ln in lineas_lista:
        cantidad, precio = int(ln["cantidad"]), float(ln["precio"])
        if float(ln.get("descuento") or 0) > 0:
            lista = float(ln.get("precio_lista") or precio)
            sub = float(precio * cantidad if ln.get("subtotal") is None else ln["subtotal"])
            etiq = f" ({ln['etiqueta_oferta']})" if ln.get("etiqueta_oferta") else ""
            filas.append(
                f"🎁 {cantidad} × {ln['nombre']} — ~{bs(lista * cantidad)}~ {bs(sub)}{etiq}"
            )
        else:
            filas.append(f"🎁 {cantidad} × {ln['nombre']}")
            if cantidad > 1 or len(lineas_lista) > 1:
                filas.append(f"      {bs(precio)} c/u → {bs(precio * cantidad)}")
    filas.append(_accesos(sum(int(ln["cantidad"]) for ln in lineas_lista)))
    filas.append("")
    if descuento > 0:
        filas.append(f"Ahorro: {bs(descuento)}")
    filas.extend([f"💰 *Total: {bs(total)}*", "", "¿Confirma el pedido?"])
    return "\n".join(filas)


def pedido_creado(
    codigo: str,
    items: Iterable[Any],
    total: float,
    entrega: str,
    por_cotizar: bool,
    *,
    descuento: float = 0.0,
    nombre: str | None = None,
) -> str:
    filas = [f"✅ *PEDIDO {codigo} REGISTRADO*", ""]
    if nombre:
        filas.append(f"👤 {nombre}")
    for i in items:
        cant = int(i.cantidad)
        if float(getattr(i, "descuento_bs", 0) or 0) > 0:
            lista = float(getattr(i, "precio_lista_bs", None) or i.precio_unitario_bs)
            oferta = getattr(i, "oferta", None)
            etiq = f" ({oferta.etiqueta})" if oferta else ""
            filas.append(f"🎁 {cant} × {i.nombre} — ~{bs(lista * cant)}~ {bs(i.subtotal_bs)}{etiq}")
        else:
            filas.append(f"🎁 {cant} × {i.nombre}")
    if descuento > 0:
        filas.append(f"Ahorro: {bs(descuento)}")
    filas.append(f"💰 *Total: {bs(total)}*")
    return "\n".join(filas)


def formas_de_pago(metodos: Iterable[Any], *, con_qr: bool, confianza: str = "") -> str:
    """Los pasos para pagar, uno por línea."""
    filas = ["💳 *CÓMO PAGAR*", ""]
    # Con la garantía al pie, el titular del QR ya sale ahí: no se dice dos veces.
    otros = [m for m in metodos if not (confianza and str(getattr(m, "tipo", "")) == "qr")]
    if otros:
        filas.extend([*(f"• *{m.nombre}*: {m.detalle}" for m in otros), ""])
    pasos = ["Mándeme aquí la foto del comprobante"]
    if con_qr:
        # Casi todos lo reciben en el mismo celular con el que pagan: no hay con qué escanearlo.
        pasos = [
            "Guarde este QR en su celular",
            "En la app de su banco entre a *pagar con QR*, toque *subir imagen* y elíjalo",
            "Escriba el total exacto de su pedido",
            *pasos,
        ]
    else:
        pasos = ["Pague el total exacto de su pedido", *pasos]
    filas.extend(f"{n}\ufe0f\u20e3 {paso}" for n, paso in enumerate(pasos, start=1))
    filas.extend(["", "🔎 Una persona lo valida y le confirma por este chat."])
    if confianza:
        filas.extend(["", confianza])
    return "\n".join(filas)
