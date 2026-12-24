"""Simulacros: se apaga una pieza con clientes comprando y se mira qué le pasa a cada uno."""

import asyncio
import os
import signal
import subprocess
import time
from collections.abc import Awaitable, Callable

import aguante as a
import httpx

PG_DIR = a.PRUEBA / "pg"


def pid_en(puerto: int) -> int:
    r = subprocess.run(["lsof", f"-tiTCP:{puerto}", "-sTCP:LISTEN"], capture_output=True, text=True)
    return int(r.stdout.split()[0])


async def ia_caida(h: httpx.AsyncClient) -> None:
    await a.modo(h, ia="503")
    await asyncio.sleep(35)
    await a.modo(h, ia="ok")


async def ia_principal(h: httpx.AsyncClient) -> None:
    await a.modo(h, ia="principal")
    await asyncio.sleep(35)
    await a.modo(h, ia="ok")


async def ia_sin_saldo(h: httpx.AsyncClient) -> None:
    await a.modo(h, ia="401")
    await asyncio.sleep(35)
    await a.modo(h, ia="ok")


async def ia_colgada(h: httpx.AsyncClient) -> None:
    await a.modo(h, ia="cuelga")
    await asyncio.sleep(60)
    await a.modo(h, ia="ok")


async def kapso_caido(h: httpx.AsyncClient) -> None:
    await a.modo(h, kapso="503")
    await asyncio.sleep(35)
    await a.modo(h, kapso="ok")


async def kapso_lento(h: httpx.AsyncClient) -> None:
    await a.modo(h, kapso="lento")
    await asyncio.sleep(35)
    await a.modo(h, kapso="ok")


async def base_reiniciada(_: httpx.AsyncClient) -> None:
    orden = ["pg_ctl", "-D", str(PG_DIR), "-m", "immediate", "-w"]
    await asyncio.to_thread(subprocess.run, [*orden, "stop"], capture_output=True)
    await asyncio.sleep(12)
    await asyncio.to_thread(
        subprocess.run,
        ["pg_ctl", "-D", str(PG_DIR), "-w", "-l", str(a.PRUEBA / "pg.log"), "-o",
         "-p 54340 -c listen_addresses=127.0.0.1 -k /tmp/tn-pg", "start"],
        env={**os.environ, "LC_ALL": "C", "LANG": "C"}, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )  # fmt: skip


async def agente_muerto(_: httpx.AsyncClient) -> None:
    a.PROCESOS["agente"].kill()  # como un corte de luz, a mitad de los turnos
    a.PROCESOS["agente"].wait()
    await asyncio.sleep(5)
    a.prender("agente")


async def agente_apagado_largo(_: httpx.AsyncClient) -> None:
    """Más de lo que Kapso insiste: lo que llegó mientras tanto solo está en su historial."""
    a.PROCESOS["agente"].kill()
    a.PROCESOS["agente"].wait()
    await asyncio.sleep(45)
    a.prender("agente")


async def panel_colgado(_: httpx.AsyncClient) -> None:
    pid = pid_en(3100)
    os.kill(pid, signal.SIGSTOP)
    try:
        await asyncio.sleep(35)
    finally:
        os.kill(pid, signal.SIGCONT)


CASOS: dict[str, tuple[str, Callable[[httpx.AsyncClient], Awaitable[None]]]] = {
    "ia": ("La IA contesta error 35 s", ia_caida),
    "ia_principal": ("Falla solo el modelo principal 35 s", ia_principal),
    "saldo": ("La IA rechaza la clave o no hay saldo, 35 s", ia_sin_saldo),
    "ia_colgada": ("La IA no contesta nada 60 s", ia_colgada),
    "kapso": ("Kapso caído 35 s", kapso_caido),
    "kapso_lento": ("Kapso tarda 12 s en cada envío, 35 s", kapso_lento),
    "base": ("La base se corta de golpe 12 s", base_reiniciada),
    "agente": ("El agente muere de golpe y vuelve a los 5 s", agente_muerto),
    "agente_largo": ("El agente apagado 45 s", agente_apagado_largo),
    "panel": ("El panel colgado 35 s", panel_colgado),
}


async def caidas(cuales: list[str]) -> None:
    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=200)) as http:
        ojo = a.Mirador(http)
        tarea = asyncio.create_task(ojo.correr())
        for clave in cuales or list(CASOS):
            nombre, romper = CASOS[clave]
            clientes = [a.Cliente() for _ in range(12)]
            antes = len(ojo.cruces)
            t0 = time.time()

            async def uno(c: a.Cliente, i: int) -> list[float | None]:
                await asyncio.sleep(i * 0.8)
                return await a.comprar(http, ojo, c, 240)

            charlas = [asyncio.create_task(uno(c, i)) for i, c in enumerate(clientes)]
            await asyncio.sleep(6)
            await romper(http)
            sana = time.time()
            r = await asyncio.gather(*charlas)
            await asyncio.sleep(3)
            await ojo.leer()
            tiempos = [t for x in r for t in x if t is not None]
            sin = [c.tel for c, x in zip(clientes, r, strict=True) if x[-1] is None]
            avisos = sum(
                "tenemos una demora" in s["texto"] for c in clientes for s in ojo.por_tel[c.tel]
            )
            mal = a.revisar_pedidos(clientes, ojo)
            print(
                f"{clave:<13} {nombre}\n"
                f"   compraron {12 - len(sin)} de 12 · peor espera {max(tiempos):.0f} s · todo "
                f"listo {time.time() - sana:.0f} s después de volver · avisos {avisos} · "
                f"repetidos {a.repetidos(ojo, clientes)} · mezclas {len(ojo.cruces) - antes} · "
                f"pedidos mal {len(mal)} · total {time.time() - t0:.0f} s",
                flush=True,
            )
            for x in mal[:4]:
                print("     !", x, flush=True)
            for tel in sin[:3]:
                n = a.psql(
                    "SELECT string_agg(i.status||':'||left(i.text_body,14), ', ' ORDER BY i.id) "
                    "FROM inbox_messages i JOIN conversations c ON c.id=i.conversation_id JOIN "
                    f"customers u ON u.id=c.customer_id WHERE u.phone_number LIKE '%{tel}'"
                )
                print("     ? quedó en:", n, flush=True)
        tarea.cancel()
