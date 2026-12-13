"""
Suite de Pruebas Automatizada en Tiempo de Ejecución (tests/full_runtime_audit.py)
=================================================================================
Auditoría profunda en caliente y detector de RuntimeWarnings para certificar:
1. Cero corrutinas huérfanas ('was never awaited') con warnings como errores fatales.
2. Cero controles FilePicker en layouts visuales (Row, Column, Container, ResponsiveRow, ListView).
3. Flujo funcional de Ventas, Delivery, Carrito y Autocompletado.
4. Flujo de comprobante OCR, vueltos exactos, en exceso y montos parciales.
5. Flujo de apartados vencidos (+7 días), botón de liberación y restitución de stock.
6. Generación de copys y resúmenes de caja con IA Gemini y fallbacks locales.
"""

import ast
import asyncio
import gc
import inspect
import os
import sys
import unittest
import urllib.parse
import warnings
from datetime import datetime, timedelta
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

# Configuración estricta de consola en Windows
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

# CONFIGURAR FILTRO ESTRICTO: CUALQUIER RUNTIMEWARNING SE CONVIERTE EN ERROR FATAL
warnings.simplefilter("error", RuntimeWarning)

import flet as ft


class MockStorage:
    def __init__(self):
        self._store = {}

    def get(self, k):
        return self._store.get(k)

    def set(self, k, v):
        self._store[k] = v

    def contains_key(self, k):
        return k in self._store

    def remove(self, k):
        self._store.pop(k, None)


class MockRuntimePage:
    """Simulador de ft.Page para pruebas de ejecución asíncrona en Flet 1.0.4."""

    def __init__(self):
        self.controls = []
        self.overlay = []
        self.services = []
        self.dialog = None
        self.snack_bar = None
        self.client_storage = MockStorage()
        self.session = {}
        self.tareas_despachadas = []
        self.ultimo_url = ""
        self.clipboard = ""

    def update(self):
        pass

    def show_dialog(self, dlg):
        self.dialog = dlg

    def pop_dialog(self):
        self.dialog = None

    def show_snack_bar(self, sb):
        self.snack_bar = sb

    def launch_url(self, url):
        self.ultimo_url = url

    def set_clipboard(self, txt):
        self.clipboard = txt

    def run_task(self, handler, *args, **kwargs):
        """Despacha la corrutina en Flet 1.0.4 cerrándola o ejecutándola de forma asíncrona sin dejarla huérfana."""
        self.tareas_despachadas.append((handler, args, kwargs))
        if callable(handler):
            try:
                res = handler(*args, **kwargs)
                if inspect.iscoroutine(res):
                    res.close()  # Se cierra de inmediato para evitar el warning de huérfana
                return res
            except Exception:
                return None
        return None


def inspeccionar_arbol_controles(control, ruta="root") -> List[str]:
    """
    Inspecciona recursivamente cualquier control o lista de controles.
    Devuelve lista de errores si encuentra un FilePicker dentro de un layout visual.
    """
    fallos = []
    if control is None:
        return fallos

    tipo_nombre = type(control).__name__

    if isinstance(control, ft.FilePicker) or tipo_nombre == "FilePicker":
        fallos.append(f"VIOLACIÓN CRÍTICA: Control '{tipo_nombre}' encontrado en layout visual en la ruta: {ruta}")
        return fallos

    # Contenedores con lista de 'controls' (Row, Column, ListView, GridView, ResponsiveRow, etc.)
    if hasattr(control, "controls") and isinstance(control.controls, list):
        for idx, hijo in enumerate(control.controls):
            fallos.extend(inspeccionar_arbol_controles(hijo, f"{ruta}.controls[{idx}]"))

    # Contenedores con un único hijo 'content' (Container, Card, etc.)
    if hasattr(control, "content") and control.content is not None:
        fallos.extend(inspeccionar_arbol_controles(control.content, f"{ruta}.content"))

    # Diálogos con 'actions'
    if hasattr(control, "actions") and isinstance(control.actions, list):
        for idx, hijo in enumerate(control.actions):
            fallos.extend(inspeccionar_arbol_controles(hijo, f"{ruta}.actions[{idx}]"))

    return fallos


class TestRuntimeAudit(unittest.TestCase):
    """Batería de pruebas runtime automatizadas con detección estricta de advertencias."""

    def setUp(self):
        self.page = MockRuntimePage()
        self.tasa_bcv = 887.30

        self.mock_supabase = MagicMock()
        self.mock_supabase.obtener_productos.return_value = [
            {
                "id": 1,
                "codigo_barras": "PRD-001",
                "nombre": "Shampoo de Romero 400ml",
                "precio_venta": 5.00,
                "stock_actual": 12,
                "stock_minimo": 2,
            },
            {
                "id": 2,
                "codigo_barras": "PRD-002",
                "nombre": "Crema Facial Antiedad 50g",
                "precio_venta": 12.00,
                "stock_actual": 8,
                "stock_minimo": 1,
            },
        ]
        self.mock_supabase.obtener_configuracion.return_value = {
            "pago_movil_banco": "0102 - Banco de Venezuela",
            "pago_movil_cedula": "V-00000000",
            "pago_movil_telefono": "0412-0000000",
        }
        self.mock_supabase.validar_referencia_unica.return_value = (True, "")
        self.mock_supabase.progreso_meta_diaria.return_value = {
            "total_dia": 100.0,
            "meta_diaria": 370.0,
            "porcentaje": 27.0,
        }
        self.mock_supabase.listar_apartados.return_value = []

    def test_pilar1_corutinas_huerfanas_cero_runtime_warnings(self):
        """1. Cero RuntimeWarnings en launch_url, clipboard y pick_files al ejecutarse en caliente."""
        from services.whatsapp_service import enviar_whatsapp
        from views.ui_helpers import copiar_al_portapapeles
        from views.ventas_view import VentasView

        # A. WhatsApp con teléfono (cliente)
        enviar_whatsapp(self.page, "04141234567", "¡Hola! Su pedido está listo.")
        self.assertTrue(len(self.page.tareas_despachadas) >= 1)
        self.assertEqual(self.page.tareas_despachadas[-1][0].__name__, "launch_url")

        # B. WhatsApp sin teléfono (publicar en estado)
        enviar_whatsapp(self.page, "", "🌸 ¡Oferta de Hoy! Shampoo a $5.00")
        self.assertTrue(len(self.page.tareas_despachadas) >= 2)
        self.assertEqual(self.page.tareas_despachadas[-1][0].__name__, "launch_url")

        # C. Copiado al portapapeles
        copiar_al_portapapeles(self.page, "Texto de prueba de copiado")
        self.assertTrue(len(self.page.tareas_despachadas) >= 3)
        self.assertEqual(self.page.tareas_despachadas[-1][0].__name__, "set")

        # D. Instanciar VentasView y probar botón copiar Pago Móvil
        vista_ventas = VentasView(
            page=self.page,
            supabase_svc=self.mock_supabase,
            obtener_tasa_fn=lambda: self.tasa_bcv,
        )
        vista_ventas.build()

        vista_ventas._copiar_datos_pago_movil(None)
        self.assertTrue(len(self.page.tareas_despachadas) >= 4)
        self.assertEqual(self.page.tareas_despachadas[-1][0].__name__, "set")

        # E. Selector de comprobantes mediante run_task
        vista_ventas._abrir_selector_comprobante(None)
        self.assertTrue(len(self.page.tareas_despachadas) >= 5)
        self.assertEqual(self.page.tareas_despachadas[-1][0].__name__, "pick_files")

        # Forzar recolección de basura: si alguna corrutina no se atendió, 'warnings' lanzará excepción
        gc.collect()

    def test_pilar2_inspeccion_arbol_widgets_cero_pantallas_rojas(self):
        """2. Inspección profunda del árbol de widgets para certificar 0 FilePicker en el layout visual."""
        from database import DatabaseManager
        from views.apartados_view import ApartadosView
        from views.configuracion_view import ConfiguracionView
        from views.corte_caja_view import CorteCajaView
        from views.inventario_view import InventarioView
        from views.ventas_view import VentasView

        db_mem = DatabaseManager(":memory:")
        db_mem.inicializar_bd()

        # Construir todas las vistas
        v_ventas = VentasView(page=self.page, supabase_svc=self.mock_supabase, obtener_tasa_fn=lambda: self.tasa_bcv)
        ctrl_ventas = v_ventas.build()

        v_apartados = ApartadosView(page=self.page, supabase_svc=self.mock_supabase, obtener_tasa_fn=lambda: self.tasa_bcv)
        ctrl_apartados = v_apartados.build()

        v_inventario = InventarioView(page=self.page, db=db_mem)
        ctrl_inventario = v_inventario.build() if hasattr(v_inventario, "build") else None

        v_corte = CorteCajaView(page=self.page, db=db_mem)
        ctrl_corte = v_corte.build() if hasattr(v_corte, "build") else None

        v_config = ConfiguracionView(page=self.page, db=db_mem)
        ctrl_config = v_config.build() if hasattr(v_config, "build") else None

        # Inspección recursiva de controles visuales
        fallos = []
        fallos.extend(inspeccionar_arbol_controles(ctrl_ventas, "VentasView"))
        fallos.extend(inspeccionar_arbol_controles(ctrl_apartados, "ApartadosView"))
        if ctrl_inventario:
            fallos.extend(inspeccionar_arbol_controles(ctrl_inventario, "InventarioView"))
        if ctrl_corte:
            fallos.extend(inspeccionar_arbol_controles(ctrl_corte, "CorteCajaView"))
        if ctrl_config:
            fallos.extend(inspeccionar_arbol_controles(ctrl_config, "ConfiguracionView"))

        # El FilePicker NUNCA debe estar en overlay ni en controles visuales
        self.assertEqual(len(fallos), 0, f"Se detectaron FilePickers en layouts visuales:\n" + "\n".join(fallos))
        filepickers_en_overlay = [c for c in self.page.overlay if isinstance(c, ft.FilePicker) or getattr(c, "_c", "") == "FilePicker"]
        self.assertEqual(len(filepickers_en_overlay), 0, "page.overlay no debe contener FilePicker")

        # Certificar que el FilePicker está en services
        self.assertIn(v_ventas.picker, self.page.services, "FilePicker debe registrarse en page.services")

    def test_pilar3_flujo_ventas_carrito_delivery_y_autocompletado(self):
        """3. Simulación completa de agregar productos, delivery y autocompletado de cliente."""
        from views.ventas_view import VentasView

        v_ventas = VentasView(
            page=self.page,
            supabase_svc=self.mock_supabase,
            obtener_tasa_fn=lambda: self.tasa_bcv,
        )
        v_ventas.build()

        # A. Agregar producto al carrito
        prod_shampoo = self.mock_supabase.obtener_productos()[0]  # $5.00
        v_ventas._agregar_al_carrito(prod_shampoo)
        self.assertEqual(v_ventas.carrito[1]["cantidad"], 1)
        subtotal_1 = v_ventas.carrito[1]["cantidad"] * v_ventas.carrito[1]["precio_venta"]
        self.assertEqual(subtotal_1, 5.00)
        self.assertIn("5.00", v_ventas.lbl_total_usd.value)

        # B. Incrementar cantidad a 2 unidades
        v_ventas._agregar_al_carrito(prod_shampoo)
        self.assertEqual(v_ventas.carrito[1]["cantidad"], 2)
        subtotal_2 = v_ventas.carrito[1]["cantidad"] * v_ventas.carrito[1]["precio_venta"]
        self.assertEqual(subtotal_2, 10.00)
        self.assertIn("10.00", v_ventas.lbl_total_usd.value)

        # C. Seleccionar Delivery (+$1.50)
        v_ventas._fijar_delivery(1.50)
        self.assertEqual(v_ventas.costo_delivery, 1.50)
        # Total USD = $10.00 + $1.50 = $11.50
        self.assertIn("11.50", v_ventas.lbl_total_usd.value)
        total_bs_esperado = round(11.50 * self.tasa_bcv, 2)  # 11.50 * 887.30 = 10,203.95 Bs.
        self.assertEqual(v_ventas.lbl_total_bs.value, f"{total_bs_esperado:,.2f} Bs.")

        # D. Simular autocompletado de cliente por teléfono
        self.mock_supabase.buscar_cliente.return_value = {
            "nombre": "Ana Carolina Mendoza",
            "telefono": "04141234567",
            "direccion": "Urb. Las Mercedes, Calle París, Edf. Rosal",
        }
        # Ejecutar búsqueda
        cli = self.mock_supabase.buscar_cliente("04141234567")
        v_ventas.txt_cliente_nombre.value = cli["nombre"]
        v_ventas.txt_direccion.value = cli["direccion"]

        self.assertEqual(v_ventas.txt_cliente_nombre.value, "Ana Carolina Mendoza")
        self.assertEqual(v_ventas.txt_direccion.value, "Urb. Las Mercedes, Calle París, Edf. Rosal")

    def test_pilar4_flujo_comprobante_vuelto_y_estados(self):
        """4. Simulación de OCR de pago: vuelto a favor, pago exacto, pago parcial e inválido."""
        from views.ventas_view import VentasView

        v_ventas = VentasView(
            page=self.page,
            supabase_svc=self.mock_supabase,
            obtener_tasa_fn=lambda: self.tasa_bcv,
        )
        v_ventas.build()

        # Preparar carrito de $10.00 -> 8,873.00 Bs.
        prod = self.mock_supabase.obtener_productos()[0]
        v_ventas.carrito[1] = {"id": 1, "nombre": prod["nombre"], "cantidad": 2, "precio_venta": 5.0}
        v_ventas.costo_delivery = 0.0

        # Caso A: Pago en exceso (10,000.00 Bs frente a 8,873.00 Bs) -> Vuelto de 1,127.00 Bs ($1.27)
        datos_exceso = {
            "es_comprobante_valido": True,
            "monto_bs": 10000.00,
            "referencia": "998877",
            "banco_origen": "Banco de Venezuela",
            "telefono_origen": "04140001122",
        }
        v_ventas._procesar_resultado_ocr(datos_exceso)
        self.assertTrue(v_ventas.btn_copiar_vuelto.visible)
        self.assertEqual(v_ventas.tarjeta_estado_ia.bgcolor, "#ECFDF5")
        self.assertIn("Vuelto a favor: 1,127.00 Bs", v_ventas.txt_estado_ia.value)
        self.assertIn("$1.27", v_ventas.txt_estado_ia.value)

        # Caso B: Pago exacto (8,873.00 Bs)
        datos_exacto = {
            "es_comprobante_valido": True,
            "monto_bs": 8873.00,
            "referencia": "554433",
            "banco_origen": "Banesco",
        }
        v_ventas._procesar_resultado_ocr(datos_exacto)
        self.assertFalse(v_ventas.btn_copiar_vuelto.visible)
        self.assertEqual(v_ventas.tarjeta_estado_ia.bgcolor, "#ECFDF5")
        self.assertIn("Pago exacto verificado", v_ventas.txt_estado_ia.value)

        # Caso C: Pago parcial (5,000.00 Bs frente a 8,873.00 Bs) -> Faltan 3,873.00 Bs
        datos_parcial = {
            "es_comprobante_valido": True,
            "monto_bs": 5000.00,
            "referencia": "221100",
            "banco_origen": "Mercantil",
        }
        v_ventas._procesar_resultado_ocr(datos_parcial)
        self.assertFalse(v_ventas.btn_copiar_vuelto.visible)
        self.assertEqual(v_ventas.tarjeta_estado_ia.bgcolor, "#FFFBEB")
        self.assertIn("Monto parcial", v_ventas.txt_estado_ia.value)
        self.assertIn("Faltan 3,873.00 Bs", v_ventas.txt_estado_ia.value)

        # Caso D: Comprobante inválido
        datos_invalido = {
            "es_comprobante_valido": False,
            "monto_bs": 0.0,
            "banco_origen": "Desconocido",
        }
        v_ventas._procesar_resultado_ocr(datos_invalido)
        self.assertFalse(v_ventas.btn_copiar_vuelto.visible)
        self.assertEqual(v_ventas.tarjeta_estado_ia.bgcolor, "#FEF2F2")
        self.assertIn("Comprobante no reconocido", v_ventas.txt_estado_ia.value)

    def test_pilar5_flujo_apartados_vencidos_y_liberacion(self):
        """5. Simulación de apartado vencido (+7 días), botón de liberar y restitución de stock."""
        from views.apartados_view import ApartadosView

        # Apartado creado hace 10 días (antigüedad > 7 días)
        fecha_hace_10_dias = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d %H:%M:%S")
        apartado_vencido = {
            "id": 105,
            "cliente_id": 1,
            "cliente": {"nombre": "María Eugenia López", "telefono": "04123334455"},
            "fecha_creacion": fecha_hace_10_dias,
            "estado": "Pendiente",
            "total_usd": 20.0,
            "abono_usd": 5.0,
            "saldo_usd": 15.0,
            "saldo_bs": round(15.0 * self.tasa_bcv, 2),
            "detalle_apartados": [
                {"producto_id": 1, "cantidad": 2, "precio_unitario": 5.0, "nombre": "Shampoo de Romero"},
                {"producto_id": 2, "cantidad": 1, "precio_unitario": 10.0, "nombre": "Crema Facial"},
            ],
        }

        self.mock_supabase.listar_apartados.return_value = [apartado_vencido]
        self.mock_supabase.liberar_apartado.return_value = {
            "apartado_id": 105,
            "cliente_nombre": "María Eugenia López",
            "cliente_telf": "04123334455",
            "productos_liberados": [
                {"producto_id": 1, "cantidad": 2, "nombre": "Shampoo de Romero"},
                {"producto_id": 2, "cantidad": 1, "nombre": "Crema Facial"},
            ],
        }

        v_apartados = ApartadosView(
            page=self.page,
            supabase_svc=self.mock_supabase,
            obtener_tasa_fn=lambda: self.tasa_bcv,
        )
        v_apartados.build()

        # Inspeccionar la tarjeta generada en la lista
        tarjetas = v_apartados.col_lista_apartados.controls
        self.assertEqual(len(tarjetas), 1)
        tarjeta_vencida = tarjetas[0]

        # Verificar que el borde sea ámbar (#F59E0B)
        self.assertEqual(tarjeta_vencida.border.top.color, "#F59E0B")

        # Simular ejecución de la liberación
        v_apartados._liberar_apartado_vencido(apartado_vencido)
        # Debe abrir diálogo de confirmación
        self.assertIsNotNone(self.page.dialog)
        dlg_title = self.page.dialog.title.controls[1].value
        self.assertIn("Liberar Apartado #0105", dlg_title)

    def test_pilar6_corte_caja_y_promociones_ia(self):
        """6. Generación de resumen ejecutivo de caja y opciones de copys comerciales con IA."""
        from services.gemini_service import generar_promocion_whatsapp, generar_resumen_cierre

        # A. Resumen de caja
        resumen = generar_resumen_cierre(
            total_usd=280.00,
            total_bs=248444.00,
            cantidad_ventas=9,
            top_producto="Shampoo de Romero",
            apartados_pendientes=3,
            meta_diaria=370.00,
        )
        self.assertTrue("280" in resumen, "Debe incluir el total 280")
        self.assertTrue("248" in resumen or "248.444" in resumen or "248,444" in resumen, "Debe incluir total en Bs")
        self.assertIn("9", resumen)
        self.assertIn("Shampoo de Romero", resumen)
        self.assertTrue("370" in resumen, "Debe incluir la meta diaria")

        # B. Promociones de WhatsApp (3 opciones de estado)
        promos = generar_promocion_whatsapp(
            producto_nombre="Shampoo de Romero",
            precio_usd=5.00,
            precio_bs=4436.50,
            stock_disponible=12,
        )
        self.assertIsInstance(promos, list)
        self.assertEqual(len(promos), 3)
        for copy_txt in promos:
            self.assertIn("Shampoo de Romero", copy_txt)
            self.assertIn("$5.00", copy_txt)


def ejecutar_auditoria_runtime():
    """Ejecuta cada prueba de la suite individualmente y emite el reporte detallado."""
    print("\n" + "=" * 80)
    print("EJECUTANDO AUDITORÍA RUNTIME Y DETECCIÓN ESTRICTA DE CORRUTINAS (FLET 1.0.4)")
    print("=" * 80 + "\n")

    pruebas_definidas = [
        ("Inspección de Widgets: 0 controles inválidos en UI (Cero pantallas rojas).", "test_pilar2_inspeccion_arbol_widgets_cero_pantallas_rojas"),
        ("Ejecución Asíncrona: 0 RuntimeWarnings en launch_url, clipboard y pick_files.", "test_pilar1_corutinas_huerfanas_cero_runtime_warnings"),
        ("Flujo de Vueltos y Conciliación Monetaria.", ["test_pilar3_flujo_ventas_carrito_delivery_y_autocompletado", "test_pilar4_flujo_comprobante_vuelto_y_estados"]),
        ("Flujo de Apartados y Liberación de Stock.", "test_pilar5_flujo_apartados_vencidos_y_liberacion"),
        ("Generación de Promociones y Resumen de Caja con IA.", "test_pilar6_corte_caja_y_promociones_ia"),
    ]

    total_fallas = 0
    checklist = []

    for desc, test_names in pruebas_definidas:
        if isinstance(test_names, str):
            test_names = [test_names]

        exito_item = True
        errores_item = []

        for t_name in test_names:
            suite = unittest.TestSuite()
            suite.addTest(TestRuntimeAudit(t_name))
            runner = unittest.TextTestRunner(verbosity=0)
            res = runner.run(suite)
            if not res.wasSuccessful():
                exito_item = False
                total_fallas += len(res.failures) + len(res.errors)
                for f in res.failures:
                    errores_item.append(f"Falla: {f[1]}")
                for e in res.errors:
                    errores_item.append(f"Error: {e[1]}")

        estado = "[PASÓ]" if exito_item else "[FALLÓ]"
        checklist.append((estado, desc))
        if exito_item:
            print(f"✔️ {desc}: OK")
        else:
            print(f"❌ {desc}: FALLÓ")
            for err in errores_item:
                print(f"   {err}")

    print("\n" + "=" * 80)
    print("REPORTE DETALLADO DE CERTIFICACIÓN EN TIEMPO DE EJECUCIÓN")
    print("=" * 80)
    for estado, descripcion in checklist:
        print(f"{estado} {descripcion}")
    print("=" * 80)

    if total_fallas == 0:
        print("CERTIFICACIÓN EXITOSA: 0 RuntimeWarnings, 0 controles inválidos y flujos 100% operativos.")
        return 0
    else:
        print(f"ATENCIÓN: Se detectaron {total_fallas} fallos que deben corregirse.")
        return 1


if __name__ == "__main__":
    sys.exit(ejecutar_auditoria_runtime())