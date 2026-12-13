"""
Servicio Asíncrono de Tasa Oficial BCV (services/bcv_service.py)
--------------------------------------------------------------
Consulta en segundo plano la tasa oficial USD/Bs. del Banco Central de Venezuela
con fuentes en cascada:
1. Portal oficial www.bcv.org.ve (scraping directo de la tasa y fecha valor).
2. API pública ve.dolarapi.com (respaldo secundario).

Fallback Offline Seguro:
Si no hay internet o ambas fuentes fallan, recupera la última tasa guardada
en Supabase o en la caché local persistente (bcv_cache.json), garantizando
que la operadora nunca quede bloqueada sin poder cobrar.
"""

import json
import os
import re
import ssl
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional
import urllib.request

from services.supabase_service import SupabaseService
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
}

_candado = threading.Lock()


@dataclass(frozen=True)
class TasaBCV:
    tasa: float
    fecha: str
    fuente: str


def _descargar_url(url: str, verificar_ssl: bool = True) -> str:
    contexto = None if verificar_ssl else ssl._create_unverified_context()
    req = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEGUNDOS, context=contexto) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _fuente_bcv_web() -> TasaBCV:
    """Fuente 1: Portal oficial www.bcv.org.ve."""
    html = _descargar_url("https://www.bcv.org.ve/", verificar_ssl=False)
    m = re.search(r'id=["\']dolar["\'].*?<strong[^>]*>\s*([\d\.,]+)\s*</strong>', html, re.S | re.I)
    if not m:
        raise ValueError("No se encontró el valor del dólar en www.bcv.org.ve")

    texto = m.group(1).strip()
    if "," in texto:
        tasa = float(texto.replace(".", "").replace(",", "."))
    else:
        tasa = float(texto)

    # Fecha valor
    f = re.search(r'date-display-single[^>]*content=["\']([^"\']+)["\']', html, re.I)
    fecha = f.group(1)[:10] if f else datetime.now().strftime("%Y-%m-%d")
    return TasaBCV(tasa=tasa, fecha=fecha, fuente="BCV Oficial (bcv.org.ve)")


def _fuente_dolarapi() -> TasaBCV:
    """Fuente 2: API pública ve.dolarapi.com."""
    texto = _descargar_url("https://ve.dolarapi.com/v1/dolares/oficial")
    datos = json.loads(texto)
    tasa = float(datos.get("promedio", 0.0))
    fecha_act = str(datos.get("fechaActualizacion", ""))[:10] or datetime.now().strftime("%Y-%m-%d")
    return TasaBCV(tasa=tasa, fecha=fecha_act, fuente="BCV (DolarApi)")


_FUENTES = (_fuente_bcv_web, _fuente_dolarapi)


def obtener_tasa_remota() -> TasaBCV:
    """Intenta consultar las fuentes remotas en orden de prioridad."""
    errores: List[str] = []
    for fuente in _FUENTES:
        try:
            res = fuente()
            if res.tasa > 0:
                return res
        except Exception as ex:
            errores.append(f"{fuente.__name__}: {ex}")
    raise RuntimeError("; ".join(errores))


def leer_cache_local() -> Dict[str, Any]:
    """Lee la caché persistente desde el archivo JSON local de forma inmediata sin bloquear la UI."""
    if os.path.exists(CACHE_FILENAME):
        try:
            with open(CACHE_FILENAME, "r", encoding="utf-8") as f:
                datos = json.load(f)
                if isinstance(datos, dict) and float(datos.get("tasa", 0.0)) > 0:
                    return datos
        except Exception:
            pass
    return {"tasa": 887.30, "fecha": datetime.now().strftime("%Y-%m-%d"), "fuente": "Caché predeterminada"}


def guardar_cache_local(datos: Dict[str, Any]) -> None:
    """Persiste la última tasa en la caché local JSON."""
    try:
        with open(CACHE_FILENAME, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.warning("Error al guardar cache local BCV: %s", e)


def sincronizar_tasa(supabase_svc: SupabaseService) -> Dict[str, Any]:
    """
    Sincroniza la tasa oficial del BCV.
    Nunca lanza excepciones a la UI. Si no hay internet, recurre a la última
    tasa guardada en Supabase o en la caché local.
    """
    with _candado:
        try:
            res_bcv = obtener_tasa_remota()
            tasa_val = round(res_bcv.tasa, 2)
            hoy = datetime.now().strftime("%Y-%m-%d")

            # Persistir en Supabase
            supabase_svc.guardar_configuracion("tasa_cambio", f"{tasa_val:.2f}")
            supabase_svc.guardar_configuracion("tasa_ultima_sync", hoy)
            supabase_svc.guardar_configuracion("tasa_fecha_valor", res_bcv.fecha)
            supabase_svc.guardar_configuracion("tasa_fuente", res_bcv.fuente)
            supabase_svc.guardar_configuracion("tasa_estado", "ok")

            # Persistir en caché local
            info = {
                "tasa": tasa_val,
                "fecha": res_bcv.fecha,
                "fuente": res_bcv.fuente,
                "ultima_sync": hoy,
            }
            guardar_cache_local(info)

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
            # 1. Intentar leer desde configuración en Supabase
            tasa_guardada = 0.0
            try:
                cfg = supabase_svc.obtener_configuracion()
                tasa_guardada = float(cfg.get("tasa_cambio", "0") or 0)
            except Exception:
                pass

            # 2. Si falla Supabase, recurrir a caché local en disco
            if tasa_guardada <= 0:
                cache = leer_cache_local()
                tasa_guardada = float(cache.get("tasa", 42.50))
                fecha_val = cache.get("fecha", "")
            else:
                fecha_val = cfg.get("tasa_fecha_valor", "")

            return {
                "ok": False,
                "tasa": tasa_guardada,
                "fecha": fecha_val,
                "fuente": "Caché de respaldo",
                "mensaje": f"Tasa BCV guardada: {tasa_guardada:,.2f} Bs (Modo sin conexión)",
                "offline": True,
            }


def sincronizar_en_segundo_plano(
    supabase_svc: SupabaseService,
    al_terminar: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> threading.Thread:
    """
    Ejecuta la sincronización en un hilo daemon para no congelar la pantalla del teléfono.
    """
    def _tarea():
        res = sincronizar_tasa(supabase_svc)
        if al_terminar:
            try:
                al_terminar(res)
            except Exception as e:
                logger.error("Error en callback de sincronización BCV: %s", e)

    hilo = threading.Thread(target=_tarea, name="HiloBCV", daemon=True)
    hilo.start()
    return hilo


def guardar_tasa_manual(nueva_tasa: float, supabase_svc: Optional[SupabaseService] = None) -> Dict[str, Any]:
    """
    Permite fijar manualmente la tasa BCV (ej. tasa del lunes / fin de semana o contingencia sin red)
    y la persiste de inmediato en `bcv_cache.json` y en Supabase.
    """
    tasa_val = round(max(0.01, float(nueva_tasa)), 2)
    hoy = datetime.now().strftime("%Y-%m-%d")
    info = {
        "tasa": tasa_val,
        "fecha": hoy,
        "fuente": "Manual (Personalizada)",
        "ultima_sync": hoy,
    }
    guardar_cache_local(info)
    if supabase_svc is not None:
        try:
            supabase_svc.guardar_configuracion("tasa_cambio", f"{tasa_val:.2f}")
            supabase_svc.guardar_configuracion("tasa_ultima_sync", hoy)
            supabase_svc.guardar_configuracion("tasa_fecha_valor", hoy)
            supabase_svc.guardar_configuracion("tasa_fuente", "Manual")
            supabase_svc.guardar_configuracion("tasa_estado", "ok")
        except Exception:
            pass
    return {
        "ok": True,
        "tasa": tasa_val,
        "fecha": hoy,
        "fuente": "Manual (Personalizada)",
        "mensaje": f"✅ Tasa fijada manualmente: {tasa_val:,.2f} Bs/$",
        "offline": False,
    }
