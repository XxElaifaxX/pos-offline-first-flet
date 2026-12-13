"""
Script Opcional de Datos de Demostración (seed_demo.py)
-------------------------------------------------------
Puebla la base de datos SQLite local (`db_pos.db` o una ruta personalizada) con
un catálogo genérico de 12 artículos de oficina y electrónica ficticios, junto
con clientes genéricos de prueba ("Cliente General", etc.).

Uso:
    python seed_demo.py
    python seed_demo.py --db-path ./mi_prueba.db
    python seed_demo.py --reset
"""

from __future__ import annotations

import argparse
from typing import Any, Dict, List, Tuple

from database import DB_PATH, DatabaseManager
from utils.logger import get_logger

logger = get_logger("seed_demo")

# 12 productos genéricos de oficina y electrónica (sin datos reales)
DEMO_PRODUCTS: List[Tuple[str, str, str, float, float, int, int]] = [
    ("DEMO-001", "Mouse Inalámbrico Ergonómico", "Mouse óptico 2.4GHz recargable USB-C", 8.50, 15.00, 25, 5),
    ("DEMO-002", "Teclado Mecánico Compacto 65%", "Teclado mecánico switches táctiles retroiluminado", 28.00, 48.00, 14, 3),
    ("DEMO-003", "Cable USB-C a USB-C 2m (60W)", "Cable trenzado de carga rápida y datos", 3.00, 6.50, 40, 10),
    ("DEMO-004", "Hub USB-C Multipuerto 7-en-1", "Adaptador HDMI 4K, USB 3.0, SD y carga PD", 16.00, 29.00, 12, 3),
    ("DEMO-005", "Cuaderno Ejecutivo Pasta Dura A5", "Libreta de 120 hojas rayadas papel 100g", 4.00, 8.50, 35, 8),
    ("DEMO-006", "Lámpara LED de Escritorio Regulable", "Lámpara táctil con 3 temperaturas de color", 11.00, 22.00, 18, 4),
    ("DEMO-007", "Soporte Plegable de Aluminio para Laptop", "Base ergonómica ajustable hasta 17 pulgadas", 10.00, 19.50, 20, 4),
    ("DEMO-008", "Audífonos Bluetooth Over-Ear", "Cancelación pasiva de ruido y batería de 30h", 19.00, 35.00, 15, 3),
    ("DEMO-009", "Batería Externa Power Bank 10000mAh", "Carga rápida 20W con doble salida USB", 12.50, 24.00, 22, 5),
    ("DEMO-010", "Memoria USB 3.2 64GB Metálica", "Almacenamiento portátil de alta velocidad", 5.00, 10.00, 30, 6),
    ("DEMO-011", "Webcam Full HD 1080p con Micrófono", "Cámara USB plug-and-play para videollamadas", 15.00, 28.00, 10, 3),
    ("DEMO-012", "Mousepad XL Antideslizante (80x30cm)", "Superficie textil lavable con bordes cosidos", 5.50, 12.00, 28, 5),
]

# Clientes ficticios genéricos
DEMO_CLIENTS: List[Tuple[str, str]] = [
    ("Cliente General", "0000-0000000"),
    ("Oficina Central Demo", "0412-0000001"),
    ("Distribuidora Ejemplo S.A.", "0414-0000002"),
]


def seed_demo_data(db_path: str = DB_PATH, reset: bool = False) -> Dict[str, Any]:
    """Inicializa el esquema SQLite y carga productos y clientes genéricos de demostración.

    La operación es idempotente: si un producto o cliente de demostración ya existe,
    se omite sin duplicarlo ni sobrescribir ajustes manuales (salvo con ``reset=True``).

    Args:
        db_path: Ruta al archivo SQLite destino (o ``":memory:"`` para pruebas).
        reset: Si es ``True``, elimina previamente los registros con prefijo ``DEMO-``.

    Returns:
        Diccionario resumen con ``productos_insertados``, ``clientes_insertados`` y ``db_path``.
    """
    db = DatabaseManager(db_path=db_path, auto_seed=False)
    conn = None
    productos_insertados = 0
    clientes_insertados = 0

    try:
        conn = db.obtener_conexion()
        cursor = conn.cursor()

        if reset:
            cursor.execute("DELETE FROM productos WHERE codigo_barras LIKE 'DEMO-%';")
            cursor.execute(
                "DELETE FROM clientes WHERE nombre IN (?, ?, ?);",
                tuple(c[0] for c in DEMO_CLIENTS),
            )

        for codigo, nombre, desc, costo, venta, stock, stock_min in DEMO_PRODUCTS:
            cursor.execute(
                """
                INSERT OR IGNORE INTO productos
                (codigo_barras, nombre, descripcion, precio_costo, precio_venta,
                 stock_actual, stock_minimo, stock_reservado, imagen_url)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, '');
                """,
                (codigo, nombre, desc, costo, venta, stock, stock_min),
            )
            if cursor.rowcount > 0:
                productos_insertados += 1

        for nombre_cli, tel_cli in DEMO_CLIENTS:
            cursor.execute(
                "INSERT OR IGNORE INTO clientes (nombre, telefono) VALUES (?, ?);",
                (nombre_cli, tel_cli),
            )
            if cursor.rowcount > 0:
                clientes_insertados += 1

        conn.commit()
        logger.info(
            "Seed de demostración completado en %s: %d productos nuevos, %d clientes nuevos.",
            db_path,
            productos_insertados,
            clientes_insertados,
        )
        return {
            "db_path": db_path,
            "productos_insertados": productos_insertados,
            "clientes_insertados": clientes_insertados,
            "total_catalogo_demo": len(DEMO_PRODUCTS),
        }
    except Exception as exc:
        if conn:
            conn.rollback()
        logger.error("Error ejecutando seed_demo_data: %s", exc)
        raise
    finally:
        if conn:
            conn.close()


def main() -> None:
    """Punto de entrada CLI para poblar la base de datos local con datos demo."""
    parser = argparse.ArgumentParser(
        description="Poblar la base de datos local del POS con datos genéricos de demostración."
    )
    parser.add_argument(
        "--db-path",
        default=DB_PATH,
        help=f"Ruta de la base de datos SQLite destino (por defecto: {DB_PATH})",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Reemplaza los registros DEMO-* existentes antes de volver a sembrarlos.",
    )
    args = parser.parse_args()
    resumen = seed_demo_data(db_path=args.db_path, reset=args.reset)
    logger.info("Resumen final: %s", resumen)


if __name__ == "__main__":
    main()
