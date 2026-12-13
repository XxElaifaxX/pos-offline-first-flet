# 🛒 Sistema POS Móvil Offline-First (Flet + SQLite + Supabase + Gemini AI)

[![CI — POS Offline-First](https://github.com/XxElaifaxX/pos-offline-first-flet/actions/workflows/ci.yml/badge.svg)](https://github.com/XxElaifaxX/pos-offline-first-flet/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flet](https://img.shields.io/badge/Flet-1.0.4-02569B?logo=flutter&logoColor=white)](https://flet.dev/)
[![SQLite](https://img.shields.io/badge/SQLite-Offline--First-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Supabase](https://img.shields.io/badge/Supabase-PostgreSQL-3ECF8E?logo=supabase&logoColor=white)](https://supabase.com/)
[![Google Gemini](https://img.shields.io/badge/Gemini_AI-Vision_%26_Copy-4285F4?logo=google&logoColor=white)](https://ai.google.dev/)

Aplicación de Punto de Venta (POS) móvil multiplataforma diseñada bajo arquitectura **Offline-First** y arranque **Zero-Config** para comercios con ventas online, entregas a domicilio y cobros multimoneda (USD / Bs.).

Resuelve el problema operativo de gestionar inventario, pagos móviles, tasa cambiaria diaria y pedidos desde un dispositivo móvil incluso ante caídas totales de conectividad, garantizando continuidad operativa local en **SQLite** con sincronización hacia **Supabase (PostgreSQL)** y verificación híbrida de comprobantes asistida por **IA + motor determinista offline**.

---

## 🏗️ Arquitectura del Sistema

### Flujo Offline-First y Sincronización Híbrida

```mermaid
flowchart LR
    UI["UI Flet (Material 3)<br/>Ventas · Inventario · Apartados · Reportes"]
    ENV["Env Validator & Logger<br/>(utils/env_validator.py · logs/)"]
    DB[("SQLite Local (WAL)<br/>db_pos.db<br/>Auto-Schema Zero-Config")]
    QUEUE["Cola de Sincronización<br/>(sincronizar_ventas_pendientes)"]
    SUPA[("Supabase Cloud<br/>PostgreSQL + Storage + RLS")]
    BCV["Servicio Tasa BCV<br/>(Cascada + Caché JSON)"]

    ENV -.->|Diagnóstico al arranque| UI
    UI <-->|Lectura/Escritura inmediata| DB
    UI -->|Sin conexión| QUEUE
    QUEUE -->|Al restaurar red| SUPA
    DB <-->|Sync bidireccional| SUPA
    BCV -->|Asíncrono en hilo daemon| UI
```

### Fallback Híbrido de Comprobantes (OCR & Anti-Fraude)

```mermaid
flowchart TD
    IN["Entrada de Comprobante<br/>(Captura de pantalla o SMS/WhatsApp)"]
    CHECK{"¿GEMINI_API_KEY activa<br/>y respuesta < 3.5s?"}
    GEM["Google Gemini Vision<br/>(gemini-3.5-flash-lite -> 3.1-flash-lite)<br/>Política Fail-Fast"]
    LOCAL["Motor Nativo Determinista Offline<br/>(ocr_local_service.py · Catálogo SUDEBAN)<br/>Sin dependencias de PC/Tesseract"]
    SEC["Validador Anti-Fraude<br/>(Referencia única · Banco · Monto Bs. · Fecha)"]
    OUT["Semáforo de Pago y Cálculo de Vuelto"]

    IN --> CHECK
    CHECK -->|Sí| GEM
    GEM -->|Timeout / 503 / Offline| LOCAL
    CHECK -->|No| LOCAL
    GEM -->|JSON normalizado| SEC
    LOCAL -->|Datos extraídos| SEC
    SEC --> OUT
```

---

## 🛠️ Stack Tecnológico

| Capa | Tecnología | Uso principal |
| :--- | :--- | :--- |
| **UI Multiplataforma / Android APK** | `Flet 1.0.4` (Flutter/Python) | Interfaz táctil Material Design 3 optimizada para smartphones y compilación a APK (`pyproject.toml`). |
| **Persistencia Local (Offline-First)** | `SQLite 3` en modo `WAL` (`database.py`) | Fuente única de verdad local con auto-creación de 13 tablas e índices (`CREATE TABLE IF NOT EXISTS`). |
| **Sincronización en la Nube** | `Supabase` (`sql/supabase_schema.sql`) | Respaldo y sincronización remota en PostgreSQL + RLS + Storage (100% opcional). |
| **Inteligencia Artificial** | `Google GenAI` (`google-genai`) | Lectura visual de comprobantes con política *fail-fast*, búsqueda semántica, copys promocionales y resumen ejecutivo. |
| **Motor Determinista Offline** | Regex + Catálogo SUDEBAN (`ocr_local_service.py`) | Relevo automático sin internet para validar SMS/comprobantes de Pago Móvil y armar pedidos desde WhatsApp. |
| **Observabilidad y Diagnóstico** | `utils/logger.py` + `utils/env_validator.py` | Logging estructurado con rotación de archivos en `logs/` y diagnóstico de servicios opcionales al arrancar. |
| **Calidad y CI** | `pytest` + `Ruff` + GitHub Actions | Pruebas aisladas (`:memory:` / `tmp_path`) ejecutadas automáticamente en cada push (`.github/workflows/ci.yml`). |

---

## ✨ Características Principales

- **Arranque Zero-Config (100% Portable):** No requiere credenciales ni bases de datos previas. Al ejecutar `python main.py`, `database.py` crea automáticamente `db_pos.db`, todas las tablas, índices y configuración base; si faltan variables en `.env`, el validador informa el modo activo y arranca en **Modo Offline SQLite Puro**.
- **Script de Demostración Opcional (`seed_demo.py`):** Puebla opcionalmente la base de datos local con 12 productos genéricos de oficina/electrónica (`DEMO-001`..`DEMO-012`) y clientes ficticios (`Cliente General`, etc.) de forma idempotente.
- **Esquema Supabase Reproducible (`sql/supabase_schema.sql`):** Incluye el DDL completo en PostgreSQL con llaves foráneas, restricciones `CHECK`, índices de rendimiento, políticas **Row Level Security (RLS)** y bucket de Storage listo para copiar y pegar en tu propio proyecto de Supabase.
- **Cálculo Multimoneda y Pagos Mixtos:** Conversión en tiempo real USD/Bs. con tasa oficial BCV en caché local, pagos combinados y control de referencias bancarias duplicadas.
- **Gestión de Inventario, Kardex y Apartados:** Control de stock mínimo, entradas de lotes, auditoría de movimientos (`ENTRADA`, `SALIDA`, `AJUSTE`, `VENTA`), reservas con vencimiento y automatización por WhatsApp.
- **Logging Estructurado y Pruebas Aisladas:** Trazabilidad limpia en consola y archivos rotativos en `logs/pos_app.log`, respaldado por pruebas `pytest` que nunca dejan archivos residuales.

---

## 📁 Estructura del Proyecto

```text
pos-offline-first-flet/
├── main.py                      # Punto de entrada Flet, validación de entorno y navegación móvil
├── config.py                    # Variables de entorno (python-dotenv) y constantes del negocio
├── database.py                  # Motor SQLite Offline-First (auto-schema, WAL, :memory:, Kardex)
├── seed_demo.py                 # Script CLI opcional para poblar 12 productos y clientes demo
├── pyproject.toml               # Configuración Flet Build (APK) y pytest
├── requirements.txt             # Dependencias de Python
├── .env.example                 # Plantilla documentada de variables de entorno
├── .github/workflows/ci.yml     # Pipeline CI (AST, Ruff y pytest en Python 3.11 y 3.12)
├── sql/
│   └── supabase_schema.sql      # DDL completo PostgreSQL + RLS + índices para Supabase
├── utils/
│   ├── logger.py                # Logging estructurado con RotatingFileHandler en logs/
│   └── env_validator.py         # Diagnóstico no bloqueante de servicios opcionales al iniciar
├── assets/
│   ├── placeholder.png          # Imagen por defecto para productos sin foto
│   ├── cache_productos/         # Caché local de fotos (ignorado en Git)
│   └── cache_promos/            # Caché temporal de promociones (ignorado en Git)
├── views/                       # Capa de presentación (UI táctil Material 3 en Flet)
│   ├── ventas_view.py           # Catálogo táctil, carrito, checkout multimoneda y verificador
│   ├── inventario_view.py       # Gestión de inventario, Kardex y promociones con IA
│   ├── apartados_view.py        # Apartados, abonos, vencimientos y avisos WhatsApp
│   ├── estadisticas_view.py     # Métricas, historial de tickets, CRM VIP y cierre
│   ├── corte_caja_view.py       # Panel gerencial de corte diario
│   ├── configuracion_view.py    # Parámetros del comercio y datos bancarios
│   └── ui_helpers.py            # Design system Fintech, accesibilidad y componentes reutilizables
├── services/                    # Servicios externos y lógica de dominio
│   ├── supabase_service.py      # Sincronización opcional con Supabase (fallback local automático)
│   ├── gemini_service.py        # Google Gemini Vision/Copy con fail-fast y fallbacks locales
│   ├── ocr_local_service.py     # Motor nativo determinista SUDEBAN y parser WhatsApp/SMS
│   ├── bcv_service.py           # Sincronización asíncrona y caché local de tasa BCV
│   ├── tasa_bcv.py              # Consulta en cascada de tasa BCV
│   ├── whatsapp_service.py      # Deep links nativos Android y respaldo web
│   ├── whatsapp.py              # Normalización de teléfonos y generador wa.me
│   └── exportaciones.py         # Exportación nativa ligera en CSV/TXT
└── tests/                       # Suite automatizada pytest (aislada con :memory: y tmp_path)
    ├── conftest.py              # Fixtures globales de aislamiento de artefactos
    ├── test_zero_config_and_architecture.py
    ├── test_android_mobile_adaptation.py
    ├── test_comprobante_hibrido_nativo.py
    ├── test_gemini_fail_fast.py
    ├── test_mobile_performance_and_integrity.py
    ├── test_nuevas_mejoras_pos.py
    └── test_ocr_local_service.py
```

---

## 🚀 Instalación y Ejecución (Zero-Config)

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

### 4. (Opcional) Poblar catálogo de demostración

Si deseas probar la app de inmediato con 12 artículos genéricos de oficina/electrónica y clientes de prueba:

```bash
python seed_demo.py
```

### 5. (Opcional) Configurar Supabase y/o Google Gemini

La app funciona **sin configuración previa** en modo Offline SQLite puro. Para habilitar sincronización en la nube o análisis visual con Gemini:

1. Crea un proyecto propio en [Supabase](https://supabase.com/), abre el **SQL Editor** y ejecuta el contenido completo de [`sql/supabase_schema.sql`](sql/supabase_schema.sql).
2. Copia `.env.example` a `.env` y coloca tus credenciales:

```bash
cp .env.example .env
```

```env
SUPABASE_URL=https://tu-proyecto.supabase.co
SUPABASE_KEY=tu_supabase_anon_o_publishable_key
GEMINI_API_KEY=tu_google_gemini_api_key
```

### 6. Ejecutar la aplicación

```bash
python main.py
```

### 7. Ejecutar la suite de pruebas (`pytest`)

```bash
pytest -v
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
