"""
Exportaciones Nativas Móviles (services/exportaciones.py)
---------------------------------------------------------
Generación ligera 100% Python estándar (sin openpyxl, reportlab ni os.startfile de PC)
para compatibilidad nativa en Android APK.
"""

import csv
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

from database import obtener_ruta_base


def carpeta_reportes() -> str:
    """Devuelve (creándola si hace falta) la carpeta donde se guardan los reportes en almacenamiento móvil."""
    ruta = os.path.join(obtener_ruta_base(), "reportes")
    os.makedirs(ruta, exist_ok=True)
    return ruta


def abrir_archivo(ruta: str) -> None:
    """No-op seguro en Android (los reportes se comparten vía WhatsApp o Flet Share)."""
    return None


def _nombre_archivo(prefijo: str, fecha: str, extension: str) -> str:
    marca = datetime.now().strftime("%H%M%S")
    return os.path.join(carpeta_reportes(), f"{prefijo}_{fecha}_{marca}.{extension}")


def _montos(cfg: Dict[str, str]) -> Dict[str, str]:
    return {
        "base": cfg.get("simbolo_moneda_base", "$"),
        "local": cfg.get("simbolo_moneda_local", "Bs."),
    }


def exportar_corte_excel(
    reporte: Dict[str, Any],
    cfg: Dict[str, str],
    arqueo: Optional[Dict[str, Any]] = None,
) -> str:
    """Genera el reporte de corte diario en CSV nativo compatible con móvil y devuelve su ruta."""
    sim = _montos(cfg)
    ruta = _nombre_archivo("Corte", str(reporte.get("fecha", "hoy")), "csv")
    with open(ruta, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([cfg.get("nombre_comercio", "Comercio")])
        writer.writerow([f"Corte del {reporte.get('fecha', '')}"])
        writer.writerow(["Concepto", "Valor"])
        writer.writerow(["Total recaudado ($)", f"{sim['base']} {float(reporte.get('total_recaudado', 0.0)):,.2f}"])
        writer.writerow(["Total recaudado (Bs.)", f"{sim['local']} {float(reporte.get('total_recaudado_local', 0.0)):,.2f}"])
        writer.writerow(["Ventas directas", f"{sim['base']} {float(reporte.get('total_ventas', 0.0)):,.2f}"])
        writer.writerow(["Abonos de apartados", f"{sim['base']} {float(reporte.get('total_abonos', 0.0)):,.2f}"])
        writer.writerow(["Transacciones válidas", reporte.get("total_transacciones", 0)])
    return ruta


def generar_reporte_z_pdf(
    reporte: Dict[str, Any],
    cfg: Dict[str, str],
    arqueo: Optional[Dict[str, Any]] = None,
) -> str:
    """Genera el resumen de cierre diario en texto estructurado móvil y devuelve su ruta."""
    sim = _montos(cfg)
    b, l = sim["base"], sim["local"]
    ruta = _nombre_archivo("ReporteZ", str(reporte.get("fecha", "hoy")), "txt")
    lineas = [
        f"=== {cfg.get('nombre_comercio', 'Comercio')} ===",
        f"REPORTE DE CIERRE DIARIO - Fecha: {reporte.get('fecha', '')}",
        f"Total recaudado: {b} {float(reporte.get('total_recaudado', 0.0)):,.2f}",
        f"Equivalente en bolívares: {l} {float(reporte.get('total_recaudado_local', 0.0)):,.2f}",
        f"Ventas directas: {b} {float(reporte.get('total_ventas', 0.0)):,.2f}",
        f"Abonos de apartados: {b} {float(reporte.get('total_abonos', 0.0)):,.2f}",
        f"Transacciones válidas: {reporte.get('total_transacciones', 0)}",
    ]
    with open(ruta, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas))
    return ruta


def generar_ticket_pdf(
    venta: Dict[str, Any],
    detalles: List[Dict[str, Any]],
    cfg: Dict[str, str],
) -> str:
    """Genera el comprobante de venta en texto nativo móvil y devuelve su ruta."""
    sim = _montos(cfg)
    b, l = sim["base"], sim["local"]
    tasa = float(venta.get("tasa_cambio") or 0.0)
    total = float(venta.get("total_venta") or 0.0)
    ruta = _nombre_archivo(f"Ticket{int(venta.get('id', 1)):05d}", str(venta.get("fecha_hora", "hoy"))[:10], "txt")
    lineas = [
        f"=== {cfg.get('nombre_comercio', 'Comercio')} ===",
        f"ORDEN #{int(venta.get('id', 1)):05d}",
        f"Fecha: {venta.get('fecha_hora', '')}",
        f"Pago: {venta.get('metodo_pago', '')}",
        "--------------------------------",
    ]
    for d in detalles:
        lineas.append(f"{d.get('cantidad', 1)}x {d.get('nombre', '')} -> {b} {float(d.get('subtotal', 0.0)):,.2f}")
    lineas.extend([
        "--------------------------------",
        f"TOTAL: {b} {total:,.2f} ({l} {total * tasa:,.2f})",
    ])
    with open(ruta, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas))
    return ruta
