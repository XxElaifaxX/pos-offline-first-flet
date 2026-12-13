"""
Configuración General del Sistema POS Móvil (config.py)
-------------------------------------------------------
Parámetros de conexión a Supabase, variables de entorno, constantes de negocio
y catálogo oficial de productos.
"""

import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# =============================================================================
# CONEXIÓN A SUPABASE (PostgreSQL + Auth Multi-Tenant RLS)
# =============================================================================
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "").strip()
SUPABASE_EMAIL = os.getenv("SUPABASE_EMAIL", "").strip()
SUPABASE_PASSWORD = os.getenv("SUPABASE_PASSWORD", "").strip()

# =============================================================================
# PARÁMETROS DEL NEGOCIO (100% ONLINE / DELIVERY)
# =============================================================================
NOMBRE_COMERCIO = os.getenv("NOMBRE_COMERCIO", "Sistema POS Móvil")
META_VENTAS_MENSUAL_USD = float(os.getenv("META_VENTAS_MENSUAL_USD", "365.00"))
META_VENTAS_DIARIA_USD = float(os.getenv("META_VENTAS_DIARIA_USD", "365.00"))
SIMBOLO_USD = "$"
SIMBOLO_BS = "Bs."

# Método de pago predeterminado
METODO_PAGO_MOVIL = "Pago Móvil"
METODO_EFECTIVO_USD = "Efectivo ($)"
METODO_EFECTIVO_BS = "Efectivo Bs."
METODO_TRANSFERENCIA = "Transferencia"
METODO_PUNTO = "Punto de Venta"

METODOS_PAGO = [
    METODO_PAGO_MOVIL,
    METODO_EFECTIVO_USD,
    METODO_EFECTIVO_BS,
    METODO_TRANSFERENCIA,
    METODO_PUNTO,
]

# Datos bancarios predeterminados para Pago Móvil (se pueden actualizar en .env o configuración)
PAGO_MOVIL_BANCO = os.getenv("PAGO_MOVIL_BANCO", "0102 - Banco de Venezuela")
PAGO_MOVIL_CEDULA = os.getenv("PAGO_MOVIL_CEDULA", "V-00000000")
PAGO_MOVIL_TELEFONO = os.getenv("PAGO_MOVIL_TELEFONO", "0412-0000000")

DATOS_PAGO_DEFAULT = (
    "🌸 *Datos para Pago Móvil* 🌸\n"
    f"🏦 Banco: {PAGO_MOVIL_BANCO}\n"
    f"🪪 Cédula / RIF: {PAGO_MOVIL_CEDULA}\n"
    f"📱 Teléfono: {PAGO_MOVIL_TELEFONO}\n\n"
    "Por favor envíanos el comprobante por aquí al realizar el pago. ¡Gracias! ✨"
)

# Clave de la API de Google Gemini (AI Studio)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()


def _url_imagen_producto(nombre_archivo: str) -> str:
    """Construye la URL pública en Supabase Storage solo si SUPABASE_URL está configurada."""
    if not SUPABASE_URL:
        return ""
    return f"{SUPABASE_URL.rstrip('/')}/storage/v1/object/public/productos/{nombre_archivo}"

# =============================================================================
# CATÁLOGO BASE OPCIONAL (Vacío por defecto para arranque limpio Zero-Config)
# Para poblar con productos genéricos de demostración ejecuta: python seed_demo.py
# =============================================================================
CATALOGO_OFICIAL: list = []
