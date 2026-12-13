"""
Punto de Entrada de la Aplicación Móvil POS Fintech (main.py)
--------------------------------------------------------------
Aplicación móvil multiplataforma desarrollada en Flet 1.0.4 (Python/Flutter)
conectada en tiempo real a Supabase (PostgreSQL).

Diseño UI/UX Fintech / Material Design 3:
- Marco móvil centrado (max_width=450) con proporciones de smartphone (420x840).
- Fondo general limpio (#F8FAFC) y superficies blancas (#FFFFFF) con sombras sutiles (shadow=).
- Header superior flotante:
  * Chip elegante con Tasa BCV oficial en Bs/$ y botón de sincronización.
  * Termómetro de Meta Diaria con barra verde esmeralda (#10B981) y porcentajes.
- Barra de navegación inferior refinada (NavigationBar) con selección circular.
"""

import os
import threading
from typing import Optional
import flet as ft
import config

from config import META_VENTAS_MENSUAL_USD
from services.bcv_service import guardar_tasa_manual, leer_cache_local, sincronizar_en_segundo_plano
from services.supabase_service import SupabaseService, sincronizar_ventas_pendientes
from database import DatabaseManager
from views.apartados_view import ApartadosView
from views.estadisticas_view import EstadisticasView
from views.inventario_view import InventarioView
from views.ui_helpers import (
    COLOR_BG,
    COLOR_BORDER,
    COLOR_CARD,
    COLOR_PRIMARY,
    COLOR_PRIMARY_DARK,
    COLOR_SECONDARY,
    COLOR_SLATE_DARK,
    COLOR_SLATE_MUTED,
    abrir_calculadora_bcv,
    abrir_guia_rapida,
    abrir_modal_mi_pago_movil,
    alternar_modo_comodo,
    aplicar_escala_accesibilidad,
    es_modo_comodo,
    mostrar_celebracion_meta,
    mostrar_snackbar,
    sombra_tarjeta,
)
from views.ventas_view import VentasView
from utils.env_validator import validate_environment
from utils.logger import get_logger

logger = get_logger("main")


class SistemaPOSMobile:
    """Controlador principal de la aplicación móvil y navegación Fintech."""

    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self.env_report = validate_environment()
        self.supabase_svc = SupabaseService()
        self.db = DatabaseManager()

        # Tasa BCV inicial obtenida de inmediato desde bcv_cache.json (cero bloqueo UI)
        cache_ini = leer_cache_local()
        self.tasa_bcv: float = float(cache_ini.get("tasa", 887.30))
        self.indice_actual: int = 0

        self._configurar_pagina()

        # --- Controles del Header Superior Flotante ---
        self.lbl_tasa = ft.Text(
            f"{self.tasa_bcv:,.2f} Bs/$",
            size=12,
            weight=ft.FontWeight.W_800,
            color=COLOR_PRIMARY_DARK,
        )
        self.btn_sync_tasa = ft.IconButton(
            icon=ft.Icons.REFRESH_ROUNDED,
            icon_size=16,
            icon_color=COLOR_PRIMARY_DARK,
            tooltip="Actualizar tasa BCV",
            style=ft.ButtonStyle(
                padding=0,
                shape=ft.CircleBorder(),
            ),
            on_click=self._sincronizar_tasa_manual,
        )
        self.lbl_meta_monto = ft.Text(
            "$ 0.00 / $ 365.00",
            size=12,
            weight=ft.FontWeight.W_700,
            color=COLOR_SLATE_DARK,
        )
        self.lbl_meta_porcentaje = ft.Text(
            "0%",
            size=11,
            weight=ft.FontWeight.W_800,
            color=COLOR_PRIMARY_DARK,
        )
        self.barra_meta = ft.ProgressBar(
            value=0.0,
            height=6,
            border_radius=3,
            color=COLOR_PRIMARY,
            bgcolor="#E2E8F0",
        )

        # Indicador visual compacto de Estado Online (Nube) / Offline (Local) en la cabecera
        self.estado_online: bool = True
        self.icono_estado_conexion = ft.Icon(
            ft.Icons.CLOUD_DONE_ROUNDED,
            size=12,
            color="#059669",
        )
        self.lbl_estado_conexion = ft.Text(
            "Nube",
            size=10,
            weight=ft.FontWeight.W_800,
            color="#065F46",
        )
        self.badge_estado_conexion = ft.Container(
            padding=ft.Padding.symmetric(horizontal=6, vertical=2),
            bgcolor="#DCFCE7",
            border=ft.Border.all(1, "#86EFAC"),
            border_radius=10,
            on_click=self._abrir_centro_sync_respaldo,
            tooltip="Estado de conexión (Nube / Local) y centro de respaldo",
            content=ft.Row(
                spacing=3,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    self.icono_estado_conexion,
                    self.lbl_estado_conexion,
                ],
            ),
        )

        # Vistas de la aplicación (conectadas a la misma fuente de verdad local SQLite db_pos.db)
        self.vista_ventas = VentasView(
            page=self.page,
            supabase_svc=self.supabase_svc,
            obtener_tasa_fn=lambda: self.tasa_bcv,
            al_registrar_venta=self._al_registrar_movimiento,
            db=self.db,
        )
        self.vista_apartados = ApartadosView(
            page=self.page,
            supabase_svc=self.supabase_svc,
            obtener_tasa_fn=lambda: self.tasa_bcv,
            al_actualizar_meta=self._al_registrar_movimiento,
            db=self.db,
        )
        self.vista_inventario = InventarioView(
            page=self.page,
            db=self.db,
            supabase_svc=self.supabase_svc,
            obtener_tasa_fn=lambda: self.tasa_bcv,
        )
        self.vista_reportes = EstadisticasView(
            page=self.page,
            db=self.db,
            supabase_svc=self.supabase_svc,
            obtener_tasa_fn=lambda: self.tasa_bcv,
        )

        # Garantizar servicio nativo de apertura de URLs para Android
        if not hasattr(self.page, "launch_url"):
            self._url_launcher = ft.UrlLauncher()
            if hasattr(self.page, "services") and self.page.services is not None:
                self.page.services.append(self._url_launcher)
            self.page.launch_url = self._url_launcher.launch_url

        # Indicador animado ultracorto para la tasa BCV en la cabecera
        self.switcher_tasa = ft.AnimatedSwitcher(
            content=self.lbl_tasa,
            transition=ft.AnimatedSwitcherTransition.FADE,
            duration=140,
            reverse_duration=140,
            switch_in_curve=ft.AnimationCurve.EASE_OUT_CUBIC,
            switch_out_curve=ft.AnimationCurve.EASE_OUT_CUBIC,
        )

        # Contenedor persistente ft.Stack con las 4 vistas en memoria (cambio en 0ms sin superposiciones)
        self.tab_ventas = ft.Container(expand=True, visible=True, content=self.vista_ventas.build())
        self.tab_apartados = ft.Container(expand=True, visible=False, content=self.vista_apartados.build())
        self.tab_inventario = ft.Container(expand=True, visible=False, content=self.vista_inventario.build())
        self.tab_reportes = ft.Container(expand=True, visible=False, content=self.vista_reportes.build())
        self.vistas_persistentes = [
            self.tab_ventas,
            self.tab_apartados,
            self.tab_inventario,
            self.tab_reportes,
        ]
        self.contenedor_vistas = ft.Stack(
            expand=True,
            controls=self.vistas_persistentes,
        )

        # Barra de navegación inferior
        self.nav_bar = ft.NavigationBar(
            selected_index=0,
            height=68,
            bgcolor=COLOR_CARD,
            indicator_color="#DCFCE7",
            elevation=4,
            on_change=self._al_cambiar_pestana,
            destinations=[
                ft.NavigationBarDestination(
                    icon=ft.Icons.POINT_OF_SALE_OUTLINED,
                    selected_icon=ft.Icons.POINT_OF_SALE_ROUNDED,
                    label="Ventas",
                ),
                ft.NavigationBarDestination(
                    icon=ft.Icons.BOOKMARKS_OUTLINED,
                    selected_icon=ft.Icons.BOOKMARKS_ROUNDED,
                    label="Apartados",
                ),
                ft.NavigationBarDestination(
                    icon=ft.Icons.INVENTORY_2_OUTLINED,
                    selected_icon=ft.Icons.INVENTORY_2_ROUNDED,
                    label="Inventario",
                ),
                ft.NavigationBarDestination(
                    icon=ft.Icons.INSIGHTS_OUTLINED,
                    selected_icon=ft.Icons.INSIGHTS_ROUNDED,
                    label="Reportes",
                ),
            ],
        )

        self._ensamblar_layout()
        # Pintado inicial 100% local desde SQLite (0ms, sin bloquear el hilo de arranque)
        self._actualizar_progreso_meta(notificar=False, solo_local=True)

        # Sincronización asíncrona en segundo plano (BCV + Catálogo + Ventas + Cola Offline)
        self._iniciar_sincronizacion_segundo_plano()

    def _iniciar_sincronizacion_segundo_plano(self) -> None:
        """Ejecuta toda la sincronización de red en hilos daemon sin congelar la interfaz al iniciar."""
        sincronizar_en_segundo_plano(self.supabase_svc, self._al_sincronizar_bcv)

        def _worker_sync_inicial():
            try:
                sincronizar_ventas_pendientes(self.page, self.supabase_svc)
            except Exception:
                pass
            try:
                # Sincronizar productos desde Supabase -> SQLite y refrescar vistas locales
                self.supabase_svc.obtener_productos()
                self.vista_ventas.recargar_catalogo(solo_local=True)
                self.vista_inventario.refrescar_datos()
            except Exception:
                pass
            try:
                # Sincronizar historial reciente de ventas desde Supabase -> SQLite para Reportes
                if hasattr(self.supabase_svc, "listar_ventas_rango"):
                    self.supabase_svc.listar_ventas_rango(dias=35)
                self.vista_reportes.refrescar_datos(sincronizar_nube=False)
            except Exception:
                pass
            try:
                self.vista_apartados.refrescar_en_segundo_plano()
            except Exception:
                pass
            try:
                self._actualizar_progreso_meta(notificar=True, solo_local=False)
            except Exception:
                pass

        threading.Thread(target=_worker_sync_inicial, daemon=True).start()

    def _configurar_pagina(self) -> None:
        """Configuración nativa para dispositivos móviles Android y tema Material Design 3."""
        self.page.title = "POS Móvil Fintech"
        self.page.padding = 0
        self.page.spacing = 0
        self.page.bgcolor = COLOR_BG
        self.page.theme_mode = ft.ThemeMode.LIGHT
        self.page.theme = ft.Theme(
            color_scheme_seed=COLOR_PRIMARY,
            use_material3=True,
        )

    def _ensamblar_layout(self) -> None:
        """Monta el layout 100% nativo móvil a pantalla completa con header flotante."""
        header_tarjeta = ft.Container(
            bgcolor=COLOR_CARD,
            border_radius=18,
            border=ft.Border.all(1, COLOR_BORDER),
            shadow=sombra_tarjeta(),
            padding=ft.Padding.symmetric(horizontal=14, vertical=10),
            margin=ft.Padding.only(left=12, right=12, top=10, bottom=6),
            content=ft.Column(
                spacing=8,
                controls=[
                    # Fila superior: Branding + Chip Tasa BCV
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Row(
                                spacing=6,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    ft.Container(
                                        width=8,
                                        height=8,
                                        border_radius=4,
                                        bgcolor=COLOR_PRIMARY,
                                    ),
                                    ft.Text(
                                        "POS MÓVIL",
                                        size=13,
                                        weight=ft.FontWeight.W_900,
                                        color=COLOR_SLATE_DARK,
                                    ),
                                    self.badge_estado_conexion,
                                ],
                            ),
                            ft.Container(
                                padding=ft.Padding.only(left=8, right=4, top=2, bottom=2),
                                bgcolor="#F0FDF4",
                                border=ft.Border.all(1, "#BBF7D0"),
                                border_radius=16,
                                ink=True,
                                on_click=self._abrir_modal_editar_tasa_bcv,
                                tooltip="Toca para editar la tasa BCV manualmente o sincronizar con el BCV",
                                content=ft.Row(
                                    spacing=4,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                    controls=[
                                        ft.Icon(ft.Icons.CURRENCY_EXCHANGE_ROUNDED, size=14, color=COLOR_PRIMARY_DARK),
                                        ft.Text("BCV:", size=11, weight=ft.FontWeight.W_700, color=COLOR_SLATE_MUTED),
                                        self.switcher_tasa,
                                        self.btn_sync_tasa,
                                    ],
                                ),
                            ),
                        ],
                    ),
                    # Termómetro de Meta Diaria / Mensual
                    ft.Column(
                        spacing=4,
                        controls=[
                            ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    ft.Row(
                                        spacing=5,
                                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                        controls=[
                                            ft.Icon(ft.Icons.FLAG_ROUNDED, size=14, color=COLOR_SLATE_MUTED),
                                            ft.Text("Meta Mensual:", size=11, weight=ft.FontWeight.W_600, color=COLOR_SLATE_MUTED),
                                            self.lbl_meta_monto,
                                        ],
                                    ),
                                    ft.Container(
                                        padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                                        bgcolor="#DCFCE7",
                                        border_radius=8,
                                        content=self.lbl_meta_porcentaje,
                                    ),
                                ],
                            ),
                            self.barra_meta,
                        ],
                    ),
                    # Barra Rápida de Accesibilidad y Herramientas Prácticas (Ideal para lectura cómoda)
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=4,
                        controls=[
                            ft.Container(
                                expand=True,
                                padding=ft.Padding.symmetric(horizontal=6, vertical=5),
                                bgcolor="#FEF3C7",
                                border=ft.Border.all(1, "#FDE68A"),
                                border_radius=10,
                                on_click=self._alternar_letra_grande,
                                tooltip="Agrandar letra y mejorar contraste para lectura sin lentes",
                                content=ft.Row(
                                    alignment=ft.MainAxisAlignment.CENTER,
                                    spacing=3,
                                    controls=[
                                        ft.Icon(ft.Icons.TEXT_INCREASE_ROUNDED, size=14, color="#B45309"),
                                        ft.Text("Letra Aa+", size=11, weight=ft.FontWeight.W_800, color="#92400E"),
                                    ],
                                ),
                            ),
                            ft.Container(
                                expand=True,
                                padding=ft.Padding.symmetric(horizontal=6, vertical=5),
                                bgcolor="#F0FDF4",
                                border=ft.Border.all(1, "#BBF7D0"),
                                border_radius=10,
                                on_click=lambda e: abrir_calculadora_bcv(self.page, self.tasa_bcv),
                                tooltip="Calculadora rápida de Dólares a Bolívares y Vueltos",
                                content=ft.Row(
                                    alignment=ft.MainAxisAlignment.CENTER,
                                    spacing=3,
                                    controls=[
                                        ft.Icon(ft.Icons.CALCULATE_ROUNDED, size=14, color="#059669"),
                                        ft.Text("Calc. BCV", size=11, weight=ft.FontWeight.W_800, color="#065F46"),
                                    ],
                                ),
                            ),
                            ft.Container(
                                expand=True,
                                padding=ft.Padding.symmetric(horizontal=6, vertical=5),
                                bgcolor="#EFF6FF",
                                border=ft.Border.all(1, "#BFDBFE"),
                                border_radius=10,
                                on_click=lambda e: abrir_modal_mi_pago_movil(self.page, self.supabase_svc, self.tasa_bcv),
                                tooltip="Ver o enviar mis datos de Pago Móvil en letra gigante",
                                content=ft.Row(
                                    alignment=ft.MainAxisAlignment.CENTER,
                                    spacing=3,
                                    controls=[
                                        ft.Icon(ft.Icons.QR_CODE_2_ROUNDED, size=14, color="#2563EB"),
                                        ft.Text("Mi Pago", size=11, weight=ft.FontWeight.W_800, color="#1D4ED8"),
                                    ],
                                ),
                            ),
                            ft.Container(
                                padding=ft.Padding.symmetric(horizontal=8, vertical=5),
                                bgcolor="#F3E8FF",
                                border=ft.Border.all(1, "#D8B4FE"),
                                border_radius=10,
                                on_click=lambda e: abrir_guia_rapida(self.page),
                                tooltip="Guía rápida paso a paso de cómo usar el sistema",
                                content=ft.Row(
                                    alignment=ft.MainAxisAlignment.CENTER,
                                    spacing=3,
                                    controls=[
                                        ft.Icon(ft.Icons.HELP_OUTLINE_ROUNDED, size=14, color="#7E22CE"),
                                        ft.Text("Ayuda", size=11, weight=ft.FontWeight.W_800, color="#6B21A8"),
                                    ],
                                ),
                            ),
                        ],
                    ),
                ],
            ),
        )

        # Layout 100% nativo móvil que ocupa toda la pantalla del teléfono con SafeArea
        contenido_movil = ft.Container(
            expand=True,
            content=ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    header_tarjeta,
                    self.contenedor_vistas,
                    self.nav_bar,
                ],
            ),
        )

        self.page.add(
            ft.SafeArea(
                expand=True,
                content=contenido_movil,
            )
        )

    # =========================================================================
    # NAVEGACIÓN Y CAMBIO DE VISTA (PERSISTENTE EN STACK SIN SUPERPOSICIÓN)
    # =========================================================================

    def _al_cambiar_pestana(self, e: ft.ControlEvent) -> None:
        idx = int(e.control.selected_index)
        self.indice_actual = idx

        # Alternar visibilidad de las 4 vistas persistentes en memoria (0ms, sin recrear ni superponer)
        for i, cont_vista in enumerate(self.vistas_persistentes):
            cont_vista.visible = (i == idx)

        if idx == 0:
            self.vista_ventas.recargar_inventario_en_vivo(solo_local=True)
        elif idx == 1:
            self.vista_apartados.refrescar_en_segundo_plano()
        elif idx == 2:
            self.vista_inventario.refrescar_datos()
        elif idx == 3:
            self.vista_reportes.refrescar_datos(sincronizar_nube=True)

        if es_modo_comodo(self.page):
            aplicar_escala_accesibilidad(self.vistas_persistentes[idx], True)
        self._actualizar_progreso_meta(notificar=False, solo_local=True)
        self.page.update()

    def _alternar_letra_grande(self, e: ft.ControlEvent = None) -> None:
        """Activa o desactiva el Modo Vista Cómoda (Letra Grande + Alto Contraste)."""
        activo = alternar_modo_comodo(self.page)
        if activo:
            mostrar_snackbar(
                self.page,
                "👓 Modo Letra Grande ACTIVADO: Textos más grandes y nítidos",
                "exito",
            )
        else:
            mostrar_snackbar(
                self.page,
                "Tamaño de letra estándar restaurado",
                "info",
            )

    # =========================================================================
    # TASA BCV Y META
    # =========================================================================


    def _abrir_modal_editar_tasa_bcv(self, e: ft.ControlEvent = None) -> None:
        """
        Permite fijar manualmente la tasa BCV en 1 toque (ideal para fines de semana,
        tasa del día siguiente publicada por el BCV en la tarde, o trabajo sin internet).
        """
        tf_tasa = ft.TextField(
            label="Nueva Tasa Oficial BCV (Bs/$)",
            value=f"{self.tasa_bcv:.2f}",
            keyboard_type=ft.KeyboardType.NUMBER,
            text_size=18,
            filled=True,
            fill_color="#F8FAFC",
            border=ft.OutlineInputBorder(border_radius=14),
            prefix_icon=ft.Icons.CURRENCY_EXCHANGE_ROUNDED,
        )

        def _guardar_manual(_):
            raw = (tf_tasa.value or "").strip().replace(",", ".")
            try:
                val = float(raw)
                if val <= 0:
                    raise ValueError()
            except ValueError:
                mostrar_snackbar(self.page, "Ingresa un monto numérico válido para la tasa BCV.", "advertencia")
                return

            res = guardar_tasa_manual(val, self.supabase_svc)
            self.page.pop_dialog()
            self._al_sincronizar_bcv(res)

        def _sincronizar_oficial(ev):
            self.page.pop_dialog()
            self._sincronizar_tasa_manual(ev)

        self.page.show_dialog(
            ft.AlertDialog(
                modal=True,
                shape=ft.RoundedRectangleBorder(radius=20),
                title=ft.Row(
                    spacing=8,
                    controls=[
                        ft.Icon(ft.Icons.CURRENCY_EXCHANGE_ROUNDED, color=COLOR_PRIMARY_DARK, size=24),
                        ft.Text("Configurar Tasa BCV", size=17, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                    ],
                ),
                content=ft.Container(
                    width=340,
                    content=ft.Column(
                        scroll=ft.ScrollMode.ADAPTIVE,
                        expand=True,
                        spacing=10,
                        controls=[
                            ft.Container(
                                padding=10,
                                bgcolor="#F0FDF4",
                                border=ft.Border.all(1, "#BBF7D0"),
                                border_radius=12,
                                content=ft.Text(
                                    "💡 Puedes escribir manualmente la tasa del BCV (por ejemplo, la tasa que entra en vigencia el lunes o mañana) o consultar el portal oficial del BCV en línea.",
                                    size=12,
                                    color="#065F46",
                                ),
                            ),
                            tf_tasa,
                            ft.OutlinedButton(
                                content=ft.Row(
                                    alignment=ft.MainAxisAlignment.CENTER,
                                    spacing=6,
                                    controls=[
                                        ft.Icon(ft.Icons.CLOUD_DOWNLOAD_ROUNDED, size=18, color="#2563EB"),
                                        ft.Text("Sincronizar Automáticamente con BCV", size=12, weight=ft.FontWeight.W_700, color="#1D4ED8"),
                                    ],
                                ),
                                on_click=_sincronizar_oficial,
                            ),
                        ],
                    ),
                ),
                actions=[
                    ft.TextButton("Cancelar", on_click=lambda _: self.page.pop_dialog()),
                    ft.FilledButton(
                        "Guardar Tasa",
                        icon=ft.Icons.CHECK_CIRCLE_ROUNDED,
                        style=ft.ButtonStyle(bgcolor=COLOR_PRIMARY),
                        on_click=_guardar_manual,
                    ),
                ],
            )
        )

    def _sincronizar_tasa_manual(self, e: ft.ControlEvent) -> None:
        self.btn_sync_tasa.disabled = True
        try:
            self.btn_sync_tasa.update()
        except Exception:
            self.page.update()
        sincronizar_en_segundo_plano(self.supabase_svc, self._al_sincronizar_bcv)
        threading.Thread(
            target=sincronizar_ventas_pendientes,
            args=(self.page, self.supabase_svc),
            daemon=True,
        ).start()

    def _al_sincronizar_bcv(self, resultado: dict) -> None:
        self.btn_sync_tasa.disabled = False
        tasa = float(resultado.get("tasa", self.tasa_bcv))
        es_offline_bcv = bool(resultado.get("offline", False))
        self._actualizar_indicador_conexion(online=not es_offline_bcv)
        if tasa > 0:
            self.tasa_bcv = tasa
            if resultado.get("offline"):
                self.lbl_tasa.value = f"{tasa:,.2f} Bs"
            else:
                self.lbl_tasa.value = f"{tasa:,.2f} Bs/$"

        # Actualizar únicamente los controles del header sin disparar transiciones de vista
        try:
            self.lbl_tasa.update()
            self.btn_sync_tasa.update()
        except Exception:
            pass

        # Refrescar los precios en Bolívares en la vista activa de forma local y limpia
        if self.indice_actual == 0:
            self.vista_ventas.actualizar_precios_tasa()
        elif self.indice_actual == 1:
            self.vista_apartados.actualizar_precios_tasa()
        elif self.indice_actual == 2:
            self.vista_inventario.actualizar_precios_tasa()
        elif self.indice_actual == 3:
            self.vista_reportes.refrescar_datos()

        mostrar_snackbar(
            self.page,
            resultado.get("mensaje", "Tasa BCV actualizada"),
            "exito" if resultado.get("ok") else "advertencia",
        )

    # =========================================================================
    # CENTRO DE SINCRONIZACIÓN OFFLINE Y RESPALDO EN 1 TOQUE
    # =========================================================================

    def _abrir_centro_sync_respaldo(self, e: ft.ControlEvent = None) -> None:
        """Abre el centro de control para sincronizar cola offline y generar respaldo JSON en 1 toque."""
        cola_pendiente = []
        try:
            if hasattr(self.page, "client_storage") and self.page.client_storage is not None:
                cola_pendiente = self.page.client_storage.get("ventas_offline") or []
        except Exception:
            cola_pendiente = []

        n_pendientes = len(cola_pendiente) if isinstance(cola_pendiente, list) else 0
        lbl_estado_sync = ft.Text(
            f"Ventas en cola offline: {n_pendientes} pendiente(s)",
            size=12,
            weight=ft.FontWeight.W_700,
            color="#D97706" if n_pendientes > 0 else COLOR_PRIMARY_DARK,
        )
        lbl_resultado_backup = ft.Text(
            "Genera una copia íntegra de inventario, clientes, ventas, apartados y Kardex.",
            size=11,
            color=COLOR_SLATE_MUTED,
        )

        def _ejecutar_sync_ahora(ev):
            lbl_estado_sync.value = "Sincronizando con la nube y BCV..."
            self.page.update()
            self._sincronizar_tasa_manual(ev)
            mostrar_snackbar(self.page, "Sincronización de cola offline y tasa BCV iniciada.", "exito")

        def _ejecutar_backup_json(ev):
            res = self.db.exportar_respaldo_json()
            if res.get("ok"):
                ruta = res.get("ruta", "")
                tot = res.get("total_registros", 0)
                lbl_resultado_backup.value = f"✅ Respaldo guardado ({tot} registros):\n{os.path.basename(ruta)}"
                lbl_resultado_backup.color = COLOR_PRIMARY_DARK
                mostrar_snackbar(self.page, f"Respaldo creado con éxito ({tot} registros)", "exito")
            else:
                lbl_resultado_backup.value = f"❌ Error al respaldar: {res.get('mensaje', '')}"
                lbl_resultado_backup.color = "#DC2626"
                mostrar_snackbar(self.page, "No se pudo crear el respaldo local", "error")
            self.page.update()

        self.page.show_dialog(
            ft.AlertDialog(
                modal=True,
                title=ft.Row(
                    spacing=8,
                    controls=[
                        ft.Icon(ft.Icons.CLOUD_SYNC_ROUNDED, color="#2563EB", size=22),
                        ft.Text("Sincronización y Respaldo", size=16, weight=ft.FontWeight.W_800),
                    ],
                ),
                content=ft.Container(
                    width=340,
                    content=ft.Column(
                        scroll=ft.ScrollMode.ADAPTIVE,
                        expand=True,
                        spacing=12,
                        controls=[
                            ft.Container(
                                padding=12,
                                bgcolor="#F0FDF4" if n_pendientes == 0 else "#FFFBEB",
                                border=ft.Border.all(1, "#BBF7D0" if n_pendientes == 0 else "#FDE68A"),
                                border_radius=12,
                                content=ft.Column(
                                    spacing=6,
                                    controls=[
                                        ft.Row(
                                            spacing=6,
                                            controls=[
                                                ft.Icon(
                                                    ft.Icons.CHECK_CIRCLE_ROUNDED if n_pendientes == 0 else ft.Icons.SYNC_PROBLEM_ROUNDED,
                                                    size=16,
                                                    color=COLOR_PRIMARY_DARK if n_pendientes == 0 else "#D97706",
                                                ),
                                                lbl_estado_sync,
                                            ],
                                        ),
                                        ft.FilledButton(
                                            content=ft.Row(
                                                alignment=ft.MainAxisAlignment.CENTER,
                                                spacing=6,
                                                controls=[
                                                    ft.Icon(ft.Icons.SYNC_ROUNDED, size=16, color="#FFFFFF"),
                                                    ft.Text("Sincronizar Nube + BCV Ahora", size=12, weight=ft.FontWeight.W_700, color="#FFFFFF"),
                                                ],
                                            ),
                                            style=ft.ButtonStyle(
                                                bgcolor="#2563EB",
                                                shape=ft.RoundedRectangleBorder(radius=10),
                                            ),
                                            on_click=_ejecutar_sync_ahora,
                                        ),
                                    ],
                                ),
                            ),
                            ft.Container(
                                padding=12,
                                bgcolor="#F8FAFC",
                                border=ft.Border.all(1, COLOR_BORDER),
                                border_radius=12,
                                content=ft.Column(
                                    spacing=8,
                                    controls=[
                                        ft.Row(
                                            spacing=6,
                                            controls=[
                                                ft.Icon(ft.Icons.SAVE_ALT_ROUNDED, size=16, color=COLOR_SLATE_DARK),
                                                ft.Text("Respaldo Local en 1 Toque (JSON)", size=12, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                                            ],
                                        ),
                                        lbl_resultado_backup,
                                        ft.FilledButton(
                                            content=ft.Row(
                                                alignment=ft.MainAxisAlignment.CENTER,
                                                spacing=6,
                                                controls=[
                                                    ft.Icon(ft.Icons.DOWNLOAD_ROUNDED, size=16, color="#FFFFFF"),
                                                    ft.Text("Exportar Respaldo Completo", size=12, weight=ft.FontWeight.W_700, color="#FFFFFF"),
                                                ],
                                            ),
                                            style=ft.ButtonStyle(
                                                bgcolor=COLOR_PRIMARY,
                                                shape=ft.RoundedRectangleBorder(radius=10),
                                            ),
                                            on_click=_ejecutar_backup_json,
                                        ),
                                    ],
                                ),
                            ),
                        ],
                    ),
                ),
                actions=[
                    ft.TextButton("Cerrar", on_click=lambda ev: self.page.pop_dialog()),
                ],
            )
        )

    def _actualizar_indicador_conexion(self, online: Optional[bool] = None) -> None:
        """Actualiza el indicador visual compacto Nube / Local en la cabecera superior."""
        cola_pendiente = []
        try:
            if hasattr(self.page, "client_storage") and self.page.client_storage is not None:
                cola_pendiente = self.page.client_storage.get("ventas_offline") or []
        except Exception:
            cola_pendiente = []
        n_pend = len(cola_pendiente) if isinstance(cola_pendiente, list) else 0

        if online is not None:
            self.estado_online = bool(online)

        if not self.estado_online or n_pend > 0:
            self.icono_estado_conexion.name = ft.Icons.CLOUD_OFF_ROUNDED
            self.icono_estado_conexion.color = "#D97706"
            self.lbl_estado_conexion.value = f"Local ({n_pend})" if n_pend > 0 else "Local"
            self.lbl_estado_conexion.color = "#92400E"
            self.badge_estado_conexion.bgcolor = "#FEF3C7"
            self.badge_estado_conexion.border = ft.Border.all(1, "#FDE68A")
        else:
            self.icono_estado_conexion.name = ft.Icons.CLOUD_DONE_ROUNDED
            self.icono_estado_conexion.color = "#059669"
            self.lbl_estado_conexion.value = "Nube"
            self.lbl_estado_conexion.color = "#065F46"
            self.badge_estado_conexion.bgcolor = "#DCFCE7"
            self.badge_estado_conexion.border = ft.Border.all(1, "#86EFAC")

        try:
            self.badge_estado_conexion.update()
        except Exception:
            pass

    def _al_registrar_movimiento(self) -> None:
        self._actualizar_indicador_conexion()
        self._actualizar_progreso_meta(notificar=True, solo_local=True)
        try:
            self.vista_ventas.recargar_catalogo(solo_local=True)
        except Exception:
            pass
        try:
            self.vista_inventario.refrescar_datos()
        except Exception:
            pass
        try:
            self.vista_reportes.refrescar_datos(sincronizar_nube=False)
        except Exception:
            pass

    def _actualizar_progreso_meta(self, notificar: bool = True, solo_local: bool = False) -> None:
        try:
            # 1. Lectura instantánea desde SQLite local (fuente única de verdad offline-first)
            prog_local = self.db.obtener_progreso_meta(
                periodo_override="mensual",
                meta_override=META_VENTAS_MENSUAL_USD,
            )
            alcanzado = float(prog_local.get("alcanzado", 0.0))
            meta = float(prog_local.get("meta", META_VENTAS_MENSUAL_USD))
            porc = float(prog_local.get("porcentaje", 0.0))
            cumplida = bool(prog_local.get("cumplida", False))
            por_notificar = bool(prog_local.get("por_notificar", False))
            clave_notif = str(prog_local.get("clave", ""))

            # 2. Si no es solo_local (hilo secundario), contrastar también con Supabase
            if not solo_local:
                try:
                    prog_nube = self.supabase_svc.progreso_meta_mensual()
                    alc_nube = float(prog_nube.get("alcanzado", 0.0))
                    if alc_nube > alcanzado:
                        alcanzado = alc_nube
                        meta = float(prog_nube.get("meta", meta))
                        porc = round((alcanzado / meta) * 100, 1) if meta > 0 else 0.0
                        cumplida = bool(prog_nube.get("cumplida", alcanzado >= meta))
                    por_notificar = bool(prog_nube.get("por_notificar", False))
                    clave_notif = str(prog_nube.get("clave", ""))
                except Exception:
                    pass

            self.lbl_meta_monto.value = f"${alcanzado:,.2f} / ${meta:,.2f}"
            self.lbl_meta_porcentaje.value = f"{porc:.0f}%"

            if cumplida:
                self.barra_meta.color = COLOR_PRIMARY
                self.barra_meta.value = 1.0
                if notificar and por_notificar and clave_notif:
                    self.supabase_svc.marcar_meta_notificada(clave_notif)
                    mostrar_celebracion_meta(
                        self.page,
                        {"alcanzado": alcanzado, "meta": meta, "porcentaje": porc},
                    )
            else:
                self.barra_meta.color = COLOR_PRIMARY
                self.barra_meta.value = min(porc / 100, 1.0) if meta > 0 else 0.0

            try:
                self.lbl_meta_monto.update()
                self.lbl_meta_porcentaje.update()
                self.barra_meta.update()
            except Exception:
                self.page.update()
        except Exception as e:
            print(f"Error al actualizar progreso de meta: {e}")


def main(page: ft.Page) -> None:
    SistemaPOSMobile(page)


if __name__ == "__main__":
    if hasattr(ft, "run"):
        ft.run(main)
    else:
        ft.app(target=main)