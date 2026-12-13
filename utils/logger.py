"""
Sistema de Logging Estructurado (utils/logger.py)
-------------------------------------------------
Centraliza la configuración de logging del Sistema POS con:
- Salida limpia y formateada en consola.
- Rotación automática de archivos (`RotatingFileHandler`) en `logs/pos_app.log`
  (ignorado en `.gitignore`), desactivable en entornos de pruebas.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
from typing import Optional

LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
MAX_BYTES = 2 * 1024 * 1024  # 2 MB por archivo
BACKUP_COUNT = 3

_CONFIGURED_ROOT = False


def _default_logs_dir() -> Path:
    """Resuelve el directorio `logs/` respetando almacenamiento persistente en Android."""
    storage_dir = os.environ.get("FLET_APP_STORAGE_DATA")
    if storage_dir and os.path.isdir(storage_dir):
        return Path(storage_dir) / "logs"
    return Path(__file__).resolve().parent.parent / "logs"


def configurar_logging(
    level: Optional[int] = None,
    log_dir: Optional[Path] = None,
    enable_file_handler: Optional[bool] = None,
) -> logging.Logger:
    """Configura el logger raíz de la aplicación POS con consola y archivo rotativo.

    Args:
        level: Nivel de severidad (`logging.INFO`, `logging.DEBUG`, etc.). Si es
            ``None``, se lee de la variable de entorno ``POS_LOG_LEVEL`` (default ``INFO``).
        log_dir: Directorio destino para el archivo rotativo. Si es ``None``, usa ``logs/``.
        enable_file_handler: Fuerza habilitar o deshabilitar el handler de archivo.
            Por defecto se deshabilita automáticamente durante ejecuciones de ``pytest``
            o cuando ``POS_DISABLE_FILE_LOGGING=1``.

    Returns:
        Instancia configurada del logger base ``pos``.
    """
    global _CONFIGURED_ROOT

    resolved_level = level
    if resolved_level is None:
        env_level = os.getenv("POS_LOG_LEVEL", "INFO").upper().strip()
        resolved_level = getattr(logging, env_level, logging.INFO)

    base_logger = logging.getLogger("pos")
    base_logger.setLevel(resolved_level)
    base_logger.propagate = False

    if enable_file_handler is None:
        in_pytest = "PYTEST_CURRENT_TEST" in os.environ or "pytest" in sys.modules
        disabled_by_env = os.getenv("POS_DISABLE_FILE_LOGGING", "0").strip() == "1"
        enable_file_handler = not (in_pytest or disabled_by_env)

    # Si se pide configurar con un directorio explícito (por ejemplo en tests), reconfigurar handlers
    if _CONFIGURED_ROOT and log_dir is None:
        return base_logger

    if log_dir is not None:
        for h in list(base_logger.handlers):
            base_logger.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass

    formatter = logging.Formatter(fmt=LOG_FORMAT, datefmt=DATE_FORMAT)

    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler) for h in base_logger.handlers):
        console_handler = logging.StreamHandler()
        console_handler.setLevel(resolved_level)
        console_handler.setFormatter(formatter)
        base_logger.addHandler(console_handler)

    if enable_file_handler:
        target_dir = Path(log_dir) if log_dir is not None else _default_logs_dir()
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            log_file = target_dir / "pos_app.log"
            file_handler = RotatingFileHandler(
                filename=str(log_file),
                maxBytes=MAX_BYTES,
                backupCount=BACKUP_COUNT,
                encoding="utf-8",
            )
            file_handler.setLevel(resolved_level)
            file_handler.setFormatter(formatter)
            base_logger.addHandler(file_handler)
        except OSError as exc:
            base_logger.warning("No se pudo inicializar el log en disco (%s): %s", target_dir, exc)

    _CONFIGURED_ROOT = True
    return base_logger


def get_logger(name: str) -> logging.Logger:
    """Devuelve un logger hijo bajo el espacio de nombres ``pos.<name>``.

    Args:
        name: Nombre del módulo o componente (ej. ``"database"``, ``"supabase_service"``).

    Returns:
        Instancia de :class:`logging.Logger` lista para registrar eventos estructurados.
    """
    configurar_logging()
    clean_name = name.removeprefix("pos.").strip() or "app"
    return logging.getLogger(f"pos.{clean_name}")
