"""
Pruebas Unitarias para el Motor OCR Local y Relevo de Resiliencia
(tests/test_ocr_local_service.py)
=================================================================
Verifica:
1. Mapeo y detección de códigos bancarios SUDEBAN (0102, 0134, 0105, etc.).
2. Extracción precisa de referencia (4-6 dígitos) y montos en Bolívares.
3. Arquitectura de relevo en services.gemini_service.analizar_comprobante ante fallos de red/IA.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from services import ocr_local_service, gemini_service


class TestOCRLocalService(unittest.TestCase):
    """Batería de pruebas para el motor determinista local y la arquitectura de relevo."""

    def test_mapeo_bancos_sudeban(self):
        """1. Certifica la detección de los bancos oficiales SUDEBAN por código o nombre."""
        bancos = ocr_local_service.BANCOS_VENEZUELA
        self.assertIn("0102", bancos)
        self.assertEqual(bancos["0102"], "Banco de Venezuela")
        self.assertEqual(bancos["0134"], "Banesco")
        self.assertEqual(bancos["0105"], "Banco Mercantil")
        self.assertEqual(bancos["0108"], "BBVA Provincial")
        self.assertEqual(bancos["0172"], "Bancamiga")
        self.assertEqual(bancos["0114"], "Bancaribe")

        # Detección por código enmascarado
        self.assertEqual(ocr_local_service.detectar_banco("Destino: 0102****1812"), "Banco de Venezuela")
        self.assertEqual(ocr_local_service.detectar_banco("0134 - Banesco Pago Movil"), "Banesco")
        self.assertEqual(ocr_local_service.detectar_banco("Cuenta 01051234567890123456"), "Banco Mercantil")

        # Detección por nombre comercial
        self.assertEqual(ocr_local_service.detectar_banco("Pago exitoso en Bancamiga"), "Bancamiga")
        self.assertEqual(ocr_local_service.detectar_banco("Transferencia BBVA Provincial"), "BBVA Provincial")

    def test_extraccion_referencia_y_monto(self):
        """2. Certifica la captura de últimos dígitos de referencia y parseo monetario float."""
        texto_muestra = """
        Banco de Venezuela
        Pago MóvilBDV Aprobado
        Operación: 007809567628
        Fecha: 30/10/2026 14:15
        Teléfono: 04141234567
        Monto: Bs. 7.100,00
        """
        ref_final, ref_completa = ocr_local_service.extraer_referencia(texto_muestra)
        self.assertEqual(ref_final, "567628")
        self.assertEqual(ref_completa, "007809567628")

        monto = ocr_local_service.extraer_monto_bs(texto_muestra)
        self.assertEqual(monto, 7100.0)

        # Variaciones de formatos de monto
        self.assertEqual(ocr_local_service.limpiar_monto_bs("1.250,50 Bs."), 1250.50)
        self.assertEqual(ocr_local_service.limpiar_monto_bs("350.00 VES"), 350.00)
        self.assertEqual(ocr_local_service.limpiar_monto_bs("7100,00"), 7100.00)

    def test_relevo_gemini_a_ocr_local(self):
        """3. Simula error 429 / 404 / timeout en Gemini y verifica conmutación transparente a motor nativo móvil."""
        datos_mock_local = {
            "referencia": "567628",
            "referencia_completa": "007809567628",
            "monto_bs": 7100.0,
            "banco": "Banco de Venezuela",
            "banco_origen": "Banco de Venezuela",
            "telefono": "04141234567",
            "fecha": "30/10/2026",
            "es_comprobante_valido": True,
            "metodo": "Motor Nativo Móvil (SUDEBAN)",
        }

        # Simular falla de Gemini
        with patch.object(gemini_service, "_obtener_cliente") as mock_cli:
            mock_cli.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED: Quota exceeded")

            with patch.object(
                gemini_service, "extraer_datos_nativos_imagen", return_value=datos_mock_local
            ) as mock_local:
                resultado = gemini_service.analizar_comprobante(
                    imagen_bytes=b"\x89PNG\r\n\x1a\nfakeimagebytes"
                )

                mock_local.assert_called_once()
                self.assertEqual(resultado["metodo"], "Motor Nativo Móvil (SUDEBAN)")
                self.assertEqual(resultado["referencia"], "567628")
                self.assertEqual(resultado["monto_bs"], 7100.0)
                self.assertEqual(resultado["banco"], "Banco de Venezuela")
                self.assertTrue(resultado["es_comprobante_valido"])


if __name__ == "__main__":
    unittest.main()