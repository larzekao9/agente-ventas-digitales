"""Clientes de mentira contra el agente real, con los topes de producción. Nada sale a WhatsApp.

Necesita `tarjetas-navidenas/herramientas/prueba-local.mjs` andando (base y panel). Este programa
apaga el agente de esa prueba y pone el suyo en su lugar, con su propia base `carga`.

    .venv/bin/python scripts/aguante/aguante.py carga 30 100     # clientes a la vez, por tanda
    .venv/bin/python scripts/aguante/aguante.py caidas           # todas, o: caidas ia kapso ...
"""

import asyncio
import contextlib
import hashlib
import hmac
import json
import os
import random
import signal
import statistics
import subprocess
import sys
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import httpx
from falsos import palabra

AQUI = Path(__file__).parent
RAIZ = AQUI.parents[1]
PRUEBA = RAIZ.parent / "tarjetas-navidenas/.prueba"
SECRETOS = json.loads((PRUEBA / "secretos.json").read_text())
SALIDA = Path(os.environ.get("AGUANTE_DIR", "/tmp"))
PG = "postgresql://postgres@127.0.0.1:54340"
BASE = f"{PG}/carga"
AGENTE, FALSOS = "http://127.0.0.1:8100", "http://127.0.0.1:8200"
SECRETO = "secreto-de-carga"
# Lo mismo que pone `homesoc/arranque.mjs`.
ENTORNO = {
    "PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "TZ": "America/La_Paz",
    "NOVA_ENV": "production", "NOVA_DEFAULT_TENANT_ID": "kaxor",
    "DATABASE_URL": BASE, "DATABASE_TEST_URL": BASE, "MODEL_PROVIDER": "anthropic",
    "AGENT_MODE": "herramientas", "MEMORIA_VECTORIAL": "false",
    "ANTHROPIC_API_KEY": "falsa", "ANTHROPIC_BASE_URL": FALSOS,
    "KAPSO_API_BASE_URL": FALSOS, "KAPSO_API_KEY": "falsa", "KAPSO_WEBHOOK_SECRET": SECRETO,
    "KAPSO_PHONE_NUMBER_ID": "111", "ARM_API_BASE_URL": "http://127.0.0.1:3100",
    "ARM_API_KEY": SECRETOS["agenteApiKey"], "ARM_EVENTS_SECRET": SECRETOS["agenteSecreto"],
    "STORAGE_BACKEND": "local", "STORAGE_LOCAL_DIR": str(SALIDA / "comprobantes"),
    "DB_POOL_MAX": "10", "TURNOS_A_LA_VEZ": "6", "SEGUIMIENTO_HORAS": "0",
    "PYTHONPATH": str(RAIZ / "src"),
}  # fmt: skip
for extra in os.environ.get("AGUANTE_ENV", "").split():
    ENTORNO.update([extra.split("=", 1)])
PROCESOS: dict[str, subprocess.Popen[bytes]] = {}


def psql(consulta: str, base: str = BASE) -> str:
    r = subprocess.run(["psql", base, "-qtAX", "-c", consulta], capture_output=True, text=True)
    return r.stdout.strip() or r.stderr.strip()


def prender(nombre: str) -> None:
    args = {
        "falsos": ["falsos:app", "--port", "8200", "--app-dir", str(AQUI), "--log-level", "error"],
        "agente": ["nova.main:app", "--port", "8100", "--no-access-log"],
    }[nombre]
    registro = (SALIDA / f"{nombre}.log").open("ab")
    PROCESOS[nombre] = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", *args], cwd=RAIZ, env=ENTORNO,
        stdout=registro, stderr=registro,
    )  # fmt: skip


async def esperar(url: str, seg: float = 30) -> None:
    async with httpx.AsyncClient(timeout=2) as c:
        for _ in range(int(seg * 5)):
            try:
                if (await c.get(url)).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.2)
    raise SystemExit(f"no respondió {url}")


async def preparar() -> None:
    dueño = subprocess.run(["lsof", "-tiTCP:8100", "-sTCP:LISTEN"], capture_output=True, text=True)
    for pid in dueño.stdout.split():  # el agente de prueba-local
        os.kill(int(pid), signal.SIGTERM)
    await asyncio.sleep(1.5)
    psql("DROP DATABASE IF EXISTS carga WITH (FORCE)", f"{PG}/postgres")
    psql("CREATE DATABASE carga", f"{PG}/postgres")
    psql("CREATE EXTENSION vector")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=RAIZ, env=ENTORNO, check=True, capture_output=True,
    )  # fmt: skip
    psql("INSERT INTO tenants (tenant_id, name) VALUES ('kaxor','Kaxor')")
    for f in ("falsos.log", "agente.log"):
        (SALIDA / f).unlink(missing_ok=True)
    prender("falsos")
    prender("agente")
    await esperar(f"{FALSOS}/_registro")
    await esperar(f"{AGENTE}/health")


class Cliente:
    def __init__(self) -> None:
        self.tel = f"5917{random.randint(1000000, 9999999)}"
        self.mia, self.chat = palabra(self.tel), f"conv-{uuid.uuid4().hex[:12]}"
        self.enviados: list[tuple[float, str]] = []
        self.acuses: list[float] = []

    def mensaje(self, dicho: str) -> dict[str, Any]:
        return {
            "id": f"wamid.in.{uuid.uuid4().hex}", "type": "text", "from": self.tel,
            "timestamp": str(int(time.time())), "text": {"body": dicho},
            "kapso": {"direction": "inbound", "whatsapp_conversation_id": self.chat,
                      "phone_number": self.tel},
        }  # fmt: skip

    async def dice(self, http: httpx.AsyncClient, dicho: str, reintentos: int = 3) -> bool:
        """Como Kapso: si no hay acuse, repite el mismo aviso unas veces y después lo abandona."""
        mensaje = self.mensaje(dicho)
        await http.post(f"{FALSOS}/_recibido", json=mensaje)  # Kapso guarda todo en su historial
        cuerpo = json.dumps(
            {"message": mensaje, "phone_number_id": "111",
             "conversation": {"id": self.chat, "phone_number": self.tel}}
        ).encode()  # fmt: skip
        cabeceras = {
            "X-Webhook-Signature": hmac.new(SECRETO.encode(), cuerpo, hashlib.sha256).hexdigest(),
            "X-Idempotency-Key": uuid.uuid4().hex, "Content-Type": "application/json",
        }  # fmt: skip
        self.enviados.append((time.time(), dicho))
        for n in range(reintentos + 1):
            t0 = time.time()
            try:
                r = await http.post(
                    f"{AGENTE}/webhooks/kapso", content=cuerpo, headers=cabeceras, timeout=10
                )
                if r.status_code == 200:
                    self.acuses.append(time.time() - t0)
                    return True
            except httpx.HTTPError:
                pass
            if n < reintentos:
                await asyncio.sleep(3 * (n + 1))
        return False


async def registro(http: httpx.AsyncClient) -> dict[str, Any]:
    r = await http.get(f"{FALSOS}/_registro", timeout=30)
    return dict(r.json())


async def modo(http: httpx.AsyncClient, **cambios: Any) -> None:
    await http.post(f"{FALSOS}/_modo", json=cambios)


class Mirador:
    """Lee una sola vez por segundo lo que salió, para todos los clientes."""

    def __init__(self, http: httpx.AsyncClient) -> None:
        self.http, self.por_tel = http, defaultdict[str, list[dict[str, Any]]](list)
        self.cruces: list[str] = []
        self.cuenta: dict[str, int] = {}

    async def leer(self) -> None:
        datos = await registro(self.http)
        nuevo = defaultdict[str, list[dict[str, Any]]](list)
        for s in datos["salientes"]:
            nuevo[s["para"]].append(s)
        self.por_tel, self.cruces, self.cuenta = nuevo, datos["cruces"], datos["cuenta"]

    async def correr(self) -> None:
        while True:
            with contextlib.suppress(httpx.HTTPError):
                await self.leer()
            await asyncio.sleep(0.4)

    async def respuesta(self, c: Cliente, tope: float, contiene: str = "") -> float | None:
        """Segundos hasta el último mensaje de la respuesta; None si no llegó."""
        desde = c.enviados[-1][0]
        while time.time() - desde < tope:
            hay = [
                s
                for s in self.por_tel[c.tel]
                if s["en"] > desde
                and s["texto"]
                and "tenemos una demora" not in s["texto"]
                and contiene.lower() in s["texto"].lower()
            ]
            if hay:
                return float(hay[-1]["en"]) - desde
            await asyncio.sleep(0.2)
        return None


CHARLA = ("Hola {m}", "es seguro? {m}", "quiero {n}", "{M} Rojas")


async def comprar(
    http: httpx.AsyncClient, ojo: Mirador, c: Cliente, tope: float
) -> list[float | None]:
    tiempos: list[float | None] = []
    c.cantidad = random.randint(1, 5)  # type: ignore[attr-defined]
    for paso in CHARLA:
        await c.dice(http, paso.format(m=c.mia, M=c.mia.capitalize(), n=c.cantidad))  # type: ignore[attr-defined]
        t = await ojo.respuesta(c, tope, "REGISTRADO" if "Rojas" in paso else "")
        tiempos.append(t)
        if t is None:
            break
        await asyncio.sleep(random.uniform(0.5, 2))
    return tiempos


def revisar_pedidos(clientes: list[Cliente], ojo: Mirador) -> list[str]:
    """Cada cliente: un solo pedido, con su nombre y su cantidad."""
    mal = []
    for c in clientes:
        hechos = {s["texto"] for s in ojo.por_tel[c.tel] if "REGISTRADO" in s["texto"]}
        if len(hechos) != 1:
            mal.append(f"{c.tel}: {len(hechos)} pedidos")
        elif f"{c.cantidad} ×" not in next(iter(hechos)):  # type: ignore[attr-defined]
            mal.append(f"{c.tel}: cantidad equivocada")
    return mal


def repetidos(ojo: Mirador, clientes: list[Cliente]) -> int:
    """Mensajes iguales al mismo cliente (cada respuesta de la IA es única)."""
    total = 0
    for c in clientes:
        textos = [s["texto"] for s in ojo.por_tel[c.tel] if s["texto"]]
        total += sum(n - 1 for n in Counter(textos).values())
    return total


async def carga(tandas: list[int]) -> None:
    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=400)) as http:
        ojo = Mirador(http)
        tarea = asyncio.create_task(ojo.correr())
        for cuantos in tandas:
            clientes = [Cliente() for _ in range(cuantos)]
            uso = {"conexiones": 0, "esperando": 0}

            async def medir(uso: dict[str, int] = uso) -> None:
                while True:
                    fila = await asyncio.to_thread(
                        psql,
                        "SELECT count(*), count(*) FILTER (WHERE state LIKE 'idle in tr%') "
                        "FROM pg_stat_activity WHERE datname='carga' AND pid<>pg_backend_pid()",
                    )
                    if "|" in fila:
                        a, b = (int(x) for x in fila.split("|"))
                        uso["conexiones"], uso["esperando"] = (
                            max(uso["conexiones"], a),
                            max(uso["esperando"], b),
                        )
                    await asyncio.sleep(1)

            medidor = asyncio.create_task(medir())
            t0 = time.time()

            async def uno(c: Cliente, i: int, n: int = cuantos) -> list[float | None]:
                await asyncio.sleep(10 * i / n)  # llegan todos en 10 s
                return await comprar(http, ojo, c, 180)

            r = await asyncio.gather(*(uno(c, i) for i, c in enumerate(clientes)))
            await asyncio.sleep(1)
            await ojo.leer()
            medidor.cancel()
            bien = sorted(t for uno_ in r for t in uno_ if t is not None)
            perdidos = sum(t is None for uno_ in r for t in uno_)
            acuses = sorted(a for c in clientes for a in c.acuses)
            total = time.time() - t0
            print(
                f"{cuantos:>4} clientes: {len(bien)} respuestas en {total:.0f} s "
                f"({60 * len(bien) / total:.0f}/min) · mitad {statistics.median(bien):.1f} s · "
                f"95 % {bien[int(len(bien) * 0.95) - 1]:.1f} s · peor {bien[-1]:.1f} s · "
                f"acuse a Kapso peor {acuses[-1]:.2f} s · sin respuesta {perdidos} · "
                f"conexiones {uso['conexiones']} (retenidas {uso['esperando']}) · "
                f"IA a la vez {ojo.cuenta['ia_max']} · "
                f"mezclas {len(ojo.cruces)} · repetidos {repetidos(ojo, clientes)} · "
                f"pedidos mal {len(revisar_pedidos(clientes, ojo))}",
                flush=True,
            )
            for x in [*ojo.cruces[:3], *revisar_pedidos(clientes, ojo)[:3]]:
                print("     !", x)
        tarea.cancel()


async def principal() -> None:
    await preparar()
    try:
        if sys.argv[1] == "carga":
            await carga([int(x) for x in sys.argv[2:]] or [30])
        else:
            sys.modules["aguante"] = sys.modules["__main__"]  # los mismos procesos, no otra copia
            from caidas import caidas

            await caidas(sys.argv[2:])
    finally:
        for p in PROCESOS.values():
            p.kill()


if __name__ == "__main__":
    asyncio.run(principal())
