"""Pruebas de integración de la Fase 0 (requieren PostgreSQL+pgvector y Ollama local)."""

import pytest

from nova.config import get_settings
from nova.infra.db import check_pgvector


@pytest.mark.integration
async def test_pgvector_extension_works() -> None:
    """Criterio Fase 0: SELECT '[1,2,3]'::vector funciona."""
    vec = await check_pgvector(get_settings())
    assert vec == "[1,2,3]"
