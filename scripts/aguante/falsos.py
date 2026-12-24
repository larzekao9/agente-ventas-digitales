"""Claude y Kapso de mentira, que se pueden apagar, demorar o colgar (puerto 8200).

Cada cliente tiene una palabra propia que sale de su teléfono. Claude la repite en cada respuesta, y
los dos anotan un «cruce» si la palabra de un cliente aparece en la charla de otro.
"""

import asyncio
import json
import random
import re
import time
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

app = FastAPI()
MODO: dict[str, Any] = {"ia": "ok", "kapso": "ok", "ia_seg": [1.5, 3.0], "kapso_seg": 0.15}
SALIENTES: list[dict[str, Any]] = []
CRUCES: list[str] = []
CUENTA = {"ia": 0, "ia_a_la_vez": 0, "ia_max": 0, "ia_fallas": 0}
ENTRANTES: list[
    dict[str, Any]
] = []  # lo que escribieron los clientes: Kapso lo guarda aunque su aviso no llegue
PALABRA = re.compile(r"\bkq[a-j]{8}\b")


def palabra(telefono: str) -> str:
    return "kq" + "".join("abcdefghij"[int(d)] for d in telefono[-8:])


async def _falla(que: str) -> Response | None:
    modo = MODO[que]
    if modo == "cuelga":
        await asyncio.sleep(3600)
    if modo == "lento":
        await asyncio.sleep(12)
    if modo.isdigit():
        CUENTA["ia_fallas"] += que == "ia"
        return JSONResponse({"error": {"type": "api_error", "message": "caído"}}, int(modo))
    return None


def _textos(cuerpo: dict[str, Any]) -> list[str]:
    out = []
    for m in cuerpo.get("messages", []):
        if m["role"] != "user":
            continue
        c = m["content"]
        out.append(c if isinstance(c, str) else " ".join(b.get("text", "") for b in c))
    return out


@app.post("/v1/messages")
async def claude(request: Request) -> Response:
    cuerpo = await request.json()
    crudo = json.dumps(cuerpo, ensure_ascii=False).lower()
    vistas = set(PALABRA.findall(crudo))
    if len(vistas) > 1:
        CRUCES.append(f"IA recibió {sorted(vistas)} juntas")
    if MODO["ia"] == "principal" and "haiku" in str(cuerpo.get("model")):
        return JSONResponse({"error": {"type": "api_error", "message": "caído"}}, 503)
    if falla := await _falla("ia"):
        return falla
    ping = cuerpo.get("max_tokens") == 1
    if not ping:
        CUENTA["ia"] += 1
        CUENTA["ia_a_la_vez"] += 1
        CUENTA["ia_max"] = max(CUENTA["ia_max"], CUENTA["ia_a_la_vez"])
        try:
            await asyncio.sleep(random.uniform(*MODO["ia_seg"]))
        finally:
            CUENTA["ia_a_la_vez"] -= 1
    dicho = (_textos(cuerpo) or [""])[-1].lower()
    mia = next(iter(vistas), "")
    if "quiero" in dicho:
        texto = f"¡Buenísimo {mia}! ¿A nombre de quién va el pedido?"
    elif "rojas" in dicho:
        texto = f"¡Gracias, {mia.capitalize()} Rojas!"
    else:
        texto = f"Sí {mia}, respuesta {uuid.uuid4().hex[:6]}.\n\n¿Cuántas le preparo?"
    return JSONResponse(
        {
            "id": f"msg_{uuid.uuid4().hex}", "type": "message", "role": "assistant",
            "model": cuerpo.get("model"), "content": [{"type": "text", "text": texto}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 10},
        }
    )  # fmt: skip


@app.post("/meta/whatsapp/{version}/{numero}/messages")
async def enviar(request: Request) -> Response:
    cuerpo = await request.json()
    if falla := await _falla("kapso"):
        return falla
    await asyncio.sleep(MODO["kapso_seg"])
    if cuerpo.get("status") == "read":
        return JSONResponse({"success": True})
    crudo, para = json.dumps(cuerpo, ensure_ascii=False).lower(), str(cuerpo.get("to"))
    if ajenas := set(PALABRA.findall(crudo)) - {palabra(para)}:
        CRUCES.append(f"a {para} le llegó algo de {sorted(ajenas)}")
    wamid = f"wamid.{uuid.uuid4().hex}"
    SALIENTES.append({"en": time.time(), "para": para, "tipo": cuerpo.get("type"), "id": wamid,
                      "texto": re.sub(r"\s+", " ", _dicho(cuerpo))})  # fmt: skip
    return JSONResponse({"messages": [{"id": wamid}]})


def _dicho(c: dict[str, Any]) -> str:
    tipo = c.get("type", "")
    p = c.get(tipo) or {}
    return str(p.get("body") if isinstance(p.get("body"), str)
               else (p.get("body") or {}).get("text") or p.get("caption") or "")  # fmt: skip


@app.post("/meta/whatsapp/{version}/{numero}/media")
async def subir(request: Request) -> Response:
    await request.body()
    if falla := await _falla("kapso"):
        return falla
    return JSONResponse({"id": f"medio{uuid.uuid4().hex[:8]}"})


@app.get("/meta/whatsapp/{version}/{numero}/messages")
async def historial(direction: str = "inbound") -> Response:
    if falla := await _falla("kapso"):
        return falla
    return JSONResponse({"data": ENTRANTES if direction == "inbound" else [], "paging": {}})


@app.post("/_modo")
async def modo(cambios: dict[str, Any]) -> dict[str, Any]:
    MODO.update(cambios)
    return MODO


@app.post("/_recibido")
async def recibido(mensaje: dict[str, Any]) -> int:
    ENTRANTES.append(mensaje)
    return len(ENTRANTES)


@app.get("/_registro")
async def registro() -> dict[str, Any]:
    return {"salientes": SALIENTES, "cruces": CRUCES, "cuenta": CUENTA}
