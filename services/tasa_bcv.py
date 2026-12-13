"""
Fachada Consolidada del Servicio de Tasa BCV (services/tasa_bcv.py)
-------------------------------------------------------------------
Delega todas las consultas HTTPS estrictas en `services.bcv_service` manteniendo
100% compatibilidad hacia atrás con las vistas de configuración y monitorización
basadas en `DatabaseManager`.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, Optional, Tuple

from services.bcv_service import (
    TIMEOUT_SEGUNDOS,
    TasaBCV,
    TasaNoDisponibleError,
    guardar_cache_local,
    obtener_tasa_bcv,
)
from utils.logger import get_logger

logger = get_logger("tasa_bcv")

INTERVALO_MONITOR_SEGUNDOS = 300
_candado = threading.Lock()
_monitor_iniciado = False


def sincronizar_tasa(db: Any) -> Dict[str, Any]:
    """Consulta la tasa vía `bcv_service` (TLS estricto) y la persiste en SQLite.

    Nunca lanza excepciones. Si no hay red, retorna la última tasa guardada en SQLite.
    """
    with _candado:
        try:
            r = obtener_tasa_bcv()
            hoy = datetime.now().strftime("%Y-%m-%d")
            db.guardar_configuracion({
                "tasa_cambio": f"{r.tasa:.4f}",
                "tasa_ultima_sync": hoy,
                "tasa_fecha_valor": r.fecha,
                "tasa_fuente": r.fuente,
                "tasa_estado": "ok",
            })
            guardar_cache_local({
                "tasa": round(r.tasa, 2),
                "fecha": r.fecha,
                "fuente": r.fuente,
                "ultima_sync": hoy,
            })
            return {
                "ok": True,
                "tasa": r.tasa,
                "fecha": r.fecha,
                "fuente": r.fuente,
                "respaldo": False,
                "mensaje": f"Tasa BCV actualizada: {r.tasa:,.2f} Bs./$ (fecha valor {r.fecha})",
            }
        except Exception as ex:
            logger.warning("Error sincronizando tasa BCV (%s); usando respaldo SQLite.", ex)
            try:
                db.guardar_configuracion({"tasa_estado": "error"})
                cfg = db.obtener_configuracion()
                ultima = float(cfg.get("tasa_cambio", "0") or 0)
            except Exception:
                cfg, ultima = {}, 0.0
            return {
                "ok": False,
                "tasa": ultima,
                "fecha": cfg.get("tasa_fecha_valor", ""),
                "fuente": cfg.get("tasa_fuente", "Manual"),
                "respaldo": True,
                "mensaje": f"Tasa BCV guardada: {ultima:,.2f} Bs (Modo sin conexión)",
            }


def sincronizar_en_segundo_plano(
    db: Any,
    al_terminar: Optional[Callable[[Dict[str, Any]], None]] = None,
    forzar: bool = False,
) -> Optional[threading.Thread]:
    """Lanza un hilo daemon para sincronizar la tasa BCV en SQLite sin congelar la UI."""
    if not forzar:
        try:
            cfg = db.obtener_configuracion()
        except Exception:
            return None
        if cfg.get("tasa_auto_actualizar", "1") != "1":
            return None

    def _trabajo() -> None:
        resultado = sincronizar_tasa(db)
        if al_terminar:
            try:
                al_terminar(resultado)
            except Exception as exc:
                logger.warning("Error en callback de sincronizar_en_segundo_plano: %s", exc)

    hilo = threading.Thread(target=_trabajo, name="SyncTasaBCV", daemon=True)
    hilo.start()
    return hilo


def iniciar_monitor_automatico(
    db: Any,
    al_detectar_cambio: Optional[Callable[[Dict[str, Any]], None]] = None,
    intervalo_segundos: int = INTERVALO_MONITOR_SEGUNDOS,
) -> None:
    """Inicia un vigilante periódico en segundo plano para detectar cambios de tasa BCV."""
    global _monitor_iniciado
    if _monitor_iniciado:
        return
    _monitor_iniciado = True

    def _vigilar() -> None:
        while True:
            time.sleep(intervalo_segundos)
            try:
                cfg = db.obtener_configuracion()
                if cfg.get("tasa_auto_actualizar", "1") != "1":
                    continue
                tasa_previa = float(cfg.get("tasa_cambio", "0") or 0)
                resultado = sincronizar_tasa(db)
                if resultado.get("ok") and abs(float(resultado["tasa"]) - tasa_previa) >= 0.0001:
                    resultado["mensaje"] = (
                        f"🔔 Nueva tasa BCV detectada y aplicada automáticamente: "
                        f"{resultado['tasa']:,.4f} Bs./$ (fecha valor {resultado['fecha']})"
                    )
                    if al_detectar_cambio:
                        al_detectar_cambio(resultado)
            except Exception as exc:
                logger.debug("Aviso en monitor automático BCV: %s", exc)

    threading.Thread(target=_vigilar, name="MonitorTasaBCV", daemon=True).start()


def describir_estado(cfg: Dict[str, str]) -> Tuple[str, str]:
    """Convierte la configuración en `(texto_badge, nivel)` con nivel en {'ok','aviso','error'}."""
    hoy = datetime.now().strftime("%Y-%m-%d")
    estado = cfg.get("tasa_estado", "pendiente")
    ultima = cfg.get("tasa_ultima_sync", "")
    try:
        tasa_val = float(cfg.get("tasa_cambio", "0") or 0)
    except ValueError:
        tasa_val = 0.0
    if estado == "error":
        return f"Tasa BCV guardada: {tasa_val:,.2f} Bs (Modo sin conexión)", "error"
    if estado == "ok" and ultima == hoy:
        return "🟢 Tasa BCV sincronizada hoy", "ok"
    if estado == "ok" and ultima:
        return f"🟡 Última sincronización BCV: {ultima}", "aviso"
    return "🟡 Tasa manual (sin sincronizar con BCV)", "aviso"


__all__ = [
    "TIMEOUT_SEGUNDOS",
    "INTERVALO_MONITOR_SEGUNDOS",
    "TasaBCV",
    "TasaNoDisponibleError",
    "obtener_tasa_bcv",
    "sincronizar_tasa",
    "sincronizar_en_segundo_plano",
    "iniciar_monitor_automatico",
    "describir_estado",
]
