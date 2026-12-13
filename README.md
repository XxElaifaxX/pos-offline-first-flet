# 🛒 Sistema POS Móvil Offline-First (Flet + SQLite + Supabase + Gemini AI)

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flet](https://img.shields.io/badge/Flet-1.0.4-02569B?logo=flutter&logoColor=white)](https://flet.dev/)
[![SQLite](https://img.shields.io/badge/SQLite-Offline--First-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Supabase](https://img.shields.io/badge/Supabase-PostgreSQL-3ECF8E?logo=supabase&logoColor=white)](https://supabase.com/)
[![Google Gemini](https://img.shields.io/badge/Gemini_AI-Vision_%26_Copy-4285F4?logo=google&logoColor=white)](https://ai.google.dev/)

Aplicación de Punto de Venta (POS) móvil multiplataforma diseñada bajo arquitectura **Offline-First** para comercios con ventas online, entregas a domicilio y cobros multimoneda (USD / Bs.).

Resuelve el problema operativo de gestionar inventario, pagos móviles, tasa cambiaria diaria y pedidos desde un dispositivo móvil incluso ante caídas de conectividad, garantizando continuidad operativa local en **SQLite** con sincronización hacia **Supabase (PostgreSQL)** y verificación asistida por **IA + motor determinista offline**.

---

## 🛠️ Stack Tecnológico

| Capa | Tecnología | Uso principal |
| :--- | :--- | :--- |
| **UI Multiplataforma / Android APK** | `Flet 1.0.4` (Flutter/Python) | Interfaz táctil Material Design 3 optimizada para smartphones y compilación a APK (`pyproject.toml`). |
| **Persistencia Local (Offline-First)** | `SQLite 3` (`database.py`) | Fuente única de verdad local (ventas, inventario, Kardex, apartados, clientes y metas) con índices optimizados. |
| **Sincronización en la Nube** | `Supabase` (PostgreSQL + Storage) | Respaldo y sincronización remota de catálogo, ventas, apartados y configuración. |
| **Inteligencia Artificial** | `Google GenAI` (`google-genai`) | Lectura visual de comprobantes bancarios con política *fail-fast*, búsqueda semántica de productos, copys promocionales y resumen de cierre. |
| **Motor Determinista Offline** | Regex + Catálogo SUDEBAN (`ocr_local_service.py`) | Relevo automático sin internet para validar SMS/comprobantes de Pago Móvil, detectar fraude y armar pedidos desde texto de WhatsApp. |
| **Tasa Multimoneda** | `services/bcv_service.py` / `tasa_bcv.py` | Consulta en cascada y caché local de la tasa oficial USD/Bs. del BCV sin bloquear el hilo de interfaz. |
| **Automatización y Exportación** | WhatsApp Deep Links + CSV/TXT nativo | Envío de datos de pago, listas de precios, recibos digitales y reportes de cierre sin dependencias pesadas de escritorio. |
| **Calidad y Auditoría** | `unittest` + AST + `py_compile` | Suite automatizada de auditoría pre-build APK, integridad de base de datos, *fail-fast* de IA y rendimiento móvil. |

---

## ✨ Características Principales

- **Operación Híbrida Offline-First:** Todas las operaciones (ventas, control de stock, Kardex, apartados y consultas) funcionan localmente en SQLite y se sincronizan en segundo plano con Supabase cuando hay conexión disponible.
- **Cálculo Multimoneda Automático (USD / Bs.):** Conversión en tiempo real usando la tasa oficial del BCV con sincronización asíncrona, caché local y soporte de ajuste manual.
- **Pagos Mixtos y Control Anti-Fraude:**
  - Combinación de métodos de pago (Efectivo USD, Pago Móvil Bs., Efectivo Bs., Transferencia y Punto de Venta) con cálculo automático de vueltos.
  - Verificación de referencias bancarias únicas para evitar cobros duplicados.
  - Análisis híbrido de comprobantes: **Gemini Vision** con timeout estricto (*fail-fast*) y conmutación transparente a motor determinista offline con catálogo de bancos SUDEBAN.
- **Gestión Completa de Inventario y Kardex:** Control de stock actual/mínimo, registro de entradas de lotes, historial auditable de movimientos (`ENTRADA`, `SALIDA`, `AJUSTE`, `VENTA`) y caché optimizado de imágenes.
- **Apartados, Entregas y Metas de Venta:** Seguimiento de abonos parciales, liberación automática de apartados vencidos (+7 días) con restitución de stock y termómetro visual de meta diaria/mensual.
- **Automatización Comercial por WhatsApp:** Generación de lista de precios del día ($ y Bs.), datos de Pago Móvil en un toque, avisos de despacho, copys promocionales con IA y auto-armado de pedidos a partir de mensajes de clientes.
- **Auditoría y Pruebas Automatizadas:** Suite integral en `tests/` que verifica compilación AST, ausencia de librerías incompatibles con Android, resiliencia de IA y flujos críticos de caja.

---

## 🏗️ Arquitectura del Proyecto

```text
pos-offline-first-flet/
├── main.py                      # Punto de entrada Flet, navegación móvil, cabecera BCV y estado Online/Offline
├── config.py                    # Variables de entorno (python-dotenv), constantes de negocio y catálogo base
├── database.py                  # Gestor SQLite (esquema relacional, migraciones, índices, Kardex y ventas)
├── pyproject.toml               # Metadatos y configuración de empaquetado Android APK (Flet Build)
├── requirements.txt             # Dependencias reales de Python
├── .env.example                 # Plantilla documentada de variables de entorno
├── assets/
│   ├── placeholder.png          # Imagen de respaldo para productos sin fotografía
│   ├── cache_productos/         # Caché local de imágenes de catálogo (ignorado en Git)
│   └── cache_promos/            # Caché temporal de promociones (ignorado en Git)
├── views/                       # Capa de presentación (UI táctil Material 3 en Flet)
│   ├── ventas_view.py           # Catálogo táctil, carrito, checkout multimoneda y verificador de comprobantes
│   ├── inventario_view.py       # Gestión de productos, stock, Kardex y promociones con IA
│   ├── apartados_view.py        # Control de apartados, abonos, vencimientos y recordatorios WhatsApp
│   ├── estadisticas_view.py     # Métricas comerciales, historial de tickets, CRM VIP y cierre de jornada
│   ├── corte_caja_view.py       # Panel gerencial de corte diario y análisis ejecutivo con IA
│   ├── configuracion_view.py    # Parámetros del comercio, moneda y datos de pago
│   └── ui_helpers.py            # Design system Fintech, accesibilidad, modales y componentes reutilizables
├── services/                    # Capa de servicios externos y motores de dominio
│   ├── supabase_service.py      # Singleton CRUD y sincronización con Supabase (degradación segura offline)
│   ├── gemini_service.py        # Integración Google Gemini con política fail-fast y fallbacks locales
│   ├── ocr_local_service.py     # Motor nativo determinista SUDEBAN y parser de pedidos/pagos WhatsApp
│   ├── bcv_service.py           # Sincronización asíncrona y caché local de tasa oficial BCV
│   ├── tasa_bcv.py              # Consulta en cascada de tasa BCV con respaldo secundario
│   ├── whatsapp_service.py      # Deep links nativos Android (whatsapp://) y fallback web
│   ├── whatsapp.py              # Utilidades de normalización de teléfonos y enlaces wa.me
│   └── exportaciones.py         # Generación nativa ligera de reportes CSV/TXT sin librerías de PC
└── tests/                       # Suite de pruebas unitarias, integración y auditoría pre-compilación
    ├── audit_prebuild.py        # Auditoría integral pre-APK (sintaxis AST, imports, resiliencia, UI)
    ├── full_runtime_audit.py    # Pruebas end-to-end del flujo de ventas, apartados y reportes
    ├── test_android_mobile_adaptation.py
    ├── test_comprobante_hibrido_nativo.py
    ├── test_gemini_fail_fast.py
    ├── test_mobile_performance_and_integrity.py
    ├── test_nuevas_mejoras_pos.py
    └── test_ocr_local_service.py
```

---

## 🚀 Instalación y Ejecución

### 1. Clonar el repositorio

```bash
git clone https://github.com/XxElaifaxX/pos-offline-first-flet.git
cd pos-offline-first-flet
```

### 2. Crear y activar un entorno virtual

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Instalar dependencias

```bash
pip install -r requirements.txt
```

### 4. Configurar variables de entorno

Copia la plantilla `.env.example` a `.env` y completa tus credenciales:

```bash
cp .env.example .env
```

Variables disponibles en `.env`:
- `SUPABASE_URL` y `SUPABASE_KEY`: *(Opcionales)* Credenciales de tu proyecto en Supabase. Si se dejan vacías, la aplicación arranca y opera en modo **100% offline con SQLite**.
- `GEMINI_API_KEY`: *(Opcional)* Clave de Google AI Studio para lectura visual de comprobantes, búsqueda semántica y generación de textos. Si no se configura, el sistema utiliza los fallbacks locales y el motor determinista SUDEBAN.
- `NOMBRE_COMERCIO`, `PAGO_MOVIL_BANCO`, `PAGO_MOVIL_CEDULA`, `PAGO_MOVIL_TELEFONO`: Datos comerciales y bancarios predeterminados (también editables desde la app).

### 5. Ejecutar la aplicación

```bash
python main.py
```

### 6. Ejecutar la suite de pruebas y auditoría

```bash
python -m unittest discover -s tests -v
```

---

## 📸 Capturas de Pantalla

> *Espacio reservado para capturas de la aplicación en funcionamiento.*

| Catálogo y Ventas | Checkout Multimoneda & IA | Inventario & Kardex | Reportes y Cierre |
| :---: | :---: | :---: | :---: |
| ![Ventas](docs/screenshots/ventas.png) | ![Checkout](docs/screenshots/checkout.png) | ![Inventario](docs/screenshots/inventario.png) | ![Reportes](docs/screenshots/reportes.png) |

---

## 📄 Licencia

Proyecto desarrollado para portafolio profesional. Libre para fines educativos y de evaluación técnica.
