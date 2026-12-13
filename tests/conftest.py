"""
Fixtures globales de aislamiento para pytest (tests/conftest.py).
Garantiza que ninguna prueba cree archivos residuales (.db, .log, bcv_cache.json)
dentro del árbol del repositorio.
"""

from __future__ import annotations

import os
from pathlib import Path
import pytest

import database
import services.bcv_service as bcv_service


@pytest.fixture(autouse=True)
def isolate_runtime_artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirige rutas de base de datos, caché BCV y logs a `tmp_path` en cada test."""
    isolated_db = str(tmp_path / "test_pos_isolated.db")
    isolated_bcv = str(tmp_path / "bcv_cache.json")

    monkeypatch.setenv("POS_DISABLE_FILE_LOGGING", "1")
    monkeypatch.setattr(database, "DB_PATH", isolated_db)
    monkeypatch.setattr(bcv_service, "CACHE_FILENAME", isolated_bcv)
    monkeypatch.setattr(
        database.DatabaseManager.__init__,
        "__defaults__",
        (isolated_db, False),
    )
