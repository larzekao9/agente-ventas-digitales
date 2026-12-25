"""El último mensaje de Navidad: a tibios, calientes, pedidos sin pagar y a quien ya compró.

Sale a la hora de `saludo_navidad`. A quien se le vencen antes las 24 h de WhatsApp se le escribe
tres horas y pico antes, porque después ya no se puede. Uno por conversación; quien dijo que no,
reclama o espera a una persona no lo recibe. A quien ya compró se le ofrece otra.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import structlog

from nova.agente.herramientas import codigos_en_revision, pedidos_abiertos
from nova.agente.vistas import bs
from nova.channel.kapso_adapter import KapsoAdapter
from nova.channel.seguimiento import (
    Lead,
    armar,
    calladas,
    clasificar,
    como_pagar,
    escribirle,
    leer_charla,
    resource_id_de,
    seguimiento_habilitado,
    sin_los_de_kapso,
    trato_y_qr,
)
from nova.channel.seguimiento import _foto as foto_del_producto
from nova.channel.tenants import settings_for_tenant
from nova.config import Settings
from nova.infra.db import get_db_connection
from nova.infra.models_gateway import get_model_gateway
from nova.orchestration.turn_service import build_default_arm

logger = structlog.get_logger(__name__)

CADA_SEGUNDOS = 60
POR_VUELTA = 15
ANTES = timedelta(hours=3, minutes=10)  # 20:30 para el de las 23:40
DURA = timedelta(minutes=20)  # si algo falla se reintenta hasta la medianoche, no después
# WhatsApp cierra a las 24 h y el envío se guarda 5 minutos de margen: aquí, uno más.
TOPE = timedelta(hours=23, minutes=54)
# Quien escribió hace un rato sigue conversando, y a quien recién se le recordó no se le repite.
SILENCIO = timedelta(minutes=30)
ENTRE_MENSAJES = timedelta(hours=1)


def hora_del_saludo(
    settings: Settings,
    *,
    ultimo_cliente: datetime,
    lead: dict[str, Any] | None,
    ultimo: int | None,
    ultimo_aviso: datetime | None,
    ahora: datetime,
) -> datetime | None:
    """Cuándo le tocaría el mensaje de Navidad a este chat, para el panel. None = no le toca."""
    if not settings.saludo_navidad.strip() or settings.seguimiento_horas <= 0:
        return None
    cerrado = lead and lead.get("ultimo") == ultimo and lead.get("etapa") == "cerrado"
    if lead and cerrado and lead.get("nivel") != "caliente":  # cerrado y caliente: ya compró
        return None
    hora = datetime.fromisoformat(settings.saludo_navidad)
    vence = ultimo_cliente + TOPE
    toca = max(hora - ANTES if vence < hora + DURA / 2 else hora, ultimo_cliente + SILENCIO)
    if ultimo_aviso is not None:
        toca = max(toca, ultimo_aviso + ENTRE_MENSAJES)
    if max(toca, ahora) >= min(hora + DURA, vence):
        return None
    return toca.astimezone(UTC)


def _precio(monto: float) -> str:
    return bs(monto).removesuffix(",00")


def compra_de(lead: Lead, pedidos: list[Any]) -> str:
    """«compro», «en_revision» (mandó su comprobante) o vacío. Al frío, nunca."""
    if lead.nivel == "frio" or lead.codigo:
        return ""
    if codigos_en_revision(pedidos):
        return "en_revision"
    pagos = [str(getattr(p.pagoEstado, "value", p.pagoEstado)) for p in pedidos]
    return "compro" if "pagado" in pagos and not pedidos_abiertos(pedidos) else ""


def redactar(
    lead: Lead, *, producto: Any, usted: bool, con_qr: bool, compra: str = ""
) -> tuple[str, list[str]]:
    if lead.codigo:
        listo = (
            f"🎄 ¡Feliz Navidad! {'Su' if usted else 'Tu'} pedido *{lead.codigo}* de {lead.total} "
            "ya está listo: solo falta el pago."
        )
        if con_qr:
            return f"{listo}\n\n{como_pagar(usted)}", []
        pregunta = "¿Le paso el QR para pagar?" if usted else "¿Te paso el QR para pagar?"
        return f"{listo}\n\n{pregunta}", ["Sí, páseme el QR" if usted else "Sí, pásame el QR"]
    esta, le, preparo = (
        ("está", "le", "¿Le preparo una?") if usted else ("estás", "te", "¿Te preparo una?")
    )
    if compra:
        gracias = (
            ("Gracias por su compra." if usted else "Gracias por tu compra.")
            if compra == "compro"
            else (f"Ya recibimos {'su' if usted else 'tu'} comprobante y lo estamos revisando.")
        )
        quiere, otra = ("quiere", "Le") if usted else ("quieres", "Te")
        return (
            f"🎄 ¡Feliz Navidad! {gracias}\n\n¿Hay alguien más a quien {quiere} sorprender hoy? "
            f"{otra} preparo otra *{producto.nombre}* por {_precio(producto.precio_bs)} y {le} "
            "llega por este chat.",
            ["Quiero 1", "Quiero 2", "Quiero 3"],
        )
    return (
        f"🎄 ¡Feliz Navidad! Todavía {esta} a tiempo de sorprender a alguien: la "
        f"*{producto.nombre}* cuesta {_precio(producto.precio_bs)} y {le} llega por este chat.\n\n"
        f"{preparo}",
        ["Quiero 1", "Quiero 2", "Quiero 3"],
    )


async def como_quedo(
    settings: Settings, fila: dict[str, Any], *, gateway: Any, arm: Any
) -> tuple[Lead, str] | None:
    """Cómo quedó y si ya compró. La clasificación se reusa; los pedidos se leen ahora."""
    leido = await leer_charla(settings, fila)
    if leido is None:
        return None
    transcript, anuncio, puntos = leido
    pedidos = await arm.get_customer_order(
        tenant_id=str(fila["tenant_id"]), resource_id=resource_id_de(fila)
    )
    antes = fila["lead"] or {}
    if antes.get("ultimo") != fila["ultimo"]:
        lead = await clasificar(
            gateway, transcript=transcript, pedidos=pedidos, puntos=puntos, anuncio=anuncio
        )
        return lead, compra_de(lead, pedidos)
    abiertos = pedidos_abiertos(pedidos)
    pagos = [str(getattr(p.pagoEstado, "value", p.pagoEstado)) for p in pedidos]
    nivel, motivo = str(antes.get("nivel")), str(antes.get("motivo") or "")
    cerrado = (
        nivel == "frio"
        or antes.get("etapa") == "cerrado"
        or bool(codigos_en_revision(pedidos))
        or "rechazado" in pagos
        or (not abiertos and "pagado" in pagos)
    )
    if cerrado:
        lead = Lead(nivel, motivo, etapa="cerrado")
        return lead, compra_de(lead, pedidos)
    if abiertos:
        p = abiertos[-1]
        total = bs(p["total_bs"])
        return Lead("caliente", motivo, "por_pagar", False, str(p["codigo"]), total), ""
    return Lead(nivel, motivo), ""


async def saludar(
    settings: Settings,
    fila: dict[str, Any],
    *,
    gateway: Any,
    arm: Any,
    adapter: Any,
    ahora: datetime,
) -> str:
    tenant_id, conv_id = str(fila["tenant_id"]), int(fila["id"])
    quedo = await como_quedo(settings, fila, gateway=gateway, arm=arm)
    if quedo is None:
        return "apagado"
    lead, compra = quedo
    if lead.etapa == "cerrado" and not compra:
        return "no"
    trato, qr = await trato_y_qr(arm, tenant_id=tenant_id, trato=settings.agent_trato)
    productos = await arm.search_catalog(tenant_id=tenant_id, query=None)
    if not lead.codigo and len(productos) != 1:
        return "no"
    imagen = (
        qr
        if lead.codigo
        else await foto_del_producto(arm, tenant_id=tenant_id, producto=productos[0], transcript=[])
    )
    texto, opciones = redactar(
        lead,
        producto=productos[0] if productos else None,
        usted=trato == "usted",
        con_qr=qr is not None,
        compra=compra,
    )

    async def siguen(conn: Any) -> list[dict[str, Any]]:
        filas = await calladas(
            conn, settings, ahora=ahora, silencio=SILENCIO, tope=TOPE, conv=conv_id
        )
        return [f for f in filas if not f["saludado"]]

    return await escribirle(
        settings,
        fila,
        lead=lead,
        mensaje=armar(texto, opciones, imagen),
        clave=f"saludo:{settings.saludo_navidad[:10]}:{conv_id}",
        decidir=lambda _: "enviado",
        siguen=siguen,
        arm=arm,
        adapter=adapter,
        ahora=ahora,
    )


async def dar_saludo(
    settings: Settings,
    *,
    http: httpx.AsyncClient,
    vistos: set[tuple[int, int]],
    gateway: Any = None,
    arm: Any = None,
    adapter: Any = None,
    ahora: datetime | None = None,
) -> dict[str, int]:
    """Una vuelta. `vistos` guarda a quienes no les toca, para no volver a leerlos cada minuto."""
    ahora = ahora or datetime.now(UTC)
    hora = datetime.fromisoformat(settings.saludo_navidad)
    hechos: dict[str, int] = defaultdict(int)
    if not hora - ANTES <= ahora < hora + DURA:
        return hechos
    async with get_db_connection(settings, register_pgvector=False) as conn:
        filas = [
            f
            for f in await calladas(conn, settings, ahora=ahora, silencio=SILENCIO, tope=TOPE)
            if not f["saludado"]
            and (f["id"], f["ultimo"]) not in vistos
            and (f["se_le_escribio"] is None or ahora - f["se_le_escribio"] >= ENTRE_MENSAJES)
            # Antes de la hora, solo a quien no se le va a poder escribir después.
            and (ahora >= hora or f["last_inbound_at"] + TOPE < hora + DURA / 2)
        ]
        if not filas:
            return hechos
        filas = await sin_los_de_kapso(conn, settings, filas, http)
        await conn.commit()
    gateway = gateway or get_model_gateway(settings)
    for fila in filas[:POR_VUELTA]:
        tenant_id = str(fila["tenant_id"])
        su_arm = arm or build_default_arm(settings, tenant_id)
        if su_arm is None:
            continue
        try:
            que = await saludar(
                settings,
                fila,
                gateway=gateway,
                arm=su_arm,
                adapter=adapter or KapsoAdapter(settings_for_tenant(settings, tenant_id)),
                ahora=ahora,
            )
        except Exception as exc:  # noqa: BLE001 - se vuelve a intentar en la siguiente vuelta
            logger.warning("saludo_fallo", conversation=fila["id"], error=str(exc)[:200])
            que = "fallo"
        if que == "no":
            vistos.add((fila["id"], fila["ultimo"]))
        hechos[que] += 1
    logger.info("saludo", **hechos)
    return hechos


def saludo_habilitado(settings: Settings) -> bool:
    return bool(settings.saludo_navidad.strip()) and seguimiento_habilitado(settings)


async def run_saludo(settings: Settings) -> None:
    fin = datetime.fromisoformat(settings.saludo_navidad) + DURA
    vistos: set[tuple[int, int]] = set()
    async with httpx.AsyncClient(timeout=20.0) as http:
        while datetime.now(UTC) < fin:
            try:
                await dar_saludo(settings, http=http, vistos=vistos)
            except Exception as exc:  # noqa: BLE001 - se reintenta en la siguiente vuelta
                logger.warning("saludo_no_disponible", error=str(exc)[:200])
            await asyncio.sleep(CADA_SEGUNDOS)
