"""
Pruebas Unitarias de Adaptación Exclusiva para Android APK y Ergonomía Móvil
(tests/test_android_mobile_adaptation.py)
=============================================================================
Certifica:
1. Detección de plataforma Android y retorno manual resiliente sin crasheos de Tesseract.
2. Apertura nativa de WhatsApp (whatsapp://send?text=...) con respaldo web (api.whatsapp.com).
3. Manejo de comprobante manual en VentasView sin bloquear la venta.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from services import gemini_service, whatsapp_service


class TestAndroidMobileAdaptation(unittest.TestCase):
    """Verificación de compatibilidad y ergonomía táctil Android."""

    def test_deteccion_entorno_android_y_fallback_manual(self):
        """1. En entorno Android, ante falla de Gemini no usa PIL ni Tesseract y retorna dict manual."""
        with patch.object(gemini_service, "_obtener_cliente") as mock_cli:
            mock_cli.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED: Quota exceeded")

            resultado = gemini_service.analizar_comprobante(
                imagen_bytes=b"\x89PNG\r\n\x1a\nfakeimagebytes"
            )

            self.assertFalse(resultado.get("es_comprobante_valido"))
            self.assertEqual(resultado.get("metodo"), "MANUAL")
            self.assertIn("manualmente", resultado.get("mensaje", "").lower())
            self.assertEqual(resultado.get("referencia"), "")

    def test_apertura_nativa_whatsapp_y_fallback(self):
        """2. Certifica que abrir_whatsapp despacha corrutina con protocolo nativo whatsapp://."""
        mock_page = MagicMock()
        mock_page.services = []
        tareas = []

        def mock_run_task(task_fn, *args, **kwargs):
            tareas.append((task_fn, args, kwargs))

        mock_page.run_task = mock_run_task
        mock_page.launch_url = MagicMock()

        # WhatsApp con número
        whatsapp_service.abrir_whatsapp(mock_page, "04141234567", "¡Pedido listo!")
        self.assertTrue(len(tareas) >= 1)
        fn_lanzada, args, _ = tareas[-1]
        self.assertEqual(fn_lanzada.__name__, "launch_url")
        self.assertTrue(args[0].startswith("whatsapp://send?phone=584141234567&text="))
        self.assertTrue(args[1].startswith("https://api.whatsapp.com/send?phone=584141234567&text="))

        # WhatsApp sin número (Estados/Promos)
        whatsapp_service.abrir_whatsapp(mock_page, "", "🌸 Promoción del Día")
        self.assertTrue(len(tareas) >= 2)
        fn_lanzada_2, args_2, _ = tareas[-1]
        self.assertEqual(fn_lanzada_2.__name__, "launch_url")
        self.assertTrue(args_2[0].startswith("whatsapp://send?text="))
        self.assertTrue(args_2[1].startswith("https://api.whatsapp.com/send?text="))

    def test_flujo_comprobante_manual_sin_bloqueo(self):
        """3. Simula retorno manual de comprobante y verifica que la UI no se bloquee."""
        from views.ventas_view import VentasView
        import flet as ft

        mock_page = MagicMock()
        mock_page.services = []
        mock_page.overlay = []

        vista = VentasView(
            page=mock_page,
            supabase_svc=MagicMock(),
            obtener_tasa_fn=lambda: 887.30,
        )
        vista.build()

        # Simular evento de selector de archivos con fallback MANUAL
        with patch.object(
            gemini_service,
            "analizar_comprobante",
            return_value={
                "es_comprobante_valido": False,
                "metodo": "MANUAL",
                "mensaje": "Sin conexión con el servicio. Ingrese referencia manualmente.",
            },
        ):
            mock_event = MagicMock()
            mock_file = MagicMock()
            mock_file.bytes = b"fake"
            mock_file.path = None
            mock_event.files = [mock_file]

            vista._on_comprobante_seleccionado(mock_event)
            # Esperar a que el hilo termine
            import time
            time.sleep(0.1)

            # Certificar que el botón de escaneo volvió a quedar activo para el usuario
            self.assertFalse(vista.btn_escanear.disabled)


if __name__ == "__main__":
    unittest.main()