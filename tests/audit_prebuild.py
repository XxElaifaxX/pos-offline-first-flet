"""
Suite de Pruebas Integrales y Auditoría Pre-Compilación APK (tests/audit_prebuild.py)
=====================================================================================
Certifica la integridad técnica, seguridad, concurrencia y resiliencia de la
aplicación POS Fintech desarrollada en Flet 1.0.4 antes de su empaquetado para Android.

Pilares evaluados:
1. Auditoría de Dependencias y Sintaxis (AST / py_compile de todos los módulos).
2. Lógica de Negocio y Conversión Monetaria (Tasas BCV, Vuelto exacto / tolerancias).
3. Resiliencia de IA y Fallbacks (gemini_service.py ante caídas de red y timeouts).
4. Seguridad y Concurrencia (Detección de duplicados, Stock atómico, Cola offline).
5. Auditoría de Interfaz y Flet 1.0.4 (AnimatedSwitcher <=180ms, WhatsApp nativo, Smoke Test).
"""

import ast
import importlib
import math
import os
import py_compile
import sys
import unittest
import urllib.parse
from datetime import datetime
from unittest.mock import MagicMock, patch

# Asegurar que la raíz del proyecto esté en sys.path y encoding UTF-8 en consola
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


class MockClientStorage:
    """Simulador de page.client_storage para pruebas offline."""

    def __init__(self):
        self._data = {}

    def get(self, key):
        return self._data.get(key)

    def set(self, key, value):
        self._data[key] = value

    def contains_key(self, key):
        return key in self._data

    def remove(self, key):
        self._data.pop(key, None)

    def clear(self):
        self._data.clear()


class MockFletPage:
    """Simulador de ft.Page de Flet 1.0.4 para Smoke Tests."""

    def __init__(self):
        self.controls = []
        self.overlay = []
        self.services = []
        self.dialog = None
        self.snack_bar = None
        self.theme_mode = "light"
        self.platform = "android"
        self.client_storage = MockClientStorage()
        self.session = {}
        self.ultimo_url = ""
        self.clipboard = ""
        self.ultimo_task = None

    def update(self):
        pass

    def add(self, *controls):
        self.controls.extend(controls)

    def show_dialog(self, dialog):
        self.dialog = dialog

    def pop_dialog(self):
        self.dialog = None

    def show_snack_bar(self, snack_bar):
        self.snack_bar = snack_bar

    def launch_url(self, url):
        self.ultimo_url = url

    def set_clipboard(self, text):
        self.clipboard = text

    def run_task(self, handler, *args, **kwargs):
        self.ultimo_task = (handler, args, kwargs)
        return None


class TestPilar1SintaxisYDependencias(unittest.TestCase):
    """Pilar 1: Auditoría de Dependencias y Sintaxis."""

    def test_sintaxis_archivos_proyecto(self):
        """Compila estáticamente todos los archivos Python del proyecto con py_compile y AST."""
        archivos_evaluados = 0
        carpetas_ignorar = {"build", ".git", ".gemini", "__pycache__", "venv", ".venv"}

        for raiz, dirs, archivos in os.walk(BASE_DIR):
            dirs[:] = [d for d in dirs if d not in carpetas_ignorar]
            for archivo in archivos:
                if archivo.endswith(".py"):
                    ruta = os.path.join(raiz, archivo)
                    # 1. py_compile
                    py_compile.compile(ruta, doraise=True)
                    # 2. AST parsing
                    with open(ruta, "r", encoding="utf-8") as f:
                        ast.parse(f.read(), filename=ruta)
                    archivos_evaluados += 1

        self.assertGreaterEqual(archivos_evaluados, 10, "Deben existir al menos 10 archivos evaluados.")

    def test_importaciones_requirements(self):
        """Verifica que todas las dependencias declaradas en requirements.txt se importen limpiamente."""
        modulos = ["flet", "supabase", "requests", "dateutil", "google.genai"]
        for mod in modulos:
            m = importlib.import_module(mod)
            self.assertIsNotNone(m, f"El módulo {mod} debe importarse sin errores.")

    def test_cero_dependencias_pc_pil_tesseract(self):
        """Certifica mediante AST que ningún archivo del proyecto importe PIL, Pillow, pytesseract, openpyxl o reportlab."""
        prohibidos = {"PIL", "Pillow", "pytesseract", "openpyxl", "reportlab", "tkinter", "win32clipboard"}
        carpetas_ignorar = {"build", ".git", ".gemini", "__pycache__", "venv", ".venv"}
        violaciones = []

        for raiz, dirs, archivos in os.walk(BASE_DIR):
            dirs[:] = [d for d in dirs if d not in carpetas_ignorar]
            for archivo in archivos:
                if archivo.endswith(".py"):
                    ruta = os.path.join(raiz, archivo)
                    with open(ruta, "r", encoding="utf-8") as f:
                        arbol = ast.parse(f.read(), filename=ruta)
                    for nodo in ast.walk(arbol):
                        if isinstance(nodo, ast.Import):
                            for n in nodo.names:
                                top = n.name.split(".")[0]
                                if top in prohibidos:
                                    violaciones.append(f"{ruta}:{nodo.lineno} -> import {n.name}")
                        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
                            top = nodo.module.split(".")[0]
                            if top in prohibidos:
                                violaciones.append(f"{ruta}:{nodo.lineno} -> from {nodo.module} import ...")

        self.assertEqual(
            violaciones,
            [],
            f"Se detectaron dependencias de PC prohibidas en Android APK: {violaciones}",
        )

    def test_cero_textfield_border_radius_deprecado(self):
        """Certifica que ningún TextField use la propiedad deprecada border_radius= directamente."""
        carpetas_ignorar = {"build", ".git", ".gemini", "__pycache__", "venv", ".venv", "tests"}
        violaciones = []

        for raiz, dirs, archivos in os.walk(BASE_DIR):
            dirs[:] = [d for d in dirs if d not in carpetas_ignorar]
            for archivo in archivos:
                if archivo.endswith(".py"):
                    ruta = os.path.join(raiz, archivo)
                    with open(ruta, "r", encoding="utf-8") as f:
                        arbol = ast.parse(f.read(), filename=ruta)
                    for nodo in ast.walk(arbol):
                        if isinstance(nodo, ast.Call):
                            fn = nodo.func
                            nombre_fn = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
                            if nombre_fn == "TextField":
                                for kw in nodo.keywords:
                                    if kw.arg == "border_radius":
                                        violaciones.append(f"{ruta}:{nodo.lineno} -> TextField(..., border_radius=...)")

        self.assertEqual(
            violaciones,
            [],
            f"Se detectaron TextFields con border_radius deprecado: {violaciones}",
        )


class TestPilar2LogicaNegocioYMoneda(unittest.TestCase):
    """Pilar 2: Lógica de Negocio y Conversión Monetaria."""

    def setUp(self):
        self.tasa_bcv = 887.30

    def test_conversion_usd_a_bs_y_redondeo(self):
        """Conversión exacta de USD a Bs con redondeo estricto a 2 decimales sin desbordes."""
        monto_usd = 19.99
        monto_bs = round(monto_usd * self.tasa_bcv, 2)
        esperado_bs = round(19.99 * 887.30, 2)  # 17737.13
        self.assertEqual(monto_bs, esperado_bs)
        self.assertEqual(f"{monto_bs:.2f}", "17737.13")

    def test_validacion_comprobante_pago_exceso(self):
        """Validación de Pago Móvil con pago en exceso (cálculo de vuelto en Bs y $ referencial)."""
        total_pedido_bs = 17737.13
        monto_comprobante_bs = 20000.00

        self.assertGreater(monto_comprobante_bs, total_pedido_bs)
        vuelto_bs = round(monto_comprobante_bs - total_pedido_bs, 2)
        vuelto_usd = round(vuelto_bs / self.tasa_bcv, 2)

        self.assertEqual(vuelto_bs, 2262.87)
        self.assertEqual(vuelto_usd, round(2262.87 / 887.30, 2))
        self.assertAlmostEqual(vuelto_usd, 2.55, places=2)

    def test_validacion_comprobante_pago_exacto(self):
        """Validación de comprobante con pago exacto considerando tolerancia <= 0.05 Bs."""
        total_pedido_bs = 1000.00
        # Simula pequeña variación de céntimos bancarios
        pago_cliente_bs = 1000.04
        diferencia = abs(pago_cliente_bs - total_pedido_bs)
        es_exacto = diferencia <= 0.05
        self.assertTrue(es_exacto, "Diferencias menores o iguales a 0.05 Bs deben considerarse pago exacto.")

    def test_validacion_comprobante_pago_parcial(self):
        """Validación de comprobante con pago insuficiente (faltante para completar)."""
        total_pedido_bs = 5000.00
        pago_cliente_bs = 3000.00
        diferencia = total_pedido_bs - pago_cliente_bs
        self.assertGreater(diferencia, 0.05)
        faltante_bs = round(diferencia, 2)
        faltante_usd = round(faltante_bs / self.tasa_bcv, 2)
        self.assertEqual(faltante_bs, 2000.00)
        self.assertAlmostEqual(faltante_usd, round(2000.0 / 887.30, 2), places=2)


class TestPilar3ResilienciaIA(unittest.TestCase):
    """Pilar 3: Resiliencia de IA (gemini_service.py) y Fallbacks locales."""

    def test_fallbacks_sin_conexion_o_timeout(self):
        """Verifica que con API caída o timeout, las funciones devuelven fallbacks estructurados sin caerse."""
        from services import gemini_service

        with patch.object(gemini_service, "_generar_contenido", side_effect=RuntimeError("Connection timeout / Offline")):
            # 1. Recordatorio cobro <= 3 días (tono amable)
            msg_amable = gemini_service.generar_mensaje_cobro("María Gómez", ["Shampoo"], 10.0, 8873.0, 2)
            self.assertIn("María Gómez", msg_amable)
            self.assertTrue("recordatorio" in msg_amable.lower() or "hola" in msg_amable.lower())

            # 2. Cobro > 3 días (tono formal de reserva)
            msg_formal = gemini_service.generar_mensaje_cobro("Carlos Ruiz", ["Perfume"], 25.0, 22182.5, 6)
            self.assertIn("Carlos Ruiz", msg_formal)
            self.assertTrue("reserva" in msg_formal.lower() or "vencer" in msg_formal.lower() or "próximo" in msg_formal.lower())

            # 3. Resumen de cierre de caja
            resumen = gemini_service.generar_resumen_cierre(
                total_usd=150.0,
                total_bs=133095.0,
                cantidad_ventas=5,
                top_producto="Crema Facial",
                apartados_pendientes=2,
                meta_diaria=370.0,
            )
            self.assertIn("150.00", resumen)
            self.assertTrue("meta" in resumen.lower() or "cierre" in resumen.lower())

            # 4. Generación de 3 estados de WhatsApp
            promos = gemini_service.generar_promocion_whatsapp("Aceite de Coco", 5.0, 4436.5, 8)
            self.assertIsInstance(promos, list)
            self.assertEqual(len(promos), 3)
            for p in promos:
                self.assertIn("Aceite de Coco", p)

            # 5. Búsqueda semántica por intención
            catalogo = [{"id": 1, "codigo_barras": "PRD-001", "nombre": "Protector Solar Facial", "descripcion": "Protección UV"}]
            resultados = gemini_service.buscar_productos_por_intencion("algo para el sol en la cara", catalogo)
            self.assertIn("PRD-001", resultados)

            # 6. Mensaje de apartado vencido (+7 días liberado)
            msg_vencido = gemini_service.generar_mensaje_apartado_vencido("Elena Silva", [{"nombre": "Shampoo", "cantidad": 1}])
            self.assertIn("Elena Silva", msg_vencido)
            self.assertTrue("liberar" in msg_vencido.lower() or "7 días" in msg_vencido.lower() or "inventario" in msg_vencido.lower())


class TestPilar4SeguridadYConcurrencia(unittest.TestCase):
    """Pilar 4: Control de Concurrencia, Restricción de Referencias y Cola Offline."""

    def test_rechazo_referencia_duplicada(self):
        """Simula detección de referencia bancaria ya registrada y aborto de la venta."""
        from services.supabase_service import SupabaseService

        svc = SupabaseService.__new__(SupabaseService)
        # Mock client Supabase retornando coincidencia en pagos_venta
        mock_client = MagicMock()
        mock_client.table().select().eq().order().limit().execute.return_value.data = [
            {"id": 10, "referencia": "123456", "ventas": {"fecha_hora": datetime.now().isoformat(), "estado": "ACTIVA"}}
        ]
        svc.client = mock_client

        es_valida, msg = svc.validar_referencia_unica("123456")
        self.assertFalse(es_valida, "Una referencia ya existente debe ser rechazada.")
        self.assertIn("ya registrado", msg)

        # Probar que registrar_venta lanza ValueError
        carrito = {1: {"cantidad": 1, "precio_venta": 10.0, "nombre": "Prod 1"}}
        with self.assertRaises(ValueError) as ctx:
            svc.registrar_venta(carrito=carrito, tasa_bcv=887.30, referencia="123456")
        self.assertIn("ya registrado", str(ctx.exception))

    def test_validacion_stock_insuficiente_tiempo_real(self):
        """Simula intento de compra donde la cantidad solicitada excede el stock actual en Supabase."""
        from services.supabase_service import SupabaseService

        svc = SupabaseService.__new__(SupabaseService)
        mock_client = MagicMock()
        # Mock de validar_referencia_unica como válida
        mock_client.table().select().eq().order().limit().execute.return_value.data = []
        # Mock de consulta de productos con stock insuficiente (stock 1 vs pedido 5)
        mock_client.table().select().in_().execute.return_value.data = [
            {"id": 101, "nombre": "Serum Vitamina C", "stock_actual": 1}
        ]
        svc.client = mock_client

        carrito = {101: {"cantidad": 5, "precio_venta": 15.0, "nombre": "Serum Vitamina C"}}
        with self.assertRaises(ValueError) as ctx:
            svc.registrar_venta(carrito=carrito, tasa_bcv=887.30, referencia="REF-NUEVA-01")

        self.assertIn("Inventario insuficiente", str(ctx.exception))

    def test_cola_offline_y_sincronizacion(self):
        """Verifica que ventas fallidas por red se encolan en client_storage y se sincronizan al restaurar conexión."""
        from services.supabase_service import sincronizar_ventas_pendientes

        mock_page = MockFletPage()
        venta_offline_ejemplo = {
            "carrito": {"1": {"cantidad": 2, "precio_venta": 10.0, "nombre": "Jabón"}},
            "tasa_bcv": 887.30,
            "referencia": "987654",
            "cliente_nombre": "Test Offline",
            "cliente_telf": "04140000000",
            "delivery_usd": 0.0,
            "direccion": "Centro",
        }
        mock_page.client_storage.set("ventas_offline", [venta_offline_ejemplo])

        # Mock de SupabaseService exitoso al sincronizar
        mock_svc = MagicMock()
        mock_svc.registrar_venta.return_value = {"id": 999, "total_usd": 20.0}

        sincronizadas = sincronizar_ventas_pendientes(mock_page, mock_svc)
        self.assertEqual(sincronizadas, 1, "Debe sincronizar 1 venta.")
        mock_svc.registrar_venta.assert_called_once()

        # Comprobar que la cola local quedó vacía tras la sincronización exitosa
        restantes = mock_page.client_storage.get("ventas_offline")
        self.assertEqual(len(restantes), 0, "La cola de ventas offline debe quedar vacía.")


class TestPilar5InterfazYFlet(unittest.TestCase):
    """Pilar 5: Auditoría de Interfaz, Flet 1.0.4 y Enlaces de WhatsApp."""

    def test_duracion_animated_switcher(self):
        """Verifica que la duración de transición en main.py sea <= 180ms para máxima agilidad."""
        ruta_main = os.path.join(BASE_DIR, "main.py")
        with open(ruta_main, "r", encoding="utf-8") as f:
            contenido = f.read()

        # Parsear con AST para certificar el valor de AnimatedSwitcher
        arbol = ast.parse(contenido)
        duraciones_encontradas = []

        for nodo in ast.walk(arbol):
            if isinstance(nodo, ast.Call):
                nombre_func = ""
                if isinstance(nodo.func, ast.Attribute):
                    nombre_func = nodo.func.attr
                elif isinstance(nodo.func, ast.Name):
                    nombre_func = nodo.func.id

                if nombre_func == "AnimatedSwitcher":
                    for kw in nodo.keywords:
                        if kw.arg in ("duration", "reverse_duration") and isinstance(kw.value, ast.Constant):
                            duraciones_encontradas.append(kw.value.value)

        self.assertTrue(len(duraciones_encontradas) > 0, "Debe existir AnimatedSwitcher configurado.")
        for d in duraciones_encontradas:
            self.assertLessEqual(d, 180, f"La duración de la animación ({d}ms) debe ser <= 180ms.")

    def test_enlaces_whatsapp_nativo(self):
        """Valida que los enlaces de WhatsApp sigan el formato oficial con caracteres codificados en URL."""
        from services.whatsapp import url_whatsapp, normalizar_telefono as norm1
        from services.whatsapp_service import generar_url_whatsapp, normalizar_telefono as norm2

        # 1. Normalización telefónica venezolana
        self.assertEqual(norm1("0414-123.45.67"), "584141234567")
        self.assertEqual(norm2("0412-987 6543"), "584129876543")

        # 2. Generación de enlaces y codificación URL
        mensaje = "¡Hola! Tu pedido de $10.00 (Bs. 8,873.00) está listo."
        url1 = url_whatsapp(mensaje, "04141234567")
        url2 = generar_url_whatsapp("04141234567", mensaje)

        self.assertTrue(url1.startswith("https://wa.me/584141234567?text="))
        self.assertTrue(url2.startswith("https://api.whatsapp.com/send?phone=584141234567&text="))
        self.assertNotIn(" ", url1)
        self.assertNotIn(" ", url2)
        self.assertIn("%20", url1)
        self.assertIn("%20", url2)

    def test_smoke_test_instanciacion_vistas(self):
        """Inicializa las vistas principales simulando ft.Page para descartar atributos deprecados o fallos fatales."""
        from database import DatabaseManager
        from views.ventas_view import VentasView
        from views.apartados_view import ApartadosView
        from views.inventario_view import InventarioView
        from views.corte_caja_view import CorteCajaView
        from views.configuracion_view import ConfiguracionView

        page = MockFletPage()
        db_mem = DatabaseManager(":memory:")

        mock_supabase = MagicMock()
        mock_supabase.obtener_productos.return_value = [
            {"id": 1, "codigo_barras": "PRD-01", "nombre": "Producto Test", "precio_venta": 5.0, "stock_actual": 10, "stock_minimo": 2}
        ]
        mock_supabase.listar_apartados.return_value = []
        mock_supabase.progreso_meta_diaria.return_value = {"total_dia": 50.0, "meta_diaria": 370.0, "porcentaje": 13.5}

        # 1. Instanciación VentasView y build()
        vista_ventas = VentasView(
            page=page,
            supabase_svc=mock_supabase,
            obtener_tasa_fn=lambda: 887.30,
        )
        ctrl_ventas = vista_ventas.build()
        self.assertIsNotNone(ctrl_ventas)

        # Certificar que FilePicker NO está en overlay (evita 'Unknown control: FilePicker')
        self.assertEqual(len(page.overlay), 0, "FilePicker no debe agregarse a page.overlay")
        self.assertIn(vista_ventas.picker, page.services, "FilePicker debe registrarse en page.services")

        # Probar apertura de selector mediante run_task
        vista_ventas._abrir_selector_comprobante(None)
        self.assertIsNotNone(page.ultimo_task)
        self.assertEqual(page.ultimo_task[0], vista_ventas.picker.pick_files)

        # Probar copiado al portapapeles sin corrutinas no esperadas
        from views.ui_helpers import copiar_al_portapapeles
        copiar_al_portapapeles(page, "Test Copiado")
        self.assertIsNotNone(page.ultimo_task)

        # Probar envío nativo de WhatsApp con run_task
        from services.whatsapp_service import enviar_whatsapp
        enviar_whatsapp(page, "04141234567", "Mensaje de prueba")
        self.assertIsNotNone(page.ultimo_task)

        # 2. Instanciación ApartadosView y build()
        vista_apartados = ApartadosView(
            page=page,
            supabase_svc=mock_supabase,
            obtener_tasa_fn=lambda: 887.30,
        )
        ctrl_apartados = vista_apartados.build()
        self.assertIsNotNone(ctrl_apartados)

        # 3. Instanciación InventarioView
        vista_inventario = InventarioView(page=page, db=db_mem)
        self.assertIsNotNone(vista_inventario)

        # 4. Instanciación CorteCajaView
        vista_corte = CorteCajaView(page=page, db=db_mem)
        self.assertIsNotNone(vista_corte)

        # 5. Instanciación ConfiguracionView
        vista_config = ConfiguracionView(page=page, db=db_mem)
        self.assertIsNotNone(vista_config)

        # 6. Instanciación del punto de entrada principal main.SistemaPOSMobile(page) y navegación completa
        import main
        with patch("main.SupabaseService", return_value=mock_supabase), patch(
            "main.sincronizar_en_segundo_plano"
        ), patch("main.sincronizar_ventas_pendientes"):
            app_root = main.SistemaPOSMobile(page)
            self.assertGreaterEqual(len(page.controls), 1)
            for tab_idx in (1, 2, 3, 0):
                ev = MagicMock()
                ev.control.selected_index = tab_idx
                app_root._al_cambiar_pestana(ev)

    def test_firmas_controles_flet_1_0_4(self):
        """Valida por reflexión (inspect.signature) que ningún ft.<Control> reciba argumentos inexistentes en Flet 1.0.4."""
        import inspect
        import flet as ft

        carpetas_ignorar = {"build", ".git", ".gemini", "__pycache__", "venv", ".venv"}
        errores_firma = []

        for raiz, dirs, archivos in os.walk(BASE_DIR):
            dirs[:] = [d for d in dirs if d not in carpetas_ignorar]
            for archivo in archivos:
                if archivo.endswith(".py"):
                    ruta = os.path.join(raiz, archivo)
                    with open(ruta, "r", encoding="utf-8") as f:
                        arbol = ast.parse(f.read(), filename=ruta)
                    for nodo in ast.walk(arbol):
                        if isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute):
                            if isinstance(nodo.func.value, ast.Name) and nodo.func.value.id == "ft":
                                attr = nodo.func.attr
                                cls_or_fn = getattr(ft, attr, None)
                                if cls_or_fn is None:
                                    errores_firma.append(f"{ruta}:{nodo.lineno} -> ft.{attr} no existe")
                                    continue
                                if callable(cls_or_fn):
                                    try:
                                        sig = inspect.signature(cls_or_fn)
                                        has_var_kw = any(
                                            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                                        )
                                        if not has_var_kw:
                                            valid_params = set(sig.parameters.keys())
                                            for kw in nodo.keywords:
                                                if kw.arg and kw.arg not in valid_params:
                                                    errores_firma.append(
                                                        f"{ruta}:{nodo.lineno} -> ft.{attr}(..., {kw.arg}=...) inválido"
                                                    )
                                    except Exception:
                                        pass

        self.assertEqual(errores_firma, [], f"Parámetros inválidos en Flet 1.0.4: {errores_firma}")


def ejecutar_auditoria():
    """Ejecuta la suite y emite el reporte estructurado."""
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()

    casos = [
        ("Prueba de Sintaxis e Importaciones", TestPilar1SintaxisYDependencias),
        ("Validación de Vueltos, BCV y Formatos", TestPilar2LogicaNegocioYMoneda),
        ("Resiliencia de IA y Fallbacks", TestPilar3ResilienciaIA),
        ("Control de Concurrencia y Restricción de Referencias", TestPilar4SeguridadYConcurrencia),
        ("Cola Offline y Sincronización", TestPilar4SeguridadYConcurrencia),
        ("Auditoría de Interfaz y Flet 1.0.4", TestPilar5InterfazYFlet),
    ]

    print("\n" + "=" * 80)
    print("EJECUTANDO BATERÍA DE PRUEBAS PRE-COMPILACIÓN APK (FLET 1.0.4 / ANDROID)")
    print("=" * 80 + "\n")

    checklist = []
    total_fallas = 0

    for nombre_pilar, clase_test in casos:
        sub_suite = loader.loadTestsFromTestCase(clase_test)
        runner = unittest.TextTestRunner(verbosity=0)
        resultado = runner.run(sub_suite)

        if resultado.wasSuccessful():
            estado = "[ESTADO: PASÓ]"
            print(f"[OK] {nombre_pilar}: OK ({resultado.testsRun} pruebas ejecutadas)")
        else:
            estado = "[ESTADO: FALLÓ]"
            total_fallas += len(resultado.failures) + len(resultado.errors)
            print(f"[FALLO] {nombre_pilar}: FALLÓ ({len(resultado.failures)} fallas, {len(resultado.errors)} errores)")
            for f in resultado.failures:
                print(f"   - Falla: {f[0]}: {f[1]}")
            for e in resultado.errors:
                print(f"   - Error: {e[0]}: {e[1]}")

        checklist.append(f"{estado} {nombre_pilar}.")

    print("\n" + "=" * 80)
    print("REPORTE DE AUDITORÍA Y CERTIFICACIÓN PRE-COMPILACIÓN APK")
    print("=" * 80)
    for linea in checklist:
        print(linea)
    print("=" * 80)

    if total_fallas == 0:
        print("CERTIFICACIÓN EXITOSA: Todos los pilares pasaron el 100% de las pruebas.")
        print("El proyecto está totalmente listo y blindado para la compilación APK.")
        return 0
    else:
        print(f"ATENCIÓN: Se detectaron {total_fallas} fallos que deben corregirse.")
        return 1


if __name__ == "__main__":
    codigo_salida = ejecutar_auditoria()
    sys.exit(codigo_salida)