"""
Vista Móvil de Estadísticas, Reportes y Cierre de Caja (views/estadisticas_view.py)
---------------------------------------------------------------------------------
Módulo de analítica y auditoría comercial 100% optimizado para smartphones:
- Filtro táctil por período: 'Hoy', 'Ayer', 'Últimos 7 Días' y 'Este Mes'.
- Tarjetas de KPIs ejecutivos: Total Facturado ($ y Bs), Ganancia Bruta, Margen y Ticket Promedio.
- Desglose por métodos de pago (Pago Móvil, Efectivo $, Punto de Venta, Zelle).
- Ranking visual del Top 5 de productos más vendidos.
- Historial táctil de tickets con modal de detalle y reenvío de recibos por WhatsApp.
- Generador de Resumen Ejecutivo de Cierre de Caja con IA y botón de envío directo a WhatsApp.
"""

import logging
import threading
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional
import flet as ft
from database import DatabaseManager
from services.gemini_service import generar_resumen_cierre
from services.supabase_service import SupabaseService
from services.whatsapp_service import abrir_whatsapp
from views.ui_helpers import (
    COLOR_BG,
    COLOR_BORDER,
    COLOR_CARD,
    COLOR_PRIMARY,
    COLOR_PRIMARY_DARK,
    COLOR_SECONDARY,
    COLOR_SLATE_DARK,
    COLOR_SLATE_MUTED,
    boton_confirmar,
    boton_volver,
    copiar_al_portapapeles,
    mostrar_snackbar,
    sombra_tarjeta,
)

logger = logging.getLogger("estadisticas_view")


class EstadisticasView:
    """
    Controlador y vista móvil de Métricas, Reportes y Cierre de Jornada.
    """

    def __init__(
        self,
        page: ft.Page,
        db: DatabaseManager,
        supabase_svc: Optional[SupabaseService] = None,
        obtener_tasa_fn: Optional[Any] = None,
    ) -> None:
        self.page = page
        self.db = db
        self.supabase_svc = supabase_svc or SupabaseService()
        self.obtener_tasa_fn = obtener_tasa_fn or (lambda: 887.30)

        # Período activo: "HOY", "AYER", "7_DIAS", "MES"
        self.periodo_activo: str = "HOY"
        self.fecha_inicio_str: str = date.today().isoformat()
        self.fecha_fin_str: str = date.today().isoformat()

        # Datos calculados
        self.metricas: Dict[str, Any] = {}
        self.ventas_historial: List[Dict[str, Any]] = []
        self.top_productos: List[Dict[str, Any]] = []
        self.desglose_pagos: List[Dict[str, Any]] = []

        # Controles de UI
        self.lbl_rango_fechas = ft.Text("Hoy", size=13, weight=ft.FontWeight.W_700, color=COLOR_SLATE_MUTED)

        # Chips de selección de período
        self.chip_hoy = ft.Chip(
            label=ft.Text("Hoy"),
            selected=True,
            selected_color="#DCFCE7",
            on_select=lambda _: self._cambiar_periodo("HOY"),
        )
        self.chip_ayer = ft.Chip(
            label=ft.Text("Ayer"),
            selected=False,
            selected_color="#E0F2FE",
            on_select=lambda _: self._cambiar_periodo("AYER"),
        )
        self.chip_7dias = ft.Chip(
            label=ft.Text("7 Días"),
            selected=False,
            selected_color="#F3E8FF",
            on_select=lambda _: self._cambiar_periodo("7_DIAS"),
        )
        self.chip_mes = ft.Chip(
            label=ft.Text("Este Mes"),
            selected=False,
            selected_color="#FEF3C7",
            on_select=lambda _: self._cambiar_periodo("MES"),
        )

        # Contenedores dinámicos
        self.col_kpis = ft.Column(spacing=10)
        self.col_metodos_pago = ft.Column(spacing=8)
        self.col_top_productos = ft.Column(spacing=8)
        self.col_historial_ventas = ft.Column(spacing=8)

        # Contenedor con scroll vertical adaptativo
        self.scroll_principal = ft.Column(
            scroll=ft.ScrollMode.ADAPTIVE,
            expand=True,
            spacing=14,
            controls=[
                self.col_kpis,
                self.col_metodos_pago,
                self.col_top_productos,
                self.col_historial_ventas,
                ft.Container(height=40),  # Buffer táctil
            ],
        )

    # =========================================================================
    # LÓGICA DE CÁLCULO Y CONSULTA SQL
    # =========================================================================

    def _cambiar_periodo(self, periodo: str) -> None:
        self.periodo_activo = periodo
        hoy = date.today()

        if periodo == "HOY":
            self.fecha_inicio_str = hoy.isoformat()
            self.fecha_fin_str = hoy.isoformat()
            self.lbl_rango_fechas.value = f"Hoy ({hoy.strftime('%d/%m/%Y')})"
        elif periodo == "AYER":
            ayer = hoy - timedelta(days=1)
            self.fecha_inicio_str = ayer.isoformat()
            self.fecha_fin_str = ayer.isoformat()
            self.lbl_rango_fechas.value = f"Ayer ({ayer.strftime('%d/%m/%Y')})"
        elif periodo == "7_DIAS":
            inicio_7d = hoy - timedelta(days=6)
            self.fecha_inicio_str = inicio_7d.isoformat()
            self.fecha_fin_str = hoy.isoformat()
            self.lbl_rango_fechas.value = f"{inicio_7d.strftime('%d/%m')} al {hoy.strftime('%d/%m/%Y')}"
        elif periodo == "MES":
            inicio_mes = hoy.replace(day=1)
            self.fecha_inicio_str = inicio_mes.isoformat()
            self.fecha_fin_str = hoy.isoformat()
            self.lbl_rango_fechas.value = f"Mes de {hoy.strftime('%B %Y')}"

        self.chip_hoy.selected = periodo == "HOY"
        self.chip_ayer.selected = periodo == "AYER"
        self.chip_7dias.selected = periodo == "7_DIAS"
        self.chip_mes.selected = periodo == "MES"

        try:
            self.chip_hoy.update()
            self.chip_ayer.update()
            self.chip_7dias.update()
            self.chip_mes.update()
            self.lbl_rango_fechas.update()
        except Exception:
            pass

        self.refrescar_datos()

    def sincronizar_desde_nube_en_segundo_plano(self) -> None:
        """Sincroniza ventas recientes de Supabase hacia SQLite local en segundo plano sin bloquear UI."""
        if getattr(self, "_sync_nube_en_curso", False):
            return
        self._sync_nube_en_curso = True

        def _worker():
            try:
                if self.supabase_svc and hasattr(self.supabase_svc, "listar_ventas_rango"):
                    ventas_nube = self.supabase_svc.listar_ventas_rango(dias=35)
                    if ventas_nube:
                        self.refrescar_datos(sincronizar_nube=False)
            except Exception as ex:
                logger.warning(f"Aviso sincronizando ventas en segundo plano: {ex}")
            finally:
                self._sync_nube_en_curso = False

        threading.Thread(target=_worker, daemon=True).start()

    def refrescar_datos(self, sincronizar_nube: bool = False) -> None:
        """Calcula todas las métricas, ventas y rankings para el rango de fechas."""
        if sincronizar_nube:
            self.sincronizar_desde_nube_en_segundo_plano()
        conn = None
        try:
            conn = self.db.obtener_conexion()
            cursor = conn.cursor()

            f_ini = self.fecha_inicio_str
            f_fin = self.fecha_fin_str

            # 1. Ventas directas activas (usando strftime('%Y-%m-%d', ...) normalizado)
            cursor.execute(
                """
                SELECT v.id, v.fecha_hora, v.total_venta, v.metodo_pago, v.estado,
                       IFNULL(v.cliente_nombre, 'Consumidor Final') AS cliente_nombre,
                       IFNULL(v.cliente_telefono, '') AS cliente_telefono,
                       IFNULL(v.tasa_cambio, 0) AS tasa_cambio,
                       IFNULL(v.costo_delivery_usd, 0) AS costo_delivery_usd,
                       COUNT(dv.id) AS cant_items,
                       IFNULL(SUM(dv.cantidad), 0) AS total_unidades
                FROM ventas v
                LEFT JOIN detalle_ventas dv ON dv.venta_id = v.id
                WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) >= strftime('%Y-%m-%d', ?)
                  AND strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) <= strftime('%Y-%m-%d', ?)
                GROUP BY v.id
                ORDER BY v.fecha_hora DESC;
                """,
                (f_ini, f_fin),
            )
            todas_ventas = [dict(r) for r in cursor.fetchall()]
            ventas_activas = [v for v in todas_ventas if v.get("estado") == "ACTIVA"]
            total_ventas_usd = sum(float(v.get("total_venta", 0.0)) for v in ventas_activas)
            total_delivery_usd = sum(float(v.get("costo_delivery_usd", 0.0) or 0.0) for v in ventas_activas)
            ventas_netas_productos_usd = max(0.0, round(total_ventas_usd - total_delivery_usd, 2))

            # 2. Abonos de apartados en el rango
            cursor.execute(
                """
                SELECT ab.id, ab.apartado_id, ab.fecha_hora, ab.metodo_pago, ab.monto_usd,
                       ab.monto_bs, IFNULL(ab.tasa_cambio, 0) AS tasa_cambio,
                       IFNULL(ab.referencia, '') AS referencia,
                       IFNULL(a.cliente_nombre, 'Cliente') AS cliente_nombre
                FROM abonos_apartados ab
                JOIN apartados a ON a.id = ab.apartado_id
                WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(ab.fecha_hora, 'T', ' '), 1, 19)) >= strftime('%Y-%m-%d', ?)
                  AND strftime('%Y-%m-%d', SUBSTR(REPLACE(ab.fecha_hora, 'T', ' '), 1, 19)) <= strftime('%Y-%m-%d', ?)
                ORDER BY ab.fecha_hora DESC;
                """,
                (f_ini, f_fin),
            )
            abonos_rango = [dict(r) for r in cursor.fetchall()]
            total_abonos_usd = sum(float(ab.get("monto_usd", 0.0)) for ab in abonos_rango)

            # 3. Ganancia bruta estimada
            cursor.execute(
                """
                SELECT SUM((dv.precio_unitario - IFNULL(p.precio_costo, 0)) * dv.cantidad) AS ganancia
                FROM detalle_ventas dv
                JOIN ventas v ON v.id = dv.venta_id
                JOIN productos p ON p.id = dv.producto_id
                WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) >= strftime('%Y-%m-%d', ?)
                  AND strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) <= strftime('%Y-%m-%d', ?)
                  AND v.estado = 'ACTIVA';
                """,
                (f_ini, f_fin),
            )
            r_gan = cursor.fetchone()
            ganancia_usd = float(r_gan["ganancia"]) if r_gan and r_gan["ganancia"] else 0.0

            # 4. Desglose de métodos de pago
            cursor.execute(
                """
                SELECT p.metodo_pago, SUM(p.monto_usd) AS usd, SUM(p.monto_bs) AS bs, COUNT(*) AS cant
                FROM pagos_venta p
                JOIN ventas v ON v.id = p.venta_id
                WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) >= strftime('%Y-%m-%d', ?)
                  AND strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) <= strftime('%Y-%m-%d', ?)
                  AND v.estado = 'ACTIVA'
                GROUP BY p.metodo_pago;
                """,
                (f_ini, f_fin),
            )
            pagos_ventas = [dict(r) for r in cursor.fetchall()]

            # 5. Top 5 productos más vendidos
            cursor.execute(
                """
                SELECT p.nombre, SUM(dv.cantidad) AS total_unidades, SUM(dv.subtotal) AS total_recaudado
                FROM detalle_ventas dv
                JOIN ventas v ON v.id = dv.venta_id
                JOIN productos p ON p.id = dv.producto_id
                WHERE strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) >= strftime('%Y-%m-%d', ?)
                  AND strftime('%Y-%m-%d', SUBSTR(REPLACE(v.fecha_hora, 'T', ' '), 1, 19)) <= strftime('%Y-%m-%d', ?)
                  AND v.estado = 'ACTIVA'
                GROUP BY dv.producto_id
                ORDER BY total_unidades DESC
                LIMIT 5;
                """,
                (f_ini, f_fin),
            )
            top_prods = [dict(r) for r in cursor.fetchall()]

            # Totales consolidados
            recaudacion_total_usd = round(total_ventas_usd + total_abonos_usd, 2)
            tasa = self.obtener_tasa_fn()
            recaudacion_total_bs = round(recaudacion_total_usd * tasa, 2)
            n_transacciones = len(ventas_activas)
            ticket_promedio = round(total_ventas_usd / n_transacciones, 2) if n_transacciones > 0 else 0.0
            margen_pct = round((ganancia_usd / total_ventas_usd) * 100, 1) if total_ventas_usd > 0 else 0.0

            self.metricas = {
                "total_recaudado_usd": recaudacion_total_usd,
                "total_recaudado_bs": recaudacion_total_bs,
                "ventas_usd": round(total_ventas_usd, 2),
                "ventas_netas_productos_usd": ventas_netas_productos_usd,
                "delivery_recaudado_usd": round(total_delivery_usd, 2),
                "delivery_recaudado_bs": round(total_delivery_usd * tasa, 2),
                "abonos_usd": round(total_abonos_usd, 2),
                "ganancia_usd": round(ganancia_usd, 2),
                "margen_pct": margen_pct,
                "n_transacciones": n_transacciones,
                "ticket_promedio": ticket_promedio,
                "n_anuladas": sum(1 for v in todas_ventas if v.get("estado") == "ANULADA"),
            }
            self.ventas_historial = todas_ventas
            self.top_productos = top_prods
            self.desglose_pagos = pagos_ventas

        except Exception as ex:
            logger.error(f"Error calculando métricas de estadísticas: {ex}")
        finally:
            if conn:
                conn.close()

        self._renderizar_dashboard()

    # =========================================================================
    # RENDERIZADO VISUAL DEL DASHBOARD MÓVIL
    # =========================================================================

    def _renderizar_dashboard(self) -> None:
        tasa = self.obtener_tasa_fn()
        m = self.metricas

        # ---------------------------------------------------------------------
        # 1. KPIs Financieros Principales
        # ---------------------------------------------------------------------
        self.col_kpis.controls.clear()
        self.col_kpis.controls.append(
            ft.Container(
                bgcolor=COLOR_SLATE_DARK,
                border_radius=20,
                padding=ft.Padding.all(16),
                shadow=sombra_tarjeta(),
                content=ft.Column(
                    spacing=6,
                    controls=[
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Text("TOTAL FACTURADO", size=12, weight=ft.FontWeight.W_800, color="#94A3B8"),
                                ft.Container(
                                    bgcolor="#1E293B",
                                    padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                                    border_radius=10,
                                    content=ft.Text(f"BCV: {tasa:,.2f}", size=11, weight=ft.FontWeight.W_700, color="#38BDF8"),
                                ),
                            ],
                        ),
                        ft.Text(
                            f"$ {m.get('total_recaudado_usd', 0.0):,.2f}",
                            size=28,
                            weight=ft.FontWeight.W_900,
                            color="#34D399",  # Verde esmeralda brillante
                        ),
                        ft.Text(
                            f"{m.get('total_recaudado_bs', 0.0):,.2f} Bs.",
                            size=16,
                            weight=ft.FontWeight.W_700,
                            color="#60A5FA",  # Azul celeste brillante
                        ),
                        ft.Divider(height=1, color="#334155"),
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Text(f"🛍️ Productos: ${m.get('ventas_netas_productos_usd', m.get('ventas_usd', 0.0)):,.2f}", size=12, color="#E2E8F0", weight=ft.FontWeight.W_600),
                                ft.Text(f"🛵 Delivery: ${m.get('delivery_recaudado_usd', 0.0):,.2f}", size=12, color="#FDE68A", weight=ft.FontWeight.W_700),
                                ft.Text(f"📌 Abonos: ${m.get('abonos_usd', 0.0):,.2f}", size=12, color="#E2E8F0"),
                            ],
                        ),
                    ],
                ),
            )
        )

        # Fila de métricas complementarias (Ganancia y Ticket Promedio)
        self.col_kpis.controls.append(
            ft.Row(
                spacing=10,
                controls=[
                    ft.Container(
                        expand=True,
                        bgcolor=COLOR_CARD,
                        border_radius=16,
                        border=ft.Border.all(1, COLOR_BORDER),
                        padding=12,
                        content=ft.Column(
                            spacing=3,
                            controls=[
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    controls=[
                                        ft.Text("Ganancia", size=12, weight=ft.FontWeight.W_700, color=COLOR_SLATE_MUTED),
                                        ft.Container(
                                            bgcolor="#DCFCE7",
                                            padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                                            border_radius=6,
                                            content=ft.Text(f"+{m.get('margen_pct', 0.0)}%", size=10, weight=ft.FontWeight.W_800, color=COLOR_PRIMARY_DARK),
                                        ),
                                    ],
                                ),
                                ft.Text(f"${m.get('ganancia_usd', 0.0):,.2f}", size=18, weight=ft.FontWeight.W_800, color=COLOR_PRIMARY_DARK),
                                ft.Text("Margen Bruto", size=10, color=COLOR_SLATE_MUTED),
                            ],
                        ),
                    ),
                    ft.Container(
                        expand=True,
                        bgcolor=COLOR_CARD,
                        border_radius=16,
                        border=ft.Border.all(1, COLOR_BORDER),
                        padding=12,
                        content=ft.Column(
                            spacing=3,
                            controls=[
                                ft.Text("Ticket Promedio", size=12, weight=ft.FontWeight.W_700, color=COLOR_SLATE_MUTED),
                                ft.Text(f"${m.get('ticket_promedio', 0.0):,.2f}", size=18, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                                ft.Text(f"{m.get('n_transacciones', 0)} ventas activas", size=10, color=COLOR_SLATE_MUTED),
                            ],
                        ),
                    ),
                ],
            )
        )

        # ---------------------------------------------------------------------
        # 2. Desglose por Método de Pago
        # ---------------------------------------------------------------------
        self.col_metodos_pago.controls.clear()
        self.col_metodos_pago.controls.append(
            ft.Text("Desglose de Métodos de Pago", size=15, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK)
        )
        if not self.desglose_pagos:
            self.col_metodos_pago.controls.append(
                ft.Container(
                    bgcolor=COLOR_CARD,
                    border_radius=12,
                    padding=14,
                    content=ft.Text("No hay cobros registrados en este período.", size=13, color=COLOR_SLATE_MUTED),
                )
            )
        else:
            total_usd_pagos = sum(float(p.get("usd", 0.0) or 0.0) for p in self.desglose_pagos) or 1.0
            filas_metodos = []
            for p in self.desglose_pagos:
                m_nom = str(p.get("metodo_pago", "Otro"))
                m_usd = float(p.get("usd", 0.0) or 0.0)
                m_bs = float(p.get("bs", 0.0) or 0.0)
                porcentaje = min(1.0, max(0.0, m_usd / total_usd_pagos))

                filas_metodos.append(
                    ft.Container(
                        bgcolor=COLOR_CARD,
                        border_radius=12,
                        border=ft.Border.all(1, COLOR_BORDER),
                        padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                        content=ft.Column(
                            spacing=4,
                            controls=[
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    controls=[
                                        ft.Text(m_nom, size=13, weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK),
                                        ft.Text(f"${m_usd:,.2f} ({m_bs:,.2f} Bs.)", size=13, weight=ft.FontWeight.W_800, color=COLOR_PRIMARY_DARK),
                                    ],
                                ),
                                ft.ProgressBar(value=porcentaje, height=5, border_radius=3, color=COLOR_PRIMARY, bgcolor="#F1F5F9"),
                            ],
                        ),
                    )
                )
            self.col_metodos_pago.controls.extend(filas_metodos)

        # ---------------------------------------------------------------------
        # 3. Top 5 Productos Más Vendidos
        # ---------------------------------------------------------------------
        self.col_top_productos.controls.clear()
        self.col_top_productos.controls.append(
            ft.Text("Productos Más Vendidos", size=15, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK)
        )
        if not self.top_productos:
            self.col_top_productos.controls.append(
                ft.Container(
                    bgcolor=COLOR_CARD,
                    border_radius=12,
                    padding=14,
                    content=ft.Text("Sin movimientos de inventario en este período.", size=13, color=COLOR_SLATE_MUTED),
                )
            )
        else:
            medallas = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣"]
            for i, prod in enumerate(self.top_productos):
                med = medallas[i] if i < len(medallas) else "📦"
                self.col_top_productos.controls.append(
                    ft.Container(
                        bgcolor=COLOR_CARD,
                        border_radius=12,
                        border=ft.Border.all(1, COLOR_BORDER),
                        padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                        content=ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Row(
                                    spacing=8,
                                    expand=True,
                                    controls=[
                                        ft.Text(med, size=20),
                                        ft.Column(
                                            spacing=2,
                                            expand=True,
                                            controls=[
                                                ft.Text(prod["nombre"], size=13, weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                                                ft.Text(f"{prod['total_unidades']} unidades vendidas", size=11, color=COLOR_SLATE_MUTED),
                                            ],
                                        ),
                                    ],
                                ),
                                ft.Text(f"${float(prod['total_recaudado']):,.2f}", size=14, weight=ft.FontWeight.W_800, color=COLOR_PRIMARY_DARK),
                            ],
                        ),
                    )
                )

        # ---------------------------------------------------------------------
        # 4. Historial Táctil de Operaciones (Tickets)
        # ---------------------------------------------------------------------
        self.col_historial_ventas.controls.clear()
        self.col_historial_ventas.controls.append(
            ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Text("Historial de Ventas", size=15, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                    ft.Text(f"{len(self.ventas_historial)} tickets", size=12, color=COLOR_SLATE_MUTED),
                ],
            )
        )
        if not self.ventas_historial:
            self.col_historial_ventas.controls.append(
                ft.Container(
                    bgcolor=COLOR_CARD,
                    border_radius=12,
                    padding=20,
                    alignment=ft.Alignment(0, 0),
                    content=ft.Text("No hay ventas registradas en esta fecha.", size=13, color=COLOR_SLATE_MUTED),
                )
            )
        else:
            for v in self.ventas_historial[:15]:  # Mostrar los primeros 15 más recientes
                vid = int(v.get("id", 0))
                hora_str = str(v.get("fecha_hora", ""))[11:16] or "--:--"
                total_usd = float(v.get("total_venta", 0.0))
                total_bs = round(total_usd * tasa, 2)
                estado = str(v.get("estado", "ACTIVA"))
                es_activa = estado == "ACTIVA"

                card_venta = ft.Container(
                    bgcolor=COLOR_CARD,
                    border_radius=14,
                    border=ft.Border.all(1, COLOR_BORDER if es_activa else "#FECACA"),
                    padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                    content=ft.Column(
                        spacing=6,
                        controls=[
                            ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                controls=[
                                    ft.Row(
                                        spacing=6,
                                        controls=[
                                            ft.Text(f"#{vid:04d}", size=13, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                                            ft.Text(f"• {hora_str}", size=12, color=COLOR_SLATE_MUTED),
                                            ft.Container(
                                                bgcolor="#DCFCE7" if es_activa else "#FEE2E2",
                                                padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                                                border_radius=6,
                                                content=ft.Text(estado, size=10, weight=ft.FontWeight.W_700, color="#15803D" if es_activa else "#B91C1C"),
                                            ),
                                        ],
                                    ),
                                    ft.Text(f"$ {total_usd:,.2f}", size=15, weight=ft.FontWeight.W_800, color=COLOR_PRIMARY_DARK if es_activa else "#94A3B8"),
                                ],
                            ),
                            ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                controls=[
                                    ft.Text(f"Cliente: {v.get('cliente_nombre', 'Cliente')}", size=12, color=COLOR_SLATE_MUTED),
                                    ft.Text(f"{total_bs:,.2f} Bs.", size=12, weight=ft.FontWeight.W_700, color=COLOR_SECONDARY),
                                ],
                            ),
                            ft.Row(
                                alignment=ft.MainAxisAlignment.END,
                                spacing=4,
                                controls=[
                                    *(
                                        [
                                            ft.TextButton(
                                                content="Anular",
                                                icon=ft.Icons.UNDO_ROUNDED,
                                                style=ft.ButtonStyle(color="#DC2626"),
                                                tooltip="Anular venta por error y devolver productos al stock",
                                                on_click=lambda e, venta=v: self._confirmar_anular_venta(venta),
                                            )
                                        ]
                                        if es_activa
                                        else []
                                    ),
                                    ft.TextButton(
                                        content="Ver Detalle",
                                        icon=ft.Icons.RECEIPT_LONG_ROUNDED,
                                        on_click=lambda e, venta=v: self._ver_detalle_ticket(venta),
                                    ),
                                    ft.IconButton(
                                        icon=ft.Icons.SHARE_ROUNDED,
                                        icon_size=18,
                                        icon_color=COLOR_SECONDARY,
                                        tooltip="Reenviar Recibo",
                                        on_click=lambda e, venta=v: self._compartir_recibo_whatsapp(venta),
                                    ),
                                ],
                            ),
                        ],
                    ),
                )
                self.col_historial_ventas.controls.append(card_venta)

        try:
            self.page.update()
        except Exception:
            pass

    # =========================================================================
    # ACCIONES: DETALLE DE TICKET Y REENVÍO WHATSAPP
    # =========================================================================

    def _confirmar_anular_venta(self, venta: Dict[str, Any]) -> None:
        """Pide confirmación en lenguaje claro y anula una venta devolviendo el stock automáticamente."""
        vid = int(venta.get("id", 0))
        tot_usd = float(venta.get("total_venta", 0.0))
        tasa = self.obtener_tasa_fn()
        tot_bs = round(tot_usd * tasa, 2)
        cli = venta.get("cliente_nombre") or "Cliente General"

        def _ejecutar_anulacion(_=None):
            self.page.pop_dialog()
            anulada_ok = False
            try:
                self.db.anular_venta(vid, "Corrección de cobro desde Reportes")
                anulada_ok = True
            except Exception as ex_db:
                logger.debug(f"Aviso anulando en BD local: {ex_db}")

            if self.supabase_svc is not None and hasattr(self.supabase_svc, "anular_venta"):
                try:
                    if self.supabase_svc.anular_venta(vid, "Corrección de cobro desde Reportes"):
                        anulada_ok = True
                except Exception as ex_sp:
                    logger.debug(f"Aviso anulando en Supabase: {ex_sp}")

            venta["estado"] = "ANULADA"
            self.refrescar_datos()
            mostrar_snackbar(
                self.page,
                f"✅ Ticket #{vid:04d} anulado. Los productos regresaron al inventario.",
                "exito" if anulada_ok else "info",
            )

        self.page.show_dialog(
            ft.AlertDialog(
                modal=True,
                shape=ft.RoundedRectangleBorder(radius=20),
                title=ft.Row(
                    spacing=8,
                    controls=[
                        ft.Icon(ft.Icons.UNDO_ROUNDED, color="#DC2626", size=26),
                        ft.Text(f"¿Anular Ticket #{vid:04d}?", size=18, weight=ft.FontWeight.W_900, color=COLOR_SLATE_DARK),
                    ],
                ),
                content=ft.Container(
                    width=340,
                    content=ft.Column(
                        tight=True,
                        spacing=10,
                        controls=[
                            ft.Text(
                                "Si registraste esta venta por error, puedes anularla con total tranquilidad:",
                                size=14,
                                color=COLOR_SLATE_DARK,
                            ),
                            ft.Container(
                                padding=12,
                                bgcolor="#FEF2F2",
                                border=ft.Border.all(1, "#FECACA"),
                                border_radius=12,
                                content=ft.Column(
                                    spacing=4,
                                    controls=[
                                        ft.Text(f"👤 Cliente: {cli}", size=14, weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK),
                                        ft.Text(f"💵 Monto: ${tot_usd:,.2f} ({tot_bs:,.2f} Bs.)", size=15, weight=ft.FontWeight.W_900, color="#DC2626"),
                                        ft.Text("📦 Los productos volverán a sumarse al inventario automáticamente.", size=13, weight=ft.FontWeight.W_600, color="#065F46"),
                                    ],
                                ),
                            ),
                        ],
                    ),
                ),
                actions=[
                    boton_volver("No, Conservar Venta", on_click=lambda e: self.page.pop_dialog()),
                    boton_confirmar(
                        "Sí, Anular y Devolver Stock",
                        icono=ft.Icons.RESTORE_ROUNDED,
                        color_bg="#DC2626",
                        on_click=_ejecutar_anulacion,
                    ),
                ],
            )
        )

    def _ver_detalle_ticket(self, venta: Dict[str, Any]) -> None:
        vid = int(venta["id"])
        items = []
        try:
            items = self.db.obtener_detalle_venta(vid)
        except Exception as ex:
            logger.error(f"Error consultando detalle: {ex}")

        if not items:
            items = venta.get("detalle_ventas") or venta.get("items") or []

        lista_items_ui = []
        for it in items:
            prod_obj = it.get("productos") if isinstance(it.get("productos"), dict) else {}
            nom = it.get("nombre") or (prod_obj or {}).get("nombre") or f"Producto #{it.get('producto_id')}"
            cant = int(it.get("cantidad", 1))
            p_unit = float(it.get("precio_unitario", 0.0))
            sub = float(it.get("subtotal", round(cant * p_unit, 2)))
            lista_items_ui.append(
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Column(
                            spacing=1,
                            controls=[
                                ft.Text(nom, size=13, weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK),
                                ft.Text(f"{cant} un. x ${p_unit:,.2f}", size=11, color=COLOR_SLATE_MUTED),
                            ],
                        ),
                        ft.Text(f"${sub:,.2f}", size=13, weight=ft.FontWeight.W_800, color=COLOR_PRIMARY_DARK),
                    ],
                )
            )

        self.page.show_dialog(
            ft.AlertDialog(
                modal=True,
                title=ft.Row([
                    ft.Icon(ft.Icons.RECEIPT_ROUNDED, color=COLOR_PRIMARY),
                    ft.Text(f"Ticket #{vid:04d}", weight=ft.FontWeight.W_800),
                ], spacing=8),
                content=ft.Container(
                    width=320,
                    content=ft.Column(
                        tight=True,
                        scroll=ft.ScrollMode.ADAPTIVE,
                        spacing=10,
                        controls=[
                            ft.Text(f"Fecha: {venta.get('fecha_hora', '')}", size=12, color=COLOR_SLATE_MUTED),
                            ft.Text(f"Cliente: {venta.get('cliente_nombre', 'Consumidor Final')}", size=13, weight=ft.FontWeight.W_700),
                            ft.Divider(height=1, color=COLOR_BORDER),
                            *lista_items_ui,
                            ft.Divider(height=1, color=COLOR_BORDER),
                            ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                controls=[
                                    ft.Text("TOTAL:", weight=ft.FontWeight.W_800),
                                    ft.Text(f"$ {float(venta.get('total_venta', 0.0)):,.2f}", size=16, weight=ft.FontWeight.W_900, color=COLOR_PRIMARY_DARK),
                                ],
                            ),
                        ],
                    ),
                ),
                actions=[
                    boton_volver("Cerrar", on_click=lambda e: self.page.pop_dialog()),
                ],
            )
        )

    def _compartir_recibo_whatsapp(self, venta: Dict[str, Any]) -> None:
        vid = int(venta["id"])
        tot = float(venta.get("total_venta", 0.0))
        tasa = self.obtener_tasa_fn()
        tot_bs = round(tot * tasa, 2)
        cli = venta.get("cliente_nombre", "Cliente")
        telf = venta.get("cliente_telefono", "")

        msg = (
            f"🧾 *COMPROBANTE DE COMPRA - TICKET #{vid:04d}*\n\n"
            f"Estimado(a) *{cli}*, gracias por su compra.\n"
            f"📅 Fecha: {str(venta.get('fecha_hora', ''))[:16]}\n"
            f"💵 Total: *${tot:,.2f}* ({tot_bs:,.2f} Bs.)\n"
            f"Tasa Oficial BCV: {tasa:,.2f} Bs/$\n\n"
            f"¡Esperamos verle pronto de nuevo! ✨"
        )
        abrir_whatsapp(self.page, telf, msg)
        mostrar_snackbar(self.page, "Abriendo WhatsApp con el recibo digital...", "info")

    # =========================================================================
    # DIRECTORIO CRM DE CLIENTES VIP E HISTORIAL DE FIDELIZACIÓN
    # =========================================================================

    def _abrir_modal_clientes_vip(self, e: Optional[ft.ControlEvent] = None) -> None:
        """Muestra el ranking CRM de Clientes VIP por volumen de compras y permite enviar saludo WhatsApp."""
        tasa = self.obtener_tasa_fn()
        try:
            ranking = self.db.obtener_ranking_clientes_vip(
                ventas_externas=self.ventas_historial,
                limite=20,
            )
        except Exception:
            ranking = []

        items_ui: List[ft.Control] = []
        medallas = {1: "🥇", 2: "🥈", 3: "🥉"}

        if not ranking:
            items_ui.append(
                ft.Container(
                    padding=20,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Text(
                        "Aún no hay compras registradas con clientes identificados.",
                        size=12,
                        color=COLOR_SLATE_MUTED,
                        text_align=ft.TextAlign.CENTER,
                    ),
                )
            )
        else:
            for idx, cli in enumerate(ranking, 1):
                nom = cli.get("nombre", "Cliente")
                tel = cli.get("telefono", "")
                tot_usd = float(cli.get("total_usd", 0.0))
                tot_bs = round(tot_usd * tasa, 2)
                n_ped = int(cli.get("total_pedidos", 0))
                tkt_prom = float(cli.get("ticket_promedio_usd", 0.0))
                ult_fecha = str(cli.get("ultima_compra", ""))[:10]
                medalla = medallas.get(idx, f"#{idx}")

                def _enviar_saludo_vip(ev, c_nom=nom, c_tel=tel, c_tot=tot_usd, c_ped=n_ped):
                    msg = (
                        f"👑 *¡Hola {c_nom}!*\n\n"
                        f"Queremos agradecerte por tu preferencia VIP ({c_ped} compras realizadas con nosotros "
                        f"por un total acumulado de *${c_tot:,.2f}*).\n\n"
                        f"🎁 En tu próxima visita tienes un beneficio especial de cliente frecuente. "
                        f"¡Escríbenos para conocer las novedades de hoy! ✨"
                    )
                    abrir_whatsapp(self.page, c_tel, msg)
                    mostrar_snackbar(self.page, f"Abriendo WhatsApp VIP para {c_nom}...", "info")

                items_ui.append(
                    ft.Container(
                        padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                        bgcolor="#FFFBEB" if idx <= 3 else "#F8FAFC",
                        border=ft.Border.all(1, "#FDE68A" if idx <= 3 else COLOR_BORDER),
                        border_radius=12,
                        content=ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Row(
                                    spacing=8,
                                    expand=True,
                                    controls=[
                                        ft.Container(
                                            width=32,
                                            height=32,
                                            border_radius=10,
                                            bgcolor="#FEF3C7" if idx <= 3 else "#E2E8F0",
                                            alignment=ft.Alignment.CENTER,
                                            content=ft.Text(medalla, size=14, weight=ft.FontWeight.W_800),
                                        ),
                                        ft.Column(
                                            spacing=2,
                                            expand=True,
                                            controls=[
                                                ft.Text(
                                                    nom,
                                                    size=12,
                                                    weight=ft.FontWeight.W_800,
                                                    color=COLOR_SLATE_DARK,
                                                    max_lines=1,
                                                    overflow=ft.TextOverflow.ELLIPSIS,
                                                ),
                                                ft.Text(
                                                    f"{n_ped} pedidos • Prom: ${tkt_prom:,.2f} • Últ: {ult_fecha}",
                                                    size=10,
                                                    color=COLOR_SLATE_MUTED,
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                                ft.Row(
                                    spacing=4,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                    controls=[
                                        ft.Column(
                                            spacing=1,
                                            horizontal_alignment=ft.CrossAxisAlignment.END,
                                            controls=[
                                                ft.Text(
                                                    f"${tot_usd:,.2f}",
                                                    size=12,
                                                    weight=ft.FontWeight.W_900,
                                                    color=COLOR_PRIMARY_DARK,
                                                ),
                                                ft.Text(
                                                    f"{tot_bs:,.0f} Bs.",
                                                    size=9,
                                                    color=COLOR_SLATE_MUTED,
                                                ),
                                            ],
                                        ),
                                        ft.IconButton(
                                            icon=ft.Icons.CHAT_ROUNDED,
                                            icon_color="#25D366",
                                            icon_size=18,
                                            tooltip="Saludo VIP por WhatsApp",
                                            on_click=_enviar_saludo_vip,
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    )
                )

        self.page.show_dialog(
            ft.AlertDialog(
                modal=True,
                title=ft.Row(
                    spacing=8,
                    controls=[
                        ft.Icon(ft.Icons.WORKSPACE_PREMIUM_ROUNDED, color="#F59E0B", size=22),
                        ft.Text("Directorio Clientes VIP", size=16, weight=ft.FontWeight.W_800),
                    ],
                ),
                content=ft.Container(
                    width=360,
                    height=380,
                    content=ft.Column(
                        spacing=8,
                        scroll=ft.ScrollMode.ADAPTIVE,
                        controls=items_ui,
                    ),
                ),
                actions=[
                    boton_volver("Cerrar", on_click=lambda ev: self.page.pop_dialog()),
                ],
            )
        )


    def _abrir_conciliador_bancario(self, e: Optional[ft.ControlEvent] = None) -> None:
        """
        Conciliador Bancario de Pagos Móviles para Negocios Online (Sin Caja Física):
        Lista todos los Pagos Móviles recibidos en el período con su Referencia, Hora, Cliente y Monto en Bs.
        Permite marcar con un check [✓] cada operación a medida que se revisa en la app del banco.
        """
        tasa = self.obtener_tasa_fn()
        pagos = self.db.obtener_pagos_conciliacion_bancaria(self.fecha_inicio_str, self.fecha_fin_str)

        # Si hay ventas en memoria/Supabase que aún no estén en pagos_venta local, incorporarlas
        ids_locales = {int(p.get("origen_id", 0)) for p in pagos}
        for v in self.ventas_historial:
            vid = int(v.get("id", 0))
            if v.get("estado") == "ACTIVA" and vid not in ids_locales:
                tot_u = float(v.get("total_venta", 0.0))
                t_hist = float(v.get("tasa_cambio") or tasa)
                pagos.append({
                    "pago_id": 0,
                    "origen_id": vid,
                    "fecha_hora": v.get("fecha_hora", ""),
                    "cliente_nombre": v.get("cliente_nombre", "Cliente Online"),
                    "metodo_pago": v.get("metodo_pago", "Pago Móvil"),
                    "monto_usd": tot_u,
                    "monto_bs": round(tot_u * t_hist, 2),
                    "referencia": v.get("referencia", "Ver Ticket"),
                    "conciliado": 0,
                })

        total_bs_esperado = round(sum(float(p.get("monto_bs", 0.0) or 0.0) for p in pagos), 2)
        total_usd_esperado = round(sum(float(p.get("monto_usd", 0.0) or 0.0) for p in pagos), 2)
        delivery_usd = float(self.metricas.get("delivery_recaudado_usd", 0.0))
        delivery_bs = float(self.metricas.get("delivery_recaudado_bs", 0.0))

        lbl_resumen_verificados = ft.Text(
            "",
            size=12,
            weight=ft.FontWeight.W_800,
            color="#065F46",
        )

        def _actualizar_contador():
            verif = sum(1 for p in pagos if int(p.get("conciliado", 0)) == 1)
            bs_verif = sum(float(p.get("monto_bs", 0.0) or 0.0) for p in pagos if int(p.get("conciliado", 0)) == 1)
            lbl_resumen_verificados.value = (
                f"✅ Verificados en Banco: {verif} de {len(pagos)} pagos ({bs_verif:,.2f} Bs.)"
            )

        _actualizar_contador()

        filas_ui: List[ft.Control] = []
        if not pagos:
            filas_ui.append(
                ft.Container(
                    padding=24,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Text(
                        "No hay pagos digitales registrados en este período para conciliar.",
                        size=13,
                        color=COLOR_SLATE_MUTED,
                        text_align=ft.TextAlign.CENTER,
                    ),
                )
            )
        else:
            for p in pagos:
                pid = int(p.get("pago_id", 0))
                vid = int(p.get("origen_id", 0))
                ref = str(p.get("referencia") or "S/R")
                cli = str(p.get("cliente_nombre") or "Cliente")
                fh = str(p.get("fecha_hora") or "")[11:16] or "Hoy"
                m_bs = float(p.get("monto_bs", 0.0) or 0.0)
                m_usd = float(p.get("monto_usd", 0.0) or 0.0)
                esta_ok = int(p.get("conciliado", 0)) == 1

                def _al_cambiar_check(ev, item_p=p, pago_id=pid):
                    nuevo_val = bool(ev.control.value)
                    item_p["conciliado"] = 1 if nuevo_val else 0
                    if pago_id > 0:
                        self.db.marcar_pago_conciliado(pago_id, nuevo_val)
                    _actualizar_contador()
                    try:
                        lbl_resumen_verificados.update()
                    except Exception:
                        pass

                filas_ui.append(
                    ft.Container(
                        padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                        bgcolor="#F0FDF4" if esta_ok else "#FFFFFF",
                        border=ft.Border.all(1, "#86EFAC" if esta_ok else COLOR_BORDER),
                        border_radius=12,
                        content=ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Row(
                                    spacing=6,
                                    expand=True,
                                    controls=[
                                        ft.Checkbox(
                                            value=esta_ok,
                                            active_color="#059669",
                                            on_change=_al_cambiar_check,
                                        ),
                                        ft.Column(
                                            spacing=1,
                                            expand=True,
                                            controls=[
                                                ft.Text(
                                                    f"Ref: {ref} • {fh}",
                                                    size=13,
                                                    weight=ft.FontWeight.W_800,
                                                    color=COLOR_SLATE_DARK,
                                                ),
                                                ft.Text(
                                                    f"👤 {cli} (Orden #{vid:04d})",
                                                    size=11,
                                                    color=COLOR_SLATE_MUTED,
                                                    max_lines=1,
                                                    overflow=ft.TextOverflow.ELLIPSIS,
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                                ft.Column(
                                    spacing=1,
                                    horizontal_alignment=ft.CrossAxisAlignment.END,
                                    controls=[
                                        ft.Text(
                                            f"{m_bs:,.2f} Bs.",
                                            size=13,
                                            weight=ft.FontWeight.W_900,
                                            color="#1D4ED8",
                                        ),
                                        ft.Text(
                                            f"${m_usd:,.2f}",
                                            size=11,
                                            color=COLOR_PRIMARY_DARK,
                                            weight=ft.FontWeight.W_700,
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    )
                )

        self.page.show_dialog(
            ft.AlertDialog(
                modal=True,
                shape=ft.RoundedRectangleBorder(radius=20),
                title=ft.Row(
                    spacing=8,
                    controls=[
                        ft.Icon(ft.Icons.ACCOUNT_BALANCE_ROUNDED, color="#2563EB", size=22),
                        ft.Text("Conciliación Bancaria Online", size=16, weight=ft.FontWeight.W_800),
                    ],
                ),
                content=ft.Container(
                    width=365,
                    height=440,
                    content=ft.Column(
                        spacing=8,
                        controls=[
                            ft.Container(
                                padding=10,
                                bgcolor="#EFF6FF",
                                border=ft.Border.all(1, "#BFDBFE"),
                                border_radius=12,
                                content=ft.Column(
                                    spacing=3,
                                    controls=[
                                        ft.Text(
                                            f"🏦 Total esperado en cuenta: {total_bs_esperado:,.2f} Bs. (${total_usd_esperado:,.2f})",
                                            size=12,
                                            weight=ft.FontWeight.W_800,
                                            color="#1E3A8A",
                                        ),
                                        ft.Text(
                                            f"🛵 Total Delivery recaudado (Motorizado): ${delivery_usd:,.2f} ({delivery_bs:,.2f} Bs.)",
                                            size=11,
                                            weight=ft.FontWeight.W_700,
                                            color="#B45309",
                                        ),
                                        lbl_resumen_verificados,
                                    ],
                                ),
                            ),
                            ft.Container(
                                expand=True,
                                content=ft.ListView(
                                    spacing=6,
                                    controls=filas_ui,
                                ),
                            ),
                        ],
                    ),
                ),
                actions=[
                    boton_volver("Cerrar", on_click=lambda ev: self.page.pop_dialog()),
                ],
            )
        )

    # =========================================================================
    # CIERRE DE JORNADA Y REPORTE COMPARTIBLE POR WHATSAPP
    # =========================================================================

    def _compartir_reporte_whatsapp(self, e: Optional[ft.ControlEvent] = None) -> None:
        """Genera un reporte resumido del período seleccionado y lo envía por WhatsApp."""
        m = self.metricas
        tasa = self.obtener_tasa_fn()
        nombres_periodo = {
            "HOY": "HOY",
            "AYER": "AYER",
            "7DIAS": "ÚLTIMOS 7 DÍAS",
            "MES": "ESTE MES",
        }
        nom_p = nombres_periodo.get(self.periodo_activo, "PERÍODO")

        lineas = [
            f"📊 *REPORTE OPERATIVO ({nom_p})*",
            "🏪 *Sistema POS Móvil Fintech*",
            f"💵 Tasa Oficial BCV: {tasa:,.2f} Bs/$",
            "",
            f"💰 *Total Facturado:* $ {m.get('total_recaudado_usd', 0.0):,.2f}",
            f"   Equivalente: {m.get('total_recaudado_bs', 0.0):,.2f} Bs.",
            f"📈 *Ganancia Bruta:* $ {m.get('ganancia_estimada_usd', 0.0):,.2f} ({m.get('margen_porcentaje', 0.0):.1f}%)",
            f"🧾 *Total Ventas:* {m.get('n_transacciones', 0)}",
            f"🎯 *Ticket Promedio:* $ {m.get('ticket_promedio_usd', 0.0):,.2f}",
            "",
            "💳 *Desglose de Cobranza:*",
            f"• Pago Móvil: $ {m.get('pago_movil_usd', 0.0):,.2f} ({m.get('pago_movil_bs', 0.0):,.2f} Bs.)",
            f"• Efectivo USD: $ {m.get('efectivo_usd', 0.0):,.2f}",
            f"• Punto de Venta: $ {m.get('punto_usd', 0.0):,.2f}",
            f"• Zelle / Otros: $ {m.get('zelle_usd', 0.0):,.2f}",
        ]

        if self.top_productos:
            lineas.append("")
            lineas.append("🏆 *Top Productos Más Vendidos:*")
            for idx, p in enumerate(self.top_productos[:5], 1):
                lineas.append(f"{idx}. {p.get('nombre', 'Producto')} - {p.get('unidades_vendidas', 0)} un. (${p.get('total_usd', 0.0):,.2f})")

        lineas.append("")
        lineas.append("✅ _Enviado desde el Sistema POS Móvil_")
        texto = "\n".join(lineas)

        abrir_whatsapp(self.page, "", texto)
        mostrar_snackbar(self.page, "Abriendo WhatsApp con el reporte del período...", "info")

    def _generar_cierre_caja_ia(self, e: ft.ControlEvent) -> None:
        m = self.metricas
        tot_usd = m.get("total_recaudado_usd", 0.0)
        tot_bs = m.get("total_recaudado_bs", 0.0)
        n_ventas = m.get("n_transacciones", 0)
        top_nom = self.top_productos[0]["nombre"] if self.top_productos else "Varios"

        mostrar_snackbar(self.page, "Generando informe ejecutivo de cierre con IA...", "info")

        def _hilo():
            try:
                resumen = generar_resumen_cierre(
                    total_usd=tot_usd,
                    total_bs=tot_bs,
                    cantidad_ventas=n_ventas,
                    top_producto=top_nom,
                    apartados_pendientes=0,
                    meta_diaria=365.00,
                )
                self._mostrar_dialogo_resumen_ia(resumen)
            except Exception as ex:
                mostrar_snackbar(self.page, f"Error generando resumen: {ex}", "error")

        threading.Thread(target=_hilo, daemon=True).start()

    def _mostrar_dialogo_resumen_ia(self, resumen_texto: str) -> None:
        def _copiar(e):
            copiar_al_portapapeles(self.page, resumen_texto)

        def _enviar_wa(e):
            self.page.pop_dialog()
            abrir_whatsapp(self.page, "", resumen_texto)

        self.page.show_dialog(
            ft.AlertDialog(
                modal=True,
                title=ft.Row([
                    ft.Icon(ft.Icons.AUTO_AWESOME_ROUNDED, color="#8B5CF6"),
                    ft.Text("Reporte de Cierre con IA", weight=ft.FontWeight.W_800),
                ], spacing=8),
                content=ft.Container(
                    width=340,
                    content=ft.Column(
                        tight=True,
                        scroll=ft.ScrollMode.ADAPTIVE,
                        spacing=10,
                        controls=[
                            ft.Text(resumen_texto, size=13, color=COLOR_SLATE_DARK),
                        ],
                    ),
                ),
                actions=[
                    boton_volver("Cerrar", on_click=lambda e: self.page.pop_dialog()),
                    ft.TextButton("Copiar", icon=ft.Icons.COPY_ALL_ROUNDED, on_click=_copiar),
                    boton_confirmar("Enviar WhatsApp", icono=ft.Icons.CHAT_ROUNDED, on_click=_enviar_wa),
                ],
            )
        )

    # =========================================================================
    # BUILD DEL MÓDULO MÓVIL
    # =========================================================================

    def build(self) -> ft.Control:
        """Construye el dashboard móvil completo de Estadísticas y Reportes."""
        self.refrescar_datos()

        return ft.Container(
            expand=True,
            bgcolor=COLOR_BG,
            content=ft.Column(
                expand=True,
                spacing=8,
                controls=[
                    # Cabecera superior táctil
                    ft.Container(
                        padding=ft.Padding.only(left=12, right=12, top=10, bottom=4),
                        content=ft.Column(
                            spacing=8,
                            controls=[
                                # Fila Título y Botón Cierre IA
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                    controls=[
                                        ft.Row(
                                            spacing=8,
                                            controls=[
                                                ft.Icon(ft.Icons.INSIGHTS_ROUNDED, color=COLOR_PRIMARY, size=24),
                                                ft.Text("Reportes", size=18, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                                            ],
                                        ),
                                        ft.Row(
                                            spacing=4,
                                            controls=[
                                                ft.Container(
                                                    padding=ft.Padding.symmetric(horizontal=8, vertical=6),
                                                    bgcolor="#EFF6FF",
                                                    border=ft.Border.all(1, "#BFDBFE"),
                                                    border_radius=12,
                                                    on_click=self._abrir_conciliador_bancario,
                                                    tooltip="Conciliar Pagos Móviles recibidos en el Banco y liquidación de Delivery",
                                                    content=ft.Row(
                                                        spacing=4,
                                                        controls=[
                                                            ft.Icon(ft.Icons.ACCOUNT_BALANCE_ROUNDED, size=14, color="#2563EB"),
                                                            ft.Text("Banco", size=11, weight=ft.FontWeight.W_800, color="#1D4ED8"),
                                                        ],
                                                    ),
                                                ),
                                                ft.Container(
                                                    padding=ft.Padding.symmetric(horizontal=8, vertical=6),
                                                    bgcolor="#FEF3C7",
                                                    border=ft.Border.all(1, "#FDE68A"),
                                                    border_radius=12,
                                                    on_click=self._abrir_modal_clientes_vip,
                                                    tooltip="Directorio CRM de Clientes VIP",
                                                    content=ft.Row(
                                                        spacing=4,
                                                        controls=[
                                                            ft.Icon(ft.Icons.WORKSPACE_PREMIUM_ROUNDED, size=15, color="#D97706"),
                                                            ft.Text("Clientes", size=11, weight=ft.FontWeight.W_800, color="#B45309"),
                                                        ],
                                                    ),
                                                ),
                                                ft.IconButton(
                                                    icon=ft.Icons.SHARE_ROUNDED,
                                                    icon_color="#25D366",
                                                    icon_size=20,
                                                    tooltip="Compartir Reporte por WhatsApp",
                                                    on_click=self._compartir_reporte_whatsapp,
                                                ),
                                                ft.FilledButton(
                                                    content=ft.Row(
                                                        spacing=4,
                                                        controls=[
                                                            ft.Icon(ft.Icons.AUTO_AWESOME_ROUNDED, size=16, color="#FFFFFF"),
                                                            ft.Text("Cierre IA", size=12, weight=ft.FontWeight.W_700, color="#FFFFFF"),
                                                        ],
                                                    ),
                                                    style=ft.ButtonStyle(
                                                        bgcolor="#8B5CF6",
                                                        shape=ft.RoundedRectangleBorder(radius=12),
                                                        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                                                    ),
                                                    on_click=self._generar_cierre_caja_ia,
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                                # Chips de selección de período
                                ft.Row(
                                    spacing=8,
                                    scroll=ft.ScrollMode.ADAPTIVE,
                                    controls=[
                                        self.chip_hoy,
                                        self.chip_ayer,
                                        self.chip_7dias,
                                        self.chip_mes,
                                    ],
                                ),
                                self.lbl_rango_fechas,
                            ],
                        ),
                    ),
                    ft.Divider(height=1, color=COLOR_BORDER),
                    # Dashboard deslizable
                    ft.Container(
                        expand=True,
                        padding=ft.Padding.symmetric(horizontal=12),
                        content=self.scroll_principal,
                    ),
                ],
            ),
        )