"""
Pruebas de Regresión del Plan #2: TLS Estricto BCV, Modo Offline Puro,
Cola Transaccional `sync_outbox` Idempotente y RLS Multi-Tenant
(tests/test_plan2_security_and_offline_sync.py)
"""

from __future__ import annotations

from pathlib import Path
import ssl
from types import SimpleNamespace
from unittest.mock import MagicMock
import uuid

from database import DatabaseManager
from seed_demo import seed_demo_data
import services.bcv_service as bcv_service
import services.tasa_bcv as tasa_bcv
from services.supabase_service import SupabaseService, sincronizar_ventas_pendientes


# ==============================================================================
# 1. TLS Estricto y Consolidación de Servicios BCV
# ==============================================================================
def test_bcv_services_have_zero_unverified_ssl_contexts() -> None:
    """Certifica que ni bcv_service.py ni tasa_bcv.py desactivan la verificación TLS."""
    base_dir = Path(__file__).resolve().parent.parent / "services"
    for filename in ("bcv_service.py", "tasa_bcv.py"):
        source = (base_dir / filename).read_text(encoding="utf-8")
        assert "_create_unverified_context" not in source
        assert "CERT_NONE" not in source
        assert "verificar_ssl=False" not in source

    ctx = bcv_service._crear_contexto_tls_estricto()
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True
    # Consolidación: tasa_bcv delega directamente en bcv_service
    assert tasa_bcv.obtener_tasa_bcv is bcv_service.obtener_tasa_remota


def test_tasa_bcv_falls_back_to_sqlite_when_offline(monkeypatch) -> None:
    """Ante falla de red, tasa_bcv.sincronizar_tasa recupera la última tasa guardada en SQLite."""
    db = DatabaseManager(":memory:")
    try:
        db.guardar_configuracion({"tasa_cambio": "912.5000", "tasa_fecha_valor": "2026-12-10"})
        monkeypatch.setattr(
            tasa_bcv,
            "obtener_tasa_bcv",
            MagicMock(side_effect=bcv_service.TasaNoDisponibleError("offline")),
        )
        res = tasa_bcv.sincronizar_tasa(db)
        assert res["ok"] is False
        assert res["respaldo"] is True
        assert res["tasa"] == 912.5
    finally:
        db.close()


# ==============================================================================
# 2. Modo Offline Puro (`SupabaseService.client is None`) e Inyección de Dependencias
# ==============================================================================
def test_supabase_service_pure_offline_mode_never_raises_attribute_error(tmp_path: Path) -> None:
    """actualizar_producto(), ventas y consultas funcionan limpiamente con client=None."""
    db_file = str(tmp_path / "offline_pos.db")
    seed_demo_data(db_path=db_file)
    db = DatabaseManager(db_path=db_file)

    svc = SupabaseService(db=db, client=None, auto_connect=False)
    assert svc.client is None
    assert svc.db is db

    # 1. Consultar catálogo y actualizar producto sin conexión -> cero AttributeError
    productos = svc.obtener_productos()
    assert len(productos) >= 12
    p0 = productos[0]
    pid = int(p0["id"])
    stock_inicial = int(p0["stock_actual"])

    updated = svc.actualizar_producto(
        producto_id=pid,
        stock_actual=stock_inicial + 5,
        precio_venta=19.99,
    )
    assert updated["offline"] is True
    assert updated["precio_venta"] == 19.99

    refreshed = {int(p["id"]): p for p in svc.obtener_productos()}[pid]
    assert int(refreshed["stock_actual"]) == stock_inicial + 5
    assert float(refreshed["precio_venta"]) == 19.99

    # 2. Registrar venta en modo offline puro -> descuenta stock local y encola en sync_outbox
    carrito = {
        pid: {
            "producto_id": pid,
            "nombre": refreshed["nombre"],
            "precio_venta": float(refreshed["precio_venta"]),
            "cantidad": 2,
        }
    }
    ticket = svc.registrar_venta(
        carrito=carrito,
        tasa_bcv=900.0,
        referencia="4821",
        cliente_nombre="Cliente Offline",
        cliente_telf="04120001122",
    )
    assert ticket["offline"] is True
    assert ticket["venta_id"] > 0
    # Valida que idempotency_key sea un UUIDv4 válido
    parsed_uuid = uuid.UUID(ticket["idempotency_key"])
    assert parsed_uuid.version == 4

    # Stock local descontado exactamente 2 unidades
    post_sale = {int(p["id"]): p for p in svc.obtener_productos()}[pid]
    assert int(post_sale["stock_actual"]) == stock_inicial + 3

    # Otros métodos remotos degradan sin excepciones
    assert svc.guardar_configuracion("tasa_cambio", "900.00") is True
    assert svc.obtener_configuracion().get("tasa_cambio") == "900.00"
    assert svc.listar_ventas_rango() == []
    assert svc.listar_apartados() == []
    assert svc.progreso_meta_mensual()["alcanzado"] == 0.0
    assert db.contar_outbox_pendiente("venta") == 1


# ==============================================================================
# 3. Cola Transaccional `sync_outbox` Idempotente Ante Fallo de Red y Reintentos
# ==============================================================================
def test_sync_outbox_retries_after_network_failure_without_duplicating_sales(tmp_path: Path) -> None:
    """Una venta offline conserva su idempotency_key tras fallo de red y no se duplica al reintentar."""
    db_file = str(tmp_path / "outbox_pos.db")
    seed_demo_data(db_path=db_file)
    db = DatabaseManager(db_path=db_file)

    # 1. Registrar venta mientras estamos offline
    svc_offline = SupabaseService(db=db, client=None, auto_connect=False)
    p0 = svc_offline.obtener_productos()[0]
    pid = int(p0["id"])
    carrito = {
        pid: {
            "producto_id": pid,
            "nombre": p0["nombre"],
            "precio_venta": float(p0["precio_venta"]),
            "cantidad": 1,
        }
    }
    ticket_off = svc_offline.registrar_venta(
        carrito=carrito,
        tasa_bcv=900.0,
        referencia="9901",
        cliente_nombre="Cliente Reintento",
        cliente_telf="04140009901",
    )
    idem_key = ticket_off["idempotency_key"]
    assert db.contar_outbox_pendiente("venta") == 1

    # 2. Intento de sync #1 con falla de red simulada -> permanece pendiente con retry_count=1
    remote_sales_by_key: dict[str, dict] = {}
    stock_deduction_calls: list[int] = []
    fail_network = {"active": True}

    class _FakeTable:
        def __init__(self, table_name: str) -> None:
            self.table_name = table_name
            self._eq_filters: dict[str, object] = {}
            self._op = "select"
            self._payload = None

        def select(self, *_args, **_kwargs):
            self._op = "select"
            return self

        def eq(self, col: str, val):
            self._eq_filters[col] = val
            return self

        def limit(self, *_args):
            return self

        def upsert(self, payload, **_kwargs):
            self._op = "upsert"
            self._payload = payload
            return self

        def insert(self, payload):
            self._op = "insert"
            self._payload = payload
            return self

        def update(self, payload):
            self._op = "update"
            self._payload = payload
            return self

        def execute(self):
            if fail_network["active"]:
                raise ConnectionError("Simulated network drop during sync")

            if self.table_name == "ventas":
                if self._op == "select" and "idempotency_key" in self._eq_filters:
                    key = str(self._eq_filters["idempotency_key"])
                    row = remote_sales_by_key.get(key)
                    return SimpleNamespace(data=[row] if row else [])
                if self._op == "upsert":
                    key = str(self._payload["idempotency_key"])
                    if key not in remote_sales_by_key:
                        remote_sales_by_key[key] = {
                            "id": len(remote_sales_by_key) + 100,
                            **self._payload,
                        }
                    return SimpleNamespace(data=[remote_sales_by_key[key]])
            if self.table_name == "productos":
                if self._op == "select":
                    return SimpleNamespace(
                        data=[{"id": self._eq_filters.get("id", pid), "stock_actual": 25, "stock_reservado": 0}]
                    )
                if self._op == "update":
                    stock_deduction_calls.append(int(self._eq_filters.get("id", 0)))
                    return SimpleNamespace(data=[{"id": self._eq_filters.get("id", 0)}])
            return SimpleNamespace(data=[{"id": 1}])

    fake_client = MagicMock()
    fake_client.table.side_effect = lambda name: _FakeTable(name)
    fake_client.rpc.side_effect = RuntimeError("rpc fallback")

    svc_online = SupabaseService(db=db, client=fake_client, auto_connect=False)

    synced_1 = sincronizar_ventas_pendientes(page=None, supabase_svc=svc_online, db=db)
    assert synced_1 == 0
    pendientes_tras_fallo = db.listar_outbox_pendiente("venta")
    assert len(pendientes_tras_fallo) == 1
    assert pendientes_tras_fallo[0]["idempotency_key"] == idem_key
    assert pendientes_tras_fallo[0]["retry_count"] == 1

    # 3. Intento de sync #2 con red restaurada -> sincroniza una sola vez y marca synced
    stock_local_antes_sync = int({int(p["id"]): p for p in db.obtener_productos_catalogo()}[pid]["stock_actual"])
    fail_network["active"] = False
    synced_2 = sincronizar_ventas_pendientes(page=None, supabase_svc=svc_online, db=db)
    assert synced_2 == 1
    assert db.contar_outbox_pendiente("venta") == 0
    assert list(remote_sales_by_key.keys()) == [idem_key]
    # Garantizar que sincronizar desde outbox NO vuelve a descontar stock local en SQLite
    stock_local_despues_sync = int({int(p["id"]): p for p in db.obtener_productos_catalogo()}[pid]["stock_actual"])
    assert stock_local_despues_sync == stock_local_antes_sync

    # 4. Reintento duplicado con la misma idempotency_key -> deduplicado, NO duplica venta ni stock
    dedup_res = svc_online.registrar_venta(
        carrito=carrito,
        tasa_bcv=900.0,
        referencia="9901",
        idempotency_key=idem_key,
        _desde_outbox=True,
    )
    assert dedup_res.get("deduplicated") is True
    assert len(remote_sales_by_key) == 1


# ==============================================================================
# 4. RLS Multi-Tenant (`owner_id`) y Sesión Supabase Auth
# ==============================================================================
def test_supabase_schema_enforces_owner_rls_and_auth_session_support() -> None:
    """Valida que sql/supabase_schema.sql aísle filas por owner_id y no use USING (true)."""
    schema_path = Path(__file__).resolve().parent.parent / "sql" / "supabase_schema.sql"
    sql = schema_path.read_text(encoding="utf-8")

    assert "owner_id UUID NOT NULL DEFAULT auth.uid() REFERENCES auth.users(id)" in sql
    assert "idempotency_key TEXT UNIQUE" in sql
    assert "USING ((SELECT auth.uid()) = owner_id)" in sql
    assert "WITH CHECK ((SELECT auth.uid()) = owner_id)" in sql
    assert "USING (true)" not in sql

    # Sesión Supabase Auth con cliente mockeado
    mock_client = MagicMock()
    mock_client.auth.sign_in_with_password.return_value = SimpleNamespace(
        user=SimpleNamespace(id="11111111-2222-3333-4444-555555555555")
    )
    svc = SupabaseService(db=DatabaseManager(":memory:"), client=mock_client, auto_connect=False)
    assert svc.autenticar_sesion(email="demo@example.com", password="secret-password") is True
    assert svc.esta_autenticado is True
    assert svc.owner_id == "11111111-2222-3333-4444-555555555555"

    # Si falla la autenticación -> degrada sin excepción
    mock_client.auth.sign_in_with_password.side_effect = RuntimeError("invalid credentials")
    assert svc.autenticar_sesion(email="bad@example.com", password="wrong") is False
    assert svc.esta_autenticado is False
    svc.db.close()
