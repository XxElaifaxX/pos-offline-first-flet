"""
Servicio Asíncrono de Tasa Oficial BCV con TLS Estricto (services/bcv_service.py)
---------------------------------------------------------------------------------
Consulta en segundo plano la tasa oficial USD/Bs. del Banco Central de Venezuela
usando exclusivamente conexiones HTTPS con verificación estricta de certificados
TLS (CA del sistema / `certifi`).

Fuentes HTTPS verificadas en cascada:
1. API pública `https://ve.dolarapi.com/v1/dolares/oficial` (TLS verificado).
2. Portal oficial `https://www.bcv.org.ve/` (TLS estricto; nunca desactiva SSL).

Fallback Offline Seguro:
Si no hay internet o las fuentes remotas fallan, recupera la última tasa guardada
en SQLite (`configuracion`), Supabase o caché local (`bcv_cache.json`).
"""

from __future__ import annotations

import json
import os
import re
import ssl
import threading
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from utils.logger import get_logger

logger = get_logger("bcv_service")

TIMEOUT_SEGUNDOS = 10
_STORAGE_DIR = os.environ.get("FLET_APP_STORAGE_DATA") or os.path.dirname(os.path.abspath(__file__))
CACHE_FILENAME = os.path.join(_STORAGE_DIR, "bcv_cache.json")

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}

_candado = threading.Lock()


@dataclass(frozen=True)
class TasaBCV:
    """Resultado de una consulta BCV: tasa (Bs/USD), fecha ISO y fuente."""

    tasa: float
    fecha: str
    fuente: str


class TasaNoDisponibleError(Exception):
    """Ninguna fuente HTTPS verificada pudo entregar una tasa válida."""


def _crear_contexto_tls_estricto() -> ssl.SSLContext:
    """Construye un contexto TLS estricto (CERT_REQUIRED + check_hostname) con CA del sistema o certifi."""
    cafile: Optional[str] = None
    try:
        import certifi

        cafile = certifi.where()
    except ImportError:
        cafile = None

    ctx = ssl.create_default_context(cafile=cafile)
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def _fecha_iso(texto: Optional[str]) -> str:
    """Extrae AAAA-MM-DD de un texto ISO; si no se puede, usa la fecha de hoy."""
    m = re.match(r"(\d{4}-\d{2}-\d{2})", texto or "")
    return m.group(1) if m else datetime.now().strftime("%Y-%m-%d")


def _descargar_url(url: str) -> str:
    """Descarga una URL HTTPS aplicando siempre verificación TLS estricta."""
    if not url.lower().startswith("https://"):
        raise ValueError("Solo se permiten consultas de tasa sobre HTTPS verificado.")
    contexto = _crear_contexto_tls_estricto()
    req = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEGUNDOS, context=contexto) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _fuente_dolarapi() -> TasaBCV:
    """Fuente 1 (prioritaria): API pública HTTPS verificada ve.dolarapi.com (tasa oficial BCV)."""
    texto = _descargar_url("https://ve.dolarapi.com/v1/dolares/oficial")
    datos = json.loads(texto)
    tasa = float(datos.get("promedio", 0.0))
    if tasa <= 0:
        raise ValueError("DolarApi retornó una tasa inválida.")
    fecha_act = _fecha_iso(str(datos.get("fechaActualizacion", "")))
    return TasaBCV(tasa=round(tasa, 4), fecha=fecha_act, fuente="BCV (DolarApi HTTPS)")


def _fuente_bcv_web() -> TasaBCV:
    """Fuente 2: Portal oficial www.bcv.org.ve bajo verificación TLS estricta."""
    html = _descargar_url("https://www.bcv.org.ve/")
    m = re.search(r'id=["\']dolar["\'].*?<strong[^>]*>\s*([\d\.,]+)\s*</strong>', html, re.S | re.I)
    if not m:
        raise ValueError("No se encontró el valor del dólar en www.bcv.org.ve")

    texto = m.group(1).strip()
    if "," in texto:
        tasa = float(texto.replace(".", "").replace(",", "."))
    else:
        tasa = float(texto)

    resto = html[m.end():m.end() + 1500]
    f = re.search(r'date-display-single[^>]*content=["\']([^"\']+)["\']', resto, re.I)
    if not f:
        f = re.search(r'date-display-single[^>]*content=["\']([^"\']+)["\']', html, re.I)
    fecha = _fecha_iso(f.group(1) if f else None)
    return TasaBCV(tasa=round(tasa, 4), fecha=fecha, fuente="BCV Oficial (bcv.org.ve)")


_FUENTES = (_fuente_dolarapi, _fuente_bcv_web)


def obtener_tasa_remota() -> TasaBCV:
    """Consulta las fuentes HTTPS verificadas en orden de prioridad.

    Raises:
        TasaNoDisponibleError: Si todas las fuentes remotas fallan.
    """
    errores: List[str] = []
    for fuente in _FUENTES:
        try:
            res = fuente()
            if res.tasa > 0:
                return res
            errores.append(f"{fuente.__name__}: tasa <= 0")
        except Exception as ex:
            errores.append(f"{fuente.__name__}: {type(ex).__name__}")
            logger.debug("Fuente BCV %s no disponible (%s).", fuente.__name__, type(ex).__name__)
    raise TasaNoDisponibleError("; ".join(errores))


# Alias consolidado utilizado por services/tasa_bcv.py
obtener_tasa_bcv = obtener_tasa_remota


def leer_cache_local(db: Any = None) -> Dict[str, Any]:
    """Lee la última tasa desde caché JSON local o SQLite sin bloquear la UI."""
    if os.path.exists(CACHE_FILENAME):
        try:
            with open(CACHE_FILENAME, "r", encoding="utf-8") as f:
                datos = json.load(f)
                if isinstance(datos, dict) and float(datos.get("tasa", 0.0)) > 0:
                    return datos
        except Exception:
            pass

    if db is not None:
        try:
            cfg = db.obtener_configuracion()
            tasa_db = float(cfg.get("tasa_cambio", "0") or 0)
            if tasa_db > 0:
                return {
                    "tasa": tasa_db,
                    "fecha": cfg.get("tasa_fecha_valor", datetime.now().strftime("%Y-%m-%d")),
                    "fuente": cfg.get("tasa_fuente", "SQLite local"),
                }
        except Exception:
            pass

    return {"tasa": 887.30, "fecha": datetime.now().strftime("%Y-%m-%d"), "fuente": "Caché predeterminada"}


def guardar_cache_local(datos: Dict[str, Any], db: Any = None) -> None:
    """Persiste la última tasa en la caché local JSON y opcionalmente en SQLite."""
    try:
        with open(CACHE_FILENAME, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.warning("Error al guardar cache local BCV: %s", e)

    if db is not None:
        try:
            db.guardar_configuracion({
                "tasa_cambio": f"{float(datos.get('tasa', 0.0)):.4f}",
                "tasa_ultima_sync": str(datos.get("ultima_sync") or datetime.now().strftime("%Y-%m-%d")),
                "tasa_fecha_valor": str(datos.get("fecha") or ""),
                "tasa_fuente": str(datos.get("fuente") or "BCV"),
                "tasa_estado": "ok",
            })
        except Exception as e:
            logger.warning("Error al persistir tasa BCV en SQLite: %s", e)


def sincronizar_tasa(supabase_svc: Any, db: Any = None) -> Dict[str, Any]:
    """Sincroniza la tasa oficial del BCV bajo TLS estricto con respaldo offline seguro.

    Nunca lanza excepciones a la UI. Si no hay internet, recurre a SQLite, Supabase
    o la caché local en disco.
    """
    db_local = db or getattr(supabase_svc, "db", None)
    with _candado:
        try:
            res_bcv = obtener_tasa_remota()
            tasa_val = round(res_bcv.tasa, 2)
            hoy = datetime.now().strftime("%Y-%m-%d")

            if supabase_svc is not None and hasattr(supabase_svc, "guardar_configuracion"):
                supabase_svc.guardar_configuracion("tasa_cambio", f"{tasa_val:.2f}")
                supabase_svc.guardar_configuracion("tasa_ultima_sync", hoy)
                supabase_svc.guardar_configuracion("tasa_fecha_valor", res_bcv.fecha)
                supabase_svc.guardar_configuracion("tasa_fuente", res_bcv.fuente)
                supabase_svc.guardar_configuracion("tasa_estado", "ok")

            info = {
                "tasa": tasa_val,
                "fecha": res_bcv.fecha,
                "fuente": res_bcv.fuente,
                "ultima_sync": hoy,
            }
            guardar_cache_local(info, db=db_local)

            return {
                "ok": True,
                "tasa": tasa_val,
                "fecha": res_bcv.fecha,
                "fuente": res_bcv.fuente,
                "mensaje": f"Tasa BCV actualizada: {tasa_val:,.2f} Bs/$",
                "offline": False,
            }
        except Exception as ex:
            logger.warning("Consulta remota de tasa BCV falló (%s). Usando respaldo offline.", ex)
            tasa_guardada = 0.0
            fecha_val = ""

            if supabase_svc is not None and hasattr(supabase_svc, "obtener_configuracion"):
                try:
                    cfg = supabase_svc.obtener_configuracion()
                    tasa_guardada = float(cfg.get("tasa_cambio", "0") or 0)
                    fecha_val = cfg.get("tasa_fecha_valor", "")
                except Exception:
                    pass

            if tasa_guardada <= 0:
                cache = leer_cache_local(db=db_local)
                tasa_guardada = float(cache.get("tasa", 887.30))
                fecha_val = str(cache.get("fecha", ""))

            return {
                "ok": False,
                "tasa": tasa_guardada,
                "fecha": fecha_val,
                "fuente": "Caché de respaldo",
                "mensaje": f"Tasa BCV guardada: {tasa_guardada:,.2f} Bs (Modo sin conexión)",
                "offline": True,
            }


def sincronizar_en_segundo_plano(
    supabase_svc: Any,
    al_terminar: Optional[Callable[[Dict[str, Any]], None]] = None,
    db: Any = None,
) -> threading.Thread:
    """Ejecuta la sincronización BCV en un hilo daemon sin bloquear la UI."""

    def _tarea() -> None:
        res = sincronizar_tasa(supabase_svc, db=db)
        if al_terminar:
            try:
                al_terminar(res)
            except Exception as e:
                logger.error("Error en callback de sincronización BCV: %s", e)

    hilo = threading.Thread(target=_tarea, name="HiloBCV", daemon=True)
    hilo.start()
    return hilo


def guardar_tasa_manual(
    nueva_tasa: float,
    supabase_svc: Any = None,
    db: Any = None,
) -> Dict[str, Any]:
    """Fija manualmente la tasa BCV y la persiste en caché local, SQLite y Supabase."""
    tasa_val = round(max(0.01, float(nueva_tasa)), 2)
    hoy = datetime.now().strftime("%Y-%m-%d")
    db_local = db or getattr(supabase_svc, "db", None)
    info = {
        "tasa": tasa_val,
        "fecha": hoy,
        "fuente": "Manual (Operadora)",
        "ultima_sync": hoy,
    }
    guardar_cache_local(info, db=db_local)
    if supabase_svc is not None and hasattr(supabase_svc, "guardar_configuracion"):
        try:
            supabase_svc.guardar_configuracion("tasa_cambio", f"{tasa_val:.2f}")
            supabase_svc.guardar_configuracion("tasa_ultima_sync", hoy)
            supabase_svc.guardar_configuracion("tasa_fecha_valor", hoy)
            supabase_svc.guardar_configuracion("tasa_fuente", "Manual (Operadora)")
            supabase_svc.guardar_configuracion("tasa_estado", "ok")
        except Exception as exc:
            logger.warning("No se pudo sincronizar tasa manual a Supabase (guardada localmente): %s", exc)
    return {
        "ok": True,
        "tasa": tasa_val,
        "fecha": hoy,
        "fuente": "Manual (Operadora)",
        "mensaje": f"Tasa fijada manualmente en {tasa_val:,.2f} Bs/$",
        "offline": False,
    }
