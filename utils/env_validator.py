"""
Validador de Entorno y Servicios Opcionales (utils/env_validator.py)
--------------------------------------------------------------------
Inspecciona al arrancar las variables de entorno configuradas e informa de forma
clara y no bloqueante qué capacidades opcionales están activas:
- Persistencia local SQLite (siempre activa, arquitectura Offline-First).
- Sincronización en la nube con Supabase (opcional).
- Inteligencia Artificial y Vision OCR con Google Gemini (opcional).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from typing import List, Optional
from urllib.parse import urlparse

from utils.logger import get_logger

logger = get_logger("env_validator")


@dataclass(frozen=True)
class EnvironmentReport:
    """Resumen inmutable del estado de los servicios detectados al iniciar."""

    sqlite_ready: bool
    db_path: str
    supabase_enabled: bool
    gemini_enabled: bool
    mode_label: str
    warnings: List[str] = field(default_factory=list)


def _is_valid_http_url(url: str) -> bool:
    """Verifica que una cadena sea una URL HTTP/HTTPS bien formada y no un placeholder."""
    cleaned = (url or "").strip()
    if not cleaned or "tu-proyecto" in cleaned.lower():
        return False
    parsed = urlparse(cleaned)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _is_non_placeholder_key(value: str) -> bool:
    """Verifica que una clave de API exista y no corresponda a un texto de ejemplo."""
    cleaned = (value or "").strip()
    if not cleaned:
        return False
    placeholders = ("tu_", "your_", "replace_me", "changeme", "example")
    return not any(p in cleaned.lower() for p in placeholders)


def validate_environment(
    db_path: Optional[str] = None,
    log_summary: bool = True,
) -> EnvironmentReport:
    """Valida variables de entorno y determina el modo operativo del sistema POS.

    Nunca lanza excepciones cuando faltan claves opcionales: degrada con gracia
    al modo Offline-First (SQLite local + motor determinista SUDEBAN).

    Args:
        db_path: Ruta de la base de datos SQLite local. Si es ``None``, se lee desde
            ``database.DB_PATH``.
        log_summary: Si es ``True``, imprime un resumen estructurado en los logs.

    Returns:
        Instancia :class:`EnvironmentReport` con el diagnóstico completo del entorno.
    """
    resolved_db_path = db_path
    if resolved_db_path is None:
        try:
            import database
            resolved_db_path = database.DB_PATH
        except Exception:
            resolved_db_path = "db_pos.db"

    supabase_url = os.getenv("SUPABASE_URL", "").strip()
    supabase_key = os.getenv("SUPABASE_KEY", "").strip()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()

    warnings: List[str] = []

    supabase_url_ok = _is_valid_http_url(supabase_url)
    supabase_key_ok = _is_non_placeholder_key(supabase_key)
    supabase_enabled = supabase_url_ok and supabase_key_ok

    if (supabase_url or supabase_key) and not supabase_enabled:
        warnings.append(
            "Configuración parcial o placeholder de Supabase detectada; se usará modo Offline SQLite puro."
        )
    elif not supabase_enabled:
        warnings.append(
            "SUPABASE_URL/SUPABASE_KEY no configuradas: operando en Modo Offline SQLite puro."
        )

    gemini_enabled = _is_non_placeholder_key(gemini_key)
    if not gemini_enabled:
        warnings.append(
            "GEMINI_API_KEY no configurada: OCR visual y copys IA usarán el motor determinista offline."
        )

    if supabase_enabled and gemini_enabled:
        mode_label = "Híbrido Completo (SQLite + Supabase Cloud + Gemini AI)"
    elif supabase_enabled:
        mode_label = "Híbrido Cloud (SQLite + Supabase Cloud | OCR Determinista Local)"
    elif gemini_enabled:
        mode_label = "Offline SQLite + Gemini AI"
    else:
        mode_label = "Modo Offline SQLite Puro (Zero-Config)"

    report = EnvironmentReport(
        sqlite_ready=True,
        db_path=str(resolved_db_path),
        supabase_enabled=supabase_enabled,
        gemini_enabled=gemini_enabled,
        mode_label=mode_label,
        warnings=warnings,
    )

    if log_summary:
        logger.info("============================================================")
        logger.info("Diagnóstico de Entorno — Sistema POS Offline-First")
        logger.info("  • Modo operativo : %s", report.mode_label)
        logger.info("  • SQLite Local   : ACTIVO (%s)", report.db_path)
        logger.info("  • Supabase Cloud : %s", "ACTIVO" if report.supabase_enabled else "DESACTIVADO (Offline)")
        logger.info("  • Gemini AI / OCR: %s", "ACTIVO" if report.gemini_enabled else "DESACTIVADO (Fallback Local)")
        for warn in report.warnings:
            logger.info("  ℹ %s", warn)
        logger.info("============================================================")

    return report
