"""
Prueba Unitaria Cronometrada: Política Fail-Fast y Mitigación 503 en Gemini
(tests/test_gemini_fail_fast.py)
============================================================================
Certifica que ante saturación (HTTP 503 UNAVAILABLE o timeouts) en Google Gemini:
1. Se aplica timeout estricto de 3.5s por llamada.
2. La cascada está acotada a máximo 2 modelos con pausa de 1.0s.
3. El tiempo total hasta entregar el fallback es ESTRICTAMENTE < 5.0 segundos.
"""

import os
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from services import gemini_service


class TestGeminiFailFast(unittest.TestCase):
    """Verificación de tiempo de respuesta y conmutación rápida ante fallos 503/timeout."""

    def test_fallo_503_simulado_cronometrado(self):
        """Simula error 503 en ambos modelos y mide que la respuesta fallback tarde < 5.0s."""
        intentos = []

        def mock_generate_content(*args, **kwargs):
            modelo = kwargs.get("model", "desconocido")
            intentos.append(modelo)
            # Simula respuesta de error 503 inmediata del servidor de Google
            time.sleep(0.05)
            raise RuntimeError("503 UNAVAILABLE: The model is currently experiencing high demand.")

        with patch.object(gemini_service, "_obtener_cliente") as mock_cli:
            mock_client_instance = MagicMock()
            mock_client_instance.models.generate_content.side_effect = mock_generate_content
            mock_cli.return_value = mock_client_instance

            inicio = time.time()
            resumen = gemini_service.generar_resumen_cierre(
                total_usd=280.00,
                total_bs=248444.00,
                cantidad_ventas=9,
                top_producto="Shampoo de Romero",
                apartados_pendientes=3,
                meta_diaria=370.00,
            )
            duracion = time.time() - inicio

            print(f"\n[CRONÓMETRO 503] Duración total: {duracion:.3f} segundos.")
            print(f"[CRONÓMETRO 503] Modelos intentados: {intentos}")

            # 1. Certificar que el tiempo es menor a 5.0 segundos
            self.assertLess(duracion, 5.0, f"La llamada tardó {duracion:.2f}s, debe ser < 5.0s.")

            # 2. Certificar que se intentaron máximo 2 modelos (gemini-2.5-flash y gemini-2.0-flash)
            self.assertLessEqual(len(intentos), 2, "La cascada no debe superar 2 intentos.")
            self.assertEqual(intentos, gemini_service.MODELOS_PRIORITARIOS)

            # 3. Certificar que hubo una pausa de al menos 1.0s entre los 2 intentos
            self.assertGreaterEqual(duracion, 1.0, "Debe pausar 1.0s antes del segundo intento.")

            # 4. Certificar que se entregó el fallback estructurado sin errores
            self.assertIsNotNone(resumen)
            self.assertIn("280.00", resumen)
            self.assertIn("Shampoo de Romero", resumen)

    def test_timeout_simulado_cronometrado(self):
        """Simula una llamada que agota el tiempo (3.5s) y verifica aborto inmediato < 5.0s."""
        intentos = []

        def mock_generate_timeout(*args, **kwargs):
            modelo = kwargs.get("model", "desconocido")
            intentos.append(modelo)
            # Simula timeout de 3.5 segundos en el socket
            time.sleep(3.5)
            raise RuntimeError("DeadlineExceeded: Socket timeout after 3500ms")

        with patch.object(gemini_service, "_obtener_cliente") as mock_cli:
            mock_client_instance = MagicMock()
            mock_client_instance.models.generate_content.side_effect = mock_generate_timeout
            mock_cli.return_value = mock_client_instance

            inicio = time.time()
            resumen = gemini_service.generar_resumen_cierre(
                total_usd=150.00,
                total_bs=133095.00,
                cantidad_ventas=5,
                top_producto="Crema Facial",
                apartados_pendientes=1,
                meta_diaria=370.00,
            )
            duracion = time.time() - inicio

            print(f"\n[CRONÓMETRO TIMEOUT] Duración total: {duracion:.3f} segundos.")
            print(f"[CRONÓMETRO TIMEOUT] Modelos intentados: {intentos}")

            # 1. Certificar que el tiempo es menor a 5.0 segundos
            self.assertLess(duracion, 5.0, f"La llamada tardó {duracion:.2f}s, debe ser < 5.0s.")

            # 2. Tras un timeout largo en el intento 1, no debe hacer reintento para no desbordar 5s
            self.assertEqual(len(intentos), 1, "Si el intento 1 consumió 3.5s, debe abortar inmediatamente.")

            # 3. Fallback válido
            self.assertIsNotNone(resumen)
            self.assertIn("150.00", resumen)


if __name__ == "__main__":
    unittest.main()