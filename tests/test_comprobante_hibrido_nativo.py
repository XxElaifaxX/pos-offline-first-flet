"""
Suite de Pruebas Integrales: Comprobante de Pago Híbrido (IA + OCR Local + Motor Nativo SUDEBAN)
(tests/test_comprobante_hibrido_nativo.py)
================================================================================================
Certifica:
1. Extracción con Gemini Vision normalizando montos venezolanos ("7.100,00" -> 7100.0) y bancos SUDEBAN.
2. Extracción 100% nativa en Android (sin IA ni Tesseract) mediante metadatos PNG/nombre de archivo.
3. Analizador nativo offline de SMS/WhatsApp de Pago Móvil (procesar_texto_comprobante) para todos los bancos.
4. Selector interactivo de los 25 bancos SUDEBAN y cálculo en vivo de vuelto en VentasView.
"""

import io
import json
import os
import struct
import sys
import unittest
import zlib
from unittest.mock import MagicMock, patch

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from services import gemini_service
from services.ocr_local_service import (
    BANCOS_PRINCIPALES,
    BANCOS_VENEZUELA,
    detectar_banco,
    detectar_codigo_banco,
    extraer_datos_nativos_imagen,
    limpiar_monto_bs,
    obtener_catalogo_bancos,
    procesar_texto_comprobante,
)
from views.ventas_view import VentasView


class TestComprobanteHibridoNativo(unittest.TestCase):
    """Pruebas exhaustivas del motor de comprobantes con IA y alternativas nativas móviles."""

    def test_1_normalizacion_monto_venezolano_y_bancos_sudeban(self):
        """Verifica que limpiar_monto_bs y el catálogo de 25 bancos SUDEBAN funcionen sin fallos."""
        self.assertAlmostEqual(limpiar_monto_bs("7.100,00"), 7100.00)
        self.assertAlmostEqual(limpiar_monto_bs("Bs. 1.250,50"), 1250.50)
        self.assertAlmostEqual(limpiar_monto_bs("887,30"), 887.30)
        self.assertAlmostEqual(limpiar_monto_bs(1500.75), 1500.75)

        catalogo = obtener_catalogo_bancos()
        self.assertEqual(len(catalogo), 25)
        self.assertEqual(detectar_banco("Pago Movil 0102 BDV"), "Banco de Venezuela")
        self.assertEqual(detectar_codigo_banco("Banesco Banco Universal"), "0134")
        self.assertEqual(detectar_codigo_banco("0172 - Bancamiga"), "0172")

    def test_2_gemini_vision_normaliza_monto_string_y_codigo_banco(self):
        """Simula respuesta JSON de Gemini Vision con monto en formato '7.100,00' y banco."""
        fake_resp = MagicMock()
        fake_resp.text = json.dumps({
            "referencia": "0045891234",
            "monto_bs": "7.100,00",
            "banco_origen": "0134 Banesco",
            "fecha": "02/11/2026",
            "telefono": "04141234567",
        })

        with patch.object(gemini_service, "_obtener_cliente"), patch.object(
            gemini_service, "_generar_contenido", return_value=fake_resp
        ):
            res = gemini_service.analizar_comprobante(imagen_bytes=b"\x89PNG\r\n\x1a\nvalid")
            self.assertTrue(res["es_comprobante_valido"])
            self.assertEqual(res["metodo"], "Gemini AI")
            self.assertEqual(res["referencia"], "891234")
            self.assertAlmostEqual(res["monto_bs"], 7100.00)
            self.assertEqual(res["banco"], "Banesco")
            self.assertEqual(res["codigo_banco"], "0134")

    def test_3_alternativa_nativa_android_metadatos_imagen_sin_ia(self):
        """En Android (sin IA ni PIL), extrae datos nativamente desde metadatos PNG del comprobante."""
        def _chunk(t, d):
            return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

        ihdr = struct.pack(">IIBBBBB", 10, 10, 8, 2, 0, 0, 0)
        txt_chunk = b"Description\x00Comprobante Pago Movil 0102 Banco de Venezuela Ref: 00987654 Monto: Bs. 1.774,60 Telf: 0412-9876543"
        idat = zlib.compress(b"\x00" + b"\xff" * 30) * 10
        png_bytes = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"tEXt", txt_chunk) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")

        with patch.object(
            gemini_service,
            "_obtener_cliente",
            side_effect=RuntimeError("Sin conexión a Internet"),
        ):
            res = gemini_service.analizar_comprobante(imagen_bytes=png_bytes)
            self.assertTrue(res["es_comprobante_valido"])
            self.assertIn("Nativo", res["metodo"])
            self.assertEqual(res["referencia"], "987654")
            self.assertAlmostEqual(res["monto_bs"], 1774.60)
            self.assertEqual(res["banco"], "Banco de Venezuela")
            self.assertEqual(res["codigo_banco"], "0102")
            self.assertEqual(res["telefono"], "04129876543")

    def test_4_analizador_nativo_sms_whatsapp_multibanco(self):
        """Prueba el motor nativo 100% offline con textos reales de SMS y WhatsApp de bancos venezolanos."""
        casos = [
            (
                "BDV Pago Movil recibido del 0414-5556677 por Bs. 887,30 Ref: 00543219",
                "Banco de Venezuela",
                "0102",
                "543219",
                887.30,
                "04145556677",
            ),
            (
                "Banesco Pago Movil exitoso. Monto: 3.549,20 Bs. Banco destino: 0134 Operacion: 129087",
                "Banesco",
                "0134",
                "129087",
                3549.20,
                None,
            ),
            (
                "Mercantil Tpago realizado por Bs 1.200,00 al telf 04241112233 Nro. Referencia 778899",
                "Banco Mercantil",
                "0105",
                "778899",
                1200.00,
                "04241112233",
            ),
            (
                "Bancamiga (0172) Pago Movil Bs. 4.500,00 Ref 654321",
                "Bancamiga",
                "0172",
                "654321",
                4500.00,
                None,
            ),
        ]

        for texto, esp_banco, esp_cod, esp_ref, esp_monto, esp_tel in casos:
            res = gemini_service.analizar_texto_pago_movil(texto)
            self.assertTrue(res["es_comprobante_valido"], f"Falló validación para: {texto}")
            self.assertEqual(res["banco"], esp_banco)
            self.assertEqual(res["codigo_banco"], esp_cod)
            self.assertEqual(res["referencia"], esp_ref)
            self.assertAlmostEqual(res["monto_bs"], esp_monto)
            if esp_tel:
                self.assertEqual(res["telefono"], esp_tel)

    def test_5_integracion_ui_ventas_view_selector_bancos_y_vuelto(self):
        """Verifica en VentasView la selección de chips SUDEBAN, cálculo de vuelto y aplicación de SMS nativo."""
        mock_page = MagicMock()
        mock_page.services = []
        mock_page.overlay = []

        mock_supa = MagicMock()
        mock_supa.obtener_productos.return_value = [
            {"id": 1, "codigo_barras": "PRD-001", "nombre": "Shampoo", "precio_venta": 10.0, "stock_actual": 5}
        ]

        vista = VentasView(
            page=mock_page,
            supabase_svc=mock_supa,
            obtener_tasa_fn=lambda: 100.0,  # 10$ = 1,000.00 Bs.
        )
        vista.build()

        # Agregar 1 producto de $10.00 (1,000.00 Bs.)
        vista._agregar_al_carrito(vista.productos[0])

        # Simular análisis nativo de un SMS por 1,500.00 Bs. (vuelto de 500.00 Bs. / $5.00)
        datos_sms = procesar_texto_comprobante(
            "Pago Movil 0134 Banesco por Bs. 1.500,00 del 04149998877 Ref: 445566"
        )
        vista._aplicar_datos_comprobante_en_ui(datos_sms)

        self.assertEqual(vista.txt_referencia.value, "445566")
        self.assertEqual(vista.codigo_banco_seleccionado, "0134")
        self.assertIn("Banesco", vista.banco_seleccionado)
        self.assertAlmostEqual(vista.monto_comprobante_bs, 1500.0)
        self.assertTrue(vista.tarjeta_estado_ia.visible)
        self.assertTrue(vista.btn_copiar_vuelto.visible)
        self.assertIn("500.00 Bs.", vista.txt_estado_ia.value)


if __name__ == "__main__":
    unittest.main()