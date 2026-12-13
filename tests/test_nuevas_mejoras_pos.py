# -*- coding: utf-8 -*-
"""
Pruebas Unitarias e Integrales de las 6 Nuevas Mejoras del Sistema POS Móvil:
1. Pagos Mixtos / Multimoneda ($ Efectivo + Pago Móvil Bs.)
2. Combos y Descuentos Rápidos en el Carrito (-$1, -$2, -5%, -10%)
3. Recibo Digital Elegante en Imagen (PNG) y Ticket WhatsApp
4. Kardex / Historial de Movimientos de Inventario y Entrada de Lotes
5. Directorio CRM de Clientes VIP e Historial de Compras
6. Centro de Sincronización Offline y Respaldo en 1 Toque (JSON)
"""

import json
import os
import struct
import tempfile
import unittest
from unittest.mock import MagicMock

from database import DatabaseManager
from seed_demo import seed_demo_data
from services.whatsapp_service import generar_imagen_recibo_png, mensaje_recibo_compra
from views.estadisticas_view import EstadisticasView
from views.inventario_view import InventarioView
from views.ventas_view import VentasView


class DummyPage:
    def __init__(self):
        self.overlay = []
        self.services = []
        self.dialogs = []
        self.client_storage = MagicMock()
        self.client_storage.get.return_value = []

    def update(self):
        pass

    def show_dialog(self, dlg):
        self.dialogs.append(dlg)

    def pop_dialog(self):
        if self.dialogs:
            self.dialogs.pop()

    def run_task(self, coro, *args, **kwargs):
        pass


class DummySupabaseSvc:
    def obtener_productos(self):
        return self.listar_productos()

    def listar_productos(self):
        return [
            {
                "id": 101,
                "nombre": "Serum Vitamina C",
                "descripcion": "Antioxidante facial",
                "costo_unitario": 5.0,
                "precio_venta": 15.0,
                "stock_actual": 10,
                "categoria": "Cuidado Piel",
                "imagen_url": "",
            },
            {
                "id": 102,
                "nombre": "Protector Solar SPF50",
                "descripcion": "Toque seco",
                "costo_unitario": 8.0,
                "precio_venta": 20.0,
                "stock_actual": 8,
                "categoria": "Cuidado Piel",
                "imagen_url": "",
            },
        ]

    def listar_ventas(self):
        return []


class TestNuevasMejorasPOS(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "test_pos_mejoras.db")
        self.db = DatabaseManager(db_path=self.db_path)
        seed_demo_data(db_path=self.db_path)
        self.page = DummyPage()
        self.supa = DummySupabaseSvc()

    def tearDown(self):
        self.tmp_dir.cleanup()

    # =========================================================================
    # 1 & 2. DESCUENTOS RÁPIDOS Y PAGOS MIXTOS EN VENTAS_VIEW
    # =========================================================================

    def test_descuentos_rapidos_y_pagos_mixtos(self):
        vista = VentasView(
            page=self.page,
            supabase_svc=self.supa,
            obtener_tasa_fn=lambda: 50.0,
        )
        vista.build()

        # Agregar 2 unidades de $15.00 = $30.00 subtotal
        prod = vista.productos[0]
        vista._agregar_al_carrito(prod)
        vista._agregar_al_carrito(prod)

        sub, desc, tot_usd, tot_bs, ef_usd, rest_usd, rest_bs = vista._calcular_totales_pedido()
        self.assertAlmostEqual(sub, 30.0)
        self.assertAlmostEqual(desc, 0.0)
        self.assertAlmostEqual(tot_usd, 30.0)
        self.assertAlmostEqual(tot_bs, 1500.0)

        # Aplicar descuento porcentual del 10% (-$3.00 -> Total $27.00)
        vista._fijar_descuento("PCT", 10.0)
        sub, desc, tot_usd, tot_bs, ef_usd, rest_usd, rest_bs = vista._calcular_totales_pedido()
        self.assertAlmostEqual(desc, 3.0)
        self.assertAlmostEqual(tot_usd, 27.0)
        self.assertAlmostEqual(tot_bs, 1350.0)

        # Aplicar pago mixto: Cliente entrega $10.00 en efectivo USD -> Restan $17.00 (850.00 Bs.)
        vista._fijar_abono_efectivo(10.0)
        sub, desc, tot_usd, tot_bs, ef_usd, rest_usd, rest_bs = vista._calcular_totales_pedido()
        self.assertAlmostEqual(ef_usd, 10.0)
        self.assertAlmostEqual(rest_usd, 17.0)
        self.assertAlmostEqual(rest_bs, 850.0)

        # Verificar semáforo de Pago Móvil comparando contra el saldo restante en Bs. (850.00 Bs.)
        vista.monto_comprobante_bs = 850.0
        vista._evaluar_estado_pago(banco="0134 - Banesco", es_valido=True)
        self.assertIn("VERIFICADO", vista.txt_estado_ia.value.upper())

    # =========================================================================
    # 3. RECIBO DIGITAL EN IMAGEN (PNG) Y TICKET WHATSAPP
    # =========================================================================

    def test_recibo_digital_png_y_whatsapp(self):
        items = [
            {"nombre": "Serum Vitamina C", "cantidad": 2, "precio_unitario": 15.0},
            {"nombre": "Protector Solar SPF50", "cantidad": 1, "precio_unitario": 20.0},
        ]
        msg = mensaje_recibo_compra(
            orden_id="0042",
            items=items,
            total_usd=47.0,
            tasa_bcv=50.0,
            cliente_nombre="María Pérez",
            delivery_usd=2.0,
            descuento_usd=5.0,
            abono_efectivo_usd=20.0,
            referencia="984512",
            banco="0134 - Banesco",
        )
        self.assertIn("NOTA DE ENTREGA DIGITAL", msg)
        self.assertIn("María Pérez", msg)
        self.assertIn("$20.00", msg)
        self.assertIn("984512", msg)

        ruta_generada = generar_imagen_recibo_png(
            orden_id="0042",
            items=items,
            total_usd=47.0,
            tasa_bcv=50.0,
            cliente_nombre="María Pérez",
            delivery_usd=2.0,
            descuento_usd=5.0,
            abono_efectivo_usd=20.0,
            referencia="984512",
            banco="0134 - Banesco",
            directorio_salida=self.tmp_dir.name,
        )
        self.assertTrue(os.path.exists(ruta_generada))
        with open(ruta_generada, "rb") as f_png:
            cabecera_png = f_png.read(24)
            self.assertTrue(cabecera_png.startswith(b"\x89PNG\r\n\x1a\n"))
            ancho, alto = struct.unpack(">II", cabecera_png[16:24])
            self.assertEqual(ancho, 600)
            self.assertGreaterEqual(alto, 500)

    # =========================================================================
    # 4. KARDEX DE INVENTARIO Y ENTRADA DE LOTES
    # =========================================================================

    def test_kardex_movimientos_inventario(self):
        productos, _ = self.db.listar_productos(filtro="", limit=100, offset=0)
        self.assertGreater(len(productos), 0)
        p0 = productos[0]
        pid = int(p0["id"])
        stock_ini = int(p0["stock_actual"])

        # Registrar movimiento de entrada de lote en Kardex
        mid = self.db.registrar_movimiento_inventario(
            producto_id=pid,
            producto_nombre=p0["nombre"],
            tipo_movimiento="ENTRADA_LOTE",
            cantidad=15,
            stock_anterior=stock_ini,
            stock_nuevo=stock_ini + 15,
            costo_unitario=6.5,
            nota="Factura #A-100 Distribuidora",
        )
        self.assertGreater(mid, 0)

        movimientos = self.db.obtener_movimientos_inventario(limite=10, producto_id=pid)
        self.assertEqual(len(movimientos), 1)
        self.assertEqual(movimientos[0]["tipo_movimiento"], "ENTRADA_LOTE")
        self.assertEqual(movimientos[0]["cantidad"], 15)
        self.assertEqual(movimientos[0]["stock_nuevo"], stock_ini + 15)
        self.assertIn("Factura #A-100", movimientos[0]["nota"])

        # Verificar apertura del modal Kardex y Entrada de Lote en InventarioView
        vista_inv = InventarioView(
            page=self.page,
            db=self.db,
            supabase_svc=None,
            obtener_tasa_fn=lambda: 50.0,
        )
        vista_inv.build()
        vista_inv._abrir_modal_kardex()
        self.assertGreater(len(self.page.dialogs), 0)
        self.page.pop_dialog()

        vista_inv._abrir_modal_entrada_lote(p0)
        self.assertGreater(len(self.page.dialogs), 0)
        self.page.pop_dialog()

    # =========================================================================
    # 5. DIRECTORIO CRM DE CLIENTES VIP
    # =========================================================================

    def test_ranking_clientes_vip_crm(self):
        ventas_demo = [
            {
                "id": 1,
                "cliente_nombre": "Ana Gómez",
                "cliente_telefono": "04141112233",
                "total_venta": 45.0,
                "fecha_hora": "2026-11-01 10:00:00",
            },
            {
                "id": 2,
                "cliente_nombre": "Carlos Rivas",
                "cliente_telefono": "04129998877",
                "total_venta": 120.0,
                "fecha_hora": "2026-11-02 11:30:00",
            },
            {
                "id": 3,
                "cliente_nombre": "Ana Gómez",
                "cliente_telefono": "04141112233",
                "total_venta": 95.0,
                "fecha_hora": "2026-11-02 15:45:00",
            },
        ]
        ranking = self.db.obtener_ranking_clientes_vip(ventas_externas=ventas_demo, limite=10)
        self.assertEqual(len(ranking), 2)
        # Ana Gómez tiene $45 + $95 = $140 (2 pedidos), por encima de Carlos Rivas ($120)
        self.assertEqual(ranking[0]["nombre"], "Ana Gómez")
        self.assertAlmostEqual(ranking[0]["total_usd"], 140.0)
        self.assertEqual(ranking[0]["total_pedidos"], 2)
        self.assertAlmostEqual(ranking[0]["ticket_promedio_usd"], 70.0)

        vista_est = EstadisticasView(
            page=self.page,
            db=self.db,
            supabase_svc=None,
            obtener_tasa_fn=lambda: 50.0,
        )
        vista_est.build()
        vista_est.ventas_historial = ventas_demo
        vista_est._abrir_modal_clientes_vip()
        self.assertGreater(len(self.page.dialogs), 0)
        self.page.pop_dialog()

    # =========================================================================
    # 6. RESPALDO LOCAL EN 1 TOQUE (JSON)
    # =========================================================================

    def test_exportar_respaldo_json(self):
        ruta_json = os.path.join(self.tmp_dir.name, "backup_pos.json")
        res = self.db.exportar_respaldo_json(ruta_destino=ruta_json)
        self.assertTrue(res["ok"])
        self.assertTrue(os.path.exists(ruta_json))
        self.assertGreater(res["total_registros"], 0)

        with open(ruta_json, "r", encoding="utf-8") as f:
            payload = json.load(f)

        self.assertIn("resumen", payload)
        self.assertIn("productos", payload)
        self.assertIn("movimientos_inventario", payload)

    # =========================================================================
    # 7. ACCESIBILIDAD Y HERRAMIENTAS PARA ADULTOS (58+ AÑOS):
    #    Letra Grande Aa+, Calculadora BCV, Mi Pago Móvil, Guía Rápida y Anular Venta
    # =========================================================================

    def test_modo_lectura_comoda_letra_grande_idempotente(self):
        import flet as ft
        from views.ui_helpers import (
            alternar_modo_comodo,
            aplicar_escala_accesibilidad,
            es_modo_comodo,
        )

        txt_titulo = ft.Text("Producto Prueba", size=13, color="#0F172A")
        txt_sub = ft.Text("650.00 Bs.", size=11, color="#64748B")
        tf_input = ft.TextField(value="10", text_size=14)
        contenedor = ft.Container(content=ft.Column(controls=[txt_titulo, txt_sub, tf_input]))

        # Activar Modo Lectura Cómoda (+3pt y mayor contraste)
        aplicar_escala_accesibilidad(contenedor, activar=True, delta=3)
        self.assertEqual(txt_titulo.size, 16)
        self.assertEqual(txt_sub.size, 14)
        self.assertEqual(txt_sub.color, "#1E293B")
        self.assertEqual(tf_input.text_size, 17)

        # Llamar por segunda vez con activar=True debe ser 100% idempotente (no seguir sumando)
        aplicar_escala_accesibilidad(contenedor, activar=True, delta=3)
        self.assertEqual(txt_titulo.size, 16)
        self.assertEqual(txt_sub.size, 14)

        # Desactivar restaura los tamaños y colores originales
        aplicar_escala_accesibilidad(contenedor, activar=False, delta=3)
        self.assertEqual(txt_titulo.size, 13)
        self.assertEqual(txt_sub.size, 11)
        self.assertEqual(txt_sub.color, "#64748B")
        self.assertEqual(tf_input.text_size, 14)

        # Verificar toggle en página
        estado1 = alternar_modo_comodo(self.page, contenedor)
        self.assertTrue(estado1)
        self.assertTrue(es_modo_comodo(self.page))
        estado2 = alternar_modo_comodo(self.page, contenedor)
        self.assertFalse(estado2)

    def test_calculadora_bcv_mi_pago_movil_y_guia_rapida(self):
        from views.ui_helpers import (
            abrir_calculadora_bcv,
            abrir_guia_rapida,
            abrir_modal_mi_pago_movil,
        )

        abrir_calculadora_bcv(self.page, tasa_bcv=50.0)
        self.assertGreater(len(self.page.dialogs), 0)
        dlg_calc = self.page.dialogs[-1]
        self.assertIn("Calculadora Rápida BCV", dlg_calc.title.controls[1].controls[0].value)
        self.page.pop_dialog()

        abrir_modal_mi_pago_movil(self.page, supabase_svc=None, tasa_bcv=50.0)
        self.assertGreater(len(self.page.dialogs), 0)
        dlg_pm = self.page.dialogs[-1]
        self.assertIn("Mis Datos de Pago Móvil", dlg_pm.title.controls[1].value)
        self.page.pop_dialog()

        abrir_guia_rapida(self.page)
        self.assertGreater(len(self.page.dialogs), 0)
        dlg_guia = self.page.dialogs[-1]
        self.assertIn("Guía Rápida Paso a Paso", dlg_guia.title.controls[1].value)
        self.page.pop_dialog()

    def test_anular_venta_devuelve_stock_y_registra_kardex(self):
        # Asegurar stock inicial en un producto local
        productos, _ = self.db.listar_productos(filtro="", limit=10, offset=0)
        p0 = productos[0]
        pid = int(p0["id"])
        self.db.actualizar_producto(
            producto_id=pid,
            codigo_barras=p0["codigo_barras"],
            nombre=p0["nombre"],
            descripcion=p0.get("descripcion") or "",
            precio_costo=float(p0.get("precio_costo", 0.0)),
            precio_venta=float(p0["precio_venta"]),
            stock_actual=20,
            stock_minimo=5,
        )

        # Registrar una venta local de 3 unidades
        ticket = self.db.procesar_venta(
            items_carrito=[
                {
                    "producto_id": pid,
                    "cantidad": 3,
                    "precio_unitario": float(p0["precio_venta"]),
                }
            ],
            metodo_pago="Pago Móvil",
            cliente_nombre="Elena Madre",
            cliente_telefono="04145556677",
        )
        vid = int(ticket["venta_id"])

        # El stock debe haber bajado de 20 a 17
        prods_post_venta, _ = self.db.listar_productos(filtro=p0["codigo_barras"], limit=1, offset=0)
        self.assertEqual(int(prods_post_venta[0]["stock_actual"]), 17)

        # Anular la venta por error de cobro
        self.db.anular_venta(vid, "Error al marcar cantidad")

        # 1. El stock debe haber regresado exactamente a 20
        prods_post_anul, _ = self.db.listar_productos(filtro=p0["codigo_barras"], limit=1, offset=0)
        self.assertEqual(int(prods_post_anul[0]["stock_actual"]), 20)

        # 2. El Kardex debe haber registrado la entrada por devolución de anulación
        movs = self.db.obtener_movimientos_inventario(limite=5, producto_id=pid)
        self.assertGreater(len(movs), 0)
        self.assertEqual(movs[0]["tipo_movimiento"], "ENTRADA")
        self.assertEqual(int(movs[0]["cantidad"]), 3)
        self.assertEqual(int(movs[0]["stock_nuevo"]), 20)
        self.assertIn("Devolución por anulación", movs[0]["nota"])

    def test_compartir_estado_whatsapp_con_imagen_y_texto(self):
        import time
        from services.whatsapp_service import (
            compartir_en_estado_whatsapp,
            descargar_imagen_producto_cache,
        )

        # Crear una imagen local simulando la foto de un producto de Supabase (100% puro Python sin PIL)
        ruta_foto_test = os.path.join(self.tmp_dir.name, "Protector_solar.jpeg")
        with open(ruta_foto_test, "wb") as f_img:
            f_img.write(b"\xff\xd8\xff\xe0" + b"\x00" * 128 + b"\xff\xd9")

        ruta_cache = descargar_imagen_producto_cache(ruta_foto_test, directorio_cache=self.tmp_dir.name)
        self.assertEqual(ruta_cache, os.path.abspath(ruta_foto_test))
        self.assertTrue(os.path.exists(ruta_cache))

        # Capturar las tareas despachadas en page.run_task
        tareas_ejecutadas = []
        self.page.run_task = lambda fn, *a, **kw: tareas_ejecutadas.append((fn, a, kw))

        texto_ia = "🌸 ¡Oferta del Día! Protector Solar 60+ a solo $10.00 (8,873.00 Bs.) ✨"
        compartir_en_estado_whatsapp(
            page=self.page,
            texto=texto_ia,
            imagen_url=ruta_foto_test,
        )
        # Esperar brevemente al hilo de preparación de imagen (< 0.2s)
        for _ in range(20):
            if any(getattr(fn, "__name__", "") == "share_files" for fn, _, _ in tareas_ejecutadas):
                break
            time.sleep(0.02)

        # Verificar que se registró ft.Share en page.services y se despachó share_files con Imagen + Texto
        self.assertIsNotNone(getattr(self.page, "_share_svc", None))
        nombres_tareas = [getattr(fn, "__name__", "") for fn, _, _ in tareas_ejecutadas]
        self.assertIn("share_files", nombres_tareas)


if __name__ == "__main__":
    unittest.main()
