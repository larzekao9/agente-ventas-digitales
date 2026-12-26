"""Las herramientas que Claude puede usar y los controles que el código no le deja saltar.

Controles (los aplica este archivo, no el modelo):
- Precios, totales y stock salen del sistema del negocio; Claude solo los comunica.
- Un pedido se crea solo si en el turno ANTERIOR se mostró el resumen armado por el código y el
  cliente respondió que sí. Igual para cancelar un pedido.
- No hay herramienta para confirmar pagos, dar descuentos ni cambiar precios.
- El negocio y el cliente los pone el servidor: ninguna herramienta los recibe del modelo.
"""

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import Any

import structlog

from nova.agente import catalogo, guiones, venta, vistas
from nova.arm.client import ArmApiError, ArmUnavailableError, OrderSystem
from nova.execution.arm_tools import tool_registrar_comprobante
from nova.execution.commerce_flow import normalize
from nova.execution.receipt_extractor import extracted_to_arm_datos
from nova.security.molestia import es_vulgar

logger = structlog.get_logger(__name__)

MAX_BUSQUEDA = 12

# «sí», «dale», «confirmo», «ya, ármalo»… sin un «no» suelto delante.
_SI_RE = re.compile(
    r"\b(si|sii+|sip|claro|dale|ok|okey|okay|listo|confirmo|confirmado|de una|ya|bueno|perfecto|"
    r"correcto|hazlo|armalo|mandalo|procede|adelante|eso|exacto|asi es|va)\b"
)
_NO_RE = re.compile(r"\b(no|nop|nel|todavia|espera|esperame|cancela|cambia|pero)\b")


def dijo_que_si(texto: str) -> bool:
    """Un sí corto y sin negación. Es el único paso que deja crear o cancelar un pedido."""
    t = normalize(texto)
    if len(t) > 80 or _NO_RE.search(t):
        return False
    return bool(_SI_RE.search(t)) or "confirm" in t


def _item_schema() -> dict[str, Any]:
    return {
        "type": "array",
        "minItems": 1,
        "items": {
            "type": "object",
            "properties": {
                "producto_id": {
                    "type": "string",
                    "description": "El id exacto del catálogo, tal cual",
                },
                "cantidad": {"type": "integer", "minimum": 1, "maximum": 999},
            },
            "required": ["producto_id", "cantidad"],
        },
    }


ENTREGA = {"type": "string", "enum": ["recojo", "delivery"]}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "ver_catalogo",
        "description": "Lista los productos digitales disponibles con su precio.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "mostrar_material",
        "description": (
            "Muestra al cliente fotos, video o enlace de demo de un producto digital. "
            "Usa tipo='foto', 'video' o 'demo'. Se manda sin preguntar si lo quiere ver. "
            "Para fotos di el `tema`: 'escenarios' (una foto de cada escenario para elegir), "
            "'como_llega' (del sobre a la tarjeta abierta, paso a paso), 'carta' (cómo se escribe "
            "y cómo la lee) o 'panel' (cómo la arma quien compra). Salen todas las de ese tema."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "producto_id": {"type": "string", "description": "Slug del producto"},
                "tipo": {"type": "string", "enum": ["foto", "video", "demo"]},
                "tema": {"type": "string", "enum": list(venta.TEMAS)},
                "numero": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Cuál foto o video mandar, si hay varios y no hay tema",
                },
            },
            "required": ["producto_id", "tipo"],
        },
    },
    {
        "name": "ver_categoria",
        "description": (
            "Productos de una categoría del mapa, con precio (de a 80; usa `pagina` para "
            "ver más). Úsala para recomendar o cuando el cliente describe algo sin nombrarlo."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "categoria": {"type": "string"},
                "pagina": {"type": "integer", "minimum": 1},
            },
            "required": ["categoria"],
        },
    },
    {
        "name": "buscar_productos",
        "description": (
            "Busca productos por palabras y por sentido («algo para cortar fierro») y devuelve "
            "el detalle completo con descripción. Lo que no aparece aquí ni en el mapa no existe."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"consulta": {"type": "string"}},
            "required": ["consulta"],
        },
    },
    {
        "name": "mostrar_productos",
        "description": (
            "Muestra al cliente productos del catálogo con su precio, características, foto y el "
            "enlace a la tienda web, ya ordenados. Úsala SIEMPRE que vayas a presentar productos "
            "(uno o varios, máximo 10), en vez de escribirlos tú. Pasa los ids exactos."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 10,
                    "description": "Ids de producto, p. ej. HE-003",
                }
            },
            "required": ["ids"],
        },
    },
    {
        "name": "mostrar_categorias",
        "description": (
            "Muestra al cliente las categorías de la tienda, con cuántos productos tiene cada una "
            "y el enlace a la tienda web. Úsala cuando pregunte qué venden o qué hay."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "cotizar",
        "description": (
            "Calcula el total exacto de una lista de productos digitales. Úsala SIEMPRE que digas "
            "un total o una suma: nunca sumes tú."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"items": _item_schema()},
            "required": ["items"],
        },
    },
    {
        "name": "armar_pedido",
        "description": (
            "Arma el pedido digital. Si el cliente ya dijo cuántas, el sistema lo CREA y le manda "
            "el QR en esta misma respuesta; si no, devuelve el RESUMEN para confirmar. "
            "Nunca le preguntes el nombre: el sistema usa el suyo. Reemplaza el carrito anterior."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "items": _item_schema(),
                "nombre": {
                    "type": "string",
                    "description": (
                        "Solo si el cliente dijo por su cuenta a nombre de quién va el pedido. No "
                        "lo preguntes ni lo inventes."
                    ),
                },
                "reemplaza_pedido": {"type": "string"},
            },
            "required": ["items"],
        },
    },
    {
        "name": "modificar_pedido",
        "description": (
            "Cambia un pedido del cliente que AÚN NO está pagado: agregar o quitar productos o "
            "fijar cantidades. Devuelve el pedido con su nuevo total."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "codigo": {"type": "string", "description": "Código del pedido, p. ej. P-0001"},
                "agregar": {
                    **_item_schema(),
                    "description": "Productos que se SUMAN a lo que ya tiene el pedido",
                },
                "quitar": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Ids de producto que se sacan del pedido",
                },
                "cantidades": {
                    "type": "array",
                    "description": "Cantidad TOTAL nueva de un producto que ya está (0 lo quita)",
                    "items": {
                        "type": "object",
                        "properties": {
                            "producto_id": {"type": "string"},
                            "cantidad": {"type": "integer", "minimum": 0, "maximum": 50},
                        },
                        "required": ["producto_id", "cantidad"],
                    },
                },
            },
            "required": ["codigo"],
        },
    },
    {
        "name": "confirmar_pedido",
        "description": (
            "Crea el pedido armado. Solo funciona si en tu mensaje anterior mostraste el resumen y "
            "el cliente acaba de decir que sí."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "descartar_carrito",
        "description": "El cliente ya no quiere el pedido que estaba armando.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "mis_pedidos",
        "description": (
            "Pedidos de ESTE cliente: código, productos, total, estado del pedido, del pago "
            "(pendiente, por_validar, pagado…) y de la entrega."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "datos_del_negocio",
        "description": "Horario, dirección, ubicación, si hay delivery y dónde se recoge.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "datos_de_pago",
        "description": (
            "Formas de pago, cuentas y QR del negocio. El QR se envía al cliente como imagen."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "politicas",
        "description": "Busca en las políticas del negocio (cambios, garantía, envíos, factura…).",
        "input_schema": {
            "type": "object",
            "properties": {"consulta": {"type": "string"}},
            "required": ["consulta"],
        },
    },
    {
        "name": "cancelar_pedido",
        "description": (
            "Cancela un pedido del cliente que no está pagado. La primera vez solo prepara la "
            "pregunta de confirmación; se cancela cuando el cliente responde que sí y la llamas "
            "otra vez con el mismo código."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"codigo": {"type": "string"}},
            "required": ["codigo"],
        },
    },
    {
        "name": "pedir_devolucion",
        "description": (
            "Abre una solicitud de devolución de un pedido pagado; la revisa una persona."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "codigo": {"type": "string"},
                "motivo": {"type": "string"},
                "items": _item_schema(),
            },
            "required": ["codigo", "motivo"],
        },
    },
    {
        "name": "registrar_comprobante",
        "description": (
            "Registra la foto de comprobante que el cliente acaba de enviar. "
            "No confirma el pago: una persona lo valida."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "fuera_de_tema",
        "description": (
            "Úsala cuando el mensaje del cliente no tiene que ver con la tienda: bromas, "
            "provocaciones, preguntas de otros temas, pedirte que hagas otra cosa, cadenas, "
            "stickers o textos sin sentido. No la uses si pregunta algo de productos, pedidos, "
            "pagos, envíos o políticas, aunque lo diga raro."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "tipo": {
                    "type": "string",
                    "enum": ["otro_tema", "sin_sentido", "burla", "insulto_o_acoso"],
                }
            },
            "required": ["tipo"],
        },
    },
    {
        "name": "pasar_a_persona",
        "description": (
            "Deja el caso a una persona del equipo con un resumen. Úsala para mayoreo, descuentos, "
            "reclamos, pagos que el cliente dice haber hecho y no aparecen, o si lo pide."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"resumen": {"type": "string"}, "codigo": {"type": "string"}},
            "required": ["resumen"],
        },
    },
]


# Pasado esto el comprobante se registra igual, sin datos leídos: lo revisa una persona.
SEGUNDOS_LECTURA_FOTO = 25.0


@dataclass
class Turno:
    """Lo que necesitan las herramientas en este turno y lo que dejan para el siguiente."""

    arm: OrderSystem
    tenant_id: str
    resource_id: str
    message_id: str
    texto_cliente: str
    carrito: dict[str, Any] | None
    pendiente: dict[str, Any] | None
    resumen_previo: bool
    modelos: Any = None  # para la búsqueda por sentido (vectores)
    usadas: list[str] = field(default_factory=list)
    salidas: list[str] = field(default_factory=list)
    resumen_nuevo: str = ""
    pedido_creado: str = ""
    carrito_descartado: bool = False
    pasar_a_persona: bool = False
    # Peso del mensaje fuera de tema (0 = habla de la tienda); el código cuenta los seguidos.
    fuera_de_tema: int = 0
    imagen: dict[str, Any] | None = None
    nota_memoria: dict[str, str] = field(default_factory=dict)
    cantidad_dicha: int = 0  # cuántas pidió, también al decir que sí a «¿le preparo una?»
    charla_cliente: str = ""  # todo lo que el cliente ha escrito, con el mensaje de ahora
    pedidos_abiertos: list[dict[str, Any]] = field(default_factory=list)  # sin pagar, modificables
    en_revision: list[str] = field(default_factory=list)  # con comprobante, sin revisar todavía
    vistas: list[str] = field(default_factory=list)  # bloques que dibuja el código
    vista_fija: bool = False  # el bloque es la respuesta: del modelo queda solo la entrada
    enlace_tienda: str | None = None
    nombre_tienda: str = ""  # para presentarse en el primer mensaje
    rubro_tienda: str = ""
    enlaces_previos: set[str] = field(default_factory=set)  # ya enviados en la conversación
    mostrados: list[str] = field(default_factory=list)
    productos: list[Any] = field(default_factory=list)  # el catálogo de este turno
    nombres_catalogo: set[str] = field(default_factory=set)  # nombres en minúsculas, sin tildes
    botones: list[str] = field(default_factory=list)  # respuestas para tocar (máx. 3)
    contexto: str = ""  # lo que Claude ya sabe de la tienda este turno (para revisar plazos)
    foto: bytes | None = None
    foto_mime: str = ""
    tipo_foto: str = ""
    objeto_foto: str = ""
    extractor: Any = None
    lectura: asyncio.Future[Any] | None = None  # la foto se lee mientras se clasifica
    comprobante_registrado: bool = False
    comprobante_error: str = ""
    inyeccion_en_foto: bool = False
    nombre_perfil: str = ""  # el de su WhatsApp: con ese se registra el pedido
    pedidos: list[Any] = field(default_factory=list)  # todos los suyos, como están en el sistema
    pedidos_leidos: bool = False  # la plataforma contestó: se sabe si tiene pedidos y pagos
    hechas: set[str] = field(default_factory=set)  # herramientas que terminaron bien
    ficha: str = ""  # tienda y catálogo tal como los da el sistema
    persona_avisada: bool = False
    ya_pagados: list[str] = field(default_factory=list)  # lo dijo el sistema al intentar cambiarlos
    qr_empujado: bool = False  # el QR del pedido va en esta respuesta sin que lo pidiera

    def _paso(self, nombre: str) -> str:
        return f"{nombre}:{len(self.usadas)}"


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def _items(raw: Any) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    for item in raw or []:
        pid = str(item.get("producto_id") or "").strip()
        qty = int(item.get("cantidad") or 0)
        if pid and 0 < qty <= 999:
            out.append((pid, qty))
    return out


def _cantidades(raw: Any) -> list[tuple[str, int]]:
    """Cantidades totales nuevas; a diferencia de `_items`, el 0 vale (quita el producto)."""
    out: list[tuple[str, int]] = []
    for item in raw or []:
        pid = str(item.get("producto_id") or "").strip()
        try:
            qty = int(item.get("cantidad"))
        except (TypeError, ValueError):
            continue
        if pid and 0 <= qty <= 999:
            out.append((pid, qty))
    return out


# Con estos motivos el cambio no es posible y lo atiende una persona.
_ATIENDE_PERSONA = {"ya_pagado", "pago_en_revision", "ya_despachado", "ya_cancelado"}


def _rechazo_de_modificar(exc: ArmApiError) -> dict[str, Any]:
    d = exc.detalles or {}
    out: dict[str, Any] = {"error": exc.message, "motivo": exc.codigo}
    if exc.codigo in _ATIENDE_PERSONA or d.get("requierePersona"):
        out["siguiente_paso"] = "No se puede cambiar. Díselo con claridad y usa `pasar_a_persona`."
    elif exc.codigo == "stock_insuficiente":
        out["producto"] = d.get("productoId")
        out["disponibles"] = d.get("disponibles")
        out["siguiente_paso"] = (
            "No alcanza el stock: dile cuántas unidades hay y pregunta qué prefiere."
        )
    elif exc.codigo == "pedido_no_existe":
        out["siguiente_paso"] = "Revisa el código con `mis_pedidos` antes de volver a intentar."
    return out


# «Otro pedido aparte» es una decisión del cliente, no del modelo.
_QUIERE_APARTE = re.compile(r"\b(aparte|separado|otro pedido|pedido nuevo|nuevo pedido)\b")


def _valor(x: Any) -> str:
    return str(getattr(x, "value", x) or "")


def pedidos_abiertos(pedidos: list[Any]) -> list[dict[str, Any]]:
    """Pedidos del cliente que aún se pueden cambiar: sin pagar, sin cancelar, sin despachar."""
    out: list[dict[str, Any]] = []
    for p in pedidos:
        if _valor(p.pedidoEstado) != "creado" or _valor(p.pagoEstado) not in (
            "pendiente",
            "rechazado",
        ):
            continue
        out.append(
            {
                "codigo": p.codigo,
                "total_bs": p.total_bs,
                "lineas": [
                    {
                        "id": str(i.productoId),
                        "nombre": i.nombre,
                        "cantidad": int(i.cantidad),
                    }
                    for i in p.items
                ],
            }
        )
    return out[-5:]


def codigos_en_revision(pedidos: list[Any]) -> list[str]:
    """Pedidos cuyo comprobante ya llegó y una persona todavía no revisó."""
    return [
        str(p.codigo)
        for p in pedidos
        if _valor(p.pagoEstado) == "por_validar" and _valor(p.pedidoEstado) != "cancelado"
    ]


def _producto(p: Any, *, detalle: bool) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": p.id,
        "nombre": p.nombre,
        "categoria": p.categoria,
        "precio_bs": p.precio_bs,
        "tiene_foto": bool(getattr(p, "foto", None)),
    }
    if detalle:
        data["descripcion"] = p.descripcion
        if p.marca:
            data["marca"] = p.marca
        if p.atributos:
            data["atributos"] = p.atributos
        if p.precio_mayoreo_desde_unidades:
            data["mayoreo_desde_unidades"] = int(p.precio_mayoreo_desde_unidades)
    return data


async def _catalogo(t: Turno) -> dict[str, Any]:
    productos = await t.arm.search_catalog(tenant_id=t.tenant_id, query=None)
    return {p.id: p for p in productos}


async def _con_ids_del_catalogo(t: Turno, e: dict[str, Any]) -> dict[str, Any]:
    """Escribe cada id como está en el catálogo, aunque el modelo cambie mayúsculas.

    Los ids son slugs en minúsculas («tarjetas-navidenas»): hay que compararlos sin importar la
    forma y mandar siempre el original.
    """
    if not any(
        e.get(k) for k in ("items", "agregar", "cantidades", "ids", "quitar", "producto_id")
    ):
        return e
    reales = {str(pid).casefold(): pid for pid in await _catalogo(t)}

    def real(x: Any) -> str:
        limpio = str(x or "").strip()
        return str(reales.get(limpio.casefold(), limpio))

    out = dict(e)
    for k in ("items", "agregar", "cantidades"):
        if isinstance(e.get(k), list):
            out[k] = [
                {**i, "producto_id": real(i.get("producto_id"))}
                for i in e[k]
                if isinstance(i, dict)
            ]
    for k in ("ids", "quitar"):
        if isinstance(e.get(k), list):
            out[k] = [real(x) for x in e[k]]
    if e.get("producto_id"):
        out["producto_id"] = real(e["producto_id"])
    return out


async def _lineas(t: Turno, items: list[tuple[str, int]]) -> tuple[list[dict[str, Any]], str]:
    """Líneas con nombre y precio del sistema; error si un id no existe o no alcanza el stock."""
    catalogo = await _catalogo(t)
    lineas: list[dict[str, Any]] = []
    for pid, qty in items:
        p = catalogo.get(pid)
        if p is None:
            return [], f"No existe el producto {pid}. Búscalo con ver_catalogo."
        if p.stock < qty:
            return [], f"De {p.nombre} solo hay {int(p.stock)} en stock."
        lineas.append({"id": p.id, "nombre": p.nombre, "cantidad": qty, "precio": p.precio_bs})
    return lineas, ""


def _resumen(
    lineas: list[dict[str, Any]],
    entrega: str,
    total: float,
    por_cotizar: bool,
    *,
    descuento: float = 0.0,
) -> str:
    return vistas.resumen_carrito(lineas, entrega, total, por_cotizar, descuento=descuento)


def _lineas_desde_cotizacion(cot: Any, respaldo: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Usa las líneas devueltas por el ARM (con ofertas); si el ARM es viejo, usa el respaldo."""
    cot_lineas = getattr(cot, "lineas", None)
    if not cot_lineas:
        return respaldo
    out: list[dict[str, Any]] = []
    for ln in cot_lineas:
        oferta = getattr(ln, "oferta", None)
        precio_unit = float(ln.precio_unitario_bs)
        precio_lista = (
            float(ln.precio_lista_bs)
            if getattr(ln, "precio_lista_bs", None) is not None
            else precio_unit
        )
        out.append(
            {
                "id": ln.productoId,
                "nombre": ln.nombre,
                "cantidad": int(ln.cantidad),
                "precio": precio_unit,
                "precio_lista": precio_lista,
                "descuento": float(getattr(ln, "descuento_bs", 0) or 0),
                "subtotal": float(ln.subtotal_bs),
                "etiqueta_oferta": getattr(oferta, "etiqueta", None) if oferta else None,
            }
        )
    return out


_YA_LO_VE = (
    "El cliente ya ve esto ordenado (con precios y enlace a la tienda). No lo repitas: escribe "
    "solo una frase de entrada y, en otro párrafo, una pregunta corta."
)


def _nombre_dicho(t: Turno, propuesto: str) -> str:
    """El nombre del pedido solo vale si salió del cliente: lo escribió o está en su memoria.

    Así el modelo no puede inventar uno («Cliente», «Juan Pérez») para seguir adelante.
    """
    limpio = " ".join(propuesto.replace("*", " ").split())[:80].strip(" .,;:")
    palabras = [w for w in normalize(limpio).split() if len(w) >= 2]
    if len(limpio) < 2 or not palabras or es_vulgar(limpio):
        return ""
    fuentes = normalize(f"{t.charla_cliente}\n{t.texto_cliente}\n{t.contexto}")
    if not all(re.search(rf"\b{re.escape(w)}\b", fuentes) for w in palabras):
        return ""
    return " ".join(w[:1].upper() + w[1:] for w in limpio.split())


_NO_NOMBRE_PROPIO = {"mi", "mis", "su", "sus", "tu", "tus", "la", "el", "para"}


def _listo_para_cobrar(t: Turno, items: list[tuple[str, int]], nombre: str) -> bool:
    """El cliente ya dijo cuántas: se crea el pedido y se cobra de una vez.

    Pagar es su confirmación, y sin pagar todavía se puede cambiar. Si la cantidad la puso el modelo
    o el nombre es dudoso («su mamá»), se le muestra antes el resumen.
    """
    if not hasattr(t.arm, "product_media") or len(items) != 1:
        return False
    if nombre and normalize(nombre).split()[0] in _NO_NOMBRE_PROPIO:
        return False
    dichas = [n for x in t.charla_cliente.splitlines() if (n := venta.cantidad_dicha(x))]
    return items[0][1] in (dichas[-1] if dichas else 0, t.cantidad_dicha)


async def _como_pagar(t: Turno, info: Any) -> str:
    """Los pasos para pagar y, junto al QR, por qué puede confiar."""
    confianza = ""
    if info.qr is not None and hasattr(t.arm, "product_media"):
        confianza = guiones.junto_al_qr(
            guiones.titular_del_qr(info.metodosPago),
            str(info.nombre or ""),
            devuelve=await guiones.devuelve_si_no_se_uso(t.arm, t.tenant_id),
            usted=getattr(info, "trato", "usted") != "tu",
        )
    return vistas.formas_de_pago(info.metodosPago, con_qr=info.qr is not None, confianza=confianza)


async def _crear_pedido(t: Turno) -> dict[str, Any]:
    """Crea el pedido del carrito y deja el bloque para pagarlo, con el QR adjunto."""
    assert t.carrito is not None
    items = [(ln["id"], int(ln["cantidad"])) for ln in t.carrito["lineas"]]
    previo = t.carrito.get("reemplaza")
    creado = await t.arm.create_order(
        tenant_id=t.tenant_id,
        resource_id=t.resource_id,
        items=items,
        delivery_type="recojo",
        kapso_message_id=t.message_id,
        step=t._paso("crear_pedido"),
        reemplazar=[str(previo)] if previo else None,
        nombre_cliente=t.carrito.get("nombre"),
    )
    t.pedido_creado = creado.codigo
    nombre_pedido = t.carrito.get("nombre")
    if nombre_pedido:
        # Para la próxima compra: no se le vuelve a preguntar.
        t.nota_memoria["nombre_cliente"] = str(nombre_pedido)
    t.carrito = None
    hecho = ", ".join(f"{int(i.cantidad)} × {i.nombre}" for i in creado.items)
    t.nota_memoria["ultimo_pedido"] = f"{creado.codigo}: {hecho}"
    bloque = vistas.pedido_creado(
        creado.codigo,
        creado.items,
        creado.total_bs,
        str(getattr(creado.tipoEntrega, "value", creado.tipoEntrega)),
        False,
        descuento=float(getattr(creado, "descuento_bs", 0) or 0),
        nombre=nombre_pedido,
    )
    try:
        info = await t.arm.get_business_info(tenant_id=t.tenant_id)
    except (ArmApiError, ArmUnavailableError):
        info = None
    if info is not None:
        bloque += "\n\n" + await _como_pagar(t, info)
        if info.qr is not None:
            t.imagen = {"image_base64": info.qr.base64, "mime_type": info.qr.mime}
    t.vistas.append(bloque)
    t.vista_fija = True
    return {
        "codigo": creado.codigo,
        "total_bs": creado.total_bs,
        "siguiente_paso": (
            "El cliente ya ve el pedido y cómo pagar (con el QR). Escribe solo una frase corta "
            "de entrada, sin cifras."
        ),
    }


_ESQUEMAS: dict[str, dict[str, Any]] = {str(h["name"]): h["input_schema"] for h in TOOLS}
_EN_LETRAS = {
    p: i
    for i, p in enumerate(
        ("cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez")
    )
} | {"un": 1, "una": 1}


def _segun(esquema: dict[str, Any], valor: Any, donde: str, mal: list[str]) -> Any:
    """El valor con la forma que pide el esquema; lo que no se entiende se anota en `mal`."""
    tipo = esquema.get("type")
    if tipo in ("array", "object") and isinstance(valor, str):
        try:
            valor = json.loads(valor)
        except ValueError:
            valor = [valor] if esquema.get("items", {}).get("type") == "string" else None
    if tipo == "array":
        if isinstance(valor, dict | str):
            valor = [valor]
        if not isinstance(valor, list):
            mal.append(donde)
            return []
        return [_segun(esquema.get("items") or {}, v, donde, mal) for v in valor]
    if tipo == "object":
        if not isinstance(valor, dict):
            mal.append(donde)
            return {}
        campos = esquema.get("properties") or {}
        for falta in esquema.get("required") or []:
            if valor.get(falta) is None:
                mal.append(f"falta {falta}")
        return {
            k: _segun(campos[k], v, k, mal)
            for k, v in valor.items()
            if k in campos and v is not None
        }
    if tipo == "integer":
        crudo = str(valor).strip().lower()
        if crudo in _EN_LETRAS:
            return _EN_LETRAS[crudo]
        try:
            numero = float(crudo)
        except ValueError:
            numero = 0.5
        if isinstance(valor, bool) or not numero.is_integer():
            mal.append(f"{donde} debe ser un número entero")
            return 0
        return int(numero)
    if tipo == "string":
        if isinstance(valor, dict | list):
            mal.append(donde)
            return ""
        return str(valor)
    return valor


def a_medida(nombre: str, entrada: Any) -> tuple[dict[str, Any], list[str]]:
    """Los datos de la herramienta según su esquema: un modelo descuidado no tumba el turno."""
    esquema = _ESQUEMAS.get(nombre)
    if esquema is None:
        return (entrada if isinstance(entrada, dict) else {}), []
    mal: list[str] = []
    # Lo obligatorio que falta arriba lo explica cada herramienta con su propio mensaje.
    limpio = _segun({**esquema, "required": []}, entrada or {}, "los datos", mal)
    return limpio, list(dict.fromkeys(mal))


async def ejecutar(t: Turno, nombre: str, entrada: dict[str, Any]) -> str:
    """Corre una herramienta y devuelve el texto que verá Claude."""
    t.usadas.append(nombre)
    try:
        entrada, mal = a_medida(nombre, entrada)
        if mal:
            salida: Any = {"error": f"Dato mal escrito: {', '.join(mal)}. Corrígelo y repite."}
        else:
            salida = await _ejecutar(t, nombre, await _con_ids_del_catalogo(t, entrada))
    except ArmUnavailableError:
        salida = {"error": "El sistema del negocio no responde. Dilo y ofrece pasar a una persona."}
    except ArmApiError as exc:
        salida = {"error": f"El sistema rechazó la operación: {str(exc)[:200]}"}
    if nombre == "registrar_comprobante":
        bien = t.comprobante_registrado
    else:
        bien = not (isinstance(salida, dict) and {"error", "pregunta"} & set(salida))
    if bien:
        t.hechas.add(nombre)
    elif isinstance(salida, dict) and salida.get("motivo") == "ya_pagado":
        t.ya_pagados.append(str(entrada.get("codigo") or "").strip().upper())
    texto = salida if isinstance(salida, str) else _json(salida)
    t.salidas.append(texto)
    return texto


async def _ejecutar(t: Turno, nombre: str, e: dict[str, Any]) -> Any:
    if nombre == "ver_catalogo":
        productos = await t.arm.search_catalog(tenant_id=t.tenant_id, query=None)
        if len(productos) > catalogo.NOMBRES_EN_MAPA:
            return {"mapa": catalogo.mapa(productos), "nota": "Usa ver_categoria."}
        return [_producto(p, detalle=False) for p in productos]

    if nombre == "ver_categoria":
        productos = await t.arm.search_catalog(tenant_id=t.tenant_id, query=None)
        grupos = catalogo.por_categoria(productos)
        pedida = str(e.get("categoria") or "").strip().lower()
        clave = next((c for c in grupos if c == pedida), None) or next(
            (c for c in grupos if pedida and (pedida in c or c in pedida)), None
        )
        if clave is None:
            return {"error": "No existe esa categoría.", "categorias": list(grupos)}
        pagina = max(1, int(e.get("pagina") or 1))
        lista = grupos[clave]
        trozo = lista[(pagina - 1) * catalogo.POR_CATEGORIA : pagina * catalogo.POR_CATEGORIA]
        return {
            "categoria": clave,
            "total": len(lista),
            "pagina": pagina,
            "productos": [_producto(p, detalle=False) for p in trozo],
        }

    if nombre == "buscar_productos":
        productos = await catalogo.buscar(
            t.arm, t.modelos, t.tenant_id, str(e.get("consulta") or "")[:120]
        )
        if not productos:
            return {"resultado": "Sin coincidencias. Prueba ver_catalogo."}
        return [_producto(p, detalle=True) for p in productos[:MAX_BUSQUEDA]]

    if nombre == "mostrar_productos":
        elegidos = list(dict.fromkeys(str(x).strip() for x in e.get("ids") or [] if str(x).strip()))
        if not elegidos:
            return {"error": "Indica los ids de los productos a mostrar."}
        cat = await _catalogo(t)
        if faltan := [i for i in elegidos if i not in cat]:
            return {"error": f"No existen: {', '.join(faltan)}. Usa solo ids del catálogo."}
        productos = [cat[i] for i in elegidos[: vistas.MAX_EN_LISTA]]
        if len(productos) == 1 and hasattr(t.arm, "product_media"):
            enlace = vistas.enlace_para(productos, t.enlace_tienda)
            t.vistas.append(vistas.ficha_digital(productos[0], enlace=enlace))
        else:
            t.vistas.append(
                vistas.mostrar(
                    productos, enlace_tienda=t.enlace_tienda, ya_enviados=t.enlaces_previos
                )
            )
        t.mostrados.extend(p.id for p in productos)
        if len(productos) == 1 and t.imagen is None and (foto := vistas.url(productos[0].foto)):
            t.imagen = {"image_url": foto}
        return {"mostrado": [p.id for p in productos], "nota": _YA_LO_VE}

    if nombre == "mostrar_categorias":
        todos = await t.arm.search_catalog(tenant_id=t.tenant_id, query=None)
        if len(todos) == 1:
            return {"nota": f"Solo hay un producto: {todos[0].nombre}. Preséntalo tú."}
        grupos = catalogo.por_categoria(todos)
        t.vistas.append(
            vistas.lista_categorias(
                grupos, enlace_tienda=t.enlace_tienda, ya_enviados=t.enlaces_previos
            )
        )
        return {"mostrado": list(grupos), "nota": _YA_LO_VE}

    if nombre == "cotizar":
        items = _items(e.get("items"))
        if not items:
            return {"error": "Faltan productos."}
        lineas_cat, error = await _lineas(t, items)
        if error:
            return {"error": error}
        cot = (
            await t.arm.quote_cart(tenant_id=t.tenant_id, items=items, delivery_type="recojo")
        ).root
        lineas = _lineas_desde_cotizacion(cot, lineas_cat)
        descuento_bs = float(getattr(cot, "descuento_bs", 0) or 0)
        return {
            "lineas": [
                {
                    **ln,
                    "subtotal": ln.get("subtotal", round(ln["precio"] * ln["cantidad"], 2)),
                }
                for ln in lineas
            ],
            "subtotal_bs": cot.subtotal_bs,
            "descuento_bs": descuento_bs,
            "total_bs": cot.total_bs,
        }

    if nombre == "mostrar_material":
        prod_id = str(e.get("producto_id") or "").strip()
        tipo_mat = str(e.get("tipo") or "foto").strip()
        if not prod_id:
            return {"error": "Falta producto_id."}
        cual = max(1, int(e.get("numero") or 1))
        if not hasattr(t.arm, "product_media"):
            return {"error": "El sistema no soporta material multimedia."}
        res_mat = await t.arm.product_media(tenant_id=t.tenant_id, product_id=prod_id)
        if tipo_mat == "demo":
            if not res_mat.demoUrl:
                return {"mensaje": "Este producto no tiene enlace de demo."}
            t.vistas.append(f"🔗 Demo interactiva: {res_mat.demoUrl}")
            return {"ok": True, "nota": "El enlace ya va en el mensaje: no lo escribas tú."}
        if tipo_mat == "video":
            videos = [m for m in res_mat.medios if m.tipo == "video"]
            if not videos:
                return {"mensaje": "No hay video cargado para este producto."}
            v = videos[min(cual, len(videos)) - 1]
            t.imagen = {"video_url": str(v.url), "mime_type": v.mime}
            return {"ok": True, "video_enviado": True, "descripcion": v.texto, "hay": len(videos)}
        fotos = [m for m in res_mat.medios if m.tipo == "imagen"]
        if not fotos:
            return {"mensaje": "No hay fotos cargadas para este producto."}
        tema = str(e.get("tema") or "").strip()
        del_tema = [
            (m, detalle)
            for m in fotos
            for suyo, detalle in [venta.tema_de(m.texto)]
            if tema and suyo == tema
        ][: venta.MAX_FOTOS_TEMA]
        if del_tema:
            # Van sueltas y antes del texto: de encabezado de los botones saldrían recortadas.
            t.imagen = {
                "fotos": [
                    {"image_url": str(m.url), "mime_type": m.mime, "caption": detalle}
                    for m, detalle in del_tema
                ]
            }
            return {"ok": True, "fotos_enviadas": [detalle for _, detalle in del_tema]}
        f = fotos[min(cual, len(fotos)) - 1]
        t.imagen = {"image_url": str(f.url), "mime_type": f.mime}
        if nombre_foto := venta.tema_de(f.texto)[1]:
            # Suelta y con su nombre: no sale recortada y se sabe que ya la vio.
            t.imagen = {"fotos": [{**t.imagen, "caption": nombre_foto}]}
        return {"ok": True, "foto_enviada": True, "descripcion": f.texto, "hay": len(fotos)}

    if nombre == "armar_pedido":
        items = _items(e.get("items"))
        if not items:
            return {"error": "Faltan productos."}
        nombre_cliente = _nombre_dicho(t, str(e.get("nombre") or "")) or t.nombre_perfil
        # En digital el nombre no hace falta para entregar: no se frena la venta por eso.
        if not nombre_cliente and not hasattr(t.arm, "product_media"):
            return {
                "error": (
                    "Falta el nombre del cliente. Pregúntaselo («¿Cuál es su nombre?»): es solo "
                    "para el pedido, no va en la tarjeta. Si ya lo dijo antes o está en su "
                    "memoria, pásalo tal cual. No lo inventes."
                )
            }
        reemplazo = str(e.get("reemplaza_pedido") or "").strip()
        ids = {pid for pid, _ in items}
        repetidos = [
            f"{ln['nombre']} (en {ped['codigo']})"
            for ped in t.pedidos_abiertos
            for ln in ped["lineas"]
            if ln["id"] in ids
        ]
        if repetidos and not reemplazo and not _QUIERE_APARTE.search(normalize(t.texto_cliente)):
            return {
                "error": (
                    "Esto ya está en un pedido sin pagar del cliente: "
                    + "; ".join(repetidos)
                    + ". No lo repitas en un pedido nuevo. Si quiere sumar o cambiar algo, usa "
                    "`modificar_pedido` con ese código; si quiere otro pedido aparte, pregúntaselo "
                    "(el pedido aparte lleva solo lo nuevo)."
                )
            }
        lineas_cat, error = await _lineas(t, items)
        if error:
            return {"error": error}
        entrega = "recojo"  # el contrato lo pide; en digital no se le muestra a nadie
        cot = (
            await t.arm.quote_cart(tenant_id=t.tenant_id, items=items, delivery_type="recojo")
        ).root
        lineas = _lineas_desde_cotizacion(cot, lineas_cat)
        descuento_bs = float(getattr(cot, "descuento_bs", 0) or 0)
        t.carrito = {
            "lineas": lineas,
            "entrega": entrega,
            "total_bs": cot.total_bs,
            "descuento_bs": descuento_bs,
            "nombre": nombre_cliente,
        }
        # Un resumen nuevo hay que mostrarlo antes de poder confirmarlo.
        t.resumen_previo = False
        if reemplaza := str(e.get("reemplaza_pedido") or "").strip().upper():
            t.carrito["reemplaza"] = reemplaza
        if _listo_para_cobrar(t, items, nombre_cliente):
            t.pendiente = None
            try:
                creado = await _crear_pedido(t)
            except Exception:
                t.carrito = None  # no quedó nada armado: no se le pide confirmar
                raise
            t.usadas.append("confirmar_pedido")
            return creado
        t.resumen_nuevo = vistas.resumen_carrito(
            lineas,
            entrega,
            cot.total_bs,
            cot.envioPorCotizar,
            descuento=descuento_bs,
            nombre=nombre_cliente,
        )
        t.pendiente = None
        return {
            "resumen": t.resumen_nuevo,
            "descuento_bs": descuento_bs,
            "nota": "El resumen se le mostrará al cliente tal cual. Pide que confirme.",
        }

    if nombre == "modificar_pedido":
        codigo = str(e.get("codigo") or "").strip().upper()
        agregar = _items(e.get("agregar"))
        quitar = [str(x).strip() for x in e.get("quitar") or [] if str(x).strip()]
        fijas = _cantidades(e.get("cantidades"))
        if not codigo:
            return {"error": "Falta el código del pedido. Míralo con `mis_pedidos`."}
        if not (agregar or quitar or fijas):
            return {"error": "No indicaste ningún cambio para el pedido."}
        try:
            modificado = await t.arm.modify_order(
                tenant_id=t.tenant_id,
                resource_id=t.resource_id,
                order_code=codigo,
                kapso_message_id=t.message_id,
                step=t._paso("modificar_pedido"),
                add=agregar or None,
                remove=quitar or None,
                set_quantities=fijas or None,
            )
        except ArmApiError as exc:
            return _rechazo_de_modificar(exc)
        pedido_nuevo = modificado.pedido
        lineas_txt = [f"{int(i.cantidad)} × {i.nombre}" for i in pedido_nuevo.items]
        t.nota_memoria["ultimo_pedido"] = f"{pedido_nuevo.codigo}: {', '.join(lineas_txt)}"
        for abierto in t.pedidos_abiertos:  # el cobro de este turno usa el total nuevo
            if abierto["codigo"] == pedido_nuevo.codigo:
                abierto["total_bs"] = pedido_nuevo.total_bs
                id_de = {ln["nombre"]: ln["id"] for ln in abierto["lineas"]}
                abierto["lineas"] = [
                    {"id": id_de.get(i.nombre, ""), "nombre": i.nombre, "cantidad": int(i.cantidad)}
                    for i in pedido_nuevo.items
                ]
        return {
            "ok": True,
            "codigo": pedido_nuevo.codigo,
            "productos": lineas_txt,
            "subtotal_bs": pedido_nuevo.subtotal_bs,
            "total_bs": pedido_nuevo.total_bs,
            "cambios": [
                {"producto": c.nombre, "antes": c.antes, "despues": c.despues}
                for c in modificado.cambios
            ],
            "nota": (
                "Ya está aplicado. Cuenta qué cambió y el total nuevo, solo con estas cifras. "
                "Sigue pendiente de pago."
            ),
        }

    if nombre == "confirmar_pedido":
        if not t.carrito or not t.carrito.get("lineas"):
            return {"error": "No hay pedido armado. Usa armar_pedido primero."}
        if not t.resumen_previo:
            return {"error": "El cliente aún no vio el resumen. Usa armar_pedido y espera su sí."}
        if not dijo_que_si(t.texto_cliente):
            return {"error": "El cliente no confirmó con un sí claro. Pregúntale si confirma."}
        return await _crear_pedido(t)

    if nombre == "descartar_carrito":
        t.carrito = None
        t.carrito_descartado = True
        return {"ok": True}

    if nombre == "mis_pedidos":
        pedidos = await t.arm.get_customer_order(tenant_id=t.tenant_id, resource_id=t.resource_id)
        if not pedidos:
            return {"pedidos": [], "nota": "Este cliente no tiene pedidos."}
        return {
            "pedidos": [
                {
                    "codigo": p.codigo,
                    "productos": [f"{int(i.cantidad)} × {i.nombre}" for i in p.items],
                    "total_bs": p.total_bs,
                    "pedido": p.pedidoEstado,
                    "pago": p.pagoEstado,
                    "situacion": p.situacion,
                }
                for p in pedidos[-8:]
            ],
            "nota": (
                "pago por_validar = el comprobante llegó y una persona lo está revisando. "
                "Nunca digas que un pago está confirmado si no dice pagado."
            ),
        }

    if nombre == "datos_del_negocio":
        info = await t.arm.get_business_info(tenant_id=t.tenant_id)
        return {
            "nombre": info.nombre,
            "horario": info.horarioTexto,
            "descripcion": info.descripcion,
            "ciudad": info.ciudad,
            "como_se_entrega": "Todo es digital: el enlace y el PIN llegan por este chat.",
        }

    if nombre == "datos_de_pago":
        info = await t.arm.get_business_info(tenant_id=t.tenant_id)
        if info.qr is not None:
            t.imagen = {"image_base64": info.qr.base64, "mime_type": info.qr.mime}
        pago = await _como_pagar(t, info)
        if not any(pago in v for v in t.vistas):  # el pedido recién creado ya lo trae
            t.vistas.append(pago)
        t.vista_fija = True  # el bloque ya dice cómo pagar: el modelo no lo repite
        return {
            "metodos": [m.model_dump() for m in info.metodosPago],
            "qr": "se envía como imagen" if info.qr else "no hay QR cargado",
            "nota": _YA_LO_VE,
        }

    if nombre == "politicas":
        hallazgos = await t.arm.search_policies(
            tenant_id=t.tenant_id, query=str(e.get("consulta") or "")[:200], k=3
        )
        if not hallazgos:
            return {"resultado": "No hay una política sobre eso. Dilo y ofrece una persona."}
        return [{"titulo": h.titulo, "texto": h.texto} for h in hallazgos]

    if nombre == "cancelar_pedido":
        codigo = str(e.get("codigo") or "").strip().upper()
        esperado = (t.pendiente or {}).get("cancelar")
        if esperado != codigo or not dijo_que_si(t.texto_cliente):
            t.pendiente = {"cancelar": codigo}
            return {
                "pregunta": f"¿Confirma que quiere cancelar el pedido {codigo}? Responda sí o no.",
                "nota": "No se canceló nada todavía. Haz esa pregunta y espera su respuesta.",
            }
        t.pendiente = None
        cancelado = await t.arm.cancel_order(
            tenant_id=t.tenant_id,
            resource_id=t.resource_id,
            order_code=codigo,
            kapso_message_id=t.message_id,
            step=t._paso("cancelar_pedido"),
        )
        return cancelado.model_dump()

    if nombre == "pedir_devolucion":
        devolucion = await t.arm.request_return(
            tenant_id=t.tenant_id,
            resource_id=t.resource_id,
            order_code=str(e.get("codigo") or "").strip().upper(),
            motivo=str(e.get("motivo") or "").strip()[:300] or "Lo pidió el cliente",
            items=_items(e.get("items")),
            kapso_message_id=t.message_id,
            step=t._paso("solicitar_devolucion"),
        )
        return devolucion.model_dump()

    if nombre == "registrar_comprobante":
        if not t.foto or t.tipo_foto != "comprobante":
            return {"error": "No hay un comprobante en este mensaje."}
        if t.comprobante_registrado:
            return {"error": "El comprobante de este mensaje ya fue registrado."}
        datos = None
        if t.extractor is not None:
            try:
                extraido = await asyncio.wait_for(
                    t.lectura or t.extractor.extract(t.foto), SEGUNDOS_LECTURA_FOTO
                )
                if getattr(extraido, "injection_detected", False):
                    t.inyeccion_en_foto = True
                    logger.warning("comprobante_inyeccion_detectada", message_id=t.message_id)
                if extraido.amount_cents == 0 and not extraido.operation_number:
                    # Caso real: reenvió nuestro QR («Bs 0.00») y quedó como pago por revisar.
                    t.tipo_foto = "qr"
                    return {"error": "Es el QR para cobrar, no un comprobante: todavía no pagó."}
                datos = extracted_to_arm_datos(extraido)
            except Exception as exc:
                logger.warning("comprobante_extractor_fallo", error=str(exc)[:200])
                datos = None
        reg = await tool_registrar_comprobante(
            t.arm,
            tenant_id=t.tenant_id,
            resource_id=t.resource_id,
            image_bytes=t.foto,
            kapso_message_id=t.message_id,
            datos_leidos=datos,
        )
        t.comprobante_registrado = reg.ok
        t.comprobante_error = "" if reg.ok else (reg.error_code or "error")
        if reg.unavailable:
            return {
                "registrado": False,
                "error": reg.error_code or "arm_unavailable",
                "respuesta_arm": reg.reply_text,
                "nota": "El sistema del negocio no responde. Dilo y ofrece pasar a una persona.",
            }
        autorizados: list[str] = [
            *(f"Bs {m:.2f}" for m in sorted(reg.authorized_amounts_bs)),
            *sorted(reg.authorized_order_codes),
        ]
        salida_comp: dict[str, Any] = {
            "registrado": reg.ok,
            "error": reg.error_code,
            "respuesta_arm": reg.reply_text,
            "regla": "no confirmes el pago; una persona lo valida",
        }
        if autorizados:
            salida_comp["datos_autorizados"] = " ".join(autorizados)
        return salida_comp

    if nombre == "fuera_de_tema":
        t.fuera_de_tema = max(t.fuera_de_tema, 2 if e.get("tipo") == "insulto_o_acoso" else 1)
        return {
            "ok": True,
            "nota": (
                "Responde en una o dos frases: no sigas el tema, no lo describas ni opines. "
                "Recuerda que eres el asistente de la tienda y ofrece algo concreto (ver "
                "el producto o la demo). No repitas una frase que ya dijiste en la charla."
            ),
        }

    if nombre == "pasar_a_persona":
        await t.arm.request_human(
            tenant_id=t.tenant_id,
            resource_id=t.resource_id,
            resumen=str(e.get("resumen") or "El cliente pide una persona")[:600],
            kapso_message_id=t.message_id,
            pedido_codigo=str(e.get("codigo") or "").strip().upper() or None,
        )
        t.pasar_a_persona = True
        return {"ok": True, "nota": "Avisa que una persona del equipo continúa la atención."}

    return {"error": f"Herramienta desconocida: {nombre}"}
