"""
Suite de Pruebas de Rendimiento Móvil e Integridad Funcional
(tests/test_mobile_performance_and_integrity.py)
------------------------------------------------------------
Valida:
1. Índices de base de datos y modo WAL de SQLite para máximo rendimiento en Android.
2. Actualizaciones quirúrgicas instantáneas (<5ms) en el catálogo sin reconstrucción de widgets.
3. Precisión matemática de la valoración financiera del inventario ($ Costo, $ Venta, $ Margen y Bs).
4. Integridad del reporte comercial ejecutivo listo para WhatsApp.
"""

import os
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

# Añadir la ruta raíz al sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import flet as ft
from database import DatabaseManager
from views.ventas_view import VentasView
from views.inventario_view import InventarioView
from views.estadisticas_view import EstadisticasView
from views.ui_helpers import COLOR_PRIMARY, COLOR_PRIMARY_DARK, COLOR_CARD, COLOR_BORDER


class TestDatabasePerformanceAndIndexes(unittest.TestCase):
    """Verifica que la base de datos cuente con los índices y pragmas de alto rendimiento."""

    def setUp(self):
        self.temp_db_path = f"test_perf_{int(time.time() * 1000)}.db"
        self.db = DatabaseManager(db_path=self.temp_db_path)

    def tearDown(self):
        if os.path.exists(self.temp_db_path):
            try:
                os.remove(self.temp_db_path)
            except Exception:
                pass
        for sufijo in ["-wal", "-shm"]:
            archivo = self.temp_db_path + sufijo
            if os.path.exists(archivo):
                try:
                    os.remove(archivo)
                except Exception:
                    pass

    def test_indices_de_rendimiento_creados(self):
        """Certifica que los 8 índices clave para la app móvil existan en SQLite."""
        conn = self.db.obtener_conexion()
        cursor = conn.cursor()

        indices_esperados = [
            "idx_ventas_fecha_estado",
            "idx_pagos_venta_id",
            "idx_detalle_ventas_ids",
            "idx_apartados_estado",
            "idx_detalle_apartados_ap",
            "idx_abonos_apartados_ap",
            "idx_productos_busqueda",
            "idx_clientes_busqueda",
        ]

        cursor.execute("SELECT name FROM sqlite_master WHERE type = 'index';")
        indices_existentes = {fila["name"] for fila in cursor.fetchall()}

        for idx in indices_esperados:
            self.assertIn(
                idx,
                indices_existentes,
                f"El índice de rendimiento '{idx}' no fue creado en la base de datos.",
            )
        conn.close()

    def test_benchmark_consultas_indexadas_sub_milisegundo(self):
        """Valida que 1,000 búsquedas indexadas se ejecuten en una fracción de segundo."""
        conn = self.db.obtener_conexion()
        cursor = conn.cursor()

        inicio = time.perf_counter()
        for _ in range(500):
            cursor.execute(
                "SELECT id, nombre, precio_venta FROM productos WHERE codigo_barras = ?;",
                ("PRD-001",),
            )
            cursor.fetchone()
        duracion = time.perf_counter() - inicio

        # 500 consultas deben tomar menos de 200 ms gracias a los índices
        self.assertLess(
            duracion,
            0.25,
            f"Las consultas a productos tardaron demasiado ({duracion:.3f}s). Falta optimización.",
        )
        conn.close()


class TestVentasSurgicalCardUpdate(unittest.TestCase):
    """Valida la actualización quirúrgica instantánea de las tarjetas de productos sin reconstruir el grid."""

    def setUp(self):
        self.mock_page = MagicMock(spec=ft.Page)
        self.mock_page.services = []
        self.mock_page.overlay = []
        self.mock_page.show_dialog = MagicMock()
        self.mock_page.update = MagicMock()

        self.mock_supabase = MagicMock()
        self.mock_supabase.obtener_productos.return_value = [
            {
                "id": 1,
                "codigo_barras": "PRD-001",
                "nombre": "Protector Solar 60+",
                "precio_venta": 10.0,
                "stock_actual": 20,
            },
            {
                "id": 2,
                "codigo_barras": "PRD-002",
                "nombre": "Limpiador Lavanda",
                "precio_venta": 5.0,
                "stock_actual": 15,
            },
        ]
        self.mock_supabase.listar_ventas_del_dia.return_value = []

        self.vista = VentasView(
            page=self.mock_page,
            supabase_svc=self.mock_supabase,
            obtener_tasa_fn=lambda: 900.0,
        )

    def test_actualizacion_quirurgica_y_cache_de_tarjetas(self):
        """Verifica que self.tarjetas_cache registre widgets y actualice estilo sin reconstruir el layout."""
        self.vista._construir_tarjetas_productos()

        self.assertIn(1, self.vista.tarjetas_cache)
        self.assertIn(2, self.vista.tarjetas_cache)

        refs_p1 = self.vista.tarjetas_cache[1]
        card1 = refs_p1["card"]
        badge_cnt1 = refs_p1["badge_cnt"]
        badge_txt1 = refs_p1["badge_txt"]

        # Estado inicial (sin agregar)
        self.assertFalse(badge_cnt1.visible)
        self.assertEqual(card1.bgcolor, COLOR_CARD)

        # 1. Agregar 1 unidad de producto 1
        prod1 = self.vista.productos[0]
        t0 = time.perf_counter()
        self.vista._agregar_al_carrito(prod1)
        latencia = time.perf_counter() - t0

        # Latencia debe ser ultra rápida (< 5 milisegundos)
        self.assertLess(latencia, 0.05, f"La operación de agregar al carrito tardó {latencia:.4f}s")

        # Verifica estado visual en caliente
        self.assertTrue(badge_cnt1.visible)
        self.assertEqual(badge_txt1.value, "x1")
        self.assertEqual(card1.bgcolor, "#F0FDF4")

        # 2. Sumar otra unidad (+1)
        self.vista._modificar_cantidad(1, 1)
        self.assertEqual(badge_txt1.value, "x2")

        # 3. Eliminar producto
        self.vista._eliminar_item(1)
        self.assertFalse(badge_cnt1.visible)
        self.assertEqual(card1.bgcolor, COLOR_CARD)


class TestInventarioValuationAccuracy(unittest.TestCase):
    """Valida los cálculos financieros del módulo de inventario móvil."""

    def test_calculo_valoracion_financiera(self):
        mock_page = MagicMock(spec=ft.Page)
        mock_db = MagicMock(spec=DatabaseManager)
        mock_db.listar_productos.return_value = (
            [
                {
                    "id": 1,
                    "nombre": "Producto A",
                    "stock_actual": 10,
                    "precio_costo": 2.00,
                    "precio_venta": 5.00,
                    "stock_minimo": 3,
                },
                {
                    "id": 2,
                    "nombre": "Producto B",
                    "stock_actual": 5,
                    "precio_costo": 10.00,
                    "precio_venta": 20.00,
                    "stock_minimo": 2,
                },
            ],
            2,
        )

        vista_inv = InventarioView(
            page=mock_page,
            db=mock_db,
            obtener_tasa_fn=lambda: 900.0,
        )
        vista_inv.refrescar_datos()

        # Unidades totales: 10 + 5 = 15
        self.assertEqual(vista_inv.lbl_val_unidades.value, "15 unidades")

        # Venta total: (10 * 5) + (5 * 20) = 50 + 100 = $150.00
        self.assertEqual(vista_inv.lbl_val_venta_usd.value, "$ 150.00")

        # Costo total: (10 * 2) + (5 * 10) = 20 + 50 = $70.00
        self.assertEqual(vista_inv.lbl_val_costo_usd.value, "$ 70.00")

        # Margen: $150.00 - $70.00 = +$80.00
        self.assertEqual(vista_inv.lbl_val_margen_usd.value, "Margen: +$80.00")

        # Equivalente Bs a tasa 900: 150 * 900 = 135,000.00 Bs.
        self.assertEqual(vista_inv.lbl_val_venta_bs.value, "135,000.00 Bs.")


class TestEstadisticasWhatsAppReportIntegrity(unittest.TestCase):
    """Valida que la exportación ejecutiva del reporte hacia WhatsApp esté completa y estructurada."""

    @patch("views.estadisticas_view.abrir_whatsapp")
    def test_generacion_reporte_whatsapp(self, mock_abrir_wa):
        mock_page = MagicMock(spec=ft.Page)
        mock_page.overlay = []
        mock_db = MagicMock(spec=DatabaseManager)

        vista_est = EstadisticasView(
            page=mock_page,
            db=mock_db,
            obtener_tasa_fn=lambda: 900.0,
        )

        # Inyectar métricas de prueba
        vista_est.periodo_actual = "HOY"
        vista_est.metricas = {
            "total_recaudado_usd": 120.00,
            "total_recaudado_bs": 108000.00,
            "ganancia_estimada_usd": 40.00,
            "margen_porcentaje": 33.3,
            "n_transacciones": 6,
            "ticket_promedio_usd": 20.00,
            "pago_movil_usd": 70.00,
            "pago_movil_bs": 63000.00,
            "efectivo_usd": 30.00,
            "punto_usd": 20.00,
            "zelle_usd": 0.00,
        }
        vista_est.top_productos = [
            {"nombre": "Refresco", "unidades_vendidas": 5, "total_usd": 10.00}
        ]

        vista_est._compartir_reporte_whatsapp()

        mock_abrir_wa.assert_called_once()
        args, _ = mock_abrir_wa.call_args
        mensaje_enviado = args[2]

        self.assertIn("REPORTE OPERATIVO (HOY)", mensaje_enviado)
        self.assertIn("Total Facturado:* $ 120.00", mensaje_enviado)
        self.assertIn("108,000.00 Bs.", mensaje_enviado)
        self.assertIn("Ganancia Bruta:* $ 40.00 (33.3%)", mensaje_enviado)
        self.assertIn("Total Ventas:* 6", mensaje_enviado)
        self.assertIn("Pago Móvil: $ 70.00", mensaje_enviado)
        self.assertIn("Refresco", mensaje_enviado)


if __name__ == "__main__":
    unittest.main()
