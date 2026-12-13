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
# CONEXIÓN A SUPABASE (PostgreSQL)
# =============================================================================
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "").strip()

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
# CATÁLOGO OFICIAL DE LOS 11 PRODUCTOS
# =============================================================================
CATALOGO_OFICIAL = [
    {
        "id": 1,
        "codigo": "PRD-001",
        "nombre": "Protector Solar 60+ (50g)",
        "descripcion": "Protector solar FPS 60+",
        "precio_costo": 5.00,
        "precio": 10.00,
        "imagen_url": _url_imagen_producto("Protector%20solar.jpeg"),
    },
    {
        "id": 2,
        "codigo": "PRD-002",
        "nombre": "Limpiador Concentrado Maravilloso Lavanda (200ml)",
        "descripcion": "Limpiador concentrado aroma lavanda",
        "precio_costo": 2.50,
        "precio": 5.00,
        "imagen_url": _url_imagen_producto("Maravilloso.jpeg"),
    },
    {
        "id": 3,
        "codigo": "PRD-003",
        "nombre": "Jabón de Glicerina Facial (100g)",
        "descripcion": "Jabón facial de glicerina",
        "precio_costo": 2.50,
        "precio": 5.00,
        "imagen_url": _url_imagen_producto("Jabon%20glicerina.jpeg"),
    },
    {
        "id": 4,
        "codigo": "PRD-004",
        "nombre": "Kit Lavado",
        "descripcion": "Kit de lavado",
        "precio_costo": 6.00,
        "precio": 12.50,
        "imagen_url": _url_imagen_producto("Kit%20lavado.jpeg"),
    },
    {
        "id": 5,
        "codigo": "PRD-005",
        "nombre": "Kit Higiene",
        "descripcion": "Kit de higiene",
        "precio_costo": 6.00,
        "precio": 12.50,
        "imagen_url": _url_imagen_producto("Kit%20higiene.jpeg"),
    },
    {
        "id": 6,
        "codigo": "PRD-006",
        "nombre": "Mini Kit Higiene",
        "descripcion": "Kit de higiene en presentación mini",
        "precio_costo": 4.00,
        "precio": 8.00,
        "imagen_url": _url_imagen_producto("Mini%20kit.jpeg"),
    },
    {
        "id": 7,
        "codigo": "PRD-007",
        "nombre": "Champú para Niños (295ml)",
        "descripcion": "Champú infantil",
        "precio_costo": 4.50,
        "precio": 9.00,
        "imagen_url": _url_imagen_producto("Champu%20infante.jpeg"),
    },
    {
        "id": 8,
        "codigo": "PRD-008",
        "nombre": "Jabón / Gel Íntimo (295ml)",
        "descripcion": "Jabón o gel de higiene íntima",
        "precio_costo": 4.50,
        "precio": 9.00,
        "imagen_url": _url_imagen_producto("Gel%20intimo.jpeg"),
    },
    {
        "id": 9,
        "codigo": "PRD-009",
        "nombre": "Alisado Orgánico (295ml)",
        "descripcion": "Tratamiento de alisado orgánico",
        "precio_costo": 10.00,
        "precio": 20.00,
        "imagen_url": _url_imagen_producto("Alisado%20organico.jpeg"),
    },
    {
        "id": 10,
        "codigo": "PRD-010",
        "nombre": "Acondicionador (295ml)",
        "descripcion": "Acondicionador capilar",
        "precio_costo": 4.50,
        "precio": 9.00,
        "imagen_url": _url_imagen_producto("Acondicionador.jpeg"),
    },
    {
        "id": 11,
        "codigo": "PRD-011",
        "nombre": "Crema Hidratante Corporal (Field Peony / Oriental Rouge 295ml)",
        "descripcion": "Crema hidratante corporal",
        "precio_costo": 5.00,
        "precio": 10.00,
        "imagen_url": _url_imagen_producto("Crema%20hidratante.jpeg"),
    },
]