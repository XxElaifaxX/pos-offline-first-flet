"""
Servicio de Tasa BCV (services/tasa_bcv.py)
-------------------------------------------
Consulta la tasa oficial USD/Bs. del Banco Central de Venezuela con fuentes en cascada
(API pública -> scraping de bcv.org.ve) y la guarda en `configuracion`.

- `obtener_tasa_bcv()` devuelve un `TasaBCV(tasa: float, fecha: str, fuente: str)` limpio.
- Si NO hay internet o todas las fuentes fallan, el sistema sigue funcionando con la ÚLTIMA
  tasa guardada en la BD (respaldo) y lo informa en el resultado, sin lanzar excepciones.
- Todo se ejecuta en un hilo daemon: la interfaz nunca se congela.
- Solo usa la librería estándar para compatibilidad nativa en Android.

Cambiar la tasa aquí NO altera tickets/abonos ya guardados: cada uno conserva su tasa histórica.
"""

import json
import re
import ssl
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

TIMEOUT_SEGUNDOS = 10
INTERVALO_MONITOR_SEGUNDOS = 300  # Revisión automática cada 5 minutos en segundo plano
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 14; Mobile) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}

# Evita sincronizaciones simultáneas (inicio automático + botón manual + monitor)
_candado = threading.Lock()
_monitor_iniciado = False


@dataclass(frozen=True)
class TasaBCV:
    """Resultado de una consulta: tasa (Bs. por USD), fecha de emisión AAAA-MM-DD y fuente."""
    tasa: float
    fecha: str
    fuente: str


class TasaNoDisponibleError(Exception):
    """Ninguna fuente pudo entregar una tasa válida."""


def _descargar(url: str, verificar_ssl: bool = True) -> str:
    """Descarga una URL y devuelve su texto (UTF-8)."""
    contexto = None if verificar_ssl else ssl._create_unverified_context()
    req = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEGUNDOS, context=contexto) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _fecha_iso(texto: Optional[str]) -> str:
    """Extrae AAAA-MM-DD de un texto ISO; si no se puede, usa la fecha de hoy."""
    m = re.match(r"(\d{4}-\d{2}-\d{2})", texto or "")
    return m.group(1) if m else datetime.now().strftime("%Y-%m-%d")


def _fuente_bcv_web() -> TasaBCV:
    """Fuente principal: portal oficial directo www.bcv.org.ve (se actualiza primero)."""
    # El sitio del BCV suele presentar una cadena de certificados incompleta
    html = _descargar("https://www.bcv.org.ve/", verificar_ssl=False)
    m = re.search(r'id=["\']dolar["\'].*?<strong[^>]*>\s*([\d\.,]+)\s*</strong>', html, re.S | re.I)
    if not m:
        raise ValueError("No se encontró la tasa USD en la página oficial del BCV.")
    texto_tasa = m.group(1).strip()
    if "," in texto_tasa:
        tasa = float(texto_tasa.replace(".", "").replace(",", "."))
    else:
        tasa = float(texto_tasa)
    # Buscar la fecha valor inmediatamente después del bloque del dólar (o en la página)
    resto = html[m.end():m.end() + 1500]
    f = re.search(r'date-display-single[^>]*content=["\']([^"\']+)["\']', resto, re.I)
    if not f:
        f = re.search(r'date-display-single[^>]*content=["\']([^"\']+)["\']', html, re.I)
    return TasaBCV(tasa, _fecha_iso(f.group(1) if f else None), "BCV Oficial (bcv.org.ve)")


def _fuente_dolarapi() -> TasaBCV:
    """Respaldo secundario: API pública ve.dolarapi.com (dólar oficial = BCV)."""
    datos = json.loads(_descargar("https://ve.dolarapi.com/v1/dolares/oficial"))
    return TasaBCV(float(datos["promedio"]), _fecha_iso(datos.get("fechaActualizacion")), "BCV (DolarApi)")


_FUENTES = (_fuente_bcv_web, _fuente_dolarapi)


def obtener_tasa_bcv() -> TasaBCV:
    """
    Consulta primero el portal directo del BCV (www.bcv.org.ve) y como respaldo DolarApi.
    Si ambas responden, prioriza la que tenga fecha valor más reciente (o mayor tasa en caso de
    que una fuente secundaria aún no haya actualizado el cierre del día).
    """
    errores: List[str] = []
    candidatos: List[TasaBCV] = []
    for fuente in _FUENTES:
        try:
            r = fuente()
            if r.tasa > 0:
                candidato = TasaBCV(round(r.tasa, 4), r.fecha, r.fuente)
                candidatos.append(candidato)
                # Si la página oficial directa del BCV respondió con éxito, podemos usarla pero
                # igual comparamos por si acaso para garantizar siempre la tasa más reciente.
            else:
                errores.append(f"{r.fuente}: valor inválido")
        except Exception as ex:
            errores.append(f"{fuente.__name__}: {ex}")

    if candidatos:
        # Ordenar por (fecha valor más reciente, tasa más alta, prioridad a bcv.org.ve)
        candidatos.sort(
            key=lambda c: (c.fecha, c.tasa, 1 if "bcv.org.ve" in c.fuente else 0),
            reverse=True,
        )
        return candidatos[0]

    raise TasaNoDisponibleError("; ".join(errores))


def sincronizar_tasa(db) -> Dict[str, Any]:
    """
    Consulta la tasa y la persiste. Nunca lanza excepciones. Retorna:
    {"ok": bool, "tasa": float, "fecha": str, "fuente": str, "respaldo": bool, "mensaje": str}
    Con ok=False y respaldo=True la tasa devuelta es la última guardada en la BD.
    """
    with _candado:
        try:
            r = obtener_tasa_bcv()
            db.guardar_configuracion({
                "tasa_cambio": f"{r.tasa:.4f}",
                "tasa_ultima_sync": datetime.now().strftime("%Y-%m-%d"),
                "tasa_fecha_valor": r.fecha,
                "tasa_fuente": r.fuente,
                "tasa_estado": "ok",
            })
            return {"ok": True, "tasa": r.tasa, "fecha": r.fecha, "fuente": r.fuente, "respaldo": False,
                    "mensaje": f"Tasa BCV actualizada: {r.tasa:,.2f} Bs./$ (fecha valor {r.fecha})"}
        except Exception as ex:
            # Respaldo: conservar y reportar la última tasa guardada
            try:
                db.guardar_configuracion({"tasa_estado": "error"})
                cfg = db.obtener_configuracion()
                ultima = float(cfg.get("tasa_cambio", "0") or 0)
            except Exception:
                cfg, ultima = {}, 0.0
            return {"ok": False, "tasa": ultima, "fecha": cfg.get("tasa_fecha_valor", ""),
                    "fuente": cfg.get("tasa_fuente", "Manual"), "respaldo": True,
                    "mensaje": f"Tasa BCV guardada: {ultima:,.2f} Bs (Modo sin conexión)"}


def sincronizar_en_segundo_plano(
    db,
    al_terminar: Optional[Callable[[Dict[str, Any]], None]] = None,
    forzar: bool = False,
) -> Optional[threading.Thread]:
    """
    Lanza un hilo daemon que sincroniza la tasa inmediatamente con el BCV.
    - forzar=False (arranque): consulta siempre que el switch automático esté activo, incluso si
      ya sincronizó más temprano hoy (porque el BCV publica nueva tasa en la tarde).
    - forzar=True (botón manual): consulta siempre.
    """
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
            except Exception:
                pass

    hilo = threading.Thread(target=_trabajo, name="SyncTasaBCV", daemon=True)
    hilo.start()
    return hilo


def iniciar_monitor_automatico(
    db,
    al_detectar_cambio: Optional[Callable[[Dict[str, Any]], None]] = None,
    intervalo_segundos: int = INTERVALO_MONITOR_SEGUNDOS,
) -> None:
    """
    Mantiene un vigilante en segundo plano mientras la aplicación esté abierta.
    Revisa periódicamente la página oficial del BCV y, apenas detecta que el BCV publicó
    un nuevo precio, lo actualiza en la base de datos y refresca la interfaz de inmediato.
    """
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
            except Exception:
                pass

    threading.Thread(target=_vigilar, name="MonitorTasaBCV", daemon=True).start()


def describir_estado(cfg: Dict[str, str]) -> Tuple[str, str]:
    """
    Convierte la configuración en (texto_badge, nivel) con nivel in {"ok","aviso","error"}:
    🟢 sincronizada hoy · 🟡 desactualizada/manual · 🔴 error (Modo sin conexión).
    """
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