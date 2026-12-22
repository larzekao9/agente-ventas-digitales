"""El agente entiende todo lo que la plataforma puede responder, y no le manda nada que no espere.

El esquema lo genera la plataforma desde su Zod (`pnpm contrato:agente`): si alguien cambia un
campo de un solo lado, esto falla antes de que falle una venta.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from nova.arm import schemas

DEFS: dict[str, Any] = json.loads(
    (Path(__file__).parents[1] / "contracts" / "agente-api-v1.schema.json").read_text()
)["$defs"]
SALIDAS = sorted(n for n in DEFS if n.startswith("Salida") and hasattr(schemas, n))
ENTRADAS = sorted(n for n in DEFS if n.startswith("Entrada") and hasattr(schemas, n))

_FORMATOS = {
    "uri": "https://x.test/a",
    "date": "2026-12-22",
    "date-time": "2026-12-22T10:00:00.000Z",
    "uuid": "00000000-0000-4000-8000-000000000001",
}


def ejemplo(s: dict[str, Any], modo: str, i: int = 0) -> Any:
    """Un valor válido: `minimo` (solo lo obligatorio), `completo` (todo) o `nulos`."""
    if "const" in s:
        return s["const"]
    if "enum" in s:
        return s["enum"][i % len(s["enum"])]
    if opciones := (s.get("anyOf") or s.get("oneOf")):
        nulos = [o for o in opciones if o.get("type") == "null"]
        otros = [o for o in opciones if o.get("type") != "null"]
        return None if modo == "nulos" and nulos else ejemplo(otros[i % len(otros)], modo, i)
    tipo = s.get("type")
    if isinstance(tipo, list):
        if modo == "nulos" and "null" in tipo:
            return None
        tipo = next(t for t in tipo if t != "null")
    if tipo == "object" or "properties" in s:
        pedidos = set(s.get("required", []))
        return {
            k: ejemplo(v, modo, i)
            for k, v in s.get("properties", {}).items()
            if k in pedidos or modo != "minimo"
        }
    if tipo == "null":
        return None
    if tipo == "array":
        if "not" in s["items"]:  # `z.never()`: siempre vacía
            return []
        return [ejemplo(s["items"], modo, i)] * max(1, int(s.get("minItems", 1)))
    if tipo in ("integer", "number"):
        return max(1, int(s.get("minimum", 1)))
    if tipo == "boolean":
        return bool(i % 2)
    return _FORMATOS.get(str(s.get("format")), "x" * max(5, int(s.get("minLength", 5))))


def test_el_contrato_cubre_todas_las_operaciones() -> None:
    assert {n for n in DEFS if not hasattr(schemas, n)} == set()


@pytest.mark.parametrize("modo", ["minimo", "completo", "nulos"])
@pytest.mark.parametrize("nombre", SALIDAS)
def test_el_agente_entiende_cada_respuesta(nombre: str, modo: str) -> None:
    modelo: type[BaseModel] = getattr(schemas, nombre)
    for i in range(12):  # recorre los valores de cada enumeración
        modelo.model_validate_json(json.dumps(ejemplo(DEFS[nombre], modo, i)))


@pytest.mark.parametrize("nombre", ENTRADAS)
def test_el_agente_no_manda_campos_desconocidos(nombre: str) -> None:
    s = DEFS[nombre]
    campos: set[str] = set(getattr(schemas, nombre).model_fields)
    assert set(s.get("required", [])) <= campos
    if s.get("additionalProperties") is False:
        sobran = campos - set(s.get("properties", {}))
        assert sobran == set()
