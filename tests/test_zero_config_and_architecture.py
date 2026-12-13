"""
Pruebas Unitarias de Arquitectura Zero-Config, Seed Demo, Logging y Validador de Entorno
(tests/test_zero_config_and_architecture.py)
"""

from __future__ import annotations

from pathlib import Path
import pytest

from database import DatabaseManager
from seed_demo import DEMO_CLIENTS, DEMO_PRODUCTS, seed_demo_data
from utils.env_validator import validate_environment
from utils.logger import configurar_logging, get_logger


def test_zero_config_memory_database_creates_full_schema() -> None:
    """DatabaseManager(':memory:') crea todas las tablas e índices sin residuos en disco."""
    db = DatabaseManager(db_path=":memory:")
    try:
        conn = db.obtener_conexion()
        tablas = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table';"
            ).fetchall()
        }
        conn.close()

        tablas_esperadas = {
            "productos",
            "ventas",
            "detalle_ventas",
            "configuracion",
            "arqueos",
            "pagos_venta",
            "apartados",
            "detalle_apartados",
            "abonos_apartados",
            "entregas_apartados",
            "metas_ventas",
            "clientes",
            "movimientos_inventario",
        }
        assert tablas_esperadas.issubset(tablas)

        # Arranque limpio Zero-Config: sin productos personales precargados
        productos, total = db.listar_productos()
        assert total == 0
        assert productos == []
    finally:
        db.close()


def test_seed_demo_is_idempotent_and_uses_generic_data(tmp_path: Path) -> None:
    """seed_demo_data siembra 12 productos genéricos y clientes demo sin duplicarlos."""
    db_file = str(tmp_path / "demo_pos.db")

    first_run = seed_demo_data(db_path=db_file)
    assert first_run["productos_insertados"] == len(DEMO_PRODUCTS)
    assert first_run["clientes_insertados"] == len(DEMO_CLIENTS)

    # Segunda ejecución idempotente: no inserta duplicados
    second_run = seed_demo_data(db_path=db_file)
    assert second_run["productos_insertados"] == 0
    assert second_run["clientes_insertados"] == 0

    db = DatabaseManager(db_path=db_file)
    productos, total = db.listar_productos(limit=50)
    assert total == len(DEMO_PRODUCTS)
    assert any(p["codigo_barras"] == "DEMO-001" for p in productos)

    # Reset vuelve a poblar limpiamente
    reset_run = seed_demo_data(db_path=db_file, reset=True)
    assert reset_run["productos_insertados"] == len(DEMO_PRODUCTS)


def test_env_validator_detects_all_operational_modes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """validate_environment informa correctamente el modo activo sin lanzar errores."""
    db_file = str(tmp_path / "env_test.db")

    # 1. Modo Offline SQLite puro
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    rep_offline = validate_environment(db_path=db_file, log_summary=False)
    assert rep_offline.sqlite_ready is True
    assert rep_offline.supabase_enabled is False
    assert rep_offline.gemini_enabled is False
    assert "Offline" in rep_offline.mode_label

    # 2. Placeholders no deben activar servicios externos
    monkeypatch.setenv("SUPABASE_URL", "https://tu-proyecto.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "tu_supabase_anon_o_publishable_key")
    monkeypatch.setenv("GEMINI_API_KEY", "tu_google_gemini_api_key")
    rep_placeholder = validate_environment(db_path=db_file, log_summary=False)
    assert rep_placeholder.supabase_enabled is False
    assert rep_placeholder.gemini_enabled is False

    # 3. Modo Híbrido Completo con credenciales ficticias válidas
    monkeypatch.setenv("SUPABASE_URL", "https://demo-instance.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "anon-key-valid-demo-token")
    monkeypatch.setenv("GEMINI_API_KEY", "demo-gemini-key-12345")
    rep_hybrid = validate_environment(db_path=db_file, log_summary=False)
    assert rep_hybrid.supabase_enabled is True
    assert rep_hybrid.gemini_enabled is True
    assert "Híbrido Completo" in rep_hybrid.mode_label


def test_structured_logger_writes_rotating_log_in_tmp_dir(tmp_path: Path) -> None:
    """configurar_logging crea archivo rotativo en el directorio temporal especificado."""
    logs_dir = tmp_path / "logs"
    base = configurar_logging(log_dir=logs_dir, enable_file_handler=True)
    test_log = get_logger("test_unit")
    test_log.info("Evento de auditoría estructurado de prueba")

    for handler in base.handlers:
        handler.flush()

    log_file = logs_dir / "pos_app.log"
    assert log_file.exists()
    content = log_file.read_text(encoding="utf-8")
    assert "Evento de auditoría estructurado de prueba" in content

    # Limpiar handlers de archivo al terminar el test para evitar file locks en Windows
    for handler in list(base.handlers):
        base.removeHandler(handler)
        handler.close()
    configurar_logging(enable_file_handler=False)


def test_supabase_schema_sql_file_exists_and_has_core_ddl() -> None:
    """Verifica que el archivo sql/supabase_schema.sql esté presente y completo."""
    schema_path = Path(__file__).resolve().parent.parent / "sql" / "supabase_schema.sql"
    assert schema_path.exists()
    sql_text = schema_path.read_text(encoding="utf-8")
    for required in (
        "CREATE TABLE IF NOT EXISTS public.productos",
        "CREATE TABLE IF NOT EXISTS public.ventas",
        "CREATE TABLE IF NOT EXISTS public.pagos_venta",
        "ENABLE ROW LEVEL SECURITY",
        "CREATE INDEX IF NOT EXISTS",
    ):
        assert required in sql_text
