"""
Panel Gerencial - Corte Diario (views/corte_caja_view.py)
---------------------------------------------------------
Tres pestañas:
  a) Resumen y Arqueo de Caja  : KPIs + conteo físico de efectivo ($ y Bs.) con diferencias
                                 en verde (sobrante) / rojo (faltante).
  b) Desglose de Métodos de Pago: totales y nº de operaciones de los 5 métodos.
  c) Auditoría de Tickets       : tabla del día con Ver detalle, Re-impresión y Anulación.

Exportaciones: Excel (.xlsx) y Reporte Z (PDF).
Los montos en Bs. salen de la tasa HISTÓRICA de cada ticket (nunca de la tasa actual).
"""

from datetime import datetime
import threading
from typing import Any, Dict, List, Optional

import flet as ft

from database import (
    DatabaseManager,
    METODO_EFECTIVO_BS,
    METODO_EFECTIVO_USD,
    METODOS_PAGO,
)
from services import exportaciones
from services.gemini_service import generar_resumen_cierre
from views.ui_helpers import mostrar_snackbar

_ICONOS_METODO = {
    "Efectivo ($)": ft.Icons.PAYMENTS,
    "Efectivo Bs.": ft.Icons.MONEY,
    "Pago Móvil": ft.Icons.PHONE_ANDROID,
    "Punto de Venta / Tarjeta": ft.Icons.CREDIT_CARD,
    "Transferencia": ft.Icons.ACCOUNT_BALANCE,
}


class CorteCajaView:
    """Controlador y vista del Panel Gerencial de Corte Diario."""

    def __init__(self, page: ft.Page, db: DatabaseManager) -> None:
        self.page = page
        self.db = db
        self.reporte: Dict[str, Any] = {}
        self.cfg: Dict[str, str] = {}
        self.arqueo_guardado: Optional[Dict[str, Any]] = None
        self.esperado_usd = 0.0
        self.esperado_bs = 0.0

        self.txt_fecha = ft.TextField(
            label="Fecha (AAAA-MM-DD)",
            value=datetime.now().strftime("%Y-%m-%d"),
            width=190,
            dense=True,
            prefix_icon=ft.Icons.CALENDAR_MONTH,
            on_submit=lambda e: self._consultar_fecha(),
        )

        # KPIs
        self.lbl_total_usd = ft.Text("$ 0.00", size=26, weight=ft.FontWeight.BOLD, color=ft.Colors.GREEN_600)
        self.lbl_total_local = ft.Text("", size=13, weight=ft.FontWeight.W_600)
        self.lbl_num_ventas = ft.Text("0", size=26, weight=ft.FontWeight.BOLD, color=ft.Colors.BLUE_600)
        self.lbl_anuladas = ft.Text("", size=12)
        self.lbl_promedio = ft.Text("$ 0.00", size=26, weight=ft.FontWeight.BOLD, color=ft.Colors.PURPLE_600)

        # Arqueo
        self.txt_contado_usd = ft.TextField(
            label="Efectivo contado en divisas ($)", value="0.00", expand=True,
            prefix_icon=ft.Icons.PAYMENTS, keyboard_type=ft.KeyboardType.NUMBER,
            on_change=lambda e: self._recalcular_diferencias(),
        )
        self.txt_contado_bs = ft.TextField(
            label="Efectivo contado en bolívares (Bs.)", value="0.00", expand=True,
            prefix_icon=ft.Icons.MONEY, keyboard_type=ft.KeyboardType.NUMBER,
            on_change=lambda e: self._recalcular_diferencias(),
        )
        self.txt_notas = ft.TextField(label="Observaciones del cierre (opcional)", multiline=True, min_lines=2)
        self.lbl_esperado_usd = ft.Text("$ 0.00", size=18, weight=ft.FontWeight.BOLD)
        self.lbl_esperado_bs = ft.Text("Bs. 0.00", size=18, weight=ft.FontWeight.BOLD)
        self.lbl_dif_usd = ft.Text("—", size=20, weight=ft.FontWeight.BOLD)
        self.lbl_dif_bs = ft.Text("—", size=20, weight=ft.FontWeight.BOLD)
        self.lbl_estado_arqueo = ft.Text("", size=12, italic=True)

        # Métodos de pago / tickets
        self.fila_metodos = ft.ResponsiveRow(spacing=12, run_spacing=12)
        # Auditoría: ventas directas vs abonos de apartados, por método
        self.tabla_audit = ft.DataTable(
            heading_row_height=44, column_spacing=22,
            columns=[
                ft.DataColumn(ft.Text("Método", weight=ft.FontWeight.BOLD)),
                ft.DataColumn(ft.Text("Ventas directas", weight=ft.FontWeight.BOLD), numeric=True),
                ft.DataColumn(ft.Text("Abonos apartados", weight=ft.FontWeight.BOLD), numeric=True),
                ft.DataColumn(ft.Text("Total ($ eq.)", weight=ft.FontWeight.BOLD), numeric=True),
                ft.DataColumn(ft.Text("Total (Bs. eq.)", weight=ft.FontWeight.BOLD), numeric=True),
                ft.DataColumn(ft.Text("Recibido (moneda del método)", weight=ft.FontWeight.BOLD), numeric=True),
            ],
            rows=[],
        )
        self.tabla_ventas = ft.DataTable(
            heading_row_height=44,
            data_row_min_height=48,
            column_spacing=22,
            columns=[
                ft.DataColumn(ft.Text("N° Ticket", weight=ft.FontWeight.BOLD)),
                ft.DataColumn(ft.Text("Hora", weight=ft.FontWeight.BOLD)),
                ft.DataColumn(ft.Text("Método", weight=ft.FontWeight.BOLD)),
                ft.DataColumn(ft.Text("Art.", weight=ft.FontWeight.BOLD), numeric=True),
                ft.DataColumn(ft.Text("Total ($)", weight=ft.FontWeight.BOLD), numeric=True),
                ft.DataColumn(ft.Text("Tasa", weight=ft.FontWeight.BOLD), numeric=True),
                ft.DataColumn(ft.Text("Total (Bs.)", weight=ft.FontWeight.BOLD), numeric=True),
                ft.DataColumn(ft.Text("Estado", weight=ft.FontWeight.BOLD)),
                ft.DataColumn(ft.Text("Acciones", weight=ft.FontWeight.BOLD)),
            ],
            rows=[],
        )

        # Resumen de Cierre Inteligente con Gemini IA
        self.progreso_ia_cierre = ft.ProgressBar(
            height=4,
            border_radius=2,
            color="#10B981",
            bgcolor="#E2E8F0",
            visible=False,
        )
        self.txt_analisis_ia = ft.Text(
            "",
            size=14,
            color="#0F172A",
            weight=ft.FontWeight.W_500,
            selectable=True,
        )
        self.tarjeta_ia_cierre = ft.Container(
            visible=False,
            bgcolor="#F0FDF4",
            border=ft.Border.all(1.5, "#10B981"),
            border_radius=14,
            padding=16,
            content=ft.Column(
                spacing=8,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Row(
                                spacing=8,
                                controls=[
                                    ft.Icon(ft.Icons.INSIGHTS_ROUNDED, color="#059669", size=24),
                                    ft.Text(
                                        "Análisis Ejecutivo de Cierre (Gemini IA)",
                                        size=15,
                                        weight=ft.FontWeight.W_800,
                                        color="#065F46",
                                    ),
                                ],
                            ),
                            ft.Container(
                                padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                                bgcolor="#DCFCE7",
                                border_radius=10,
                                content=ft.Text(
                                    "IA EN VIVO",
                                    size=10,
                                    weight=ft.FontWeight.W_800,
                                    color="#059669",
                                ),
                            ),
                        ],
                    ),
                    ft.Divider(height=1, color="#BBF7D0"),
                    self.txt_analisis_ia,
                ],
            ),
        )

    # ------------------------------------------------------------------ build
    def build(self) -> ft.Control:
        """Construye el layout con cabecera, exportaciones y las 3 pestañas."""
        self.refrescar_datos()

        cabecera = ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Row(spacing=10, controls=[
                    ft.Icon(ft.Icons.ASSESSMENT, size=28, color=ft.Colors.BLUE_600),
                    ft.Column(spacing=1, controls=[
                        ft.Text("Panel Gerencial — Corte Diario", size=20, weight=ft.FontWeight.BOLD),
                        ft.Text("Arqueo, métodos de pago y auditoría de tickets", size=12),
                    ]),
                ]),
                ft.Row(spacing=8, controls=[
                    self.txt_fecha,
                    ft.FilledButton("Consultar", icon=ft.Icons.SEARCH, on_click=lambda e: self._consultar_fecha()),
                    ft.OutlinedButton("Hoy", icon=ft.Icons.TODAY, on_click=lambda e: self._ir_a_hoy()),
                    ft.FilledTonalButton("📥 Exportar Corte a Excel (.xlsx)", on_click=self._exportar_excel),
                    ft.FilledTonalButton("📄 Generar Reporte Z en PDF", on_click=self._exportar_pdf),
                ]),
            ],
        )

        tabs = ft.Tabs(
            length=3,
            selected_index=0,
            animation_duration=300,  # transición fluida entre pestañas
            expand=True,
            content=ft.Column(
                expand=True,
                spacing=8,
                controls=[
                    ft.TabBar(tabs=[
                        ft.Tab(label="Resumen y Arqueo", icon=ft.Icons.CALCULATE),
                        ft.Tab(label="Métodos de Pago", icon=ft.Icons.PAYMENTS),
                        ft.Tab(label="Auditoría de Tickets", icon=ft.Icons.FACT_CHECK),
                    ]),
                    ft.TabBarView(expand=True, controls=[
                        self._construir_tab_arqueo(),
                        self._construir_tab_metodos(),
                        self._construir_tab_tickets(),
                    ]),
                ],
            ),
        )
        return ft.Container(expand=True, padding=16, content=ft.Column(expand=True, spacing=12, controls=[cabecera, tabs]))

    # ------------------------------------------------------------ pestañas
    def _tarjeta(self, contenido: ft.Control, expand: Optional[int] = None) -> ft.Container:
        return ft.Container(
            expand=expand, padding=16, border_radius=12,
            border=ft.Border.all(1, ft.Colors.OUTLINE_VARIANT), content=contenido,
        )

    def _kpi(self, titulo: str, icono, color: str, valor: ft.Control, sub: ft.Control) -> ft.Container:
        return self._tarjeta(
            ft.Row(alignment=ft.MainAxisAlignment.SPACE_BETWEEN, controls=[
                ft.Column(spacing=3, controls=[ft.Text(titulo, size=13, weight=ft.FontWeight.W_600), valor, sub]),
                ft.Container(padding=12, border_radius=10, bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
                             content=ft.Icon(icono, size=30, color=color)),
            ]),
            expand=1,
        )

    def _construir_tab_arqueo(self) -> ft.Control:
        kpis = ft.Row(spacing=12, controls=[
            self._kpi("Total recaudado", ft.Icons.MONETIZATION_ON, ft.Colors.GREEN_600,
                      self.lbl_total_usd, self.lbl_total_local),
            self._kpi("Transacciones válidas", ft.Icons.RECEIPT_LONG, ft.Colors.BLUE_600,
                      self.lbl_num_ventas, self.lbl_anuladas),
            self._kpi("Ticket promedio", ft.Icons.TRENDING_UP, ft.Colors.PURPLE_600,
                      self.lbl_promedio, ft.Text("Por cliente atendido", size=12)),
        ])

        fila_boton_ia = ft.Row(
            alignment=ft.MainAxisAlignment.START,
            controls=[
                ft.FilledButton(
                    "Generar Resumen de Cierre con IA",
                    icon=ft.Icons.INSIGHTS_ROUNDED,
                    style=ft.ButtonStyle(
                        bgcolor="#059669",
                        shape=ft.RoundedRectangleBorder(radius=12),
                    ),
                    height=46,
                    on_click=self._generar_resumen_ia,
                ),
            ],
        )

        def bloque_dif(titulo: str, esperado: ft.Text, dif: ft.Text) -> ft.Container:
            return ft.Container(
                expand=1, padding=12, border_radius=8, bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
                content=ft.Column(spacing=4, controls=[
                    ft.Text(titulo, size=12, weight=ft.FontWeight.W_600),
                    ft.Text("Esperado en caja (según ventas):", size=11), esperado,
                    ft.Text("Diferencia (contado − esperado):", size=11), dif,
                ]),
            )

        arqueo = self._tarjeta(ft.Column(spacing=12, controls=[
            ft.Row(spacing=8, controls=[
                ft.Icon(ft.Icons.POINT_OF_SALE, color=ft.Colors.BLUE_600),
                ft.Text("Arqueo de caja — cierre de turno", size=17, weight=ft.FontWeight.BOLD),
            ]),
            ft.Text("Ingrese el efectivo físico contado. Verde = sobrante · Rojo = faltante.", size=12),
            ft.Row(spacing=12, controls=[self.txt_contado_usd, self.txt_contado_bs]),
            ft.Row(spacing=12, controls=[
                bloque_dif("EFECTIVO EN DIVISAS", self.lbl_esperado_usd, self.lbl_dif_usd),
                bloque_dif("EFECTIVO EN BOLÍVARES", self.lbl_esperado_bs, self.lbl_dif_bs),
            ]),
            self.txt_notas,
            ft.Row(alignment=ft.MainAxisAlignment.SPACE_BETWEEN, controls=[
                self.lbl_estado_arqueo,
                ft.FilledButton("Guardar arqueo del turno", icon=ft.Icons.SAVE, on_click=self._guardar_arqueo),
            ]),
        ]))
        return ft.Column(
            expand=True,
            scroll=ft.ScrollMode.AUTO,
            spacing=12,
            controls=[
                kpis,
                fila_boton_ia,
                self.progreso_ia_cierre,
                self.tarjeta_ia_cierre,
                arqueo,
            ],
        )

    def _generar_resumen_ia(self, e: ft.ControlEvent) -> None:
        """Calcula las métricas de la jornada y genera el informe ejecutivo con Gemini IA."""
        fecha = (self.txt_fecha.value or datetime.now().strftime("%Y-%m-%d")).strip()
        r = self.reporte or {}
        tot_usd = float(r.get("total_recaudado", 0.0))
        tot_bs = float(r.get("total_recaudado_local", 0.0))
        cant_ventas = int(r.get("total_transacciones", 0))

        top_producto = "Varios"
        apartados_pendientes = 0

        # Intentar obtener estadísticas auxiliares de la BD
        try:
            if hasattr(self.db, "obtener_conexion"):
                conn = self.db.obtener_conexion()
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT COALESCE(p.nombre, 'Producto') as nombre_producto, SUM(dv.cantidad) as total_cant
                    FROM detalle_ventas dv
                    JOIN ventas v ON v.id = dv.venta_id
                    LEFT JOIN productos p ON p.id = dv.producto_id
                    WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) = strftime('%Y-%m-%d', ?)
                      AND v.estado = 'ACTIVA'
                    GROUP BY dv.producto_id
                    ORDER BY total_cant DESC
                    LIMIT 1;
                    """,
                    (fecha,)
                )
                row_prod = cursor.fetchone()
                if row_prod and row_prod["nombre_producto"]:
                    top_producto = f"{row_prod['nombre_producto']} ({row_prod['total_cant']} unds)"

                cursor.execute("SELECT COUNT(*) as n FROM apartados WHERE estado = 'Pendiente';")
                row_ap = cursor.fetchone()
                if row_ap:
                    apartados_pendientes = int(row_ap["n"])
        except Exception as ex:
            print(f"Error extrayendo datos auxiliares para IA: {ex}")

        # Fallback para top_producto si hay ventas en reporte
        if top_producto == "Varios" and r.get("ventas"):
            top_producto = "Productos oficiales del catálogo"

        self.progreso_ia_cierre.visible = True
        try:
            self.progreso_ia_cierre.update()
        except Exception:
            try:
                self.page.update()
            except Exception:
                pass
        mostrar_snackbar(self.page, "Generando análisis ejecutivo de cierre con IA...", "info")

        def _hilo_analisis():
            try:
                analisis = generar_resumen_cierre(
                    total_usd=tot_usd,
                    total_bs=tot_bs,
                    cantidad_ventas=cant_ventas,
                    top_producto=top_producto,
                    apartados_pendientes=apartados_pendientes,
                    meta_diaria=370.0,
                )
                self.txt_analisis_ia.value = analisis
                self.tarjeta_ia_cierre.visible = True
            except Exception as exc:
                self.txt_analisis_ia.value = f"No se pudo generar el análisis: {exc}"
                self.tarjeta_ia_cierre.visible = True
            finally:
                self.progreso_ia_cierre.visible = False
                try:
                    self.progreso_ia_cierre.update()
                    self.tarjeta_ia_cierre.update()
                    self.txt_analisis_ia.update()
                except Exception:
                    try:
                        self.page.update()
                    except Exception:
                        pass
                mostrar_snackbar(self.page, "¡Resumen de cierre generado con éxito!", "exito")

        t = threading.Thread(target=_hilo_analisis, daemon=True)
        t.start()

    def _construir_tab_metodos(self) -> ft.Control:
        return ft.Column(expand=True, scroll=ft.ScrollMode.AUTO, spacing=14, controls=[
            self.fila_metodos,
            self._tarjeta(ft.Column(spacing=8, controls=[
                ft.Text("Auditoría de ingresos: ventas directas vs. abonos de apartados",
                        size=15, weight=ft.FontWeight.BOLD),
                ft.Row(scroll=ft.ScrollMode.AUTO, controls=[self.tabla_audit]),
            ])),
        ])

    def _construir_tab_tickets(self) -> ft.Control:
        return self._tarjeta(
            ft.Column(expand=True, scroll=ft.ScrollMode.AUTO, controls=[
                ft.Row(scroll=ft.ScrollMode.AUTO, controls=[self.tabla_ventas]),
            ]),
            expand=1,
        )

    # --------------------------------------------------------------- datos
    def refrescar_datos(self) -> None:
        """Consulta el corte de la fecha elegida y actualiza las tres pestañas."""
        try:
            self.cfg = self.db.obtener_configuracion()
        except Exception:
            self.cfg = {}
        self.sb = self.cfg.get("simbolo_moneda_base", "$")
        self.sl = self.cfg.get("simbolo_moneda_local", "Bs.")

        fecha = (self.txt_fecha.value or datetime.now().strftime("%Y-%m-%d")).strip()
        try:
            self.reporte = self.db.obtener_corte_diario(fecha)
            self.arqueo_guardado = self.db.obtener_ultimo_arqueo(fecha)
        except Exception as ex:
            mostrar_snackbar(self.page, f"Error al consultar corte de caja: {ex}", "error")
            return

        r = self.reporte
        n = r["total_transacciones"]
        self.lbl_total_usd.value = f"{self.sb} {r['total_recaudado']:,.2f}"
        self.lbl_total_local.value = (
            f"{self.sl} {r['total_recaudado_local']:,.2f} (tasa de cada pago)\n"
            f"Ventas {self.sb} {r['total_ventas']:,.2f} · Abonos {self.sb} {r['total_abonos']:,.2f}"
        )
        self.lbl_num_ventas.value = str(n)
        self.lbl_anuladas.value = f"{r['total_anuladas']} ticket(s) anulado(s)"
        self.lbl_promedio.value = f"{self.sb} {(r['total_recaudado'] / n if n else 0):,.2f}"

        por_metodo = {m["metodo_pago"]: m for m in r["desglose_metodos"]}
        # Efectivo esperado = lo realmente recibido en cada moneda (ventas directas + abonos)
        self.esperado_usd = float(por_metodo.get(METODO_EFECTIVO_USD, {}).get("recibido_original", 0.0))
        self.esperado_bs = float(por_metodo.get(METODO_EFECTIVO_BS, {}).get("recibido_original", 0.0))
        self.lbl_esperado_usd.value = f"{self.sb} {self.esperado_usd:,.2f}"
        self.lbl_esperado_bs.value = f"{self.sl} {self.esperado_bs:,.2f}"

        if self.arqueo_guardado:
            a = self.arqueo_guardado
            self.txt_contado_usd.value = f"{a['contado_usd']:.2f}"
            self.txt_contado_bs.value = f"{a['contado_bs']:.2f}"
            self.txt_notas.value = a.get("notas") or ""
            self.lbl_estado_arqueo.value = f"Último arqueo guardado: {a['fecha_hora']}"
        else:
            self.txt_contado_usd.value = "0.00"
            self.txt_contado_bs.value = "0.00"
            self.txt_notas.value = ""
            self.lbl_estado_arqueo.value = "Arqueo pendiente para esta fecha."
        self._recalcular_diferencias()
        self._render_metodos()
        self._render_auditoria()
        self._render_tickets()

    @staticmethod
    def _num(texto: Optional[str]) -> Optional[float]:
        """Convierte texto a float aceptando coma decimal; None si es inválido."""
        try:
            return float((texto or "").replace(",", ".").strip() or 0)
        except ValueError:
            return None

    def _aplicar_dif(self, lbl: ft.Text, contado: Optional[float], esperado: float, simbolo: str) -> None:
        if contado is None:
            lbl.value, lbl.color = "Valor inválido", ft.Colors.AMBER_800
            return
        dif = round(contado - esperado, 2)
        if abs(dif) < 0.005:
            lbl.value, lbl.color = f"{simbolo} 0.00 · Cuadrado ✔", ft.Colors.GREEN_600
        elif dif > 0:
            lbl.value, lbl.color = f"+{simbolo} {dif:,.2f} · SOBRANTE", ft.Colors.GREEN_600
        else:
            lbl.value, lbl.color = f"−{simbolo} {abs(dif):,.2f} · FALTANTE", ft.Colors.RED_600

    def _recalcular_diferencias(self) -> None:
        """Recalcula en vivo sobrantes/faltantes cada vez que cambia el conteo."""
        self._aplicar_dif(self.lbl_dif_usd, self._num(self.txt_contado_usd.value), self.esperado_usd, self.sb)
        self._aplicar_dif(self.lbl_dif_bs, self._num(self.txt_contado_bs.value), self.esperado_bs, self.sl)
        try:
            self.page.update()
        except Exception:
            pass  # aún no montado en la página (primer build)

    def consultar_rango(self, periodo: str = "HOY") -> Dict[str, Any]:
        """
        Consulta ventas del rango ('HOY', 'AYER', '7_DIAS', 'MES') usando strftime('%Y-%m-%d', fecha_hora).
        """
        from datetime import date, timedelta

        hoy = date.today()
        p = (periodo or "HOY").upper().strip()
        if p == "AYER":
            f_ini = f_fin = (hoy - timedelta(days=1)).isoformat()
        elif p in ("7_DIAS", "7DIAS"):
            f_ini = (hoy - timedelta(days=6)).isoformat()
            f_fin = hoy.isoformat()
        elif p == "MES":
            f_ini = hoy.replace(day=1).isoformat()
            f_fin = hoy.isoformat()
        else:
            f_ini = f_fin = hoy.isoformat()

        conn = None
        try:
            conn = self.db.obtener_conexion()
            cur = conn.cursor()
            cur.execute(
                """
                SELECT COUNT(*) AS n_ventas,
                       IFNULL(SUM(total_venta), 0.0) AS total_usd,
                       IFNULL(AVG(total_venta), 0.0) AS ticket_promedio
                FROM ventas
                WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(fecha_hora, 'T', ' '), 1, 19)) >= strftime('%Y-%m-%d', ?)
                  AND strftime('%Y-%m-%d', SUBSTR(REPLACE(fecha_hora, 'T', ' '), 1, 19)) <= strftime('%Y-%m-%d', ?)
                  AND estado = 'ACTIVA';
                """,
                (f_ini, f_fin),
            )
            r = cur.fetchone()
            return {
                "periodo": p,
                "fecha_inicio": f_ini,
                "fecha_fin": f_fin,
                "total_transacciones": int(r["n_ventas"] or 0) if r else 0,
                "total_facturado_usd": round(float(r["total_usd"] or 0.0), 2) if r else 0.0,
                "ticket_promedio_usd": round(float(r["ticket_promedio"] or 0.0), 2) if r else 0.0,
            }
        except Exception:
            return {
                "periodo": p,
                "fecha_inicio": f_ini,
                "fecha_fin": f_fin,
                "total_transacciones": 0,
                "total_facturado_usd": 0.0,
                "ticket_promedio_usd": 0.0,
            }
        finally:
            if conn:
                conn.close()

    def _render_metodos(self) -> None:
        self.fila_metodos.controls.clear()
        for m in self.reporte.get("desglose_metodos", []):
            metodo = m["metodo_pago"]
            icono = _ICONOS_METODO.get(metodo, ft.Icons.PAYMENTS)
            self.fila_metodos.controls.append(
                ft.Container(
                    col={"xs": 12, "sm": 6, "md": 4},
                    padding=14,
                    border_radius=12,
                    border=ft.Border.all(1, ft.Colors.OUTLINE_VARIANT),
                    content=ft.Column(
                        spacing=4,
                        controls=[
                            ft.Row(
                                spacing=8,
                                controls=[
                                    ft.Icon(icono, color=ft.Colors.BLUE_600, size=22),
                                    ft.Text(metodo, size=14, weight=ft.FontWeight.BOLD),
                                ],
                            ),
                            ft.Text(f"{self.sb} {float(m.get('subtotal', 0.0)):,.2f}", size=18, weight=ft.FontWeight.BOLD),
                            ft.Text(f"{self.sl} {float(m.get('subtotal_local', 0.0)):,.2f} · {int(m.get('cantidad_operaciones', 0))} op.", size=12),
                        ],
                    ),
                )
            )

    def _render_auditoria(self) -> None:
        self.tabla_audit.rows.clear()
        for m in self.reporte.get("desglose_metodos", []):
            mon = self.sl if m.get("moneda") == "VES" else self.sb
            self.tabla_audit.rows.append(
                ft.DataRow(
                    cells=[
                        ft.DataCell(ft.Text(str(m.get("metodo_pago", "")))),
                        ft.DataCell(ft.Text(f"{self.sb} {float(m.get('ventas_usd', 0.0)):,.2f}")),
                        ft.DataCell(ft.Text(f"{self.sb} {float(m.get('abonos_usd', 0.0)):,.2f}")),
                        ft.DataCell(ft.Text(f"{self.sb} {float(m.get('subtotal', 0.0)):,.2f}")),
                        ft.DataCell(ft.Text(f"{self.sl} {float(m.get('subtotal_local', 0.0)):,.2f}")),
                        ft.DataCell(ft.Text(f"{mon} {float(m.get('recibido_original', 0.0)):,.2f}")),
                    ]
                )
            )

    def _render_tickets(self) -> None:
        self.tabla_ventas.rows.clear()
        for v in self.reporte.get("ventas", []):
            vid = int(v["id"])
            hora = str(v.get("fecha_hora", ""))[11:19]
            estado = str(v.get("estado", "ACTIVA"))
            self.tabla_ventas.rows.append(
                ft.DataRow(
                    cells=[
                        ft.DataCell(ft.Text(f"#{vid:06d}")),
                        ft.DataCell(ft.Text(hora)),
                        ft.DataCell(ft.Text(str(v.get("metodo_pago", "")))),
                        ft.DataCell(ft.Text(str(v.get("total_unidades", 0)))),
                        ft.DataCell(ft.Text(f"{self.sb} {float(v.get('total_venta', 0.0)):,.2f}")),
                        ft.DataCell(ft.Text(f"{float(v.get('tasa_cambio', 0.0)):,.2f}")),
                        ft.DataCell(ft.Text(f"{self.sl} {float(v.get('total_moneda_local', 0.0)):,.2f}")),
                        ft.DataCell(ft.Text(estado)),
                        ft.DataCell(ft.Text("—")),
                    ]
                )
            )

    def _consultar_fecha(self) -> None:
        self.refrescar_datos()
        try:
            self.page.update()
        except Exception:
            pass

    def _ir_a_hoy(self) -> None:
        self.txt_fecha.value = datetime.now().strftime("%Y-%m-%d")
        self._consultar_fecha()

    def _guardar_arqueo(self, e: Optional[ft.ControlEvent] = None) -> None:
        c_usd = self._num(self.txt_contado_usd.value)
        c_bs = self._num(self.txt_contado_bs.value)
        if c_usd is None or c_bs is None:
            mostrar_snackbar(self.page, "Ingrese montos numéricos válidos para el arqueo.", "advertencia")
            return
        fecha = (self.txt_fecha.value or datetime.now().strftime("%Y-%m-%d")).strip()
        try:
            self.db.guardar_arqueo(
                {
                    "fecha": fecha,
                    "esperado_usd": self.esperado_usd,
                    "esperado_bs": self.esperado_bs,
                    "contado_usd": c_usd,
                    "contado_bs": c_bs,
                    "notas": self.txt_notas.value or "",
                }
            )
            self.refrescar_datos()
            mostrar_snackbar(self.page, "Arqueo guardado correctamente.", "exito")
        except Exception as ex:
            mostrar_snackbar(self.page, f"Error al guardar arqueo: {ex}", "error")

    def _exportar_excel(self, e: Optional[ft.ControlEvent] = None) -> None:
        try:
            ruta = exportaciones.exportar_corte_excel(self.reporte, self.cfg, self.arqueo_guardado)
            mostrar_snackbar(self.page, f"Reporte exportado: {ruta}", "exito")
        except Exception as ex:
            mostrar_snackbar(self.page, f"Error al exportar: {ex}", "error")

    def _exportar_pdf(self, e: Optional[ft.ControlEvent] = None) -> None:
        try:
            ruta = exportaciones.generar_reporte_z_pdf(self.reporte, self.cfg, self.arqueo_guardado)
            mostrar_snackbar(self.page, f"Reporte Z generado: {ruta}", "exito")
        except Exception as ex:
            mostrar_snackbar(self.page, f"Error al generar Reporte Z: {ex}", "error")

