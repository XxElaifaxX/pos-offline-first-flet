"""
Módulo de Base de Datos (database.py)
-------------------------------------
Gestiona la conexión a SQLite (db_pos.db), la creación automática del esquema relacional
con llaves foráneas, y todas las operaciones CRUD y transacciones seguras (con rollback
automático en caso de error) para el Sistema POS y Control de Inventario.
"""

import json
import os
import sys
import sqlite3
import uuid
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple

from utils.logger import get_logger

logger = get_logger("database")


def obtener_ruta_base() -> str:
    """
    Obtiene el directorio de almacenamiento persistente en dispositivos móviles Android
    (FLET_APP_STORAGE_DATA) o el directorio raíz de la aplicación.
    """
    ruta_android = os.environ.get("FLET_APP_STORAGE_DATA")
    if ruta_android and os.path.isdir(ruta_android):
        return ruta_android
    return os.path.dirname(os.path.abspath(__file__))


DB_FILENAME = "db_pos.db"
DB_PATH = os.path.join(obtener_ruta_base(), DB_FILENAME)

# Métodos de pago canónicos (se usan en ventas, corte, Excel y PDF)
METODO_EFECTIVO_USD = "Efectivo ($)"
METODO_EFECTIVO_BS = "Efectivo Bs."
METODO_PAGO_MOVIL = "Pago Móvil"
METODO_TARJETA = "Punto de Venta / Tarjeta"
METODO_TRANSFERENCIA = "Transferencia"
METODOS_PAGO = [
    METODO_EFECTIVO_USD,
    METODO_EFECTIVO_BS,
    METODO_PAGO_MOVIL,
    METODO_TARJETA,
    METODO_TRANSFERENCIA,
]

# Equivalencias de nombres usados por la versión anterior del sistema
_ALIAS_METODOS = {
    "efectivo": METODO_EFECTIVO_USD,
    "efectivo moneda local": METODO_EFECTIVO_BS,
    "tarjeta / punto": METODO_TARJETA,
}


def normalizar_metodo_pago(metodo: str) -> str:
    """Devuelve el nombre canónico de un método de pago (mapea nombres antiguos)."""
    limpio = (metodo or "").strip()
    return _ALIAS_METODOS.get(limpio.lower(), limpio)



# Pagos mixtos y monedas ------------------------------------------------------
METODO_MIXTO = "Pago Mixto"          # valor de ventas.metodo_pago cuando hay varios pagos
METODOS_EN_USD = {METODO_EFECTIVO_USD}   # el resto de métodos se cobra en bolívares


def moneda_de_metodo(metodo: str) -> str:
    """'USD' si el método se cobra en divisa; 'VES' (bolívares) en caso contrario."""
    return "USD" if normalizar_metodo_pago(metodo) in METODOS_EN_USD else "VES"


# Estados de un apartado
APARTADO_PENDIENTE = "Pendiente"
APARTADO_PARCIAL = "Entregado Parcial"
APARTADO_COMPLETADO = "Completado"
APARTADO_CANCELADO = "Cancelado"

# Catálogo base opcional (vacío por defecto para Zero-Config Startup; usar seed_demo.py para demo)
CATALOGO_OFICIAL: List[Tuple[str, str, str, float]] = []

class DatabaseManager:
    """Gestor de base de datos SQLite Offline-First para el Sistema POS.

    Implementa creación automática de esquema relacional, soporte aislado en memoria
    (``:memory:``), transacciones atómicas con rollback y control de inventario/Kardex.
    """

    def __init__(self, db_path: str = DB_PATH, auto_seed: bool = False) -> None:
        """Inicializa el gestor y asegura que el esquema SQLite esté listo.

        Args:
            db_path: Ruta del archivo SQLite o ``":memory:"`` para pruebas aisladas.
            auto_seed: Si es ``True`` y existe ``CATALOGO_OFICIAL``, siembra catálogo inicial.
        """
        self.db_path = db_path
        self.auto_seed = auto_seed
        self._is_memory = db_path == ":memory:"
        self._memory_uri: Optional[str] = None
        self._memory_anchor: Optional[sqlite3.Connection] = None

        if self._is_memory:
            self._memory_uri = f"file:pos_mem_{uuid.uuid4().hex}?mode=memory&cache=shared"
            self._memory_anchor = sqlite3.connect(self._memory_uri, uri=True, timeout=10.0)
        else:
            parent_dir = os.path.dirname(os.path.abspath(db_path))
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)

        self.inicializar_bd()

    def close(self) -> None:
        """Libera la conexión ancla cuando la instancia opera sobre una base ``:memory:``."""
        if self._memory_anchor is not None:
            try:
                self._memory_anchor.close()
            except Exception:
                pass
            self._memory_anchor = None

    def __del__(self) -> None:
        self.close()

    def obtener_conexion(self) -> sqlite3.Connection:
        """Crea y retorna una conexión SQLite configurada con llaves foráneas y WAL.

        Returns:
            Conexión :class:`sqlite3.Connection` con ``row_factory = sqlite3.Row``.
        """
        if self._is_memory and self._memory_uri:
            conn = sqlite3.connect(self._memory_uri, uri=True, timeout=10.0)
        else:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        if not self._is_memory:
            try:
                conn.execute("PRAGMA journal_mode = WAL;")
                conn.execute("PRAGMA synchronous = NORMAL;")
                conn.execute("PRAGMA cache_size = -32000;")
                conn.execute("PRAGMA temp_store = MEMORY;")
            except Exception:
                pass
        return conn

    @staticmethod
    def _migrar_esquema(cursor: sqlite3.Cursor) -> None:
        """
        Actualiza bases de datos antiguas sin perder datos:
        - ventas.tasa_cambio: tasa vigente al momento de la venta. Para tickets anteriores a
          esta versión se rellena UNA sola vez con la tasa actual (única referencia disponible);
          a partir de ahora cada ticket nuevo guarda la suya y nunca se recalcula.
        - ventas.estado / motivo_anulacion / fecha_anulacion: soporte de anulaciones.
        - Normaliza los nombres antiguos de métodos de pago.
        """
        columnas = {fila["name"] for fila in cursor.execute("PRAGMA table_info(ventas);").fetchall()}

        if "tasa_cambio" not in columnas:
            cursor.execute("ALTER TABLE ventas ADD COLUMN tasa_cambio REAL;")
            fila = cursor.execute("SELECT valor FROM configuracion WHERE clave = 'tasa_cambio';").fetchone()
            try:
                tasa_actual = float(fila["valor"]) if fila else 0.0
            except (TypeError, ValueError):
                tasa_actual = 0.0
            cursor.execute("UPDATE ventas SET tasa_cambio = ? WHERE tasa_cambio IS NULL;", (tasa_actual,))
        if "estado" not in columnas:
            cursor.execute("ALTER TABLE ventas ADD COLUMN estado TEXT NOT NULL DEFAULT 'ACTIVA';")
        if "motivo_anulacion" not in columnas:
            cursor.execute("ALTER TABLE ventas ADD COLUMN motivo_anulacion TEXT;")
        if "fecha_anulacion" not in columnas:
            cursor.execute("ALTER TABLE ventas ADD COLUMN fecha_anulacion TIMESTAMP;")
        if "costo_delivery_usd" not in columnas:
            cursor.execute("ALTER TABLE ventas ADD COLUMN costo_delivery_usd REAL NOT NULL DEFAULT 0.0;")
        if "cliente_nombre" not in columnas:
            cursor.execute("ALTER TABLE ventas ADD COLUMN cliente_nombre TEXT;")
        if "cliente_telefono" not in columnas:
            cursor.execute("ALTER TABLE ventas ADD COLUMN cliente_telefono TEXT;")
        if "estado_despacho" not in columnas:
            cursor.execute("ALTER TABLE ventas ADD COLUMN estado_despacho TEXT NOT NULL DEFAULT 'POR_DESPACHAR';")
        if "notas" not in columnas:
            cursor.execute("ALTER TABLE ventas ADD COLUMN notas TEXT DEFAULT '';")
        if "nube_id" not in columnas:
            cursor.execute("ALTER TABLE ventas ADD COLUMN nube_id INTEGER;")

        # Estandarizar todas las fechas al formato YYYY-MM-DD HH:MM:SS para evitar fallos en consultas de reportes
        cursor.execute(
            "UPDATE ventas SET fecha_hora = SUBSTR(REPLACE(fecha_hora, 'T', ' '), 1, 19) WHERE fecha_hora LIKE '%T%';"
        )
        cursor.execute(
            "UPDATE abonos_apartados SET fecha_hora = SUBSTR(REPLACE(fecha_hora, 'T', ' '), 1, 19) WHERE fecha_hora LIKE '%T%';"
        )

        columnas_pagos = {fila["name"] for fila in cursor.execute("PRAGMA table_info(pagos_venta);").fetchall()}
        if "referencia" not in columnas_pagos:
            cursor.execute("ALTER TABLE pagos_venta ADD COLUMN referencia TEXT;")
        if "conciliado" not in columnas_pagos:
            cursor.execute("ALTER TABLE pagos_venta ADD COLUMN conciliado INTEGER NOT NULL DEFAULT 0;")

        # Poblar directorio de clientes recurrentes a partir de apartados existentes
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS clientes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nombre TEXT NOT NULL,
                telefono TEXT NOT NULL,
                ultima_actualizacion TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(nombre, telefono)
            );
            """
        )
        for fila_cli in cursor.execute(
            "SELECT DISTINCT TRIM(cliente_nombre) AS n, TRIM(cliente_telefono) AS t FROM apartados "
            "WHERE TRIM(IFNULL(cliente_nombre, '')) <> '' AND TRIM(IFNULL(cliente_telefono, '')) <> '';"
        ).fetchall():
            cursor.execute(
                "INSERT OR IGNORE INTO clientes (nombre, telefono) VALUES (?, ?);",
                (fila_cli["n"], fila_cli["t"]),
            )

        for alias, canonico in _ALIAS_METODOS.items():
            cursor.execute(
                "UPDATE ventas SET metodo_pago = ? WHERE LOWER(metodo_pago) = ?;", (canonico, alias)
            )

        # --- Reservas de apartados e imagen del catálogo: unidades apartadas y foto local/nube ---
        columnas_prod = {f["name"] for f in cursor.execute("PRAGMA table_info(productos);").fetchall()}
        if "stock_reservado" not in columnas_prod:
            cursor.execute("ALTER TABLE productos ADD COLUMN stock_reservado INTEGER NOT NULL DEFAULT 0;")
        if "imagen_url" not in columnas_prod:
            cursor.execute("ALTER TABLE productos ADD COLUMN imagen_url TEXT;")

        # --- Pagos por venta: los tickets anteriores reciben un único pago equivalente ----
        for v in cursor.execute(
            "SELECT id, total_venta, metodo_pago, IFNULL(tasa_cambio, 0) AS tasa FROM ventas "
            "WHERE id NOT IN (SELECT venta_id FROM pagos_venta);"
        ).fetchall():
            metodo = normalizar_metodo_pago(v["metodo_pago"] or METODO_EFECTIVO_USD)
            moneda = moneda_de_metodo(metodo)
            bs = round(v["total_venta"] * v["tasa"], 2)
            cursor.execute(
                """
                INSERT INTO pagos_venta (venta_id, metodo_pago, moneda, monto_usd, monto_bs, monto_original, tasa_cambio)
                VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (v["id"], metodo, moneda, v["total_venta"], bs,
                 v["total_venta"] if moneda == "USD" else bs, v["tasa"]),
            )

    @staticmethod
    def _sembrar_catalogo(cursor: sqlite3.Cursor) -> None:
        """Siembra el catálogo base opcional cuando `auto_seed=True` y `CATALOGO_OFICIAL` tiene datos."""
        if not CATALOGO_OFICIAL:
            return
        cursor.execute(
            "DELETE FROM detalle_ventas WHERE producto_id IN (SELECT id FROM productos WHERE codigo_barras LIKE '7591%');"
        )
        cursor.execute(
            "DELETE FROM detalle_apartados WHERE producto_id IN (SELECT id FROM productos WHERE codigo_barras LIKE '7591%');"
        )
        cursor.execute("DELETE FROM productos WHERE codigo_barras LIKE '7591%';")
        # Limpiar tickets demostrativos antiguos huérfanos (sin detalles y tasa demo 40.0)
        cursor.execute(
            "DELETE FROM ventas WHERE tasa_cambio = 40.0 AND id NOT IN (SELECT DISTINCT venta_id FROM detalle_ventas);"
        )

        try:
            import config as cfg_mod
            mapa_img = {
                str(it.get("codigo", "")).strip(): str(it.get("imagen_url") or "").strip()
                for it in getattr(cfg_mod, "CATALOGO_OFICIAL", [])
                if isinstance(it, dict)
            }
            mapa_costo = {
                str(it.get("codigo", "")).strip(): float(it.get("precio_costo") or 0.0)
                for it in getattr(cfg_mod, "CATALOGO_OFICIAL", [])
                if isinstance(it, dict)
            }
        except Exception:
            mapa_img = {}
            mapa_costo = {}

        nombres_oficiales_lower = {nom.strip().lower() for _, nom, _, _ in CATALOGO_OFICIAL}
        codigos_oficiales = {cod.strip() for cod, _, _, _ in CATALOGO_OFICIAL} | {"PRD-01"}

        # 1. Liberar colisiones UNIQUE(codigo_barras) en filas con IDs desalineados
        for idx_cat, (codigo, nombre, _, _) in enumerate(CATALOGO_OFICIAL, start=1):
            cursor.execute(
                "UPDATE productos SET codigo_barras = 'TMP-' || id || '-' || codigo_barras "
                "WHERE (codigo_barras = ? OR codigo_barras = 'PRD-01') AND id != ?;",
                (codigo, idx_cat),
            )

        # 2. Garantizar que cada producto oficial ocupe su ID canónico (1..11) y fusionar duplicados
        for idx_cat, (codigo, nombre, descripcion, precio) in enumerate(CATALOGO_OFICIAL, start=1):
            img_def = mapa_img.get(codigo, "")
            costo_def = mapa_costo.get(codigo, round(precio * 0.5, 2))

            # Buscar datos previos (stock, imagen) de cualquier fila con el mismo nombre
            filas_mismo_nombre = cursor.execute(
                """
                SELECT id, codigo_barras, stock_actual, stock_minimo,
                       IFNULL(stock_reservado, 0) AS stock_reservado,
                       precio_costo, IFNULL(imagen_url, '') AS imagen_url
                FROM productos
                WHERE LOWER(TRIM(nombre)) = LOWER(TRIM(?))
                ORDER BY CASE WHEN id = ? THEN 0 ELSE 1 END,
                         CASE WHEN TRIM(IFNULL(imagen_url, '')) <> '' THEN 0 ELSE 1 END,
                         id ASC;
                """,
                (nombre, idx_cat),
            ).fetchall()

            stk_act = int(filas_mismo_nombre[0]["stock_actual"]) if filas_mismo_nombre else 0
            stk_min = int(filas_mismo_nombre[0]["stock_minimo"]) if filas_mismo_nombre else 5
            stk_res = int(filas_mismo_nombre[0]["stock_reservado"]) if filas_mismo_nombre else 0
            p_costo = float(filas_mismo_nombre[0]["precio_costo"] or costo_def) if filas_mismo_nombre else costo_def
            img_prev = ""
            for f_nom in filas_mismo_nombre:
                if (f_nom["imagen_url"] or "").strip():
                    img_prev = str(f_nom["imagen_url"]).strip()
                    break
            img_final = img_prev or img_def

            fila_en_id = cursor.execute(
                "SELECT id, nombre, codigo_barras, IFNULL(imagen_url, '') AS imagen_url FROM productos WHERE id = ?;",
                (idx_cat,),
            ).fetchone()

            id_canonico = idx_cat
            if not fila_en_id:
                cursor.execute(
                    """
                    INSERT INTO productos
                    (id, codigo_barras, nombre, descripcion, precio_costo, precio_venta,
                     stock_actual, stock_minimo, stock_reservado, imagen_url)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (idx_cat, codigo, nombre, descripcion, p_costo, precio, stk_act, stk_min, stk_res, img_final),
                )
            elif (
                str(fila_en_id["nombre"] or "").strip().lower() in nombres_oficiales_lower
                or str(fila_en_id["codigo_barras"] or "").strip() in codigos_oficiales
            ):
                cursor.execute(
                    """
                    UPDATE productos
                    SET codigo_barras = ?,
                        nombre = ?,
                        descripcion = ?,
                        precio_costo = CASE WHEN precio_costo > 0 THEN precio_costo ELSE ? END,
                        precio_venta = ?,
                        stock_actual = ?,
                        stock_minimo = ?,
                        stock_reservado = ?,
                        imagen_url = ?
                    WHERE id = ?;
                    """,
                    (codigo, nombre, descripcion, p_costo, precio, stk_act, stk_min, stk_res, img_final, idx_cat),
                )
            elif filas_mismo_nombre:
                id_canonico = int(filas_mismo_nombre[0]["id"])
                cursor.execute(
                    "UPDATE productos SET codigo_barras = ?, imagen_url = ? WHERE id = ?;",
                    (codigo, img_final, id_canonico),
                )

            # Reasignar referencias de filas duplicadas al id_canonico y eliminar duplicados
            for f_dup in filas_mismo_nombre:
                dup_id = int(f_dup["id"])
                if dup_id != id_canonico:
                    cursor.execute(
                        "UPDATE detalle_ventas SET producto_id = ? WHERE producto_id = ?;",
                        (id_canonico, dup_id),
                    )
                    cursor.execute(
                        "UPDATE detalle_apartados SET producto_id = ? WHERE producto_id = ?;",
                        (id_canonico, dup_id),
                    )
                    cursor.execute("DELETE FROM productos WHERE id = ?;", (dup_id,))

    def inicializar_bd(self) -> None:
        """
        Crea las tablas requeridas (`productos`, `ventas`, `detalle_ventas` y `configuracion`)
        si no existen en el archivo local `db_pos.db`. Inserta valores iniciales de configuración
        y un catálogo demostrativo inicial si la base de datos está recién creada.
        """
        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()

            # 1. Tabla productos
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS productos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    codigo_barras TEXT UNIQUE,
                    nombre TEXT NOT NULL,
                    descripcion TEXT,
                    precio_costo REAL NOT NULL,
                    precio_venta REAL NOT NULL,
                    stock_actual INTEGER NOT NULL,
                    stock_minimo INTEGER DEFAULT 5
                );
                """
            )

            # 2. Tabla ventas (Cabecera de ticket)
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS ventas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fecha_hora TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    total_venta REAL NOT NULL,
                    metodo_pago TEXT
                );
                """
            )

            # 3. Tabla detalle_ventas (Productos por ticket)
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS detalle_ventas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    venta_id INTEGER NOT NULL,
                    producto_id INTEGER NOT NULL,
                    cantidad INTEGER NOT NULL,
                    precio_unitario REAL NOT NULL,
                    subtotal REAL NOT NULL,
                    FOREIGN KEY (venta_id) REFERENCES ventas(id) ON DELETE CASCADE,
                    FOREIGN KEY (producto_id) REFERENCES productos(id) ON DELETE RESTRICT
                );
                """
            )

            # 4. Tabla configuracion (Para Tasa de Cambio, Nombre del Comercio, etc.)
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS configuracion (
                    clave TEXT PRIMARY KEY,
                    valor TEXT NOT NULL
                );
                """
            )

            # 5. Tabla arqueos (cierres de turno con conteo físico de efectivo)
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS arqueos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fecha TEXT NOT NULL,
                    fecha_hora TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    esperado_usd REAL NOT NULL,
                    esperado_bs REAL NOT NULL,
                    contado_usd REAL NOT NULL,
                    contado_bs REAL NOT NULL,
                    diferencia_usd REAL NOT NULL,
                    diferencia_bs REAL NOT NULL,
                    notas TEXT
                );
                """
            )

            # 6. Pagos de cada venta (permite pagos mixtos: varias filas por ticket)
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS pagos_venta (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    venta_id INTEGER NOT NULL,
                    metodo_pago TEXT NOT NULL,
                    moneda TEXT NOT NULL,            -- 'USD' | 'VES' (moneda propia del método)
                    monto_usd REAL NOT NULL,         -- equivalente en dólares
                    monto_bs REAL NOT NULL,          -- equivalente en bolívares a la tasa del pago
                    monto_original REAL NOT NULL,    -- lo realmente recibido, en la moneda del método
                    tasa_cambio REAL NOT NULL,
                    referencia TEXT,                 -- últimos 4 dígitos de Pago Móvil / bancaria
                    FOREIGN KEY (venta_id) REFERENCES ventas(id) ON DELETE CASCADE
                );
                """
            )

            # 7. Apartados / créditos con entregas parciales
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS apartados (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cliente_nombre TEXT NOT NULL,
                    cliente_telefono TEXT NOT NULL,
                    fecha_creacion TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    fecha_limite TEXT NOT NULL,      -- YYYY-MM-DD
                    estado TEXT NOT NULL DEFAULT 'Pendiente'
                        CHECK (estado IN ('Pendiente','Entregado Parcial','Completado','Cancelado')),
                    total_usd REAL NOT NULL,
                    notas TEXT,
                    fecha_cancelacion TIMESTAMP,
                    motivo_cancelacion TEXT
                );
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS detalle_apartados (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    apartado_id INTEGER NOT NULL,
                    producto_id INTEGER NOT NULL,
                    cantidad INTEGER NOT NULL CHECK (cantidad > 0),
                    cantidad_entregada INTEGER NOT NULL DEFAULT 0,
                    precio_unitario REAL NOT NULL,   -- precio fijado al apartar
                    subtotal REAL NOT NULL,
                    FOREIGN KEY (apartado_id) REFERENCES apartados(id) ON DELETE CASCADE,
                    FOREIGN KEY (producto_id) REFERENCES productos(id) ON DELETE RESTRICT
                );
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS abonos_apartados (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    apartado_id INTEGER NOT NULL,
                    fecha_hora TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    metodo_pago TEXT NOT NULL,
                    moneda TEXT NOT NULL,
                    monto_usd REAL NOT NULL,
                    monto_bs REAL NOT NULL,
                    monto_original REAL NOT NULL,
                    tasa_cambio REAL NOT NULL,       -- tasa del día del pago (histórica)
                    referencia TEXT,
                    FOREIGN KEY (apartado_id) REFERENCES apartados(id) ON DELETE CASCADE
                );
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS entregas_apartados (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    apartado_id INTEGER NOT NULL,
                    detalle_id INTEGER NOT NULL,
                    cantidad INTEGER NOT NULL CHECK (cantidad > 0),
                    fecha_hora TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (apartado_id) REFERENCES apartados(id) ON DELETE CASCADE,
                    FOREIGN KEY (detalle_id) REFERENCES detalle_apartados(id) ON DELETE CASCADE
                );
                """
            )

            # 8. Control de metas de ventas por ciclo (evita repetir la felicitación)
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS metas_ventas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    periodo TEXT NOT NULL,           -- 'diaria' | 'mensual'
                    clave TEXT NOT NULL,             -- '2026-10-26' | '2026-10'
                    meta_usd REAL NOT NULL,
                    alcanzada INTEGER NOT NULL DEFAULT 0,
                    fecha_alcanzada TIMESTAMP,
                    notificada INTEGER NOT NULL DEFAULT 0,
                    UNIQUE (periodo, clave)
                );
                """
            )

            # Valores por defecto para la configuración del negocio
            config_inicial = {
                "nombre_comercio": "Mi Comercio Local POS",
                "rif_nit": "J-12345678-9",
                "direccion": "Av. Principal, Local #1, Centro",
                "telefono": "+58 412-0000000",
                "tasa_cambio": "40.00",
                "simbolo_moneda_base": "$",
                "simbolo_moneda_local": "Bs.",
                "mensaje_ticket": "¡Gracias por su compra! Vuelva pronto.",
                # Sincronización automática de la tasa BCV
                "tasa_auto_actualizar": "1",
                "tasa_ultima_sync": "",      # fecha YYYY-MM-DD de la última sincronización exitosa
                "tasa_fuente": "Manual",
                "tasa_estado": "pendiente",  # pendiente | ok | error
                "tasa_fecha_valor": "",      # fecha de emisión (valor) informada por el BCV
                # Meta de ventas (ver tabla metas_ventas para el control de notificaciones)
                "meta_ventas_usd": "370.00",
                "meta_periodo": "diaria",    # diaria | mensual
                # Datos que se envían al cliente por WhatsApp (Pago Móvil / cuenta bancaria)
                "datos_pago": (
                    f"Pago Móvil\n"
                    f"Banco: {os.getenv('PAGO_MOVIL_BANCO', '0102 - Banco de Venezuela')}\n"
                    f"Cédula: {os.getenv('PAGO_MOVIL_CEDULA', 'V-00000000')}\n"
                    f"Teléfono: {os.getenv('PAGO_MOVIL_TELEFONO', '0412-0000000')}"
                ),
            }

            for clave, valor in config_inicial.items():
                cursor.execute(
                    "INSERT OR IGNORE INTO configuracion (clave, valor) VALUES (?, ?);",
                    (clave, valor),
                )

            # Migración no destructiva de bases creadas con versiones anteriores
            self._migrar_esquema(cursor)

            # Catálogo base opcional (desactivado por defecto; usar seed_demo.py para demo)
            if self.auto_seed and CATALOGO_OFICIAL:
                self._sembrar_catalogo(cursor)

            # Índices de alto rendimiento para acelerar consultas y reportes en Android
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_ventas_fecha_estado ON ventas(fecha_hora DESC, estado);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_pagos_venta_id ON pagos_venta(venta_id);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_detalle_ventas_ids ON detalle_ventas(venta_id, producto_id);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_apartados_estado ON apartados(estado, fecha_limite);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_detalle_apartados_ap ON detalle_apartados(apartado_id, producto_id);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_abonos_apartados_ap ON abonos_apartados(apartado_id);")
            # 9. Tabla de Kardex / Historial de Movimientos de Inventario
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS movimientos_inventario (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    producto_id INTEGER NOT NULL,
                    producto_nombre TEXT NOT NULL DEFAULT '',
                    tipo_movimiento TEXT NOT NULL,   -- 'ENTRADA' | 'SALIDA' | 'AJUSTE' | 'VENTA'
                    cantidad INTEGER NOT NULL,
                    stock_anterior INTEGER NOT NULL,
                    stock_nuevo INTEGER NOT NULL,
                    costo_unitario REAL NOT NULL DEFAULT 0.0,
                    nota TEXT DEFAULT '',
                    fecha_hora TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

            cursor.execute("CREATE INDEX IF NOT EXISTS idx_productos_busqueda ON productos(codigo_barras, nombre);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_clientes_busqueda ON clientes(telefono, nombre);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_movimientos_prod_fecha ON movimientos_inventario(fecha_hora DESC, producto_id);")

            # 10. Cola transaccional Offline-First (Outbox idempotente hacia Supabase)
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS sync_outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    entity_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'synced', 'failed')),
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    synced_at TIMESTAMP
                );
                """
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_sync_outbox_status ON sync_outbox(status, created_at);"
            )

            conn.commit()
        except sqlite3.Error as e:
            if conn:
                conn.rollback()
            raise RuntimeError(f"Error al inicializar la base de datos: {e}") from e
        finally:
            if conn:
                conn.close()

    # =========================================================================
    # OPERACIONES DE INVENTARIO (PRODUCTOS)
    # =========================================================================

    def listar_productos(
        self, filtro: str = "", limit: Optional[int] = None, offset: int = 0
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Lista productos del inventario con soporte de búsqueda por código o nombre
        y paginación opcional. Retorna una tupla: (lista_de_productos, total_coincidencias).
        """
        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()

            patron = f"%{filtro.strip()}%"
            where_sql = """
                WHERE codigo_barras LIKE ?
                   OR nombre LIKE ?
                   OR IFNULL(descripcion, '') LIKE ?
            """
            params_base = [patron, patron, patron]

            # Contar total de registros que coinciden con el filtro (para la paginación)
            cursor.execute(f"SELECT COUNT(*) AS total FROM productos {where_sql};", params_base)
            total_registros = int(cursor.fetchone()["total"])

            query = f"""
                SELECT id, codigo_barras, nombre, descripcion,
                       precio_costo, precio_venta, stock_actual, stock_minimo,
                       stock_reservado, IFNULL(imagen_url, '') AS imagen_url
                FROM productos
                {where_sql}
                ORDER BY nombre ASC
            """
            params_query: List[Any] = list(params_base)

            if limit is not None:
                query += " LIMIT ? OFFSET ?;"
                params_query.extend([limit, offset])

            cursor.execute(query, params_query)
            filas = [dict(row) for row in cursor.fetchall()]
            return filas, total_registros
        except sqlite3.Error as e:
            raise RuntimeError(f"Error al consultar el inventario: {e}") from e
        finally:
            if conn:
                conn.close()

    def buscar_producto_por_codigo(self, codigo_barras: str) -> Optional[Dict[str, Any]]:
        """
        Busca un producto exacto por su código de barras (ideal para lector láser / pistola).
        """
        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, codigo_barras, nombre, descripcion,
                       precio_costo, precio_venta, stock_actual, stock_minimo,
                       stock_reservado, IFNULL(imagen_url, '') AS imagen_url
                FROM productos
                WHERE codigo_barras = ?;
                """,
                (codigo_barras.strip(),),
            )
            fila = cursor.fetchone()
            return dict(fila) if fila else None
        except sqlite3.Error as e:
            raise RuntimeError(f"Error al buscar código de barras: {e}") from e
        finally:
            if conn:
                conn.close()

    def crear_producto(
        self,
        codigo_barras: str,
        nombre: str,
        descripcion: str,
        precio_costo: float,
        precio_venta: float,
        stock_actual: int,
        stock_minimo: int = 5,
    ) -> int:
        """
        Registra un nuevo producto validando unicidad del código de barras y valores numéricos.
        Retorna el ID del producto creado.
        """
        conn = None
        try:
            codigo_limpio = codigo_barras.strip()
            nombre_limpio = nombre.strip()
            if not codigo_limpio or not nombre_limpio:
                raise ValueError("El código de barras y el nombre del producto son obligatorios.")
            if precio_costo < 0 or precio_venta < 0:
                raise ValueError("Los precios no pueden ser negativos.")
            if stock_actual < 0 or stock_minimo < 0:
                raise ValueError("Las cantidades de stock no pueden ser negativas.")

            conn = self.obtener_conexion()
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO productos
                (codigo_barras, nombre, descripcion, precio_costo, precio_venta, stock_actual, stock_minimo)
                VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    codigo_limpio,
                    nombre_limpio,
                    descripcion.strip(),
                    round(float(precio_costo), 2),
                    round(float(precio_venta), 2),
                    int(stock_actual),
                    int(stock_minimo),
                ),
            )
            conn.commit()
            return int(cursor.lastrowid)
        except sqlite3.IntegrityError as e:
            if conn:
                conn.rollback()
            raise ValueError(f"Ya existe un producto registrado con el código de barras '{codigo_barras}'.") from e
        except sqlite3.Error as e:
            if conn:
                conn.rollback()
            raise RuntimeError(f"Error en base de datos al crear producto: {e}") from e
        finally:
            if conn:
                conn.close()

    def actualizar_producto(
        self,
        producto_id: int,
        codigo_barras: str,
        nombre: str,
        descripcion: str,
        precio_costo: float,
        precio_venta: float,
        stock_actual: int,
        stock_minimo: int = 5,
    ) -> None:
        """
        Actualiza los datos de un producto existente en el inventario.
        """
        conn = None
        try:
            codigo_limpio = codigo_barras.strip()
            nombre_limpio = nombre.strip()
            if not codigo_limpio or not nombre_limpio:
                raise ValueError("El código de barras y el nombre del producto son obligatorios.")
            if precio_costo < 0 or precio_venta < 0:
                raise ValueError("Los precios no pueden ser negativos.")
            if stock_actual < 0 or stock_minimo < 0:
                raise ValueError("Las cantidades de stock no pueden ser negativas.")

            conn = self.obtener_conexion()
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE productos
                SET codigo_barras = ?,
                    nombre = ?,
                    descripcion = ?,
                    precio_costo = ?,
                    precio_venta = ?,
                    stock_actual = ?,
                    stock_minimo = ?
                WHERE id = ?;
                """,
                (
                    codigo_limpio,
                    nombre_limpio,
                    descripcion.strip(),
                    round(float(precio_costo), 2),
                    round(float(precio_venta), 2),
                    int(stock_actual),
                    int(stock_minimo),
                    int(producto_id),
                ),
            )
            if cursor.rowcount == 0:
                raise ValueError("No se encontró el producto que intenta actualizar.")
            conn.commit()
        except sqlite3.IntegrityError as e:
            if conn:
                conn.rollback()
            raise ValueError(f"El código de barras '{codigo_barras}' ya pertenece a otro producto.") from e
        except sqlite3.Error as e:
            if conn:
                conn.rollback()
            raise RuntimeError(f"Error al actualizar producto: {e}") from e
        finally:
            if conn:
                conn.close()

    def eliminar_producto(self, producto_id: int) -> None:
        """
        Elimina un producto del inventario por su ID.
        Si el producto tiene ventas históricas asociadas, la restricción FOREIGN KEY ON DELETE RESTRICT
        impedirá borrar el historial contable y lanzará un mensaje claro al usuario.
        """
        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()
            cursor.execute("DELETE FROM productos WHERE id = ?;", (int(producto_id),))
            if cursor.rowcount == 0:
                raise ValueError("El producto seleccionado ya no existe.")
            conn.commit()
        except sqlite3.IntegrityError as e:
            if conn:
                conn.rollback()
            raise ValueError(
                "No se puede eliminar este producto porque tiene ventas registradas en el historial. "
                "Puede editar su stock a 0 si ya no lo comercializa."
            ) from e
        except sqlite3.Error as e:
            if conn:
                conn.rollback()
            raise RuntimeError(f"Error al eliminar el producto: {e}") from e
        finally:
            if conn:
                conn.close()

    def obtener_productos_catalogo(self) -> List[Dict[str, Any]]:
        """
        Fuente Única de Verdad (Single Source of Truth) para el catálogo de Ventas e Inventario.
        Lee todos los productos directamente desde la tabla `productos` en SQLite (`db_pos.db`),
        ordenados por `id`, garantizando que Ventas e Inventario reflejen siempre el mismo stock.
        """
        conn = None
        try:
            try:
                import config as cfg_mod
                mapa_img = {
                    str(it.get("codigo", "")).strip(): str(it.get("imagen_url") or "").strip()
                    for it in getattr(cfg_mod, "CATALOGO_OFICIAL", [])
                    if isinstance(it, dict)
                }
                mapa_img_nom = {
                    str(it.get("nombre", "")).strip().lower(): str(it.get("imagen_url") or "").strip()
                    for it in getattr(cfg_mod, "CATALOGO_OFICIAL", [])
                    if isinstance(it, dict)
                }
            except Exception:
                mapa_img = {}
                mapa_img_nom = {}

            conn = self.obtener_conexion()
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, codigo_barras, nombre, IFNULL(descripcion, '') AS descripcion,
                       precio_costo, precio_venta, stock_actual, stock_minimo,
                       IFNULL(stock_reservado, 0) AS stock_reservado,
                       IFNULL(imagen_url, '') AS imagen_url
                FROM productos
                ORDER BY id ASC;
                """
            )
            filas = []
            for row in cursor.fetchall():
                d = dict(row)
                if not d.get("imagen_url"):
                    cod_k = str(d.get("codigo_barras") or "").strip()
                    nom_k = str(d.get("nombre") or "").strip().lower()
                    d["imagen_url"] = mapa_img.get(cod_k) or mapa_img_nom.get(nom_k) or None
                filas.append(d)
            return filas
        except sqlite3.Error as e:
            raise RuntimeError(f"Error al obtener catálogo unificado: {e}") from e
        finally:
            if conn:
                conn.close()

    def sincronizar_productos_desde_nube(self, productos_nube: List[Dict[str, Any]]) -> None:
        """
        Sincroniza la lista de productos proveniente de Supabase hacia la tabla `productos`
        local de SQLite (`db_pos.db`) para mantener una única fuente de verdad entre Ventas e Inventario.
        """
        if not productos_nube:
            return
        conn = None
        try:
            try:
                import config as cfg_mod
                mapa_img_nom = {
                    str(it.get("nombre", "")).strip().lower(): str(it.get("imagen_url") or "").strip()
                    for it in getattr(cfg_mod, "CATALOGO_OFICIAL", [])
                    if isinstance(it, dict)
                }
            except Exception:
                mapa_img_nom = {}

            conn = self.obtener_conexion()
            cursor = conn.cursor()
            for p in productos_nube:
                if not isinstance(p, dict):
                    continue
                pid = int(p.get("id") or 0)
                cod = str(p.get("codigo_barras") or f"PRD-{pid:03d}").strip()
                nom = str(p.get("nombre") or f"Producto #{pid}").strip()
                desc = str(p.get("descripcion") or "").strip()
                p_costo = round(float(p.get("precio_costo") or 0.0), 2)
                p_venta = round(float(p.get("precio_venta") or 0.0), 2)
                stk_act = max(0, int(p.get("stock_actual") if p.get("stock_actual") is not None else 0))
                stk_min = max(0, int(p.get("stock_minimo") if p.get("stock_minimo") is not None else 5))
                stk_res = max(0, int(p.get("stock_reservado") if p.get("stock_reservado") is not None else 0))
                img_url = str(p.get("imagen_url") or "").strip() or mapa_img_nom.get(nom.lower(), "")

                existe = None
                if pid > 0:
                    existe = cursor.execute(
                        "SELECT id, codigo_barras, imagen_url FROM productos WHERE id = ?;", (pid,)
                    ).fetchone()
                if not existe and nom:
                    existe = cursor.execute(
                        "SELECT id, codigo_barras, imagen_url FROM productos WHERE LOWER(TRIM(nombre)) = LOWER(TRIM(?)) LIMIT 1;",
                        (nom,),
                    ).fetchone()
                if not existe and cod:
                    existe = cursor.execute(
                        "SELECT id, codigo_barras, imagen_url FROM productos WHERE codigo_barras = ?;", (cod,)
                    ).fetchone()

                if existe:
                    id_ex = int(existe["id"])
                    img_final = img_url if img_url else str(existe["imagen_url"] or "")
                    cod_final = cod if cod else str(existe["codigo_barras"] or f"PRD-{id_ex:03d}")
                    # Liberar colisión UNIQUE(codigo_barras) si otra fila tenía este código
                    cursor.execute(
                        "UPDATE productos SET codigo_barras = 'TMP-' || id || '-' || codigo_barras "
                        "WHERE codigo_barras = ? AND id != ?;",
                        (cod_final, id_ex),
                    )
                    cursor.execute(
                        """
                        UPDATE productos
                        SET codigo_barras = ?,
                            nombre = ?,
                            descripcion = ?,
                            precio_costo = ?,
                            precio_venta = ?,
                            stock_actual = ?,
                            stock_minimo = ?,
                            stock_reservado = ?,
                            imagen_url = ?
                        WHERE id = ?;
                        """,
                        (cod_final, nom, desc, p_costo, p_venta, stk_act, stk_min, stk_res, img_final, id_ex),
                    )
                else:
                    cursor.execute(
                        "UPDATE productos SET codigo_barras = 'TMP-' || id || '-' || codigo_barras WHERE codigo_barras = ?;",
                        (cod,),
                    )
                    if pid > 0:
                        cursor.execute(
                            """
                            INSERT INTO productos
                            (id, codigo_barras, nombre, descripcion, precio_costo, precio_venta,
                             stock_actual, stock_minimo, stock_reservado, imagen_url)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                            """,
                            (pid, cod, nom, desc, p_costo, p_venta, stk_act, stk_min, stk_res, img_url),
                        )
                    else:
                        cursor.execute(
                            """
                            INSERT INTO productos
                            (codigo_barras, nombre, descripcion, precio_costo, precio_venta,
                             stock_actual, stock_minimo, stock_reservado, imagen_url)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                            """,
                            (cod, nom, desc, p_costo, p_venta, stk_act, stk_min, stk_res, img_url),
                        )
            conn.commit()
        except Exception as e:
            if conn:
                conn.rollback()
            logger.warning("Aviso sincronizando productos a SQLite local: %s", e)
        finally:
            if conn:
                conn.close()

    def ajustar_stock_directo(
        self,
        producto_id: int,
        delta_actual: int = 0,
        delta_reservado: int = 0,
        absoluto_actual: Optional[int] = None,
    ) -> int:
        """
        Actualiza inmediatamente el stock en SQLite (`productos`) para que tanto Ventas
        como Inventario reflejen la misma cantidad en tiempo real.
        """
        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()
            fila = cursor.execute(
                "SELECT stock_actual, IFNULL(stock_reservado, 0) AS stock_reservado FROM productos WHERE id = ?;",
                (int(producto_id),),
            ).fetchone()
            if not fila:
                return 0
            actual = int(fila["stock_actual"] or 0)
            reservado = int(fila["stock_reservado"] or 0)
            nuevo_actual = max(0, int(absoluto_actual)) if absoluto_actual is not None else max(0, actual + int(delta_actual))
            nuevo_reservado = max(0, reservado + int(delta_reservado))
            cursor.execute(
                "UPDATE productos SET stock_actual = ?, stock_reservado = ? WHERE id = ?;",
                (nuevo_actual, nuevo_reservado, int(producto_id)),
            )
            conn.commit()
            return nuevo_actual
        except Exception as e:
            if conn:
                conn.rollback()
            logger.warning("Aviso ajustando stock directo en SQLite: %s", e)
            return 0
        finally:
            if conn:
                conn.close()

    def registrar_venta_local_desde_pos(
        self,
        carrito: Dict[int, Dict[str, Any]],
        tasa_bcv: float,
        referencia: str = "",
        cliente_nombre: str = "",
        cliente_telf: str = "",
        delivery_usd: float = 0.0,
        metodo_pago: str = METODO_PAGO_MOVIL,
        direccion: str = "",
        nube_id: Optional[int] = None,
        descontar_stock: bool = True,
        fecha_hora: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Persiste una venta realizada desde `VentasView` (online u offline) en la base de datos
        local SQLite (`db_pos.db`) con formato de fecha estandarizado `YYYY-MM-DD HH:MM:SS`
        y descuenta el stock en `productos`, manteniendo sincronizados Ventas, Inventario y Reportes.
        """
        if not carrito:
            return {}
        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()

            if nube_id is not None and int(nube_id) > 0:
                ya_existe = cursor.execute(
                    "SELECT id FROM ventas WHERE nube_id = ? LIMIT 1;", (int(nube_id),)
                ).fetchone()
                if ya_existe:
                    if descontar_stock:
                        for pid, item in carrito.items():
                            cant = max(0, int(item.get("cantidad", 0)))
                            if cant > 0:
                                cursor.execute(
                                    "UPDATE productos SET stock_actual = MAX(0, stock_actual - ?) WHERE id = ?;",
                                    (cant, int(pid)),
                                )
                        conn.commit()
                    return {"venta_id": int(ya_existe["id"])}

            subtotal_prods = 0.0
            detalles_preparados = []
            for pid, item in carrito.items():
                cant = int(item.get("cantidad", 0))
                if cant <= 0:
                    continue
                precio = round(float(item.get("precio_venta") or item.get("precio_unitario") or 0.0), 2)
                sub = round(cant * precio, 2)
                subtotal_prods = round(subtotal_prods + sub, 2)
                detalles_preparados.append({
                    "producto_id": int(pid),
                    "cantidad": cant,
                    "precio_unitario": precio,
                    "subtotal": sub,
                })

            if not detalles_preparados:
                return {}

            costo_del = round(max(0.0, float(delivery_usd or 0.0)), 2)
            total_usd = round(subtotal_prods + costo_del, 2)
            tasa_val = round(float(tasa_bcv or 0.0), 2)
            monto_bs = round(total_usd * tasa_val, 2)
            metodo_canon = normalizar_metodo_pago(metodo_pago or METODO_PAGO_MOVIL)
            moneda = moneda_de_metodo(metodo_canon)
            monto_orig = total_usd if moneda == "USD" else monto_bs
            fh_norm = (
                str(fecha_hora).replace("T", " ")[:19]
                if fecha_hora
                else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            )
            cli_nom = (cliente_nombre or "").strip()
            cli_tel = (cliente_telf or "").strip()
            direc = (direccion or "").strip()
            notas = f"Dirección: {direc}" if direc else ""
            ref_limpia = (referencia or "").strip()

            if cli_nom and cli_tel:
                self._registrar_cliente(cursor, cli_nom, cli_tel)

            cursor.execute(
                """
                INSERT INTO ventas
                (fecha_hora, total_venta, metodo_pago, tasa_cambio, estado, costo_delivery_usd,
                 cliente_nombre, cliente_telefono, notas, nube_id)
                VALUES (?, ?, ?, ?, 'ACTIVA', ?, ?, ?, ?, ?);
                """,
                (
                    fh_norm,
                    total_usd,
                    metodo_canon,
                    tasa_val,
                    costo_del,
                    cli_nom,
                    cli_tel,
                    notas,
                    int(nube_id) if nube_id else None,
                ),
            )
            venta_local_id = int(cursor.lastrowid)

            cursor.execute(
                """
                INSERT INTO pagos_venta
                (venta_id, metodo_pago, moneda, monto_usd, monto_bs, monto_original, tasa_cambio, referencia)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (venta_local_id, metodo_canon, moneda, total_usd, monto_bs, monto_orig, tasa_val, ref_limpia),
            )

            for det in detalles_preparados:
                prod_existe = cursor.execute(
                    "SELECT id FROM productos WHERE id = ?;", (det["producto_id"],)
                ).fetchone()
                if not prod_existe:
                    cursor.execute(
                        """
                        INSERT OR IGNORE INTO productos
                        (id, codigo_barras, nombre, descripcion, precio_costo, precio_venta, stock_actual, stock_minimo)
                        VALUES (?, ?, ?, '', 0.0, ?, 0, 5);
                        """,
                        (
                            det["producto_id"],
                            f"PRD-{det['producto_id']:03d}",
                            f"Producto #{det['producto_id']}",
                            det["precio_unitario"],
                        ),
                    )
                cursor.execute(
                    """
                    INSERT INTO detalle_ventas (venta_id, producto_id, cantidad, precio_unitario, subtotal)
                    VALUES (?, ?, ?, ?, ?);
                    """,
                    (venta_local_id, det["producto_id"], det["cantidad"], det["precio_unitario"], det["subtotal"]),
                )
                if descontar_stock:
                    cursor.execute(
                        "UPDATE productos SET stock_actual = MAX(0, stock_actual - ?) WHERE id = ?;",
                        (det["cantidad"], det["producto_id"]),
                    )

            conn.commit()
            return {"venta_id": venta_local_id, "fecha_hora": fh_norm, "total_venta": total_usd}
        except Exception as e:
            if conn:
                conn.rollback()
            logger.warning("Aviso guardando venta en SQLite local: %s", e)
            return {}
        finally:
            if conn:
                conn.close()

    def sincronizar_ventas_desde_nube(
        self, ventas_nube: List[Dict[str, Any]], tasa_default: float = 887.30
    ) -> int:
        """
        Sincroniza el historial de ventas de Supabase hacia SQLite (`db_pos.db`) sin descontar
        stock por segunda vez y estandarizando fechas a `YYYY-MM-DD HH:MM:SS` para que
        el módulo de Reportes refleje siempre el total facturado real.
        """
        if not ventas_nube:
            return 0
        conn = None
        insertadas = 0
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()
            for idx_v, v in enumerate(ventas_nube):
                if not isinstance(v, dict):
                    continue
                sp_name = f"sp_venta_{idx_v}"
                try:
                    cursor.execute(f"SAVEPOINT {sp_name};")
                    nid = int(v.get("id") or 0)
                    fh_raw = str(v.get("fecha_hora") or v.get("created_at") or "").strip()
                    fh_norm = fh_raw.replace("T", " ")[:19] if fh_raw else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    if len(fh_norm) == 10:
                        fh_norm += " 12:00:00"
                    total_v = round(float(v.get("total_venta") or v.get("total_usd") or 0.0), 2)
                    estado_v = str(v.get("estado") or "ACTIVA").upper().strip()
                    cli_nom = str(v.get("cliente_nombre") or "").strip()
                    cli_tel = str(v.get("cliente_telefono") or "").strip()

                    existe = None
                    if nid > 0:
                        existe = cursor.execute(
                            "SELECT id, estado FROM ventas WHERE nube_id = ? LIMIT 1;", (nid,)
                        ).fetchone()
                    if not existe:
                        existe = cursor.execute(
                            """
                            SELECT id, estado FROM ventas
                            WHERE SUBSTR(REPLACE(fecha_hora, 'T', ' '), 1, 16) = ?
                              AND ABS(total_venta - ?) < 0.02
                              AND IFNULL(cliente_nombre, '') = ?
                            LIMIT 1;
                            """,
                            (fh_norm[:16], total_v, cli_nom),
                        ).fetchone()

                    if existe:
                        cursor.execute(
                            "UPDATE ventas SET estado = ?, nube_id = COALESCE(nube_id, ?), fecha_hora = ? WHERE id = ?;",
                            (estado_v, nid if nid > 0 else None, fh_norm, int(existe["id"])),
                        )
                        cursor.execute(f"RELEASE SAVEPOINT {sp_name};")
                        continue

                    metodo_v = normalizar_metodo_pago(v.get("metodo_pago") or METODO_PAGO_MOVIL)
                    tasa_v = round(float(v.get("tasa_cambio") or tasa_default or 887.30), 2)
                    delivery_v = round(float(v.get("costo_delivery_usd") or 0.0), 2)
                    notas_v = str(v.get("notas") or "").strip()

                    cursor.execute(
                        """
                        INSERT INTO ventas
                        (fecha_hora, total_venta, metodo_pago, tasa_cambio, estado, costo_delivery_usd,
                         cliente_nombre, cliente_telefono, notas, nube_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            fh_norm,
                            total_v,
                            metodo_v,
                            tasa_v,
                            estado_v,
                            delivery_v,
                            cli_nom,
                            cli_tel,
                            notas_v,
                            nid if nid > 0 else None,
                        ),
                    )
                    vid_local = int(cursor.lastrowid)

                    pagos_nube = v.get("pagos_venta") or []
                    if pagos_nube and isinstance(pagos_nube, list):
                        for pg in pagos_nube:
                            if not isinstance(pg, dict):
                                continue
                            mp = normalizar_metodo_pago(pg.get("metodo_pago") or metodo_v)
                            mon = str(pg.get("moneda") or moneda_de_metodo(mp))
                            m_usd = round(float(pg.get("monto_usd") or total_v), 2)
                            t_pg = round(float(pg.get("tasa_cambio") or tasa_v), 2)
                            m_bs = round(float(pg.get("monto_bs") or (m_usd * t_pg)), 2)
                            m_orig = round(float(pg.get("monto_original") or (m_usd if mon == "USD" else m_bs)), 2)
                            ref_pg = str(pg.get("referencia") or "").strip()
                            cursor.execute(
                                """
                                INSERT INTO pagos_venta
                                (venta_id, metodo_pago, moneda, monto_usd, monto_bs, monto_original, tasa_cambio, referencia)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                                """,
                                (vid_local, mp, mon, m_usd, m_bs, m_orig, t_pg, ref_pg),
                            )
                    else:
                        mon = moneda_de_metodo(metodo_v)
                        m_bs = round(total_v * tasa_v, 2)
                        m_orig = total_v if mon == "USD" else m_bs
                        cursor.execute(
                            """
                            INSERT INTO pagos_venta
                            (venta_id, metodo_pago, moneda, monto_usd, monto_bs, monto_original, tasa_cambio, referencia)
                            VALUES (?, ?, ?, ?, ?, ?, ?, '');
                            """,
                            (vid_local, metodo_v, mon, total_v, m_bs, m_orig, tasa_v),
                        )

                    detalles_nube = v.get("detalle_ventas") or []
                    for det in detalles_nube:
                        if not isinstance(det, dict):
                            continue
                        pid_d = int(det.get("producto_id") or 0)
                        if pid_d <= 0:
                            continue
                        cant_d = max(1, int(det.get("cantidad") or 1))
                        pu_d = round(float(det.get("precio_unitario") or 0.0), 2)
                        sub_d = round(float(det.get("subtotal") or (cant_d * pu_d)), 2)
                        p_obj = det.get("productos") if isinstance(det.get("productos"), dict) else {}
                        nom_d = str((p_obj or {}).get("nombre") or "").strip()

                        prod_ex = cursor.execute("SELECT id FROM productos WHERE id = ?;", (pid_d,)).fetchone()
                        if not prod_ex and nom_d:
                            prod_ex = cursor.execute(
                                "SELECT id FROM productos WHERE LOWER(TRIM(nombre)) = LOWER(TRIM(?)) LIMIT 1;",
                                (nom_d,),
                            ).fetchone()
                        if not prod_ex:
                            prod_ex = cursor.execute(
                                "SELECT id FROM productos WHERE codigo_barras = ? LIMIT 1;",
                                (f"PRD-{pid_d:03d}",),
                            ).fetchone()

                        if prod_ex:
                            pid_local = int(prod_ex["id"])
                        else:
                            nom_ins = nom_d or f"Producto #{pid_d}"
                            cod_ins = f"PRD-NUBE-{pid_d}-{vid_local}"
                            cursor.execute(
                                """
                                INSERT INTO productos
                                (codigo_barras, nombre, descripcion, precio_costo, precio_venta, stock_actual, stock_minimo)
                                VALUES (?, ?, '', 0.0, ?, 0, 5);
                                """,
                                (cod_ins, nom_ins, pu_d),
                            )
                            pid_local = int(cursor.lastrowid)

                        cursor.execute(
                            """
                            INSERT INTO detalle_ventas (venta_id, producto_id, cantidad, precio_unitario, subtotal)
                            VALUES (?, ?, ?, ?, ?);
                            """,
                            (vid_local, pid_local, cant_d, pu_d, sub_d),
                        )
                    cursor.execute(f"RELEASE SAVEPOINT {sp_name};")
                    insertadas += 1
                except Exception as ex_item:
                    try:
                        cursor.execute(f"ROLLBACK TO SAVEPOINT {sp_name};")
                        cursor.execute(f"RELEASE SAVEPOINT {sp_name};")
                    except Exception:
                        pass
                    logger.warning("Aviso omitiendo venta nube #%s: %s", v.get("id"), ex_item)
            conn.commit()
            return insertadas
        except Exception as e:
            if conn:
                conn.rollback()
            logger.warning("Aviso sincronizando ventas de nube a SQLite: %s", e)
            return insertadas
        finally:
            if conn:
                conn.close()

    # =========================================================================
    # OPERACIONES DE VENTAS Y CAJA (TRANSACCIONES ATÓMICAS)
    # =========================================================================

    def procesar_venta(
        self,
        items_carrito: List[Dict[str, Any]],
        metodo_pago: Optional[str] = None,
        pagos: Optional[List[Dict[str, Any]]] = None,
        costo_delivery_usd: float = 0.0,
        cliente_nombre: str = "",
        cliente_telefono: str = "",
    ) -> Dict[str, Any]:
        """
        Ejecuta una transacción SQL atómica para registrar una venta completa:
        1. Verifica en tiempo real el stock disponible de cada producto.
        2. Valida que ninguna referencia bancaria (Pago Móvil) se haya repetido hoy.
        3. Inserta la cabecera en `ventas` (incluyendo delivery y datos del cliente si aplica).
        4. Inserta cada renglón en `detalle_ventas` y descuenta el `stock_actual` en `productos`.
        5. Hace COMMIT y retorna los datos del ticket generado.
        """
        if not items_carrito:
            raise ValueError("El carrito de compras está vacío.")
        if not pagos and (not metodo_pago or not metodo_pago.strip()):
            raise ValueError("Debe seleccionar un método de pago válido.")

        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()

            # Iniciar transacción explícita inmediata para bloquear lecturas/escrituras concurrentes
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")

            subtotal_productos = 0.0
            detalles_validados: List[Dict[str, Any]] = []

            for item in items_carrito:
                prod_id = int(item["producto_id"])
                cantidad = int(item["cantidad"])
                if cantidad <= 0:
                    raise ValueError("La cantidad a vender de cada producto debe ser mayor a cero.")

                cursor.execute(
                    "SELECT id, codigo_barras, nombre, precio_venta, stock_actual FROM productos WHERE id = ?;",
                    (prod_id,),
                )
                producto_db = cursor.fetchone()
                if not producto_db:
                    raise ValueError(f"El producto con ID {prod_id} ya no existe en la base de datos.")

                stock_disponible = int(producto_db["stock_actual"])
                nombre_prod = producto_db["nombre"]

                if cantidad > stock_disponible:
                    raise ValueError(
                        f"Stock insuficiente para '{nombre_prod}'. "
                        f"Solicitado: {cantidad}, Disponible en inventario: {stock_disponible}."
                    )

                precio_unit = round(float(item.get("precio_unitario", producto_db["precio_venta"])), 2)
                subtotal = round(cantidad * precio_unit, 2)
                subtotal_productos = round(subtotal_productos + subtotal, 2)

                detalles_validados.append(
                    {
                        "producto_id": prod_id,
                        "codigo_barras": producto_db["codigo_barras"],
                        "nombre": nombre_prod,
                        "cantidad": cantidad,
                        "precio_unitario": precio_unit,
                        "subtotal": subtotal,
                    }
                )

            delivery_usd = round(max(0.0, float(costo_delivery_usd or 0.0)), 2)
            total_venta = round(subtotal_productos + delivery_usd, 2)
            fecha_hora_actual = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            # Tasa vigente en este instante: se congela en el ticket (histórica, inalterable)
            fila_tasa = cursor.execute(
                "SELECT valor FROM configuracion WHERE clave = 'tasa_cambio';"
            ).fetchone()
            try:
                tasa_venta = float(fila_tasa["valor"]) if fila_tasa else 0.0
            except (TypeError, ValueError):
                tasa_venta = 0.0

            # Pagos (uno o varios = pago mixto). Si no se indican, se paga todo con metodo_pago.
            pagos_norm = self._normalizar_pagos(
                pagos or [{"metodo": metodo_pago, "monto_usd": total_venta}], total_venta, tasa_venta
            )
            for p in pagos_norm:
                if p.get("referencia"):
                    self._validar_referencia_no_duplicada_hoy(cursor, p["referencia"])

            metodo_cabecera = pagos_norm[0]["metodo_pago"] if len(pagos_norm) == 1 else METODO_MIXTO
            cli_nom = (cliente_nombre or "").strip()
            cli_tel = (cliente_telefono or "").strip()
            if cli_nom and cli_tel:
                self._registrar_cliente(cursor, cli_nom, cli_tel)

            # Insertar cabecera de venta
            cursor.execute(
                """
                INSERT INTO ventas
                (fecha_hora, total_venta, metodo_pago, tasa_cambio, estado, costo_delivery_usd, cliente_nombre, cliente_telefono)
                VALUES (?, ?, ?, ?, 'ACTIVA', ?, ?, ?);
                """,
                (fecha_hora_actual, total_venta, metodo_cabecera, tasa_venta, delivery_usd, cli_nom, cli_tel),
            )
            venta_id = int(cursor.lastrowid)
            for p in pagos_norm:
                cursor.execute(
                    """
                    INSERT INTO pagos_venta
                    (venta_id, metodo_pago, moneda, monto_usd, monto_bs, monto_original, tasa_cambio, referencia)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (venta_id, p["metodo_pago"], p["moneda"], p["monto_usd"], p["monto_bs"],
                     p["monto_original"], tasa_venta, p.get("referencia", "")),
                )

            # Insertar detalles y descontar stock de forma segura
            for det in detalles_validados:
                cursor.execute(
                    """
                    INSERT INTO detalle_ventas
                    (venta_id, producto_id, cantidad, precio_unitario, subtotal)
                    VALUES (?, ?, ?, ?, ?);
                    """,
                    (
                        venta_id,
                        det["producto_id"],
                        det["cantidad"],
                        det["precio_unitario"],
                        det["subtotal"],
                    ),
                )

                cursor.execute(
                    """
                    UPDATE productos
                    SET stock_actual = stock_actual - ?
                    WHERE id = ? AND stock_actual >= ?;
                    """,
                    (det["cantidad"], det["producto_id"], det["cantidad"]),
                )
                if cursor.rowcount == 0:
                    raise ValueError(
                        f"No se pudo descontar el stock del producto '{det['nombre']}'. Operación cancelada."
                    )

            conn.commit()
            return {
                "venta_id": venta_id,
                "fecha_hora": fecha_hora_actual,
                "subtotal_productos": subtotal_productos,
                "costo_delivery_usd": delivery_usd,
                "total_venta": total_venta,
                "metodo_pago": metodo_cabecera,
                "tasa_cambio": tasa_venta,
                "cliente_nombre": cli_nom,
                "cliente_telefono": cli_tel,
                "pagos": pagos_norm,
                "items": detalles_validados,
            }

        except (ValueError, sqlite3.Error) as e:
            if conn:
                conn.rollback()
            if isinstance(e, ValueError):
                raise
            raise RuntimeError(f"Error de transacción al procesar la venta: {e}") from e
        finally:
            if conn:
                conn.close()

    # =========================================================================
    # REPORTES Y CORTE DE CAJA DIARIO
    # =========================================================================

    def obtener_corte_diario(self, fecha_yyyy_mm_dd: Optional[str] = None) -> Dict[str, Any]:
        """
        Corte del día indicado (por defecto hoy). Separa lo cobrado por VENTAS DIRECTAS
        (tabla pagos_venta, solo tickets ACTIVOS) de lo cobrado por ABONOS de apartados
        (tabla abonos_apartados), desglosado por método de pago.

        Los montos en Bs. usan la tasa histórica de cada pago (nunca la tasa actual).
        Cada fila de `desglose_metodos` incluye: metodo_pago, moneda, cantidad, cant_ventas,
        cant_abonos, ventas_usd, abonos_usd, subtotal_metodo ($ eq.), subtotal_local (Bs eq.)
        y recibido_original (dinero físico/digital recibido en la moneda propia del método).
        """
        if not fecha_yyyy_mm_dd:
            fecha_yyyy_mm_dd = datetime.now().strftime("%Y-%m-%d")

        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()

            filas: Dict[str, Dict[str, Any]] = {}

            def fila(metodo: str) -> Dict[str, Any]:
                return filas.setdefault(metodo, {
                    "metodo_pago": metodo, "moneda": moneda_de_metodo(metodo),
                    "cantidad": 0, "cant_ventas": 0, "cant_abonos": 0,
                    "ventas_usd": 0.0, "abonos_usd": 0.0,
                    "subtotal_metodo": 0.0, "subtotal_local": 0.0, "recibido_original": 0.0,
                })

            cursor.execute(
                """
                SELECT p.metodo_pago, COUNT(*) AS n, SUM(p.monto_usd) AS usd,
                       SUM(p.monto_bs) AS bs, SUM(p.monto_original) AS orig
                FROM pagos_venta p JOIN ventas v ON v.id = p.venta_id
                WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) = strftime('%Y-%m-%d', ?) AND v.estado = 'ACTIVA'
                GROUP BY p.metodo_pago;
                """,
                (fecha_yyyy_mm_dd,),
            )
            for r in cursor.fetchall():
                f = fila(r["metodo_pago"])
                f["cant_ventas"] += r["n"]
                f["ventas_usd"] += r["usd"] or 0.0
                f["subtotal_local"] += r["bs"] or 0.0
                f["recibido_original"] += r["orig"] or 0.0

            cursor.execute(
                """
                SELECT metodo_pago, COUNT(*) AS n, SUM(monto_usd) AS usd,
                       SUM(monto_bs) AS bs, SUM(monto_original) AS orig
                FROM abonos_apartados
                WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(fecha_hora, 'T', ' '), 1, 19)) = strftime('%Y-%m-%d', ?)
                GROUP BY metodo_pago;
                """,
                (fecha_yyyy_mm_dd,),
            )
            for r in cursor.fetchall():
                f = fila(r["metodo_pago"])
                f["cant_abonos"] += r["n"]
                f["abonos_usd"] += r["usd"] or 0.0
                f["subtotal_local"] += r["bs"] or 0.0
                f["recibido_original"] += r["orig"] or 0.0

            for m in METODOS_PAGO:  # siempre presentes los 5 métodos canónicos
                fila(m)
            desglose = [filas[m] for m in METODOS_PAGO] + [v for k, v in filas.items() if k not in METODOS_PAGO]
            for f in desglose:
                f["cantidad"] = f["cant_ventas"] + f["cant_abonos"]
                f["ventas_usd"] = round(f["ventas_usd"], 2)
                f["abonos_usd"] = round(f["abonos_usd"], 2)
                f["subtotal_metodo"] = round(f["ventas_usd"] + f["abonos_usd"], 2)
                f["subtotal_local"] = round(f["subtotal_local"], 2)
                f["recibido_original"] = round(f["recibido_original"], 2)

            cursor.execute(
                "SELECT COUNT(*) AS n FROM ventas WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(fecha_hora, 'T', ' '), 1, 19)) = strftime('%Y-%m-%d', ?) AND estado = 'ACTIVA';",
                (fecha_yyyy_mm_dd,),
            )
            n_ventas = int(cursor.fetchone()["n"])
            cursor.execute(
                "SELECT COUNT(*) AS n FROM ventas WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(fecha_hora, 'T', ' '), 1, 19)) = strftime('%Y-%m-%d', ?) AND estado = 'ANULADA';",
                (fecha_yyyy_mm_dd,),
            )
            total_anuladas = int(cursor.fetchone()["n"])

            cursor.execute(
                """
                SELECT v.id, v.fecha_hora, v.total_venta, v.metodo_pago, v.estado,
                       IFNULL(v.tasa_cambio, 0) AS tasa_cambio,
                       v.motivo_anulacion,
                       IFNULL(SUM(dv.cantidad), 0) AS total_unidades
                FROM ventas v
                LEFT JOIN detalle_ventas dv ON dv.venta_id = v.id
                WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) = strftime('%Y-%m-%d', ?)
                GROUP BY v.id
                ORDER BY v.id DESC;
                """,
                (fecha_yyyy_mm_dd,),
            )
            ventas_lista = [dict(row) for row in cursor.fetchall()]

            cursor.execute(
                """
                SELECT ab.id, ab.apartado_id, ab.fecha_hora, ab.metodo_pago, ab.monto_usd,
                       ab.monto_bs, ab.monto_original, ab.moneda, ab.tasa_cambio, a.cliente_nombre
                FROM abonos_apartados ab JOIN apartados a ON a.id = ab.apartado_id
                WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(ab.fecha_hora, 'T', ' '), 1, 19)) = strftime('%Y-%m-%d', ?)
                ORDER BY ab.id DESC;
                """,
                (fecha_yyyy_mm_dd,),
            )
            abonos_lista = [dict(row) for row in cursor.fetchall()]

            total_ventas = round(sum(f["ventas_usd"] for f in desglose), 2)
            total_abonos = round(sum(f["abonos_usd"] for f in desglose), 2)
            return {
                "fecha": fecha_yyyy_mm_dd,
                "total_ventas": total_ventas,
                "total_abonos": total_abonos,
                "total_recaudado": round(total_ventas + total_abonos, 2),
                "total_recaudado_local": round(sum(f["subtotal_local"] for f in desglose), 2),
                "total_transacciones": n_ventas,
                "total_num_abonos": len(abonos_lista),
                "total_anuladas": total_anuladas,
                "desglose_metodos": desglose,
                "ventas": ventas_lista,
                "abonos": abonos_lista,
            }
        except sqlite3.Error as e:
            raise RuntimeError(f"Error al generar el corte de caja diario: {e}") from e
        finally:
            if conn:
                conn.close()

    def obtener_venta(self, venta_id: int) -> Optional[Dict[str, Any]]:
        """Devuelve la cabecera de un ticket (incluye tasa histórica y estado) o None."""
        conn = None
        try:
            conn = self.obtener_conexion()
            fila = conn.execute("SELECT * FROM ventas WHERE id = ?;", (int(venta_id),)).fetchone()
            return dict(fila) if fila else None
        except sqlite3.Error as e:
            raise RuntimeError(f"Error al consultar la venta #{venta_id}: {e}") from e
        finally:
            if conn:
                conn.close()

    def anular_venta(self, venta_id: int, motivo: str) -> None:
        """
        Anula un ticket de forma atómica: marca la venta como ANULADA, guarda el motivo y
        reintegra al inventario las unidades vendidas. No borra registros (auditoría).
        Si algo falla se hace ROLLBACK y el inventario queda intacto.
        """
        motivo = (motivo or "").strip()
        if not motivo:
            raise ValueError("Debe indicar el motivo de la anulación.")
        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
            venta = cursor.execute("SELECT estado FROM ventas WHERE id = ?;", (int(venta_id),)).fetchone()
            if not venta:
                raise ValueError("La venta indicada no existe.")
            if venta["estado"] == "ANULADA":
                raise ValueError("Esta venta ya fue anulada anteriormente.")

            detalles = cursor.execute(
                "SELECT producto_id, cantidad FROM detalle_ventas WHERE venta_id = ?;", (int(venta_id),)
            ).fetchall()
            ahora_kardex = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            for d in detalles:
                prod_row = cursor.execute(
                    "SELECT nombre, stock_actual, precio_costo FROM productos WHERE id = ?;",
                    (d["producto_id"],),
                ).fetchone()
                stk_ant = int(prod_row["stock_actual"]) if prod_row else 0
                nom_p = str(prod_row["nombre"]) if prod_row else f"Producto #{d['producto_id']}"
                costo_p = float(prod_row["precio_costo"]) if prod_row else 0.0
                stk_nvo = stk_ant + int(d["cantidad"])
                cursor.execute(
                    "UPDATE productos SET stock_actual = stock_actual + ? WHERE id = ?;",
                    (d["cantidad"], d["producto_id"]),
                )
                cursor.execute(
                    """
                    INSERT INTO movimientos_inventario
                    (producto_id, producto_nombre, tipo_movimiento, cantidad, stock_anterior, stock_nuevo, costo_unitario, nota, fecha_hora)
                    VALUES (?, ?, 'ENTRADA', ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        int(d["producto_id"]),
                        nom_p,
                        int(d["cantidad"]),
                        stk_ant,
                        stk_nvo,
                        costo_p,
                        f"Devolución por anulación de Ticket #{int(venta_id):04d}: {motivo}",
                        ahora_kardex,
                    ),
                )
            cursor.execute(
                """
                UPDATE ventas
                SET estado = 'ANULADA', motivo_anulacion = ?, fecha_anulacion = ?
                WHERE id = ?;
                """,
                (motivo, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), int(venta_id)),
            )
            conn.commit()
        except (ValueError, sqlite3.Error) as e:
            if conn:
                conn.rollback()
            if isinstance(e, ValueError):
                raise
            raise RuntimeError(f"Error al anular la venta: {e}") from e
        finally:
            if conn:
                conn.close()

    # --- Arqueo de caja -----------------------------------------------------

    def guardar_arqueo(self, datos: Dict[str, Any]) -> int:
        """
        Persiste un arqueo (cierre de turno). Claves esperadas: fecha, esperado_usd,
        esperado_bs, contado_usd, contado_bs, notas. Las diferencias se calculan aquí.
        """
        conn = None
        try:
            dif_usd = round(float(datos["contado_usd"]) - float(datos["esperado_usd"]), 2)
            dif_bs = round(float(datos["contado_bs"]) - float(datos["esperado_bs"]), 2)
            conn = self.obtener_conexion()
            cur = conn.execute(
                """
                INSERT INTO arqueos (fecha, fecha_hora, esperado_usd, esperado_bs,
                                     contado_usd, contado_bs, diferencia_usd, diferencia_bs, notas)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    datos["fecha"], datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    float(datos["esperado_usd"]), float(datos["esperado_bs"]),
                    float(datos["contado_usd"]), float(datos["contado_bs"]),
                    dif_usd, dif_bs, str(datos.get("notas", "")).strip(),
                ),
            )
            conn.commit()
            return int(cur.lastrowid)
        except (sqlite3.Error, KeyError, ValueError) as e:
            if conn:
                conn.rollback()
            raise RuntimeError(f"Error al guardar el arqueo: {e}") from e
        finally:
            if conn:
                conn.close()

    def obtener_ultimo_arqueo(self, fecha: str) -> Optional[Dict[str, Any]]:
        """Último arqueo registrado para la fecha dada (o None)."""
        conn = None
        try:
            conn = self.obtener_conexion()
            fila = conn.execute(
                "SELECT * FROM arqueos WHERE fecha = ? ORDER BY id DESC LIMIT 1;", (fecha,)
            ).fetchone()
            return dict(fila) if fila else None
        except sqlite3.Error as e:
            raise RuntimeError(f"Error al consultar arqueos: {e}") from e
        finally:
            if conn:
                conn.close()

    def obtener_detalle_venta(self, venta_id: int) -> List[Dict[str, Any]]:
        """
        Obtiene los productos vendidos dentro de un ticket específico.
        """
        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT dv.id,
                       dv.producto_id,
                       p.codigo_barras,
                       p.nombre,
                       dv.cantidad,
                       dv.precio_unitario,
                       dv.subtotal
                FROM detalle_ventas dv
                JOIN productos p ON p.id = dv.producto_id
                WHERE dv.venta_id = ?
                ORDER BY dv.id ASC;
                """,
                (int(venta_id),),
            )
            return [dict(row) for row in cursor.fetchall()]
        except sqlite3.Error as e:
            raise RuntimeError(f"Error al consultar el detalle de la venta #{venta_id}: {e}") from e
        finally:
            if conn:
                conn.close()

    # =========================================================================
    # CONFIGURACIÓN Y AJUSTES DEL SISTEMA
    # =========================================================================

    def obtener_configuracion(self) -> Dict[str, str]:
        """
        Retorna todas las claves/valores de configuración del comercio como un diccionario.
        """
        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()
            cursor.execute("SELECT clave, valor FROM configuracion;")
            config = {row["clave"]: row["valor"] for row in cursor.fetchall()}
            return config
        except sqlite3.Error as e:
            raise RuntimeError(f"Error al leer la configuración: {e}") from e
        finally:
            if conn:
                conn.close()

    def guardar_configuracion(self, nuevos_ajustes: Dict[str, str]) -> None:
        """
        Guarda o actualiza múltiples parámetros en la tabla `configuracion` de forma transaccional.
        """
        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()
            for clave, valor in nuevos_ajustes.items():
                cursor.execute(
                    """
                    INSERT INTO configuracion (clave, valor)
                    VALUES (?, ?)
                    ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor;
                    """,
                    (clave, str(valor).strip()),
                )
            conn.commit()
        except sqlite3.Error as e:
            if conn:
                conn.rollback()
            raise RuntimeError(f"Error al guardar la configuración: {e}") from e
        finally:
            if conn:
                conn.close()

    # =========================================================================
    # PAGOS (VENTAS Y ABONOS): UNA SOLA REGLA DE MONEDAS
    # =========================================================================

    @staticmethod
    def _normalizar_pagos(
        pagos: List[Dict[str, Any]], total_usd: float, tasa: float
    ) -> List[Dict[str, Any]]:
        """
        Valida y completa una lista de pagos (permite pagos mixtos).
        Cada pago: {"metodo": str, "monto_usd": float, "monto_bs": float (opcional)}.
        - `monto_usd` es el equivalente en dólares que cubre ese pago.
        - Si se indica `monto_bs`, se respeta tal cual (lo realmente cobrado en bolívares);
          si no, se calcula como monto_usd * tasa.
        La suma de monto_usd debe igualar el total (tolerancia de 1 centavo).
        """
        resultado: List[Dict[str, Any]] = []
        suma = 0.0
        for p in pagos:
            metodo = normalizar_metodo_pago(p.get("metodo", ""))
            if metodo not in METODOS_PAGO:
                raise ValueError(f"Método de pago no válido: '{metodo}'.")
            monto_usd = round(float(p.get("monto_usd", 0)), 2)
            if monto_usd <= 0:
                raise ValueError("Cada pago debe tener un monto mayor a cero.")
            moneda = moneda_de_metodo(metodo)
            if moneda == "VES" and tasa <= 0:
                raise ValueError("No hay tasa de cambio válida para registrar pagos en bolívares.")
            monto_bs = round(float(p["monto_bs"]), 2) if p.get("monto_bs") else round(monto_usd * tasa, 2)
            referencia = (str(p.get("referencia") or "")).strip()
            resultado.append(
                {
                    "metodo_pago": metodo,
                    "moneda": moneda,
                    "monto_usd": monto_usd,
                    "monto_bs": monto_bs,
                    "monto_original": monto_usd if moneda == "USD" else monto_bs,
                    "referencia": referencia,
                }
            )
            suma = round(suma + monto_usd, 2)
        if not resultado:
            raise ValueError("Debe indicar al menos un pago.")
        if abs(suma - round(total_usd, 2)) > 0.011:
            raise ValueError(
                f"Los pagos ({suma:,.2f}) no cubren exactamente el total ({total_usd:,.2f})."
            )
        return resultado

    @staticmethod
    def _validar_referencia_no_duplicada_hoy(cursor: sqlite3.Cursor, referencia: str) -> None:
        """
        Verifica que una referencia bancaria (ej. últimos 4 dígitos de Pago Móvil)
        no se haya registrado ya el mismo día de hoy en ventas activas o abonos de apartados.
        """
        ref = (referencia or "").strip()
        if not ref or ref.lower() == "abono inicial":
            return
        hoy = datetime.now().strftime("%Y-%m-%d")
        en_venta = cursor.execute(
            """
            SELECT v.id FROM pagos_venta p
            JOIN ventas v ON v.id = p.venta_id
            WHERE v.estado = 'ACTIVA' AND DATE(v.fecha_hora) = ? AND LOWER(TRIM(IFNULL(p.referencia, ''))) = LOWER(?);
            """,
            (hoy, ref),
        ).fetchone()
        if en_venta:
            raise ValueError(
                f"⚠ La referencia bancaria '{ref}' ya fue registrada hoy en el Ticket #{en_venta['id']:05d}. "
                "Verifique el pago para evitar cobros duplicados."
            )
        en_abono = cursor.execute(
            """
            SELECT a.id FROM abonos_apartados ab
            JOIN apartados a ON a.id = ab.apartado_id
            WHERE a.estado != 'Cancelado' AND DATE(ab.fecha_hora) = ? AND LOWER(TRIM(IFNULL(ab.referencia, ''))) = LOWER(?);
            """,
            (hoy, ref),
        ).fetchone()
        if en_abono:
            raise ValueError(
                f"⚠ La referencia bancaria '{ref}' ya fue registrada hoy en un abono del Apartado #{en_abono['id']:04d}. "
                "Verifique el pago para evitar cobros duplicados."
            )

    def referencia_existe_hoy(self, referencia: str) -> Optional[str]:
        """
        Consulta rápida sin modificar la BD: devuelve un mensaje de advertencia si la referencia
        ya existe hoy, o None si está libre.
        """
        conn = None
        try:
            conn = self.obtener_conexion()
            self._validar_referencia_no_duplicada_hoy(conn.cursor(), referencia)
            return None
        except ValueError as ve:
            return str(ve)
        except Exception:
            return None
        finally:
            if conn:
                conn.close()

    @staticmethod
    def _registrar_cliente(cursor: sqlite3.Cursor, nombre: str, telefono: str) -> None:
        """Guarda o actualiza un cliente en el directorio para autocompletado rápido."""
        nom = (nombre or "").strip()
        tel = (telefono or "").strip()
        if not nom or not tel:
            return
        cursor.execute(
            """
            INSERT INTO clientes (nombre, telefono, ultima_actualizacion)
            VALUES (?, ?, ?)
            ON CONFLICT(nombre, telefono) DO UPDATE SET ultima_actualizacion = excluded.ultima_actualizacion;
            """,
            (nom, tel, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )

    def buscar_clientes(self, texto: str = "", limit: int = 8) -> List[Dict[str, str]]:
        """
        Busca clientes recurrentes por coincidencia parcial en nombre o teléfono.
        Ideal para autocompletar con 1 clic en Apartados y Ventas.
        """
        conn = None
        try:
            conn = self.obtener_conexion()
            q = f"%{(texto or '').strip()}%"
            filas = conn.execute(
                """
                SELECT nombre, telefono FROM (
                    SELECT TRIM(nombre) AS nombre, TRIM(telefono) AS telefono, ultima_actualizacion AS fecha
                    FROM clientes
                    UNION
                    SELECT TRIM(cliente_nombre) AS nombre, TRIM(cliente_telefono) AS telefono, MAX(fecha_creacion) AS fecha
                    FROM apartados
                    GROUP BY LOWER(TRIM(cliente_nombre)), TRIM(cliente_telefono)
                )
                WHERE nombre <> '' AND telefono <> ''
                  AND (LOWER(nombre) LIKE LOWER(?) OR telefono LIKE ?)
                GROUP BY LOWER(nombre), telefono
                ORDER BY MAX(fecha) DESC
                LIMIT ?;
                """,
                (q, q, int(limit)),
            ).fetchall()
            return [{"nombre": r["nombre"], "telefono": r["telefono"]} for r in filas]
        except Exception:
            return []
        finally:
            if conn:
                conn.close()

    @staticmethod
    def _tasa_actual(cursor: sqlite3.Cursor) -> float:
        """Tasa vigente guardada en configuración (0.0 si no es válida)."""
        fila = cursor.execute("SELECT valor FROM configuracion WHERE clave = 'tasa_cambio';").fetchone()
        try:
            return float(fila["valor"]) if fila else 0.0
        except (TypeError, ValueError):
            return 0.0

    # =========================================================================
    # APARTADOS / CRÉDITOS CON ENTREGAS PARCIALES
    # Modelo de inventario: al apartar, las unidades salen de `stock_actual` (disponible en
    # tienda) y pasan a `stock_reservado`. Al entregar, salen de `stock_reservado`. Al cancelar,
    # las unidades NO entregadas regresan a `stock_actual`. Existencia física = actual + reservado.
    # =========================================================================

    @staticmethod
    def _recalcular_estado_apartado(cursor: sqlite3.Cursor, apartado_id: int) -> str:
        """
        Pendiente: nada entregado · Entregado Parcial: algo entregado, o todo entregado con saldo
        pendiente · Completado: todo entregado y saldo en cero · Cancelado: no se recalcula.
        """
        ap = cursor.execute("SELECT estado, total_usd FROM apartados WHERE id = ?;", (apartado_id,)).fetchone()
        if not ap or ap["estado"] == APARTADO_CANCELADO:
            return APARTADO_CANCELADO
        r = cursor.execute(
            "SELECT IFNULL(SUM(cantidad),0) AS t, IFNULL(SUM(cantidad_entregada),0) AS e "
            "FROM detalle_apartados WHERE apartado_id = ?;", (apartado_id,),
        ).fetchone()
        pagado = cursor.execute(
            "SELECT IFNULL(SUM(monto_usd),0) AS p FROM abonos_apartados WHERE apartado_id = ?;", (apartado_id,)
        ).fetchone()["p"]
        saldo = round(ap["total_usd"] - pagado, 2)
        if r["e"] == 0:
            estado = APARTADO_PENDIENTE
        elif r["e"] >= r["t"] and saldo <= 0.005:
            estado = APARTADO_COMPLETADO
        else:
            estado = APARTADO_PARCIAL
        cursor.execute("UPDATE apartados SET estado = ? WHERE id = ?;", (estado, apartado_id))
        return estado

    def _insertar_abono(
        self, cursor: sqlite3.Cursor, apartado_id: int, metodo: str, monto: float, referencia: str = ""
    ) -> Dict[str, Any]:
        """
        Inserta un abono dentro de una transacción ya abierta. `monto` está en la moneda propia
        del método ($ para Efectivo ($); Bs. para el resto) y se convierte con la tasa DEL DÍA
        DEL PAGO, que queda guardada en el abono. Rechaza montos superiores al saldo.
        """
        metodo = normalizar_metodo_pago(metodo)
        if metodo not in METODOS_PAGO:
            raise ValueError(f"Método de pago no válido: '{metodo}'.")
        monto = round(float(monto), 2)
        if monto <= 0:
            raise ValueError("El monto del abono debe ser mayor a cero.")
        ap = cursor.execute("SELECT estado, total_usd FROM apartados WHERE id = ?;", (apartado_id,)).fetchone()
        if not ap:
            raise ValueError("El apartado no existe.")
        if ap["estado"] in (APARTADO_CANCELADO, APARTADO_COMPLETADO):
            raise ValueError(f"No se pueden registrar abonos en un apartado {ap['estado'].lower()}.")

        tasa = self._tasa_actual(cursor)
        moneda = moneda_de_metodo(metodo)
        if moneda == "VES" and tasa <= 0:
            raise ValueError("No hay tasa de cambio válida. Sincronice o configure la tasa BCV.")
        monto_usd = monto if moneda == "USD" else round(monto / tasa, 2)

        pagado = cursor.execute(
            "SELECT IFNULL(SUM(monto_usd),0) AS p FROM abonos_apartados WHERE apartado_id = ?;", (apartado_id,)
        ).fetchone()["p"]
        saldo = round(ap["total_usd"] - pagado, 2)
        if saldo <= 0.005:
            raise ValueError("Este apartado ya está totalmente pagado.")
        if monto_usd > saldo + 0.02:
            raise ValueError(f"El abono ({monto_usd:,.2f} $) excede el saldo pendiente ({saldo:,.2f} $).")
        if monto_usd > saldo:  # redondeo por conversión: se ajusta al saldo exacto
            monto_usd = saldo
        monto_bs = monto if moneda == "VES" else round(monto_usd * tasa, 2)

        ref_limpia = (referencia or "").strip()
        if ref_limpia:
            self._validar_referencia_no_duplicada_hoy(cursor, ref_limpia)

        cursor.execute(
            """
            INSERT INTO abonos_apartados
            (apartado_id, fecha_hora, metodo_pago, moneda, monto_usd, monto_bs, monto_original, tasa_cambio, referencia)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (apartado_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), metodo, moneda,
             monto_usd, monto_bs, monto, tasa, ref_limpia),
        )
        estado = self._recalcular_estado_apartado(cursor, apartado_id)
        return {"monto_usd": monto_usd, "monto_bs": monto_bs, "tasa_cambio": tasa,
                "saldo": round(saldo - monto_usd, 2), "estado": estado}

    def crear_apartado(
        self,
        cliente_nombre: str,
        cliente_telefono: str,
        fecha_limite: str,
        items: List[Dict[str, Any]],
        notas: str = "",
        abono_inicial: Optional[Dict[str, Any]] = None,
    ) -> int:
        """
        Crea un apartado de forma atómica y RESERVA el inventario.
        items: [{"producto_id", "cantidad", "precio_unitario"(opcional: si falta se fija el actual)}]
        abono_inicial (opcional): {"metodo": str, "monto": float en la moneda del método}.
        Si falta stock disponible en cualquier renglón se hace ROLLBACK de todo.
        """
        nombre = (cliente_nombre or "").strip()
        telefono = (cliente_telefono or "").strip()
        if not nombre or not telefono:
            raise ValueError("El nombre completo y el teléfono del cliente son obligatorios.")
        try:
            limite = datetime.strptime((fecha_limite or "").strip(), "%Y-%m-%d").date()
        except ValueError as e:
            raise ValueError("La fecha límite debe tener el formato AAAA-MM-DD.") from e
        if limite < datetime.now().date():
            raise ValueError("La fecha límite no puede estar en el pasado.")
        if not items:
            raise ValueError("Agregue al menos un producto al apartado.")

        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")

            lineas = []
            total = 0.0
            for it in items:
                cant = int(it["cantidad"])
                if cant <= 0:
                    raise ValueError("Las cantidades deben ser mayores a cero.")
                prod = cursor.execute(
                    "SELECT id, nombre, precio_venta, stock_actual FROM productos WHERE id = ?;",
                    (int(it["producto_id"]),),
                ).fetchone()
                if not prod:
                    raise ValueError("Uno de los productos ya no existe.")
                if cant > prod["stock_actual"]:
                    raise ValueError(
                        f"Stock disponible insuficiente para '{prod['nombre']}': "
                        f"solicitado {cant}, disponible {prod['stock_actual']}."
                    )
                precio = round(float(it.get("precio_unitario") or prod["precio_venta"]), 2)
                sub = round(cant * precio, 2)
                total = round(total + sub, 2)
                lineas.append((prod["id"], cant, precio, sub))

            cursor.execute(
                """
                INSERT INTO apartados (cliente_nombre, cliente_telefono, fecha_creacion, fecha_limite,
                                       estado, total_usd, notas)
                VALUES (?, ?, ?, ?, 'Pendiente', ?, ?);
                """,
                (nombre, telefono, datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                 limite.strftime("%Y-%m-%d"), total, (notas or "").strip()),
            )
            apartado_id = int(cursor.lastrowid)

            for prod_id, cant, precio, sub in lineas:
                cursor.execute(
                    """
                    INSERT INTO detalle_apartados (apartado_id, producto_id, cantidad, precio_unitario, subtotal)
                    VALUES (?, ?, ?, ?, ?);
                    """,
                    (apartado_id, prod_id, cant, precio, sub),
                )
                cursor.execute(
                    """
                    UPDATE productos
                    SET stock_actual = stock_actual - ?, stock_reservado = stock_reservado + ?
                    WHERE id = ? AND stock_actual >= ?;
                    """,
                    (cant, cant, prod_id, cant),
                )
                if cursor.rowcount == 0:
                    raise ValueError("No se pudo reservar el stock. Operación cancelada.")

            self._registrar_cliente(cursor, nombre, telefono)

            if abono_inicial and float(abono_inicial.get("monto") or 0) > 0:
                ref_ini = (abono_inicial.get("referencia") or "").strip() or "Abono inicial"
                self._insertar_abono(cursor, apartado_id, abono_inicial["metodo"], abono_inicial["monto"], ref_ini)
            conn.commit()
            return apartado_id
        except (ValueError, sqlite3.Error) as e:
            if conn:
                conn.rollback()
            if isinstance(e, ValueError):
                raise
            raise RuntimeError(f"Error al crear el apartado: {e}") from e
        finally:
            if conn:
                conn.close()

    def registrar_abono(self, apartado_id: int, metodo: str, monto: float, referencia: str = "") -> Dict[str, Any]:
        """
        Registra un abono (acción rápida) y devuelve el saldo actualizado.
        `monto` va en la moneda propia del método (Efectivo ($) en dólares; el resto en Bs.).
        """
        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
            resultado = self._insertar_abono(cursor, int(apartado_id), metodo, monto, referencia)
            conn.commit()
            return resultado
        except (ValueError, sqlite3.Error) as e:
            if conn:
                conn.rollback()
            if isinstance(e, ValueError):
                raise
            raise RuntimeError(f"Error al registrar el abono: {e}") from e
        finally:
            if conn:
                conn.close()

    def registrar_entrega(self, apartado_id: int, entregas: Dict[int, int]) -> str:
        """
        Registra la entrega física (total o parcial). `entregas` = {detalle_id: unidades_entregadas_ahora}.
        Las unidades salen de `stock_reservado`. Devuelve el nuevo estado del apartado.
        """
        entregas = {int(k): int(v) for k, v in entregas.items() if int(v) > 0}
        if not entregas:
            raise ValueError("Indique al menos una unidad a entregar.")
        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
            ap = cursor.execute("SELECT estado FROM apartados WHERE id = ?;", (int(apartado_id),)).fetchone()
            if not ap:
                raise ValueError("El apartado no existe.")
            if ap["estado"] in (APARTADO_CANCELADO, APARTADO_COMPLETADO):
                raise ValueError(f"El apartado está {ap['estado'].lower()}: no admite entregas.")
            ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            for detalle_id, cant in entregas.items():
                d = cursor.execute(
                    "SELECT producto_id, cantidad, cantidad_entregada FROM detalle_apartados "
                    "WHERE id = ? AND apartado_id = ?;", (detalle_id, int(apartado_id)),
                ).fetchone()
                if not d:
                    raise ValueError("Renglón de apartado no encontrado.")
                if cant > d["cantidad"] - d["cantidad_entregada"]:
                    raise ValueError("No puede entregar más unidades de las que quedan retenidas.")
                cursor.execute(
                    "UPDATE detalle_apartados SET cantidad_entregada = cantidad_entregada + ? WHERE id = ?;",
                    (cant, detalle_id),
                )
                cursor.execute(
                    "UPDATE productos SET stock_reservado = stock_reservado - ? "
                    "WHERE id = ? AND stock_reservado >= ?;", (cant, d["producto_id"], cant),
                )
                if cursor.rowcount == 0:
                    raise ValueError("Inconsistencia de reservas de inventario. Operación cancelada.")
                cursor.execute(
                    "INSERT INTO entregas_apartados (apartado_id, detalle_id, cantidad, fecha_hora) "
                    "VALUES (?, ?, ?, ?);", (int(apartado_id), detalle_id, cant, ahora),
                )
            estado = self._recalcular_estado_apartado(cursor, int(apartado_id))
            conn.commit()
            return estado
        except (ValueError, sqlite3.Error) as e:
            if conn:
                conn.rollback()
            if isinstance(e, ValueError):
                raise
            raise RuntimeError(f"Error al registrar la entrega: {e}") from e
        finally:
            if conn:
                conn.close()

    def cancelar_apartado(self, apartado_id: int, motivo: str) -> Dict[str, float]:
        """
        Cancela un apartado: las unidades NO entregadas vuelven automáticamente a `stock_actual`.
        Los abonos recibidos se conservan en el historial (el reembolso se gestiona aparte);
        se devuelve el total abonado para avisar al cajero.
        """
        motivo = (motivo or "").strip()
        if not motivo:
            raise ValueError("Indique el motivo de la cancelación.")
        conn = None
        try:
            conn = self.obtener_conexion()
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
            ap = cursor.execute("SELECT estado FROM apartados WHERE id = ?;", (int(apartado_id),)).fetchone()
            if not ap:
                raise ValueError("El apartado no existe.")
            if ap["estado"] in (APARTADO_CANCELADO, APARTADO_COMPLETADO):
                raise ValueError(f"No se puede cancelar un apartado {ap['estado'].lower()}.")
            for d in cursor.execute(
                "SELECT producto_id, cantidad - cantidad_entregada AS pendientes "
                "FROM detalle_apartados WHERE apartado_id = ?;", (int(apartado_id),),
            ).fetchall():
                if d["pendientes"] > 0:
                    cursor.execute(
                        "UPDATE productos SET stock_actual = stock_actual + ?, "
                        "stock_reservado = MAX(stock_reservado - ?, 0) WHERE id = ?;",
                        (d["pendientes"], d["pendientes"], d["producto_id"]),
                    )
            cursor.execute(
                "UPDATE apartados SET estado = 'Cancelado', motivo_cancelacion = ?, fecha_cancelacion = ? WHERE id = ?;",
                (motivo, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), int(apartado_id)),
            )
            abonado = cursor.execute(
                "SELECT IFNULL(SUM(monto_usd),0) AS p FROM abonos_apartados WHERE apartado_id = ?;",
                (int(apartado_id),),
            ).fetchone()["p"]
            conn.commit()
            return {"abonado_usd": round(abonado, 2)}
        except (ValueError, sqlite3.Error) as e:
            if conn:
                conn.rollback()
            if isinstance(e, ValueError):
                raise
            raise RuntimeError(f"Error al cancelar el apartado: {e}") from e
        finally:
            if conn:
                conn.close()

    @staticmethod
    def _enriquecer_apartado(fila: Dict[str, Any]) -> Dict[str, Any]:
        """Añade saldo, unidades retenidas y estado de vencimiento a un apartado."""
        fila["pagado_usd"] = round(float(fila.get("pagado_usd") or 0), 2)
        fila["saldo_usd"] = round(float(fila["total_usd"]) - fila["pagado_usd"], 2)
        total_u = int(fila.get("unidades_total") or 0)
        entregadas = int(fila.get("unidades_entregadas") or 0)
        fila["unidades_entregadas"] = entregadas
        fila["unidades_retenidas"] = 0 if fila["estado"] == APARTADO_CANCELADO else total_u - entregadas
        hoy = datetime.now().date()
        limite = datetime.strptime(fila["fecha_limite"], "%Y-%m-%d").date()
        abierto = fila["estado"] in (APARTADO_PENDIENTE, APARTADO_PARCIAL)
        pendiente = fila["saldo_usd"] > 0.005 or fila["unidades_retenidas"] > 0
        fila["vencido"] = bool(abierto and pendiente and limite < hoy)
        fila["dias_vencido"] = (hoy - limite).days if fila["vencido"] else 0
        return fila

    _SQL_APARTADO = """
        SELECT a.*,
               IFNULL((SELECT SUM(monto_usd) FROM abonos_apartados WHERE apartado_id = a.id), 0) AS pagado_usd,
               IFNULL((SELECT SUM(cantidad) FROM detalle_apartados WHERE apartado_id = a.id), 0) AS unidades_total,
               IFNULL((SELECT SUM(cantidad_entregada) FROM detalle_apartados WHERE apartado_id = a.id), 0)
                   AS unidades_entregadas
        FROM apartados a
    """

    def listar_apartados(
        self, estado: Optional[str] = None, texto: str = "", solo_vencidos: bool = False
    ) -> List[Dict[str, Any]]:
        """Lista apartados (filtrables por estado, texto de cliente/teléfono o solo vencidos)."""
        conn = None
        try:
            conn = self.obtener_conexion()
            cond, params = [], []
            if estado:
                cond.append("a.estado = ?")
                params.append(estado)
            if texto.strip():
                cond.append("(a.cliente_nombre LIKE ? OR a.cliente_telefono LIKE ?)")
                params += [f"%{texto.strip()}%"] * 2
            sql = self._SQL_APARTADO + (" WHERE " + " AND ".join(cond) if cond else "") + " ORDER BY a.id DESC;"
            filas = [self._enriquecer_apartado(dict(r)) for r in conn.execute(sql, params).fetchall()]
            return [f for f in filas if f["vencido"]] if solo_vencidos else filas
        except sqlite3.Error as e:
            raise RuntimeError(f"Error al listar apartados: {e}") from e
        finally:
            if conn:
                conn.close()

    def contar_apartados_vencidos(self) -> int:
        """Cantidad de apartados vencidos (para el indicador de la navegación)."""
        return len(self.listar_apartados(solo_vencidos=True))

    def obtener_apartado(self, apartado_id: int) -> Optional[Dict[str, Any]]:
        """Apartado completo: cabecera calculada + renglones + abonos + historial de entregas."""
        conn = None
        try:
            conn = self.obtener_conexion()
            fila = conn.execute(self._SQL_APARTADO + " WHERE a.id = ?;", (int(apartado_id),)).fetchone()
            if not fila:
                return None
            ap = self._enriquecer_apartado(dict(fila))
            ap["detalles"] = [dict(r) for r in conn.execute(
                """
                SELECT d.id, d.producto_id, p.nombre, p.codigo_barras, d.cantidad, d.cantidad_entregada,
                       d.cantidad - d.cantidad_entregada AS pendientes, d.precio_unitario, d.subtotal
                FROM detalle_apartados d JOIN productos p ON p.id = d.producto_id
                WHERE d.apartado_id = ? ORDER BY d.id;
                """, (int(apartado_id),)).fetchall()]
            ap["abonos"] = [dict(r) for r in conn.execute(
                "SELECT * FROM abonos_apartados WHERE apartado_id = ? ORDER BY id;", (int(apartado_id),)
            ).fetchall()]
            ap["entregas"] = [dict(r) for r in conn.execute(
                """
                SELECT e.fecha_hora, e.cantidad, p.nombre
                FROM entregas_apartados e
                JOIN detalle_apartados d ON d.id = e.detalle_id
                JOIN productos p ON p.id = d.producto_id
                WHERE e.apartado_id = ? ORDER BY e.id;
                """, (int(apartado_id),)).fetchall()]
            return ap
        except sqlite3.Error as e:
            raise RuntimeError(f"Error al consultar el apartado: {e}") from e
        finally:
            if conn:
                conn.close()

    # =========================================================================
    # META DE VENTAS (diaria / mensual)
    # =========================================================================

    def obtener_progreso_meta(
        self,
        fecha: Optional[str] = None,
        periodo_override: Optional[str] = None,
        meta_override: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Progreso del ciclo actual (día o mes según `meta_periodo`). Lo "alcanzado" es el dinero
        cobrado en el ciclo: pagos de ventas activas + abonos de apartados (equivalente en $).
        Control de la felicitación: `por_notificar` es True solo la primera vez que el ciclo
        alcanza la meta; `marcar_meta_notificada` evita repetirla. Si la meta se sube por encima
        de lo alcanzado, el ciclo se reabre y podrá celebrarse de nuevo.
        """
        conn = None
        try:
            conn = self.obtener_conexion()
            cfg = {r["clave"]: r["valor"] for r in conn.execute("SELECT clave, valor FROM configuracion;")}
            try:
                meta = float(meta_override) if meta_override is not None else float(cfg.get("meta_ventas_usd", "370"))
            except ValueError:
                meta = 370.0
            periodo = (periodo_override or cfg.get("meta_periodo", "diaria")).lower()
            periodo = periodo if periodo in ("diaria", "mensual") else "diaria"
            base = fecha or datetime.now().strftime("%Y-%m-%d")
            clave = base if periodo == "diaria" else base[:7]
            patron = clave if periodo == "diaria" else clave + "-%"

            ventas_pagos = conn.execute(
                """
                SELECT IFNULL(SUM(p.monto_usd), 0) AS t FROM pagos_venta p JOIN ventas v ON v.id = p.venta_id
                WHERE v.estado = 'ACTIVA' AND strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) LIKE ?;
                """, (patron,)).fetchone()["t"]
            ventas_directas = conn.execute(
                """
                SELECT IFNULL(SUM(v.total_venta), 0) AS t FROM ventas v
                WHERE v.estado = 'ACTIVA' AND strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) LIKE ?;
                """, (patron,)).fetchone()["t"]
            ventas = max(float(ventas_pagos or 0.0), float(ventas_directas or 0.0))
            abonos = conn.execute(
                "SELECT IFNULL(SUM(monto_usd), 0) AS t FROM abonos_apartados WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(fecha_hora, 'T', ' '), 1, 19)) LIKE ?;",
                (patron,)).fetchone()["t"]
            alcanzado = round(ventas + abonos, 2)
            cumplida = meta > 0 and alcanzado >= meta

            conn.execute(
                "INSERT OR IGNORE INTO metas_ventas (periodo, clave, meta_usd) VALUES (?, ?, ?);",
                (periodo, clave, meta),
            )
            fila = conn.execute(
                "SELECT alcanzada, notificada FROM metas_ventas WHERE periodo = ? AND clave = ?;",
                (periodo, clave)).fetchone()
            notificada = bool(fila["notificada"])
            if cumplida and not fila["alcanzada"]:
                conn.execute(
                    "UPDATE metas_ventas SET alcanzada = 1, fecha_alcanzada = ?, meta_usd = ? "
                    "WHERE periodo = ? AND clave = ?;",
                    (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), meta, periodo, clave))
            elif not cumplida:
                conn.execute(
                    "UPDATE metas_ventas SET alcanzada = 0, notificada = 0, meta_usd = ? "
                    "WHERE periodo = ? AND clave = ?;", (meta, periodo, clave))
                notificada = False
            conn.commit()
            return {
                "periodo": periodo, "clave": clave, "meta": meta, "alcanzado": alcanzado,
                "ventas_usd": round(ventas, 2), "abonos_usd": round(abonos, 2),
                "porcentaje": round(alcanzado / meta * 100, 1) if meta > 0 else 0.0,
                "cumplida": cumplida, "notificada": notificada,
                "por_notificar": cumplida and not notificada,
            }
        except sqlite3.Error as e:
            raise RuntimeError(f"Error al calcular la meta de ventas: {e}") from e
        finally:
            if conn:
                conn.close()

    def marcar_meta_notificada(self, periodo: str, clave: str) -> None:
        """Registra que la felicitación ya se mostró en este ciclo."""
        conn = None
        try:
            conn = self.obtener_conexion()
            conn.execute(
                "UPDATE metas_ventas SET notificada = 1 WHERE periodo = ? AND clave = ?;", (periodo, clave)
            )
            conn.commit()
        except sqlite3.Error as e:
            raise RuntimeError(f"Error al registrar la notificación de meta: {e}") from e
        finally:
            if conn:
                conn.close()

    # =========================================================================
    # KARDEX DE INVENTARIO, CRM CLIENTES VIP Y RESPALDO INTEGRAL
    # =========================================================================

    def registrar_movimiento_inventario(
        self,
        producto_id: int,
        producto_nombre: str,
        tipo_movimiento: str,
        cantidad: int,
        stock_anterior: int,
        stock_nuevo: int,
        costo_unitario: float = 0.0,
        nota: str = "",
    ) -> int:
        """Registra un movimiento auditable en el Kardex de inventario."""
        conn = None
        try:
            conn = self.obtener_conexion()
            cur = conn.cursor()
            fecha_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cur.execute(
                """
                INSERT INTO movimientos_inventario
                (producto_id, producto_nombre, tipo_movimiento, cantidad, stock_anterior, stock_nuevo, costo_unitario, nota, fecha_hora)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    int(producto_id),
                    str(producto_nombre or "Producto").strip(),
                    str(tipo_movimiento or "AJUSTE").upper().strip(),
                    int(cantidad),
                    int(stock_anterior),
                    int(stock_nuevo),
                    round(float(costo_unitario or 0.0), 2),
                    str(nota or "").strip(),
                    fecha_str,
                ),
            )
            mov_id = int(cur.lastrowid)
            conn.commit()
            return mov_id
        except sqlite3.Error as e:
            if conn:
                conn.rollback()
            raise RuntimeError(f"Error al registrar movimiento de inventario: {e}") from e
        finally:
            if conn:
                conn.close()

    def obtener_movimientos_inventario(
        self, limite: int = 50, producto_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """Consulta los movimientos recientes del Kardex de inventario."""
        conn = None
        try:
            conn = self.obtener_conexion()
            if producto_id is not None:
                filas = conn.execute(
                    """
                    SELECT id, producto_id, producto_nombre, tipo_movimiento, cantidad,
                           stock_anterior, stock_nuevo, costo_unitario, nota, fecha_hora
                    FROM movimientos_inventario
                    WHERE producto_id = ?
                    ORDER BY fecha_hora DESC, id DESC
                    LIMIT ?;
                    """,
                    (int(producto_id), int(limite)),
                ).fetchall()
            else:
                filas = conn.execute(
                    """
                    SELECT id, producto_id, producto_nombre, tipo_movimiento, cantidad,
                           stock_anterior, stock_nuevo, costo_unitario, nota, fecha_hora
                    FROM movimientos_inventario
                    ORDER BY fecha_hora DESC, id DESC
                    LIMIT ?;
                    """,
                    (int(limite),),
                ).fetchall()
            return [dict(r) for r in filas]
        except sqlite3.Error as e:
            raise RuntimeError(f"Error al consultar movimientos de inventario: {e}") from e
        finally:
            if conn:
                conn.close()

    def obtener_ranking_clientes_vip(
        self, ventas_externas: Optional[List[Dict[str, Any]]] = None, limite: int = 20
    ) -> List[Dict[str, Any]]:
        """
        Construye el Directorio CRM de Clientes VIP combinando el historial local SQLite
        y las ventas sincronizadas de Supabase.
        """
        clientes_map: Dict[str, Dict[str, Any]] = {}

        def _acumular(nombre: str, telefono: str, monto_usd: float, fecha: str):
            nom_l = (nombre or "").strip()
            tel_l = "".join(c for c in (telefono or "") if c.isdigit())
            if not nom_l and not tel_l:
                return
            if nom_l.lower() in ("cliente general", "venta directa", "consumidor final") and not tel_l:
                return
            clave = tel_l[-10:] if len(tel_l) >= 7 else nom_l.lower()
            entry = clientes_map.setdefault(
                clave,
                {
                    "nombre": nom_l or "Cliente Frecuente",
                    "telefono": (telefono or "").strip(),
                    "total_comprado_usd": 0.0,
                    "cantidad_pedidos": 0,
                    "ultima_compra": fecha or "",
                },
            )
            if nom_l and (entry["nombre"] == "Cliente Frecuente" or len(nom_l) > len(entry["nombre"])):
                entry["nombre"] = nom_l
            if telefono and not entry["telefono"]:
                entry["telefono"] = str(telefono).strip()
            entry["total_comprado_usd"] = round(entry["total_comprado_usd"] + max(0.0, float(monto_usd or 0.0)), 2)
            entry["cantidad_pedidos"] += 1
            if fecha and str(fecha) > str(entry["ultima_compra"]):
                entry["ultima_compra"] = str(fecha)

        if ventas_externas is not None:
            for v in ventas_externas:
                if str(v.get("estado", "ACTIVA")).upper() == "ANULADA":
                    continue
                cli_obj = v.get("clientes") if isinstance(v.get("clientes"), dict) else {}
                nom = v.get("cliente_nombre") or (cli_obj or {}).get("nombre") or ""
                tel = v.get("cliente_telefono") or v.get("cliente_telf") or (cli_obj or {}).get("telefono") or ""
                tot = float(v.get("total_venta") or v.get("total_usd") or 0.0)
                fh = str(v.get("fecha_hora") or v.get("created_at") or "")[:16].replace("T", " ")
                _acumular(nom, tel, tot, fh)
        else:
            conn = None
            try:
                conn = self.obtener_conexion()
                for r in conn.execute(
                    """
                    SELECT cliente_nombre, cliente_telefono, total_venta, fecha_hora
                    FROM ventas
                    WHERE estado = 'ACTIVA'
                      AND (TRIM(IFNULL(cliente_nombre, '')) <> '' OR TRIM(IFNULL(cliente_telefono, '')) <> '');
                    """
                ).fetchall():
                    _acumular(r["cliente_nombre"], r["cliente_telefono"], r["total_venta"], r["fecha_hora"])
            except Exception:
                pass
            finally:
                if conn:
                    conn.close()

        ranking = list(clientes_map.values())
        for item in ranking:
            pedidos = max(1, item["cantidad_pedidos"])
            item["ticket_promedio_usd"] = round(item["total_comprado_usd"] / pedidos, 2)
            item["total_usd"] = item["total_comprado_usd"]
            item["total_pedidos"] = item["cantidad_pedidos"]
        ranking.sort(key=lambda x: (x["total_comprado_usd"], x["cantidad_pedidos"]), reverse=True)
        return ranking[:limite]

    def exportar_respaldo_json(self, ruta_destino: Optional[str] = None) -> Dict[str, Any]:
        """Exporta un respaldo integral en JSON de productos, clientes, ventas y Kardex."""
        import json

        conn = None
        try:
            conn = self.obtener_conexion()
            productos = [dict(r) for r in conn.execute("SELECT * FROM productos ORDER BY id;").fetchall()]
            clientes = [dict(r) for r in conn.execute("SELECT * FROM clientes ORDER BY id;").fetchall()]
            ventas = [dict(r) for r in conn.execute("SELECT * FROM ventas ORDER BY id DESC LIMIT 500;").fetchall()]
            apartados = [dict(r) for r in conn.execute("SELECT * FROM apartados ORDER BY id DESC LIMIT 200;").fetchall()]
            movimientos = [
                dict(r) for r in conn.execute("SELECT * FROM movimientos_inventario ORDER BY id DESC LIMIT 300;").fetchall()
            ]

            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            if not ruta_destino:
                carpeta = os.path.join(obtener_ruta_base(), "backups")
                os.makedirs(carpeta, exist_ok=True)
                ruta_destino = os.path.join(carpeta, f"respaldo_pos_{ts}.json")

            payload = {
                "fecha_respaldo": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "resumen": {
                    "productos": len(productos),
                    "clientes": len(clientes),
                    "ventas": len(ventas),
                    "apartados": len(apartados),
                    "movimientos_kardex": len(movimientos),
                },
                "productos": productos,
                "clientes": clientes,
                "ventas": ventas,
                "apartados": apartados,
                "movimientos_inventario": movimientos,
            }
            with open(ruta_destino, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)

            return {
                "exito": True,
                "ok": True,
                "ruta": ruta_destino,
                "resumen": payload["resumen"],
                "total_registros": sum(payload["resumen"].values()),
            }
        except Exception as e:
            return {"exito": False, "error": str(e), "ruta": ""}
        finally:
            if conn:
                conn.close()



    def obtener_pagos_conciliacion_bancaria(
        self, fecha_inicio: str, fecha_fin: str
    ) -> List[Dict[str, Any]]:
        """
        Lista todos los cobros digitales (Pago Móvil / Transferencia / Punto / Abonos con referencia)
        recibidos en el período para conciliar contra el estado de cuenta del banco (sin caja física).
        """
        conn = None
        try:
            conn = self.obtener_conexion()
            cur = conn.cursor()
            filas_ventas = cur.execute(
                """
                SELECT p.id AS pago_id,
                       p.venta_id AS origen_id,
                       'VENTA' AS tipo_origen,
                       v.fecha_hora,
                       IFNULL(v.cliente_nombre, 'Cliente Online') AS cliente_nombre,
                       IFNULL(v.cliente_telefono, '') AS cliente_telefono,
                       p.metodo_pago,
                       p.monto_usd,
                       p.monto_bs,
                       IFNULL(p.referencia, '') AS referencia,
                       IFNULL(p.conciliado, 0) AS conciliado
                FROM pagos_venta p
                JOIN ventas v ON v.id = p.venta_id
                WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) >= strftime('%Y-%m-%d', ?)
                  AND strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) <= strftime('%Y-%m-%d', ?)
                  AND v.estado = 'ACTIVA'
                  AND (p.moneda = 'VES' OR TRIM(IFNULL(p.referencia, '')) <> '')
                ORDER BY v.fecha_hora DESC, p.id DESC;
                """,
                (fecha_inicio, fecha_fin),
            ).fetchall()
            return [dict(r) for r in filas_ventas]
        except Exception:
            return []
        finally:
            if conn:
                conn.close()

    def marcar_pago_conciliado(self, pago_id: int, conciliado: bool) -> bool:
        """Marca o desmarca un Pago Móvil como verificado en la cuenta bancaria."""
        conn = None
        try:
            conn = self.obtener_conexion()
            conn.execute(
                "UPDATE pagos_venta SET conciliado = ? WHERE id = ?;",
                (1 if conciliado else 0, int(pago_id)),
            )
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            if conn:
                conn.close()

    def actualizar_estado_despacho_venta(self, venta_id: int, nuevo_estado: str) -> bool:
        """Actualiza el estado de despacho de una orden online ('POR_DESPACHAR' | 'EN_CAMINO' | 'ENTREGADO')."""
        conn = None
        try:
            conn = self.obtener_conexion()
            conn.execute(
                "UPDATE ventas SET estado_despacho = ? WHERE id = ?;",
                (str(nuevo_estado or "POR_DESPACHAR").upper().strip(), int(venta_id)),
            )
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            if conn:
                conn.close()

    def obtener_ultima_compra_cliente(self, criterio: str) -> List[Dict[str, Any]]:
        """Devuelve los ítems de la última compra activa de un cliente (por teléfono o nombre)."""
        crit = (criterio or "").strip()
        if not crit:
            return []
        conn = None
        try:
            conn = self.obtener_conexion()
            cur = conn.cursor()
            patron = f"%{crit}%"
            v_row = cur.execute(
                """
                SELECT id FROM ventas
                WHERE estado = 'ACTIVA'
                  AND (cliente_telefono LIKE ? OR cliente_nombre LIKE ?)
                ORDER BY id DESC LIMIT 1;
                """,
                (patron, patron),
            ).fetchone()
            if not v_row:
                return []
            detalles = cur.execute(
                """
                SELECT dv.producto_id, p.nombre, p.precio_venta, p.stock_actual, dv.cantidad
                FROM detalle_ventas dv
                JOIN productos p ON p.id = dv.producto_id
                WHERE dv.venta_id = ?;
                """,
                (int(v_row["id"]),),
            ).fetchall()
            return [dict(r) for r in detalles]
        except Exception:
            return []
        finally:
            if conn:
                conn.close()

    # =========================================================================
    # COLA TRANSACCIONAL OFFLINE-FIRST (SYNC_OUTBOX IDEMPOTENTE)
    # =========================================================================

    def encolar_sync_outbox(
        self,
        entity_type: str,
        payload: Dict[str, Any],
        idempotency_key: Optional[str] = None,
    ) -> str:
        """Inserta un evento pendiente en `sync_outbox` con clave de idempotencia UUIDv4.

        Args:
            entity_type: Tipo de entidad (ej. ``"venta"``, ``"producto"``).
            payload: Diccionario serializable a JSON con los datos a sincronizar.
            idempotency_key: UUID opcional; si es ``None`` se genera un UUIDv4 nuevo.

        Returns:
            La `idempotency_key` asociada al registro en la cola.
        """
        key = (idempotency_key or "").strip() or str(uuid.uuid4())
        payload_str = json.dumps(payload, ensure_ascii=False)
        conn = None
        try:
            conn = self.obtener_conexion()
            conn.execute(
                """
                INSERT OR IGNORE INTO sync_outbox
                (idempotency_key, entity_type, payload_json, status, retry_count)
                VALUES (?, ?, ?, 'pending', 0);
                """,
                (key, str(entity_type).strip() or "venta", payload_str),
            )
            conn.commit()
            return key
        except Exception as exc:
            if conn:
                conn.rollback()
            logger.error("Error encolando evento en sync_outbox (%s): %s", key, exc)
            raise
        finally:
            if conn:
                conn.close()

    def listar_outbox_pendiente(
        self,
        entity_type: Optional[str] = None,
        limite: int = 100,
    ) -> List[Dict[str, Any]]:
        """Lista los registros pendientes o fallidos (reintentables) de `sync_outbox`."""
        conn = None
        try:
            conn = self.obtener_conexion()
            cur = conn.cursor()
            if entity_type:
                filas = cur.execute(
                    """
                    SELECT id, idempotency_key, entity_type, payload_json, status,
                           retry_count, last_error, created_at
                    FROM sync_outbox
                    WHERE status IN ('pending', 'failed') AND entity_type = ?
                    ORDER BY id ASC
                    LIMIT ?;
                    """,
                    (entity_type, int(limite)),
                ).fetchall()
            else:
                filas = cur.execute(
                    """
                    SELECT id, idempotency_key, entity_type, payload_json, status,
                           retry_count, last_error, created_at
                    FROM sync_outbox
                    WHERE status IN ('pending', 'failed')
                    ORDER BY id ASC
                    LIMIT ?;
                    """,
                    (int(limite),),
                ).fetchall()

            resultado: List[Dict[str, Any]] = []
            for f in filas:
                item = dict(f)
                try:
                    item["payload"] = json.loads(item["payload_json"])
                except Exception:
                    item["payload"] = {}
                resultado.append(item)
            return resultado
        except Exception as exc:
            logger.warning("Error consultando sync_outbox pendiente: %s", exc)
            return []
        finally:
            if conn:
                conn.close()

    def contar_outbox_pendiente(self, entity_type: Optional[str] = None) -> int:
        """Retorna el total de operaciones aún no sincronizadas en `sync_outbox`."""
        conn = None
        try:
            conn = self.obtener_conexion()
            if entity_type:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM sync_outbox WHERE status IN ('pending', 'failed') AND entity_type = ?;",
                    (entity_type,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM sync_outbox WHERE status IN ('pending', 'failed');"
                ).fetchone()
            return int(row["n"]) if row else 0
        except Exception:
            return 0
        finally:
            if conn:
                conn.close()

    def marcar_outbox_sincronizado(self, idempotency_key: str) -> None:
        """Marca un registro de `sync_outbox` como `synced` tras confirmar persistencia remota."""
        conn = None
        try:
            conn = self.obtener_conexion()
            conn.execute(
                """
                UPDATE sync_outbox
                SET status = 'synced',
                    last_error = '',
                    synced_at = CURRENT_TIMESTAMP
                WHERE idempotency_key = ?;
                """,
                (str(idempotency_key).strip(),),
            )
            conn.commit()
        except Exception as exc:
            if conn:
                conn.rollback()
            logger.warning("Error marcando outbox %s como synced: %s", idempotency_key, exc)
        finally:
            if conn:
                conn.close()

    def registrar_fallo_outbox(
        self,
        idempotency_key: str,
        error_msg: str,
        max_reintentos: int = 10,
    ) -> None:
        """Incrementa `retry_count` y conserva el evento para reintento idempotente posterior."""
        conn = None
        try:
            conn = self.obtener_conexion()
            row = conn.execute(
                "SELECT retry_count FROM sync_outbox WHERE idempotency_key = ?;",
                (str(idempotency_key).strip(),),
            ).fetchone()
            reintentos = (int(row["retry_count"]) if row else 0) + 1
            nuevo_estado = "failed" if reintentos >= max_reintentos else "pending"
            conn.execute(
                """
                UPDATE sync_outbox
                SET retry_count = ?,
                    status = ?,
                    last_error = ?
                WHERE idempotency_key = ?;
                """,
                (reintentos, nuevo_estado, str(error_msg)[:300], str(idempotency_key).strip()),
            )
            conn.commit()
        except Exception as exc:
            if conn:
                conn.rollback()
            logger.warning("Error registrando fallo de outbox %s: %s", idempotency_key, exc)
        finally:
            if conn:
                conn.close()