"""
Vista Móvil de Ventas: Catálogo Táctil y Checkout Fintech (views/ventas_view.py)
-------------------------------------------------------------------------------
Rediseñada bajo estándares Material Design 3 / iOS Fintech y Flet 1.0.4:
- Cuadrícula táctil de 2 columnas con tarjetas blancas, elevación suave (shadow=) y badge de precio.
- Botón circular [+] con animación táctil por producto.
- Actualizaciones locales ultrarrápidas de controles sin recargar la vista ni disparar transiciones.
- Selector de delivery mediante pastillas interactivas con estado activo.
- Tarjeta de Totales Dark Slate (#0F172A) con montos gigantes en $ y Bs.
- Campos de pago redondeados con relleno suave (#F1F5F9).
- Apertura nativa de WhatsApp con api.whatsapp.com mediante page.launch_url.
"""

from datetime import datetime
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple
import flet as ft

import config
from services.bcv_service import sincronizar_tasa
import services.gemini_service as gemini_service
from services.gemini_service import (
    analizar_comprobante,
    analizar_texto_pago_movil,
    buscar_productos_por_intencion,
    generar_promocion_whatsapp,
)
from services.ocr_local_service import (
    BANCOS_PRINCIPALES,
    BANCOS_VENEZUELA,
    armar_pedido_desde_texto_whatsapp,
    detectar_banco,
    detectar_codigo_banco,
    limpiar_monto_bs,
    procesar_texto_comprobante,
)
from database import DatabaseManager
from services.supabase_service import SupabaseService, sincronizar_ventas_pendientes
from services.whatsapp_service import (
    abrir_whatsapp,
    enviar_whatsapp,
    generar_imagen_recibo_png,
    mensaje_aviso_entrega,
    mensaje_datos_pago_movil,
    mensaje_lista_precios_whatsapp,
    mensaje_recibo_compra,
    obtener_src_imagen_producto,
    precargar_imagenes_catalogo_en_segundo_plano,
)
from views.ui_helpers import (
    abrir_modal_mi_pago_movil,
    COLOR_BG,
    COLOR_BORDER,
    COLOR_CARD,
    COLOR_FILL_INPUT,
    COLOR_PRIMARY,
    COLOR_PRIMARY_DARK,
    COLOR_SECONDARY,
    COLOR_SLATE_DARK,
    COLOR_SLATE_MUTED,
    COLOR_WHATSAPP,
    TAM_BOTON,
    TAM_TEXTO,
    TAM_TOTAL,
    boton_confirmar,
    confirmar_accion,
    copiar_al_portapapeles,
    mostrar_modal_promociones,
    mostrar_snackbar,
    sombra_tarjeta,
)



class ScanButton(ft.Button):
    """Botón personalizado que expone text e icon para el escáner de comprobantes."""
    @property
    def text(self):
        return self.content if isinstance(self.content, str) else ""

    @text.setter
    def text(self, val):
        self.content = val


class VentasView:

    """Vista y controlador de Venta Rápida y Catálogo Móvil Fintech."""

    def __init__(
        self,
        page: ft.Page,
        supabase_svc: SupabaseService,
        obtener_tasa_fn: Callable[[], float],
        al_registrar_venta: Optional[Callable[[], None]] = None,
        db: Optional[DatabaseManager] = None,
    ) -> None:
        self.page = page
        self.supabase_svc = supabase_svc
        self.db = db or DatabaseManager()
        self.obtener_tasa_fn = obtener_tasa_fn
        self.al_registrar_venta = al_registrar_venta
        self.tasa_local_cache: Optional[float] = None

        # Carrito: {producto_id: {"producto_id", "nombre", "precio_venta", "cantidad", "stock_actual"}}
        self.carrito: Dict[int, Dict[str, Any]] = {}
        self.productos: List[Dict[str, Any]] = []
        self.tarjetas_cache: Dict[int, Dict[str, Any]] = {}
        self.costo_delivery: float = 0.0
        self.descuento_usd: float = 0.0
        self.modo_descuento: str = "NONE"
        self.valor_descuento: float = 0.0
        self.abono_efectivo_usd: float = 0.0
        self.resumen_seguridad_ocr: str = ""
        self.destino_verificado_ocr: Optional[bool] = None
        self.despachos_estado: Dict[int, str] = {}

        # Indicador visual de tasa oficial BCV
        self.lbl_tasa_chip = ft.Text(
            f"Tasa BCV: {self.obtener_tasa_actual():,.2f} Bs/$",
            size=12,
            weight=ft.FontWeight.W_800,
            color="#1E3A8A",
        )
        self.chip_tasa_bcv = ft.Container(
            content=ft.Row(
                spacing=4,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Icon(ft.Icons.CURRENCY_EXCHANGE_ROUNDED, size=15, color="#2563EB"),
                    self.lbl_tasa_chip,
                    ft.IconButton(
                        icon=ft.Icons.SYNC_ROUNDED,
                        icon_size=16,
                        icon_color="#2563EB",
                        tooltip="Actualizar tasa oficial BCV",
                        on_click=self._refrescar_tasa_bcv,
                    ),
                ],
            ),
            padding=ft.Padding.symmetric(horizontal=10, vertical=3),
            bgcolor="#EFF6FF",
            border=ft.Border.all(1.2, "#BFDBFE"),
            border_radius=20,
            ink=True,
            on_click=self._refrescar_tasa_bcv,
            tooltip="Toca para actualizar la tasa oficial BCV",
        )

        self.vista_principal: Optional[ft.Control] = None

        # Botón compacto para Copiar Datos de Pago Móvil (sin desbordar en móvil)
        self.btn_copiar_pago_movil = ft.IconButton(
            icon=ft.Icons.ACCOUNT_BALANCE_WALLET_ROUNDED,
            icon_color="#D97706",
            icon_size=20,
            tooltip="Copiar Datos Pago Móvil",
            on_click=self._copiar_datos_pago_movil,
            style=ft.ButtonStyle(
                bgcolor="#FEF3C7",
                shape=ft.RoundedRectangleBorder(radius=10),
            ),
        )

        # Botón 1-Toque para compartir Lista de Precios del Día ($ y Bs.) por WhatsApp
        self.btn_lista_precios_wa = ft.IconButton(
            icon=ft.Icons.PRICE_CHECK_ROUNDED,
            icon_color="#059669",
            icon_size=20,
            tooltip="Enviar Lista de Precios del Día ($ y Bs.) por WhatsApp",
            on_click=self._compartir_lista_precios_wa,
            style=ft.ButtonStyle(
                bgcolor="#DCFCE7",
                shape=ft.RoundedRectangleBorder(radius=10),
            ),
        )

        # Botón Inteligente: Auto-Armar Pedido o Leer Pago desde mensaje de WhatsApp
        self.btn_auto_pedido_wa = ft.IconButton(
            icon=ft.Icons.AUTO_FIX_HIGH_ROUNDED,
            icon_color="#7C3AED",
            icon_size=20,
            tooltip="Auto-Armar Pedido o Pago pegando mensaje de WhatsApp",
            on_click=self._abrir_asistente_pedido_whatsapp,
            style=ft.ButtonStyle(
                bgcolor="#F3E8FF",
                shape=ft.RoundedRectangleBorder(radius=10),
            ),
        )

        # Botón de acceso rápido a Ventas del Día / Despachos
        self.btn_historial_ventas = ft.IconButton(
            icon=ft.Icons.RECEIPT_LONG_ROUNDED,
            icon_color="#2563EB",
            icon_size=20,
            tooltip="Ventas de Hoy",
            on_click=self._abrir_modal_historial_ventas,
            style=ft.ButtonStyle(
                bgcolor="#DBEAFE",
                shape=ft.RoundedRectangleBorder(radius=10),
            ),
        )

        # Controles de entrada redondeados y estilizados (Material 3 / Flet 1.0+)
        self.txt_referencia = ft.TextField(
            label="Últimos 4 dígitos de Referencia",
            hint_text="Ej: 4892",
            keyboard_type=ft.KeyboardType.NUMBER,
            text_size=15,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
            prefix_icon=ft.Icons.TAG_ROUNDED,
            expand=True,
            on_change=self._al_escribir_referencia,
        )
        self.tf_referencia = self.txt_referencia
        self.txt_cliente_nombre = ft.TextField(
            label="Nombre del Cliente (opcional)",
            hint_text="Ej: María Pérez",
            text_size=15,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
            prefix_icon=ft.Icons.PERSON_OUTLINE_ROUNDED,
            expand=True,
            on_change=self._al_escribir_cliente_nom,
        )
        self.txt_cliente_telf = ft.TextField(
            label="WhatsApp (opcional)",
            hint_text="04141234567",
            keyboard_type=ft.KeyboardType.PHONE,
            text_size=15,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
            prefix_icon=ft.Icons.PHONE_ANDROID_ROUNDED,
            expand=True,
            on_change=self._al_escribir_cliente_telf,
        )

        # Indicador visual de autocompletado de cliente frecuente + botón 1-toque Repetir Compra
        self.chip_cliente_frecuente = ft.Container(
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Row(
                        spacing=6,
                        tight=True,
                        controls=[
                            ft.Icon(ft.Icons.AUTO_AWESOME_ROUNDED, size=15, color="#059669"),
                            ft.Text(
                                "Cliente frecuente ✨",
                                size=12,
                                weight=ft.FontWeight.W_700,
                                color="#065F46",
                            ),
                        ],
                    ),
                    ft.Container(
                        padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                        bgcolor="#059669",
                        border_radius=8,
                        ink=True,
                        on_click=self._repetir_ultima_compra_cliente,
                        tooltip="Cargar los productos de su último pedido en 1 toque",
                        content=ft.Row(
                            spacing=4,
                            tight=True,
                            controls=[
                                ft.Icon(ft.Icons.REPLAY_ROUNDED, size=13, color="#FFFFFF"),
                                ft.Text("Repetir última compra", size=11, weight=ft.FontWeight.W_800, color="#FFFFFF"),
                            ],
                        ),
                    ),
                ],
            ),
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            bgcolor="#ECFDF5",
            border=ft.Border.all(1, "#A7F3D0"),
            border_radius=12,
            visible=False,
        )

        # Campos de entrega y botón para repartidor
        self.txt_direccion = ft.TextField(
            label="Dirección o Referencia de Entrega",
            hint_text="Ej: Urb. Los Mangos, casa 12 frente a la plaza",
            text_size=14,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
            prefix_icon=ft.Icons.LOCATION_ON_OUTLINED,
            visible=False,
            expand=True,
        )

        self.btn_datos_repartidor = ft.OutlinedButton(
            content=ft.Row(
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=8,
                controls=[
                    ft.Icon(ft.Icons.MOPED_ROUNDED, color="#2563EB", size=20),
                    ft.Text(
                        "Enviar a Repartidor",
                        size=14,
                        weight=ft.FontWeight.W_700,
                        color="#1E40AF",
                    ),
                ],
            ),
            height=46,
            visible=False,
            style=ft.ButtonStyle(
                side=ft.BorderSide(1.5, "#93C5FD"),
                shape=ft.RoundedRectangleBorder(radius=12),
                bgcolor="#EFF6FF",
            ),
            on_click=self._enviar_datos_repartidor,
        )

        # Montos del Total Gigante
        self.lbl_total_usd = ft.Text(
            "$ 0.00",
            size=TAM_TOTAL,
            weight=ft.FontWeight.W_800,
            color="#34D399",  # Verde esmeralda brillante
        )
        self.lbl_total_bs = ft.Text(
            "0.00 Bs.",
            size=20,
            weight=ft.FontWeight.W_700,
            color="#60A5FA",  # Azul celeste brillante
        )

        # FilePicker para escaneo de comprobantes de pago con IA Gemini (Servicio Flet 1.0.4)
        self.picker = ft.FilePicker(on_result=self._on_comprobante_seleccionado)
        if hasattr(self.page, "services") and self.page.services is not None:
            if self.picker not in self.page.services:
                self.page.services.append(self.picker)

        # Botón y progreso de escaneo con IA + Alternativa Nativa SUDEBAN
        self.btn_escanear = ScanButton(
            content="Escanear Comprobante con IA",
            icon=ft.Icons.AUTO_AWESOME_ROUNDED,
            icon_color="#4F46E5",
            color="#4338CA",
            bgcolor="#EEF2FF",
            style=ft.ButtonStyle(
                side=ft.BorderSide(1.5, "#C7D2FE"),
                shape=ft.RoundedRectangleBorder(radius=14),
            ),
            height=48,
            on_click=self._abrir_selector_comprobante,
        )
        self.btn_pegar_sms_pago = ft.OutlinedButton(
            content=ft.Row(
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=6,
                controls=[
                    ft.Icon(ft.Icons.CONTENT_PASTE_GO_ROUNDED, color="#0D9488", size=19),
                    ft.Text(
                        "Pegar SMS / WhatsApp de Pago (Nativo)",
                        size=13,
                        weight=ft.FontWeight.W_700,
                        color="#0F766E",
                    ),
                ],
            ),
            height=44,
            style=ft.ButtonStyle(
                side=ft.BorderSide(1.5, "#99F6E4"),
                shape=ft.RoundedRectangleBorder(radius=12),
                bgcolor="#F0FDFA",
            ),
            on_click=self._abrir_modal_pegar_sms_pago,
        )
        self.prg_escanear = ft.ProgressBar(
            height=4,
            border_radius=2,
            color="#6366F1",
            bgcolor="#E0E7FF",
            visible=False,
        )
        self.indicador_ia = self.prg_escanear
        self.txt_telefono = self.txt_cliente_telf
        self.monto_comprobante_bs: float = 0.0
        self.banco_seleccionado: str = "Desconocido"
        self.codigo_banco_seleccionado: str = ""
        self.fila_chips_bancos = ft.Row(
            scroll=ft.ScrollMode.HIDDEN,
            spacing=6,
        )
        self.txt_monto_recibido_bs = ft.TextField(
            label="Monto en Bs. del Comprobante (calcula vuelto)",
            hint_text="Ej: 1500.00",
            keyboard_type=ft.KeyboardType.NUMBER,
            text_size=14,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
            prefix_icon=ft.Icons.PAYMENTS_OUTLINED,
            expand=True,
            on_change=self._al_cambiar_monto_bs_manual,
        )
        # Controles de Descuentos / Combos Rápidos y Pagos Mixtos ($ Efectivo + Bs. Pago Móvil)
        self.fila_chips_descuento = ft.Row(
            scroll=ft.ScrollMode.HIDDEN,
            spacing=6,
        )
        self.fila_chips_efectivo = ft.Row(
            scroll=ft.ScrollMode.HIDDEN,
            spacing=6,
        )
        self.txt_abono_efectivo_usd = ft.TextField(
            label="Efectivo recibido en $ (Pago Mixto)",
            hint_text="Ej: 5.00",
            keyboard_type=ft.KeyboardType.NUMBER,
            text_size=14,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
            prefix_icon=ft.Icons.ATTACH_MONEY_ROUNDED,
            expand=True,
            on_change=self._al_cambiar_abono_efectivo_manual,
        )
        self.txt_estado_mixto = ft.Text(
            "",
            size=12,
            weight=ft.FontWeight.W_700,
            color="#065F46",
            no_wrap=False,
        )
        self.tarjeta_pago_mixto = ft.Container(
            visible=False,
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            border_radius=12,
            bgcolor="#ECFDF5",
            border=ft.Border.all(1, "#A7F3D0"),
            content=ft.Row(
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Icon(ft.Icons.CURRENCY_EXCHANGE_ROUNDED, size=18, color="#059669"),
                    ft.Column(spacing=1, expand=True, controls=[self.txt_estado_mixto]),
                ],
            ),
        )

        # Tarjeta destacada de Alto Contraste para Monto Recibido y Vuelto en Tiempo Real ($ y Bs.)
        self.lbl_tasa_resumen_pago = ft.Text(
            "",
            size=11,
            weight=ft.FontWeight.W_700,
            color="#94A3B8",
            no_wrap=False,
        )
        self.lbl_resumen_recibido = ft.Text(
            "Monto Recibido: $ 0.00  |  0.00 Bs.",
            size=13,
            weight=ft.FontWeight.W_800,
            color="#1E293B",
            no_wrap=False,
        )
        self.lbl_resumen_diferencia = ft.Text(
            "Pendiente por cubrir: $ 0.00  |  0.00 Bs.",
            size=15,
            weight=ft.FontWeight.W_900,
            color="#0F766E",
            no_wrap=False,
        )
        self.tarjeta_resumen_vuelto = ft.Container(
            padding=ft.Padding.symmetric(horizontal=14, vertical=10),
            border_radius=14,
            bgcolor="#F8FAFC",
            border=ft.Border.all(1.5, "#CBD5E1"),
            content=ft.Column(
                spacing=4,
                controls=[
                    ft.Row(
                        spacing=6,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Icon(ft.Icons.CALCULATE_ROUNDED, size=18, color="#0F766E"),
                            ft.Text(
                                "MONTO RECIBIDO Y VUELTO EN VIVO",
                                size=11,
                                weight=ft.FontWeight.W_900,
                                color="#334155",
                                expand=True,
                                no_wrap=False,
                            ),
                        ],
                    ),
                    self.lbl_resumen_recibido,
                    self.lbl_resumen_diferencia,
                ],
            ),
        )

        self._procesando_cobro: bool = False
        self.btn_confirmar_venta = boton_confirmar(
            "REGISTRAR VENTA Y COBRO",
            icono=ft.Icons.POINT_OF_SALE_ROUNDED,
            on_click=self._confirmar_y_cobrar,
            expand=True,
            height=54,
        )
        self.bottom_sheet_cobro = None
        self.caja_totales = None

        # Componentes del Carrito Flotante Inferior
        self.lbl_flotante_items = ft.Text("0 productos", size=13, weight=ft.FontWeight.W_700, color=ft.Colors.WHITE)
        self.lbl_flotante_subtotal = ft.Text("$ 0.00 / 0.00 Bs.", size=11, color="#94A3B8")

        self.barra_carrito_flotante = ft.Container(
            visible=False,
            bgcolor=COLOR_SLATE_DARK,
            border_radius=ft.BorderRadius(top_left=20, top_right=20, bottom_left=0, bottom_right=0),
            padding=ft.Padding.symmetric(horizontal=16, vertical=10),
            shadow=[
                ft.BoxShadow(
                    spread_radius=0,
                    blur_radius=16,
                    color=ft.Colors.with_opacity(0.25, ft.Colors.BLACK),
                    offset=ft.Offset(0, -4),
                )
            ],
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    # Izquierda: Cesta con badge y total de ítems
                    ft.Row(
                        spacing=10,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Container(
                                content=ft.Icon(ft.Icons.SHOPPING_BAG_ROUNDED, color="#10B981", size=22),
                                bgcolor="#064E3B",
                                border_radius=10,
                                padding=8,
                            ),
                            ft.Column(
                                spacing=2,
                                alignment=ft.MainAxisAlignment.CENTER,
                                controls=[
                                    self.lbl_flotante_items,
                                    self.lbl_flotante_subtotal,
                                ],
                            ),
                        ],
                    ),
                    # Derecha: Botón Cobrar Pedido
                    ft.FilledButton(
                        content=ft.Row(
                            spacing=6,
                            tight=True,
                            controls=[
                                ft.Text("Cobrar Pedido", size=14, weight=ft.FontWeight.W_700, color=ft.Colors.WHITE),
                                ft.Icon(ft.Icons.ARROW_FORWARD_ROUNDED, color=ft.Colors.WHITE, size=18),
                            ],
                        ),
                        style=ft.ButtonStyle(
                            bgcolor=COLOR_PRIMARY,
                            shape=ft.RoundedRectangleBorder(radius=12),
                            padding=ft.Padding.symmetric(horizontal=14, vertical=10),
                        ),
                        on_click=self._abrir_bottom_sheet_cobro,
                    ),
                ],
            ),
        )

        # Botón para copiar datos de vuelto en Pago Móvil
        self.btn_copiar_vuelto = ft.IconButton(
            icon=ft.Icons.CONTENT_COPY_ROUNDED,
            icon_size=20,
            icon_color="#059669",
            tooltip="Copiar datos para Pago Móvil de vuelto",
            visible=False,
        )

        # Tarjeta de resultado/verificación del comprobante con IA (Semáforo claro y grande)
        self.txt_estado_ia = ft.Text(
            "",
            size=14,
            weight=ft.FontWeight.W_800,
            color=COLOR_SLATE_DARK,
        )
        self.icono_estado_ia = ft.Icon(
            ft.Icons.INFO_OUTLINE_ROUNDED,
            size=22,
            color=COLOR_SLATE_MUTED,
        )
        self.tarjeta_estado_ia = ft.Container(
            visible=False,
            padding=ft.Padding.symmetric(horizontal=12, vertical=10),
            border_radius=12,
            bgcolor="#F1F5F9",
            border=ft.Border.all(1, "#E2E8F0"),
            content=ft.Row(
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    self.icono_estado_ia,
                    ft.Column(
                        spacing=2,
                        expand=True,
                        controls=[self.txt_estado_ia],
                    ),
                    self.btn_copiar_vuelto,
                ],
            ),
        )

        # Búsqueda semántica e intencional con Gemini IA
        self.filtro_busqueda: str = ""
        self.filtro_ia_activo: bool = False
        self.codigos_ia_filtrados: Optional[List[str]] = None

        self.txt_buscar = ft.TextField(
            hint_text="Buscar producto o necesidad (ej: piel, manchas, pelo)...",
            text_size=13,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
            prefix_icon=ft.Icons.SEARCH_ROUNDED,
            expand=True,
            on_change=self._al_escribir_busqueda,
            on_submit=self._ejecutar_busqueda_ia,
        )

        self.btn_buscar_ia = ft.Container(
            content=ft.Row(
                spacing=4,
                tight=True,
                controls=[
                    ft.Icon(ft.Icons.AUTO_AWESOME_ROUNDED, color="#4F46E5", size=15),
                    ft.Text("Buscar con IA ✨", size=12, weight=ft.FontWeight.W_700, color="#4338CA"),
                ],
            ),
            bgcolor="#EEF2FF",
            border=ft.Border.all(1, "#C7D2FE"),
            border_radius=10,
            padding=ft.Padding.symmetric(horizontal=10, vertical=10),
            ink=True,
            tooltip="Buscar productos según la necesidad del cliente usando Gemini",
            on_click=self._ejecutar_busqueda_ia,
        )

        self.chip_filtro_ia = ft.Container(
            visible=False,
            bgcolor="#ECFDF5",
            border=ft.Border.all(1, "#A7F3D0"),
            border_radius=10,
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Row(
                        spacing=6,
                        controls=[
                            ft.Icon(ft.Icons.AUTO_AWESOME_ROUNDED, size=15, color="#059669"),
                            ft.Text("Filtrado por IA según necesidad", size=12, weight=ft.FontWeight.W_700, color="#065F46"),
                        ],
                    ),
                    ft.TextButton(
                        "Limpiar filtro",
                        icon=ft.Icons.CLOSE_ROUNDED,
                        icon_color="#065F46",
                        style=ft.ButtonStyle(color="#065F46", padding=0),
                        on_click=self._limpiar_filtro_ia,
                    ),
                ],
            ),
        )

        # Contenedores dinámicos
        self.grid_productos = ft.ResponsiveRow(spacing=12, run_spacing=12)
        self.col_items_carrito = ft.Column(spacing=8)
        self.fila_chips_delivery = ft.Row(spacing=8, scroll=ft.ScrollMode.ADAPTIVE)

        # Arranque 100% Offline-First sin bloqueo de red: lee de inmediato desde SQLite (`db_pos.db`)
        es_mock = type(self.supabase_svc).__name__ != "SupabaseService"
        self.recargar_catalogo(solo_local=not es_mock)

    def obtener_tasa_actual(self) -> float:
        """Retorna la tasa BCV activa en pantalla (considerando caché de sincronización manual)."""
        return float(self.tasa_local_cache or self.obtener_tasa_fn())

    def _abrir_modal_historial_ventas(self, e: Optional[ft.ControlEvent] = None) -> None:
        """Muestra un modal con las ventas registradas el día de hoy."""
        ventas_hoy = self.supabase_svc.listar_ventas_del_dia()
        tasa = self.obtener_tasa_actual()

        total_dia_usd = sum(float(v.get("total_venta") or 0.0) for v in ventas_hoy if v.get("estado") != "ANULADA")
        total_dia_bs = round(total_dia_usd * tasa, 2)

        items_cards = []
        if not ventas_hoy:
            items_cards.append(
                ft.Container(
                    padding=30,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Column(
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=8,
                        controls=[
                            ft.Icon(ft.Icons.RECEIPT_LONG_OUTLINED, size=40, color="#94A3B8"),
                            ft.Text(
                                "No hay ventas registradas el día de hoy aún.",
                                size=14,
                                color=COLOR_SLATE_MUTED,
                                text_align=ft.TextAlign.CENTER,
                            ),
                        ],
                    ),
                )
            )
        else:
            for v in ventas_hoy:
                vid = v.get("id", 0)
                fh = str(v.get("fecha_hora", ""))
                hora = fh.split(" ")[1][:5] if " " in fh else fh[-8:-3] if len(fh) >= 8 else "Hoy"
                tot_usd = float(v.get("total_venta") or 0.0)
                tot_bs = round(tot_usd * tasa, 2)
                estado = v.get("estado", "ACTIVA")
                ref = v.get("referencia", "") or "S/R"

                cli_info = v.get("clientes") or {}
                cli_nom = cli_info.get("nombre") if isinstance(cli_info, dict) else ""
                cli_tel = cli_info.get("telefono") if isinstance(cli_info, dict) else ""
                if not cli_nom and v.get("cliente_nombre"):
                    cli_nom = v.get("cliente_nombre")
                if not cli_tel and v.get("cliente_telf"):
                    cli_tel = v.get("cliente_telf")
                cliente_txt = f"{cli_nom} ({cli_tel})" if (cli_nom and cli_tel) else (cli_nom or "Cliente General")

                detalles = v.get("detalle_ventas") or []
                prods_str = ", ".join(
                    f"{d.get('cantidad', 1)}x {((d.get('productos') or {}).get('nombre') if isinstance(d.get('productos'), dict) else 'Producto')}"
                    for d in detalles[:3]
                )
                if len(detalles) > 3:
                    prods_str += f" (+{len(detalles) - 3} más)"
                if not prods_str:
                    prods_str = "Venta directa"

                items_cards.append(
                    ft.Container(
                        bgcolor="#FFFFFF",
                        border=ft.Border.all(1, "#E2E8F0"),
                        border_radius=12,
                        padding=12,
                        shadow=sombra_tarjeta(),
                        content=ft.Column(
                            spacing=4,
                            controls=[
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    controls=[
                                        ft.Row(
                                            spacing=6,
                                            controls=[
                                                ft.Icon(ft.Icons.SCHEDULE_ROUNDED, size=15, color="#64748B"),
                                                ft.Text(f"{hora} • Venta #{vid}", size=12, weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK),
                                            ],
                                        ),
                                        ft.Container(
                                            padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                                            bgcolor="#DCFCE7" if estado == "ACTIVA" else "#FEE2E2",
                                            border_radius=6,
                                            content=ft.Text(
                                                estado,
                                                size=10,
                                                weight=ft.FontWeight.W_800,
                                                color="#059669" if estado == "ACTIVA" else "#DC2626",
                                            ),
                                        ),
                                    ],
                                ),
                                ft.Text(f"👤 {cliente_txt}", size=13, weight=ft.FontWeight.W_600, color=COLOR_SLATE_DARK),
                                ft.Text(f"🛍️ {prods_str}", size=12, color=COLOR_SLATE_MUTED, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    controls=[
                                        ft.Text(f"Ref: {ref}", size=11, color="#64748B", weight=ft.FontWeight.W_500),
                                        ft.Text(f"${tot_usd:,.2f} ({tot_bs:,.2f} Bs.)", size=13, weight=ft.FontWeight.W_800, color=COLOR_PRIMARY_DARK),
                                    ],
                                ),
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                    controls=[
                                        ft.Container(
                                            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                                            bgcolor="#EFF6FF" if self.despachos_estado.get(int(vid or 0)) == "EN_CAMINO" else "#FEF3C7",
                                            border=ft.Border.all(1, "#93C5FD" if self.despachos_estado.get(int(vid or 0)) == "EN_CAMINO" else "#FDE68A"),
                                            border_radius=8,
                                            ink=True,
                                            on_click=lambda ev, v_obj=v: self._alternar_despacho_orden(v_obj),
                                            content=ft.Row(
                                                spacing=4,
                                                tight=True,
                                                controls=[
                                                    ft.Icon(
                                                        ft.Icons.DELIVERY_DINING_ROUNDED if self.despachos_estado.get(int(vid or 0)) == "EN_CAMINO" else ft.Icons.INVENTORY_2_OUTLINED,
                                                        size=14,
                                                        color="#1D4ED8" if self.despachos_estado.get(int(vid or 0)) == "EN_CAMINO" else "#B45309",
                                                    ),
                                                    ft.Text(
                                                        "🛵 En Camino / Despachado" if self.despachos_estado.get(int(vid or 0)) == "EN_CAMINO" else "📦 Por Despachar (Toca al enviar)",
                                                        size=11,
                                                        weight=ft.FontWeight.W_800,
                                                        color="#1E40AF" if self.despachos_estado.get(int(vid or 0)) == "EN_CAMINO" else "#92400E",
                                                    ),
                                                ],
                                            ),
                                        ),
                                        ft.IconButton(
                                            icon=ft.Icons.SEND_TO_MOBILE_ROUNDED,
                                            icon_size=18,
                                            icon_color="#25D366",
                                            tooltip="Avisar al cliente por WhatsApp que su pedido va en camino",
                                            on_click=lambda ev, v_obj=v, p_txt=prods_str, c_n=cli_nom, c_t=cli_tel: self._avisar_pedido_en_camino_wa(v_obj, c_n, c_t, p_txt),
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    )
                )

        dlg = ft.AlertDialog(
            modal=True,
            shape=ft.RoundedRectangleBorder(radius=20),
            title=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Row(
                        spacing=8,
                        controls=[
                            ft.Icon(ft.Icons.RECEIPT_LONG_ROUNDED, color=COLOR_SECONDARY, size=24),
                            ft.Column(
                                spacing=2,
                                controls=[
                                    ft.Text("Ventas de Hoy", size=18, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                                    ft.Text(f"{len(ventas_hoy)} ventas • ${total_dia_usd:,.2f} ({total_dia_bs:,.2f} Bs.)", size=12, color=COLOR_PRIMARY_DARK, weight=ft.FontWeight.W_600),
                                ],
                            ),
                        ],
                    ),
                    ft.IconButton(icon=ft.Icons.CLOSE_ROUNDED, on_click=lambda _: self.page.pop_dialog()),
                ],
            ),
            content=ft.Container(
                width=380,
                height=450,
                content=ft.ListView(
                    controls=items_cards,
                    spacing=8,
                ),
            ),
            actions=[
                ft.FilledButton("Cerrar", on_click=lambda _: self.page.pop_dialog(), style=ft.ButtonStyle(bgcolor=COLOR_SLATE_DARK)),
            ],
        )
        self.page.show_dialog(dlg)

    def _copiar_datos_pago_movil(self, e: Optional[ft.ControlEvent] = None) -> None:
        """Copia al portapapeles los datos bancarios oficiales formateados para Pago Móvil."""
        cfg = self.supabase_svc.obtener_configuracion()
        banco = cfg.get("pago_movil_banco", getattr(config, "PAGO_MOVIL_BANCO", "0102 - Banco de Venezuela"))
        ci = cfg.get("pago_movil_cedula", getattr(config, "PAGO_MOVIL_CEDULA", "V-00000000"))
        tel = cfg.get("pago_movil_telefono", getattr(config, "PAGO_MOVIL_TELEFONO", "0412-0000000"))

        texto_pm = (
            "🌸 *Datos para Pago Móvil* 🌸\n"
            f"🏦 Banco: {banco}\n"
            f"🪪 Cédula / RIF: {ci}\n"
            f"📱 Teléfono: {tel}\n\n"
            "Por favor envíanos el comprobante por aquí al realizar el pago. ¡Gracias! ✨"
        )
        copiar_al_portapapeles(self.page, texto_pm)
        mostrar_snackbar(self.page, "Datos de Pago Móvil copiados al portapapeles", "exito")

    def _alternar_despacho_orden(self, venta: Dict[str, Any]) -> None:
        """Cambia el estado de despacho online ('POR_DESPACHAR' <-> 'EN_CAMINO') y refresca el modal."""
        vid = int(venta.get("id") or 0)
        actual = self.despachos_estado.get(vid, "POR_DESPACHAR")
        nuevo = "EN_CAMINO" if actual != "EN_CAMINO" else "POR_DESPACHAR"
        self.despachos_estado[vid] = nuevo
        try:
            self.page.pop_dialog()
        except Exception:
            pass
        self._abrir_modal_historial_ventas()
        mostrar_snackbar(
            self.page,
            f"Orden #{vid}: {'🛵 Marcada En Camino / Despachada' if nuevo == 'EN_CAMINO' else '📦 Marcada Por Despachar'}",
            "exito" if nuevo == "EN_CAMINO" else "info",
        )

    def _avisar_pedido_en_camino_wa(
        self, venta: Dict[str, Any], cli_nom: str, cli_tel: str, prods_str: str
    ) -> None:
        """Marca la orden como En Camino y abre WhatsApp con el aviso de despacho para el cliente."""
        vid = int(venta.get("id") or 0)
        self.despachos_estado[vid] = "EN_CAMINO"
        saludo = f"¡Hola {cli_nom.strip()}! " if (cli_nom or "").strip() else "¡Hola! "
        msg = (
            f"🛵 *¡TU PEDIDO YA VA EN CAMINO!* 🌸\n\n"
            f"{saludo}Te informamos que tu Orden *#{vid}* ({prods_str}) ya salió con nuestro delivery hacia tu dirección.\n\n"
            f"📱 Por favor mantente atento(a) a tu teléfono para recibir al motorizado. ¡Muchas gracias por tu compra! ✨"
        )
        abrir_whatsapp(self.page, cli_tel or "", msg)
        mostrar_snackbar(self.page, "Abriendo WhatsApp con aviso de pedido en camino...", "exito")

    def _compartir_lista_precios_wa(self, e: Optional[ft.ControlEvent] = None) -> None:
        """Genera la Lista de Precios del Día ($ y Bs. a tasa BCV), la copia al portapapeles y abre WhatsApp."""
        tasa = self.obtener_tasa_actual()
        cfg = self.supabase_svc.obtener_configuracion()
        banco = cfg.get("pago_movil_banco", getattr(config, "PAGO_MOVIL_BANCO", "0102 - Banco de Venezuela"))
        ci = cfg.get("pago_movil_cedula", getattr(config, "PAGO_MOVIL_CEDULA", "V-00000000"))
        tel = cfg.get("pago_movil_telefono", getattr(config, "PAGO_MOVIL_TELEFONO", "0412-0000000"))
        datos_pm = f"Banco: {banco} | CI: {ci} | Telf: {tel}"

        texto_catalogo = mensaje_lista_precios_whatsapp(
            productos=self.productos,
            tasa_bcv=tasa,
            datos_bancarios=datos_pm,
            solo_disponibles=True,
        )
        copiar_al_portapapeles(self.page, texto_catalogo)
        abrir_whatsapp(self.page, (self.txt_cliente_telf.value or "").strip(), texto_catalogo)
        mostrar_snackbar(
            self.page,
            "📋 Lista de precios del día ($ y Bs.) copiada y lista para enviar en WhatsApp",
            "exito",
        )

    def _repetir_ultima_compra_cliente(self, e: Optional[ft.ControlEvent] = None) -> None:
        """Busca el último pedido del cliente frecuente y carga sus productos al carrito en 1 toque."""
        criterio = (self.txt_cliente_telf.value or "").strip() or (self.txt_cliente_nombre.value or "").strip()
        if not criterio:
            mostrar_snackbar(self.page, "Ingresa primero el nombre o teléfono del cliente.", "advertencia")
            return

        items_ult = []
        if hasattr(self.supabase_svc, "obtener_ultima_compra_cliente"):
            items_ult = self.supabase_svc.obtener_ultima_compra_cliente(criterio)

        if not items_ult:
            mostrar_snackbar(self.page, "No se encontraron compras previas registradas para este cliente.", "info")
            return

        agregados = 0
        catalogo_map = {int(p.get("id", 0)): p for p in self.productos}
        for it in items_ult:
            pid = int(it.get("producto_id", 0))
            prod_cat = catalogo_map.get(pid, it)
            stk = int(prod_cat.get("stock_actual", it.get("stock_actual", 99)))
            if stk <= 0:
                continue
            cant = min(stk, max(1, int(it.get("cantidad", 1))))
            self.carrito[pid] = {
                "producto_id": pid,
                "nombre": prod_cat.get("nombre", it.get("nombre", f"Producto #{pid}")),
                "precio_venta": float(prod_cat.get("precio_venta", it.get("precio_venta", 0.0))),
                "cantidad": cant,
                "stock_actual": stk,
            }
            self._actualizar_estado_visual_tarjeta(pid)
            agregados += cant

        self._actualizar_interfaz_carrito()
        if agregados > 0:
            mostrar_snackbar(self.page, f"🔄 ¡Última compra cargada ({agregados} producto(s))!", "exito")
        else:
            mostrar_snackbar(self.page, "Los productos de su última compra están agotados actualmente.", "advertencia")

    def _abrir_asistente_pedido_whatsapp(self, e: Optional[ft.ControlEvent] = None) -> None:
        """
        Abre el asistente inteligente para negocios online:
        Pegas el mensaje de WhatsApp del cliente y el sistema detecta automáticamente:
        - Si es un Pedido: agrega los productos y cantidades al carrito, llena nombre, teléfono y dirección.
        - Si es un Pago Móvil: extrae referencia, banco SUDEBAN, monto en Bs. y valida seguridad anti-fraude.
        """
        tf_mensaje_wa = ft.TextField(
            label="Pega aquí el mensaje de WhatsApp del cliente",
            hint_text="Ej: Hola soy María Pérez 04141234567, quiero 2 champú sin sal y 1 baño de crema. Delivery en Urb. Los Mangos casa 12",
            multiline=True,
            min_lines=4,
            max_lines=6,
            text_size=13,
            filled=True,
            fill_color="#F8FAFC",
            border=ft.OutlineInputBorder(border_radius=12),
        )

        def _procesar_mensaje_wa(_):
            texto = (tf_mensaje_wa.value or "").strip()
            if not texto:
                mostrar_snackbar(self.page, "Pega primero el mensaje de WhatsApp del cliente.", "advertencia")
                return

            resultado = armar_pedido_desde_texto_whatsapp(texto, self.productos)
            self.page.pop_dialog()

            # Caso 1: El mensaje pegado era un SMS o texto de Pago Móvil sin productos
            if resultado.get("es_pago_movil") and resultado.get("datos_pago"):
                self._aplicar_datos_comprobante_en_ui(resultado["datos_pago"])
                return

            # Caso 2: Armar carrito + datos del cliente + delivery
            items_det = resultado.get("items_detectados") or []
            for it in items_det:
                pid = int(it["producto_id"])
                stk = int(it.get("stock_actual", 99))
                if stk <= 0:
                    continue
                cant = min(stk, max(1, int(it.get("cantidad", 1))))
                self.carrito[pid] = {
                    "producto_id": pid,
                    "nombre": it["nombre"],
                    "precio_venta": float(it["precio_venta"]),
                    "cantidad": cant,
                    "stock_actual": stk,
                }
                self._actualizar_estado_visual_tarjeta(pid)

            if resultado.get("cliente_nombre"):
                self.txt_cliente_nombre.value = resultado["cliente_nombre"]
            if resultado.get("cliente_telefono"):
                self.txt_cliente_telf.value = resultado["cliente_telefono"]
            if resultado.get("direccion"):
                self.txt_direccion.value = resultado["direccion"]
                if self.costo_delivery <= 0:
                    self._fijar_delivery(2.00)
            elif resultado.get("quiere_delivery") and self.costo_delivery <= 0:
                self._fijar_delivery(2.00)

            # Si además el mensaje incluía los datos del Pago Móvil en el mismo texto, aplicarlos
            if resultado.get("datos_pago") and resultado["datos_pago"].get("referencia"):
                self._aplicar_datos_comprobante_en_ui(resultado["datos_pago"])

            self._actualizar_interfaz_carrito()
            try:
                self.page.update()
            except Exception:
                pass

            if items_det:
                resumen_p = ", ".join(f"{i['cantidad']}x {i['nombre']}" for i in items_det)
                mostrar_snackbar(self.page, f"🪄 Pedido armado automáticamente: {resumen_p}", "exito")
                self._abrir_bottom_sheet_cobro()
            elif resultado.get("cliente_nombre") or resultado.get("cliente_telefono") or resultado.get("direccion"):
                mostrar_snackbar(self.page, "✅ Datos del cliente extraídos del mensaje de WhatsApp.", "exito")
            else:
                mostrar_snackbar(
                    self.page,
                    "No se detectaron productos exactos del catálogo en el texto. Selecciónalos tocando las tarjetas.",
                    "advertencia",
                )

        dlg = ft.AlertDialog(
            modal=True,
            shape=ft.RoundedRectangleBorder(radius=20),
            title=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Row(
                        spacing=8,
                        controls=[
                            ft.Icon(ft.Icons.AUTO_FIX_HIGH_ROUNDED, color="#7C3AED", size=24),
                            ft.Column(
                                spacing=1,
                                controls=[
                                    ft.Text("Auto-Armar Pedido desde WhatsApp", size=15, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                                    ft.Text("Detecta productos, cantidades, cliente, delivery o pago", size=11, color="#6D28D9", weight=ft.FontWeight.W_600),
                                ],
                            ),
                        ],
                    ),
                    ft.IconButton(icon=ft.Icons.CLOSE_ROUNDED, on_click=lambda _: self.page.pop_dialog()),
                ],
            ),
            content=ft.Container(
                width=360,
                content=ft.Column(
                    tight=True,
                    spacing=10,
                    controls=[
                        ft.Container(
                            padding=10,
                            bgcolor="#F3E8FF",
                            border=ft.Border.all(1, "#D8B4FE"),
                            border_radius=10,
                            content=ft.Text(
                                "🪄 Copia el mensaje que te envió el cliente por WhatsApp y pégalo aquí. El sistema cargará los productos al carrito, el nombre, el teléfono y la dirección de entrega en 1 toque.",
                                size=12,
                                color="#5B21B6",
                            ),
                        ),
                        tf_mensaje_wa,
                    ],
                ),
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda _: self.page.pop_dialog()),
                ft.FilledButton(
                    "Armar Pedido Automáticamente",
                    icon=ft.Icons.AUTO_AWESOME_ROUNDED,
                    style=ft.ButtonStyle(bgcolor="#7C3AED"),
                    on_click=_procesar_mensaje_wa,
                ),
            ],
        )
        self.page.show_dialog(dlg)

    def _al_escribir_cliente_telf(self, e: ft.ControlEvent) -> None:
        """Dispara búsqueda automática al teclear 7 o más dígitos en el teléfono."""
        tel = (self.txt_cliente_telf.value or "").strip()
        if len(tel) >= 7:
            self._buscar_y_autocompletar_cliente(tel, campo_origen="telefono")

    def _al_escribir_cliente_nom(self, e: ft.ControlEvent) -> None:
        """Dispara búsqueda automática al teclear 3 o más letras en el nombre si el teléfono está vacío."""
        nom = (self.txt_cliente_nombre.value or "").strip()
        if len(nom) >= 3 and not (self.txt_cliente_telf.value or "").strip():
            self._buscar_y_autocompletar_cliente(nom, campo_origen="nombre")

    def _buscar_y_autocompletar_cliente(self, criterio: str, campo_origen: str = "telefono") -> None:
        """Consulta en Supabase o ventas previas y autorrellena datos de cliente y entrega."""
        def _hilo():
            try:
                cli = self.supabase_svc.buscar_cliente(criterio)
                if cli:
                    actualizo = False
                    if campo_origen == "telefono":
                        nom_actual = (self.txt_cliente_nombre.value or "").strip()
                        if not nom_actual and cli.get("nombre"):
                            self.txt_cliente_nombre.value = cli["nombre"]
                            actualizo = True
                    elif campo_origen == "nombre":
                        tel_actual = (self.txt_cliente_telf.value or "").strip()
                        if not tel_actual and cli.get("telefono"):
                            self.txt_cliente_telf.value = cli["telefono"]
                            actualizo = True

                    dir_actual = (self.txt_direccion.value or "").strip()
                    if not dir_actual and cli.get("direccion"):
                        self.txt_direccion.value = cli["direccion"]
                        actualizo = True

                    if actualizo or cli:
                        self.chip_cliente_frecuente.visible = True
                        try:
                            self.txt_cliente_nombre.update()
                            self.txt_cliente_telf.update()
                            self.txt_direccion.update()
                            self.chip_cliente_frecuente.update()
                        except Exception:
                            try:
                                self.page.update()
                            except Exception:
                                pass
            except Exception as ex:
                print(f"Error autocompletando cliente: {ex}")

        t = threading.Thread(target=_hilo, daemon=True)
        t.start()

    def _al_escribir_referencia(self, e: ft.ControlEvent) -> None:
        """Valida contra Supabase si la referencia digitada ya fue ingresada previamente."""
        ref = (self.txt_referencia.value or "").strip()
        if len(ref) >= 4:
            def _hilo_val():
                try:
                    es_val, msg_dup = self.supabase_svc.validar_referencia_unica(ref)
                    if not es_val:
                        self.btn_copiar_vuelto.visible = False
                        self._actualizar_estado_ocr(
                            texto="⚠️ Pago ya registrado: Esta referencia ya fue ingresada previamente en el sistema.",
                            color_fondo="#FEF2F2",
                            color_borde="#FECACA",
                            color_texto="#991B1B",
                            icono=ft.Icons.DANGEROUS_ROUNDED,
                            color_icono="#EF4444",
                        )
                        mostrar_snackbar(
                            self.page,
                            "⚠️ Pago ya registrado: Esta referencia ya fue ingresada previamente en el sistema.",
                            "error",
                        )
                except Exception as ex_val:
                    print(f"Error validando referencia en vivo: {ex_val}")

            threading.Thread(target=_hilo_val, daemon=True).start()

    def recargar_inventario_en_vivo(self, solo_local: bool = False) -> None:
        """
        Recarga el catálogo inmediatamente desde SQLite (`db_pos.db`) en 0ms y, si `solo_local=False`,
        sincroniza con Supabase en un hilo secundario sin congelar la interfaz móvil.
        """
        es_mock = type(self.supabase_svc).__name__ != "SupabaseService"
        self.recargar_catalogo(solo_local=not es_mock)
        self._construir_tarjetas_productos()
        try:
            self.grid_productos.update()
        except Exception:
            try:
                self.page.update()
            except Exception:
                pass

        if not solo_local and not es_mock and self.supabase_svc is not None:
            def _sync_bg() -> None:
                try:
                    self.recargar_catalogo(solo_local=False)
                    self._construir_tarjetas_productos()
                    try:
                        self.grid_productos.update()
                    except Exception:
                        pass
                except Exception:
                    pass

            threading.Thread(target=_sync_bg, daemon=True).start()

    def _refrescar_tasa_bcv(self, e: Optional[ft.ControlEvent] = None) -> None:
        """Consulta la tasa oficial BCV más reciente y actualiza todos los precios en pantalla."""
        mostrar_snackbar(self.page, "Consultando tasa oficial BCV más reciente...", "info")

        def _hilo():
            try:
                res = sincronizar_tasa(self.supabase_svc)
                nueva_tasa = float(res.get("tasa", self.obtener_tasa_fn()))
                self.tasa_local_cache = nueva_tasa
                self.lbl_tasa_chip.value = f"Tasa BCV: {nueva_tasa:,.2f} Bs/$"
                self.actualizar_precios_tasa()
                try:
                    self.lbl_tasa_chip.update()
                    self.chip_tasa_bcv.update()
                except Exception:
                    try:
                        self.page.update()
                    except Exception:
                        pass
                mostrar_snackbar(self.page, f"Tasa BCV actualizada: {nueva_tasa:,.2f} Bs/$", "exito")

                # Sincronizar en segundo plano si hay ventas offline acumuladas
                try:
                    sincronizar_ventas_pendientes(self.page, self.supabase_svc)
                except Exception as ex_sync:
                    print(f"Error en sincronización offline: {ex_sync}")
            except Exception as ex:
                mostrar_snackbar(self.page, f"Error actualizando tasa: {ex}", "error")

        t = threading.Thread(target=_hilo, daemon=True)
        t.start()


    def _enviar_datos_repartidor(self, e: Optional[ft.ControlEvent] = None) -> None:
        """Genera el mensaje estructurado de entrega y abre WhatsApp para el chat del repartidor."""
        cliente_nom = (self.txt_cliente_nombre.value or "").strip() or "Cliente"
        cliente_tel = (self.txt_cliente_telf.value or "").strip() or "No especificado"
        direccion = (self.txt_direccion.value or "").strip() or "A coordinar con cliente"
        ref = (self.txt_referencia.value or "").strip()
        self._enviar_datos_repartidor_manual(cliente_nom, cliente_tel, direccion, ref)

    def _enviar_datos_repartidor_manual(
        self, cliente: str, telefono: str, direccion: str, ref: str
    ) -> None:
        """Construye y envía el texto de entrega estructurado al repartidor."""
        tasa = self.obtener_tasa_actual()
        _, _, total_usd, _, efectivo_usd, restante_usd, total_bs = self._calcular_totales_pedido()

        if ref:
            cobro_destino = f"0.00 Bs. (PAGADO - Ref: {ref})"
        else:
            cobro_destino = f"0.00 Bs. (PAGADO) o ${total_usd:,.2f} ({total_bs:,.2f} Bs.) si es contraentrega"

        texto_delivery = (
            "🛵 *DATOS DE ENTREGA*\n\n"
            f"👤 *Cliente:* {cliente}\n"
            f"📲 *Teléfono:* {telefono}\n"
            f"📍 *Dirección / Referencia:* {direccion}\n"
            f"💵 *Cobro en destino:* {cobro_destino}\n\n"
            "📦 Por favor confirmar recepción del pedido."
        )
        enviar_whatsapp(self.page, "", texto_delivery)
        mostrar_snackbar(self.page, "Abriendo WhatsApp para enviar datos al repartidor...", "info")

    def recargar_catalogo(self, solo_local: bool = False) -> None:
        """
        Carga o actualiza el catálogo usando SQLite (`db_pos.db`) como Fuente Única de Verdad.
        Si `solo_local=True`, lee directamente desde SQLite en 0ms sin realizar peticiones de red.
        """
        try:
            es_mock = type(self.supabase_svc).__name__ != "SupabaseService"
            if solo_local and not es_mock:
                self.productos = self.db.obtener_productos_catalogo()
            else:
                self.productos = self.supabase_svc.obtener_productos()
                if es_mock and self.productos:
                    try:
                        self.db.sincronizar_productos_desde_nube(self.productos)
                    except Exception:
                        pass
            precargar_imagenes_catalogo_en_segundo_plano(self.productos)
        except Exception as e:
            print(f"Error cargando productos: {e}")
            try:
                self.productos = self.db.obtener_productos_catalogo()
            except Exception:
                self.productos = []

    def _construir_tarjetas_productos(self) -> None:
        """Genera las tarjetas de los productos en cuadrícula táctil de 2 columnas aplicando filtros."""
        tasa = self.obtener_tasa_actual()
        tarjetas = []

        prods_visibles = self.productos
        if self.codigos_ia_filtrados is not None:
            prods_visibles = [
                p for p in self.productos
                if p.get("codigo_barras") in self.codigos_ia_filtrados
                or str(p.get("id")) in self.codigos_ia_filtrados
            ]
        elif self.filtro_busqueda:
            fb = self.filtro_busqueda.lower().strip()
            prods_visibles = [
                p for p in self.productos
                if fb in str(p.get("nombre", "")).lower()
                or fb in str(p.get("descripcion", "")).lower()
                or fb in str(p.get("codigo_barras", "")).lower()
                or fb in str(p.get("codigo", "")).lower()
            ]

        if not prods_visibles:
            self.grid_productos.controls = [
                ft.Container(
                    col=12,
                    padding=24,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Column(
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=8,
                        controls=[
                            ft.Icon(ft.Icons.SEARCH_OFF_ROUNDED, size=40, color="#CBD5E1"),
                            ft.Text(
                                "No se encontraron productos coincidentes.\nToca 'Buscar con IA ✨' para buscar por necesidad o limpia el filtro.",
                                size=13,
                                color=COLOR_SLATE_MUTED,
                                text_align=ft.TextAlign.CENTER,
                                weight=ft.FontWeight.W_500,
                            ),
                        ],
                    ),
                )
            ]
            return

        self.tarjetas_cache.clear()
        for p in prods_visibles:
            precio_usd = float(p.get("precio_venta", 0.0) if isinstance(p, dict) else getattr(p, "precio_venta", 0.0))
            precio_bs = round(precio_usd * tasa, 2)
            stock = int(p.get("stock_actual", 0) if isinstance(p, dict) else getattr(p, "stock_actual", 0))
            codigo = str(p.get("codigo_barras", "PRD") if isinstance(p, dict) else getattr(p, "codigo_barras", "PRD"))
            nombre = str(p.get("nombre", "Producto") if isinstance(p, dict) else getattr(p, "nombre", "Producto"))
            img_url = p.get("imagen_url") if isinstance(p, dict) else getattr(p, "imagen_url", None)
            pid = int(p.get("id", 0) if isinstance(p, dict) else getattr(p, "id", 0))

            cant_carrito = self.carrito.get(pid, {}).get("cantidad", 0) if pid in self.carrito else 0
            en_carrito = cant_carrito > 0

            badge_txt = ft.Text(
                f"x{cant_carrito}",
                size=10,
                weight=ft.FontWeight.W_800,
                color="#FFFFFF",
            )
            badge_cnt = ft.Container(
                visible=en_carrito,
                padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                bgcolor=COLOR_PRIMARY,
                border_radius=6,
                content=badge_txt,
            )

            btn_icono = ft.Icon(
                ft.Icons.CHECK_ROUNDED if en_carrito else ft.Icons.ADD_ROUNDED,
                color=ft.Colors.WHITE,
                size=18 if en_carrito else 20,
            )
            btn_cnt = ft.Container(
                width=32,
                height=32,
                bgcolor=COLOR_PRIMARY_DARK if en_carrito else COLOR_PRIMARY,
                border_radius=16,
                alignment=ft.Alignment.CENTER,
                content=btn_icono,
            )

            card = ft.Container(
                col=6,
                bgcolor="#F0FDF4" if en_carrito else COLOR_CARD,
                border=ft.Border.all(2 if en_carrito else 1, COLOR_PRIMARY if en_carrito else COLOR_BORDER),
                border_radius=16,
                padding=10,
                ink=True,
                shadow=sombra_tarjeta(),
                on_click=lambda e, prod=p: self._agregar_al_carrito(prod),
                content=ft.Column(
                    spacing=6,
                    controls=[
                        # 1. Cabecera: Código, Badge Carrito, Botón Promo IA y Disponibilidad compacta
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Row(
                                    spacing=4,
                                    controls=[
                                        ft.Container(
                                            padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                                            bgcolor="#F1F5F9",
                                            border_radius=6,
                                            content=ft.Text(
                                                codigo,
                                                size=10,
                                                weight=ft.FontWeight.W_700,
                                                color=COLOR_SLATE_MUTED,
                                            ),
                                        ),
                                        badge_cnt,
                                    ],
                                ),
                                ft.Row(
                                    spacing=2,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                    controls=[
                                        ft.IconButton(
                                            icon=ft.Icons.CAMPAIGN_ROUNDED,
                                            icon_size=18,
                                            icon_color="#6366F1",
                                            tooltip="Crear Promo de WhatsApp con IA",
                                            on_click=lambda e, prod=p: self._abrir_modal_promo_ia(prod),
                                        ),
                                        ft.Text(
                                            f"{stock} un." if stock > 0 else "0 un.",
                                            size=11,
                                            weight=ft.FontWeight.W_600,
                                            color=COLOR_PRIMARY_DARK if stock > 5 else ("#EF4444" if stock <= 2 else "#D97706"),
                                        ),
                                    ],
                                ),
                            ],
                        ),
                        # 2. Fotografía del producto con prioridad en caché local y límite de 75x75 (4GB RAM)
                        ft.Container(
                            content=ft.Image(
                                src=obtener_src_imagen_producto(img_url),
                                width=75,
                                height=75,
                                fit=getattr(getattr(ft, "ImageFit", ft.BoxFit), "COVER", "cover"),
                                border_radius=8,
                                error_content=ft.Icon(
                                    ft.Icons.IMAGE_NOT_SUPPORTED,
                                    color=ft.Colors.GREY_400,
                                    size=28,
                                ),
                            ),
                            height=80,
                            alignment=ft.Alignment.CENTER,
                            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                        ),
                        # 3. Título del producto con 2 líneas y alturas uniformes
                        ft.Container(
                            height=38,
                            alignment=ft.Alignment.TOP_LEFT,
                            content=ft.Text(
                                nombre,
                                size=13,
                                weight=ft.FontWeight.BOLD,
                                color=COLOR_SLATE_DARK,
                                max_lines=2,
                                overflow=ft.TextOverflow.ELLIPSIS,
                            ),
                        ),
                        # 4. Precios y botón circular [+] o [✓]
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            vertical_alignment=ft.CrossAxisAlignment.END,
                            controls=[
                                ft.Column(
                                    spacing=0,
                                    controls=[
                                        ft.Text(
                                            f"$ {precio_usd:,.2f}",
                                            size=15,
                                            weight=ft.FontWeight.W_800,
                                            color=COLOR_PRIMARY_DARK,
                                        ),
                                        ft.Text(
                                            f"{precio_bs:,.2f} Bs.",
                                            size=11,
                                            weight=ft.FontWeight.W_500,
                                            color=COLOR_SLATE_MUTED,
                                        ),
                                    ],
                                ),
                                btn_cnt,
                            ],
                        ),
                    ],
                ),
            )
            self.tarjetas_cache[pid] = {
                "card": card,
                "badge_cnt": badge_cnt,
                "badge_txt": badge_txt,
                "btn_cnt": btn_cnt,
                "btn_icono": btn_icono,
            }
            tarjetas.append(card)

        self.grid_productos.controls = tarjetas

    def _actualizar_estado_visual_tarjeta(self, pid: int) -> None:
        """Actualización quirúrgica ultra-rápida (<2ms) de una sola tarjeta sin reconstruir el grid."""
        refs = self.tarjetas_cache.get(pid)
        if not refs:
            return
        cant = self.carrito.get(pid, {}).get("cantidad", 0) if pid in self.carrito else 0
        en_carrito = cant > 0

        refs["card"].bgcolor = "#F0FDF4" if en_carrito else COLOR_CARD
        refs["card"].border = ft.Border.all(2 if en_carrito else 1, COLOR_PRIMARY if en_carrito else COLOR_BORDER)
        refs["badge_cnt"].visible = en_carrito
        refs["badge_txt"].value = f"x{cant}"
        refs["btn_cnt"].bgcolor = COLOR_PRIMARY_DARK if en_carrito else COLOR_PRIMARY
        refs["btn_icono"].name = ft.Icons.CHECK_ROUNDED if en_carrito else ft.Icons.ADD_ROUNDED
        refs["btn_icono"].size = 18 if en_carrito else 20

        try:
            refs["card"].update()
        except Exception:
            pass

    def actualizar_precios_tasa(self) -> None:
        """Actualiza los precios en Bs. tras una nueva tasa sin disparar transiciones de vista."""
        self._construir_tarjetas_productos()
        try:
            self.grid_productos.update()
        except Exception:
            pass
        self._actualizar_interfaz_carrito()

    def _agregar_al_carrito(self, prod: Dict[str, Any]) -> None:
        """Suma 1 unidad al carrito de forma táctil e inmediata."""
        pid = int(prod["id"])
        stock = int(prod.get("stock_actual", 99))
        if pid in self.carrito:
            actual = self.carrito[pid]["cantidad"]
            if actual + 1 > stock:
                mostrar_snackbar(
                    self.page,
                    f"¡Máximo de stock disponible ({stock} unidades)!",
                    "advertencia",
                )
                return
            self.carrito[pid]["cantidad"] += 1
        else:
            if stock <= 0:
                mostrar_snackbar(self.page, "Producto agotado temporalmente", "error")
                return
            self.carrito[pid] = {
                "producto_id": pid,
                "nombre": prod["nombre"],
                "precio_venta": float(prod["precio_venta"]),
                "cantidad": 1,
                "stock_actual": stock,
            }
        self._actualizar_estado_visual_tarjeta(pid)
        self._actualizar_interfaz_carrito()

    def _modificar_cantidad(self, pid: int, delta: int) -> None:
        """Ajusta cantidades desde los botones táctiles circulares [+] y [-]."""
        if pid in self.carrito:
            nueva = self.carrito[pid]["cantidad"] + delta
            stock = self.carrito[pid]["stock_actual"]
            if nueva > stock:
                mostrar_snackbar(self.page, f"Solo quedan {stock} en stock", "advertencia")
                return
            if nueva <= 0:
                del self.carrito[pid]
            else:
                self.carrito[pid]["cantidad"] = nueva
            self._actualizar_estado_visual_tarjeta(pid)
            self._actualizar_interfaz_carrito()

    def _eliminar_item(self, pid: int) -> None:
        if pid in self.carrito:
            del self.carrito[pid]
            self._actualizar_estado_visual_tarjeta(pid)
            self._actualizar_interfaz_carrito()

    def _vaciar_carrito(self) -> None:
        if not self.carrito:
            return

        def _hacer_vaciado():
            pids = list(self.carrito.keys())
            self.carrito.clear()
            for p_id in pids:
                self._actualizar_estado_visual_tarjeta(p_id)
            self.costo_delivery = 0.0
            self.txt_referencia.value = ""
            self.txt_direccion.value = ""
            self.txt_direccion.visible = False
            self.btn_datos_repartidor.visible = False
            self.btn_copiar_vuelto.visible = False
            self.tarjeta_estado_ia.visible = False
            self.chip_cliente_frecuente.visible = False
            try:
                self.txt_direccion.update()
                self.btn_datos_repartidor.update()
                self.btn_copiar_vuelto.update()
                self.tarjeta_estado_ia.update()
                self.chip_cliente_frecuente.update()
                self.txt_referencia.update()
            except Exception:
                pass
            self._construir_chips_delivery()
            try:
                self.fila_chips_delivery.update()
            except Exception:
                pass
            self._actualizar_interfaz_carrito()
            mostrar_snackbar(self.page, "Carrito vaciado", "info")

        confirmar_accion(
            self.page,
            titulo="Vaciar Carrito",
            mensaje="¿Deseas quitar todos los productos del pedido actual?",
            al_confirmar=_hacer_vaciado,
            texto_si="Sí, Vaciar",
            texto_no="No, Dejarlo",
        )

    def _fijar_delivery(self, costo: float) -> None:
        """Selecciona una opción de costo de delivery y actualiza solo los controles afectados."""
        self.costo_delivery = costo
        self.txt_direccion.visible = (costo > 0)
        self.btn_datos_repartidor.visible = (costo > 0)
        try:
            self.txt_direccion.update()
            self.btn_datos_repartidor.update()
        except Exception:
            pass
        self._construir_chips_delivery()
        try:
            self.fila_chips_delivery.update()
        except Exception:
            pass
        self._actualizar_interfaz_carrito()

    def _construir_chips_delivery(self) -> None:
        """Construye las pastillas interactivas de delivery con estado activo resaltado."""
        opciones = [
            ("Sin Delivery ($0)", 0.0),
            ("Delivery +$1.50", 1.50),
            ("Delivery +$2.00", 2.00),
            ("Delivery +$3.00", 3.00),
        ]
        chips = []
        for etiqueta, costo in opciones:
            activo = abs(self.costo_delivery - costo) < 0.01
            chips.append(
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                    bgcolor=COLOR_SECONDARY if activo else COLOR_CARD,
                    border=ft.Border.all(1.5, COLOR_SECONDARY if activo else COLOR_BORDER),
                    border_radius=20,
                    ink=True,
                    on_click=lambda e, c=costo: self._fijar_delivery(c),
                    content=ft.Text(
                        etiqueta,
                        size=13,
                        weight=ft.FontWeight.W_700 if activo else ft.FontWeight.W_600,
                        color=ft.Colors.WHITE if activo else COLOR_SLATE_DARK,
                    ),
                )
            )
        self.fila_chips_delivery.controls = chips

    def _calcular_totales_pedido(self) -> Tuple[float, float, float, float, float, float, float]:
        """
        Retorna:
        (subtotal_usd, descuento_usd, total_usd, total_bs, abono_efectivo_usd, restante_usd, restante_bs)
        """
        tasa = self.obtener_tasa_actual()
        subtotal = round(sum(i["cantidad"] * i["precio_venta"] for i in self.carrito.values()), 2)
        if self.modo_descuento == "USD":
            desc = min(subtotal, round(self.valor_descuento, 2))
        elif self.modo_descuento == "PCT":
            desc = round(subtotal * (self.valor_descuento / 100.0), 2)
        else:
            desc = 0.0
        self.descuento_usd = desc
        total_usd = max(0.0, round(subtotal - desc + self.costo_delivery, 2))
        total_bs = round(total_usd * tasa, 2)
        efectivo_usd = max(0.0, round(float(self.abono_efectivo_usd or 0.0), 2))
        restante_usd = max(0.0, round(total_usd - efectivo_usd, 2))
        restante_bs = round(restante_usd * tasa, 2)
        return subtotal, desc, total_usd, total_bs, efectivo_usd, restante_usd, restante_bs

    def _construir_chips_descuento(self) -> None:
        """Construye pastillas rápidas para aplicar descuentos por combo o promoción."""
        opciones = [
            ("Sin Desc.", "NONE", 0.0),
            ("-$1.00", "USD", 1.0),
            ("-$2.00", "USD", 2.0),
            ("-5%", "PCT", 5.0),
            ("-10%", "PCT", 10.0),
        ]
        chips = []
        for etiqueta, modo, val in opciones:
            activo = (self.modo_descuento == modo) and abs(self.valor_descuento - val) < 0.01
            chips.append(
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                    bgcolor="#059669" if activo else "#F8FAFC",
                    border=ft.Border.all(1.5 if activo else 1, "#059669" if activo else "#CBD5E1"),
                    border_radius=16,
                    ink=True,
                    on_click=lambda e, m=modo, v=val: self._fijar_descuento(m, v),
                    content=ft.Text(
                        etiqueta,
                        size=12,
                        weight=ft.FontWeight.W_700 if activo else ft.FontWeight.W_600,
                        color="#FFFFFF" if activo else COLOR_SLATE_DARK,
                    ),
                )
            )
        self.fila_chips_descuento.controls = chips

    def _fijar_descuento(self, modo: str, valor: float) -> None:
        """Aplica un descuento rápido al pedido y recalcula el total en $ y Bs."""
        self.modo_descuento = modo
        self.valor_descuento = valor
        self._construir_chips_descuento()
        try:
            self.fila_chips_descuento.update()
        except Exception:
            pass
        self._actualizar_interfaz_carrito()
        self._actualizar_banner_pago_mixto()

    def _construir_chips_efectivo(self) -> None:
        """Construye pastillas rápidas para registrar abono en Efectivo USD (Pago Mixto)."""
        opciones = [
            ("$0 Efectivo", 0.0),
            ("+$5 USD", 5.0),
            ("+$10 USD", 10.0),
            ("+$20 USD", 20.0),
        ]
        chips = []
        for etiqueta, monto in opciones:
            activo = abs(self.abono_efectivo_usd - monto) < 0.01
            chips.append(
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                    bgcolor="#0F766E" if activo else "#F8FAFC",
                    border=ft.Border.all(1.5 if activo else 1, "#0F766E" if activo else "#CBD5E1"),
                    border_radius=16,
                    ink=True,
                    on_click=lambda e, m=monto: self._fijar_abono_efectivo(m),
                    content=ft.Text(
                        etiqueta,
                        size=12,
                        weight=ft.FontWeight.W_700 if activo else ft.FontWeight.W_600,
                        color="#FFFFFF" if activo else COLOR_SLATE_DARK,
                    ),
                )
            )
        self.fila_chips_efectivo.controls = chips

    def _fijar_abono_efectivo(self, monto_usd: float) -> None:
        """Fija el monto recibido en efectivo USD para pagos mixtos."""
        self.abono_efectivo_usd = round(max(0.0, float(monto_usd or 0.0)), 2)
        self.txt_abono_efectivo_usd.value = f"{self.abono_efectivo_usd:.2f}" if self.abono_efectivo_usd > 0 else ""
        self._construir_chips_efectivo()
        try:
            self.fila_chips_efectivo.update()
            self.txt_abono_efectivo_usd.update()
        except Exception:
            pass
        self._actualizar_banner_pago_mixto()

    def _al_cambiar_abono_efectivo_manual(self, e: ft.ControlEvent) -> None:
        """Actualiza el abono en efectivo USD al teclear en el campo manual."""
        val = (self.txt_abono_efectivo_usd.value or "").strip()
        self.abono_efectivo_usd = limpiar_monto_bs(val) if val else 0.0
        self._construir_chips_efectivo()
        try:
            self.fila_chips_efectivo.update()
        except Exception:
            pass
        self._actualizar_banner_pago_mixto()

    def _actualizar_banner_pago_mixto(self) -> None:
        """Actualiza el panel informativo de Pago Mixto ($ Efectivo + Bs. Pago Móvil)."""
        tasa = self.obtener_tasa_actual()
        _, _, total_usd, _, efectivo_usd, restante_usd, restante_bs = self._calcular_totales_pedido()
        if efectivo_usd <= 0:
            self.tarjeta_pago_mixto.visible = False
        elif efectivo_usd < total_usd:
            self.tarjeta_pago_mixto.visible = True
            self.tarjeta_pago_mixto.bgcolor = "#F0FDFA"
            self.tarjeta_pago_mixto.border = ft.Border.all(1, "#99F6E4")
            self.txt_estado_mixto.color = "#115E59"
            self.txt_estado_mixto.value = (
                f"💵 Pago Mixto: Recibido ${efectivo_usd:,.2f} en Efectivo • "
                f"Resta en Pago Móvil: ${restante_usd:,.2f} ({restante_bs:,.2f} Bs.)"
            )
        else:
            vuelto_usd = round(efectivo_usd - total_usd, 2)
            vuelto_bs = round(vuelto_usd * tasa, 2)
            self.tarjeta_pago_mixto.visible = True
            self.tarjeta_pago_mixto.bgcolor = "#ECFDF5"
            self.tarjeta_pago_mixto.border = ft.Border.all(1, "#A7F3D0")
            self.txt_estado_mixto.color = "#065F46"
            if vuelto_usd > 0:
                self.txt_estado_mixto.value = (
                    f"✅ Cubierto en Efectivo (${efectivo_usd:,.2f}) • "
                    f"Vuelto a entregar: ${vuelto_usd:,.2f} ({vuelto_bs:,.2f} Bs.)"
                )
            else:
                self.txt_estado_mixto.value = f"✅ Pago exacto cubierto 100% en Efectivo (${efectivo_usd:,.2f})"

        try:
            self.tarjeta_pago_mixto.update()
        except Exception:
            pass

        if self.monto_comprobante_bs > 0:
            banco_act = self.banco_seleccionado if self.banco_seleccionado != "Desconocido" else "Pago Móvil"
            self._evaluar_estado_pago(banco=banco_act, es_valido=True)
        self._actualizar_resumen_vuelto_tiempo_real()

    def _actualizar_resumen_vuelto_tiempo_real(self) -> None:
        """
        Actualiza en tiempo real la tarjeta de Monto Recibido y Vuelto en ambas monedas ($ y Bs.)
        mientras el operador escribe el monto pagado en Bs. o en Efectivo ($).
        """
        tasa = self.obtener_tasa_actual()
        _, _, total_usd, total_bs, efectivo_usd, _, _ = self._calcular_totales_pedido()
        recibido_bs_pm = max(0.0, float(self.monto_comprobante_bs or 0.0))
        recibido_usd_pm = round(recibido_bs_pm / tasa, 2) if tasa > 0 else 0.0

        total_recibido_usd = round(efectivo_usd + recibido_usd_pm, 2)
        total_recibido_bs = round((efectivo_usd * tasa) + recibido_bs_pm, 2)

        self.lbl_tasa_resumen_pago.value = f"Tasa activa BCV: {tasa:,.2f} Bs/$"
        self.lbl_resumen_recibido.value = (
            f"Monto Recibido: $ {total_recibido_usd:,.2f}  |  {total_recibido_bs:,.2f} Bs."
        )

        dif_bs = round(total_recibido_bs - total_bs, 2)
        dif_usd = round(dif_bs / tasa, 2) if tasa > 0 else round(total_recibido_usd - total_usd, 2)

        if total_recibido_bs <= 0.01 and efectivo_usd <= 0.005:
            self.lbl_resumen_diferencia.value = f"Por cubrir: $ {total_usd:,.2f}  |  {total_bs:,.2f} Bs."
            self.lbl_resumen_diferencia.color = "#334155"
            self.tarjeta_resumen_vuelto.bgcolor = "#F8FAFC"
            self.tarjeta_resumen_vuelto.border = ft.Border.all(1.5, "#CBD5E1")
        elif abs(dif_bs) <= 0.05:
            self.lbl_resumen_diferencia.value = "✅ PAGO EXACTO CUBIERTO ($ 0.00  |  0.00 Bs.)"
            self.lbl_resumen_diferencia.color = "#065F46"
            self.tarjeta_resumen_vuelto.bgcolor = "#ECFDF5"
            self.tarjeta_resumen_vuelto.border = ft.Border.all(1.5, "#10B981")
        elif dif_bs > 0.05:
            self.lbl_resumen_diferencia.value = (
                f"🔵 VUELTO A ENTREGAR: $ {abs(dif_usd):,.2f}  |  {abs(dif_bs):,.2f} Bs."
            )
            self.lbl_resumen_diferencia.color = "#065F46"
            self.tarjeta_resumen_vuelto.bgcolor = "#ECFDF5"
            self.tarjeta_resumen_vuelto.border = ft.Border.all(1.5, "#10B981")
        else:
            self.lbl_resumen_diferencia.value = (
                f"🟡 FALTA POR COBRAR: $ {abs(dif_usd):,.2f}  |  {abs(dif_bs):,.2f} Bs."
            )
            self.lbl_resumen_diferencia.color = "#92400E"
            self.tarjeta_resumen_vuelto.bgcolor = "#FFFBEB"
            self.tarjeta_resumen_vuelto.border = ft.Border.all(1.5, "#F59E0B")

        try:
            self.lbl_tasa_resumen_pago.update()
            self.tarjeta_resumen_vuelto.update()
        except Exception:
            pass

    def _construir_chips_bancos(self) -> None:
        """Construye las pastillas interactivas de bancos SUDEBAN para selección rápida nativa."""
        chips = []
        nombres_cortos = {
            "0102": "0102 BDV",
            "0134": "0134 Banesco",
            "0105": "0105 Mercantil",
            "0108": "0108 Provincial",
            "0172": "0172 Bancamiga",
            "0191": "0191 BNC",
            "0163": "0163 Tesoro",
            "0114": "0114 Bancaribe",
        }
        for item_banco in BANCOS_PRINCIPALES:
            cod = item_banco[0] if isinstance(item_banco, (tuple, list)) else str(item_banco)
            nom_oficial = BANCOS_VENEZUELA.get(cod, cod)
            etiqueta = nombres_cortos.get(cod, f"{cod} {nom_oficial[:10]}")
            activo = (self.codigo_banco_seleccionado == cod) or (cod in str(self.banco_seleccionado))
            chips.append(
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                    bgcolor="#1E40AF" if activo else "#F8FAFC",
                    border=ft.Border.all(1.5 if activo else 1, "#1D4ED8" if activo else "#CBD5E1"),
                    border_radius=16,
                    ink=True,
                    on_click=lambda e, c=cod, n=nom_oficial: self._seleccionar_banco_chip(c, n),
                    content=ft.Row(
                        spacing=4,
                        tight=True,
                        controls=[
                            ft.Icon(
                                ft.Icons.ACCOUNT_BALANCE_ROUNDED,
                                size=13,
                                color="#FFFFFF" if activo else "#475569",
                            ),
                            ft.Text(
                                etiqueta,
                                size=11,
                                weight=ft.FontWeight.W_700 if activo else ft.FontWeight.W_600,
                                color="#FFFFFF" if activo else COLOR_SLATE_DARK,
                            ),
                        ],
                    ),
                )
            )

        # Botón para ver los 25 bancos SUDEBAN
        chips.append(
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                bgcolor="#EEF2FF",
                border=ft.Border.all(1, "#C7D2FE"),
                border_radius=16,
                ink=True,
                on_click=self._abrir_modal_todos_bancos,
                content=ft.Row(
                    spacing=4,
                    tight=True,
                    controls=[
                        ft.Icon(ft.Icons. LIST_ALT_ROUNDED, size=13, color="#4338CA"),
                        ft.Text("+25 Bancos", size=11, weight=ft.FontWeight.W_700, color="#4338CA"),
                    ],
                ),
            )
        )
        self.fila_chips_bancos.controls = chips

    def _seleccionar_banco_chip(self, codigo: str, nombre: str) -> None:
        """Selecciona un banco del catálogo SUDEBAN y actualiza el estado de verificación."""
        self.codigo_banco_seleccionado = codigo
        self.banco_seleccionado = f"{codigo} - {nombre}"
        self._construir_chips_bancos()
        try:
            self.fila_chips_bancos.update()
        except Exception:
            pass

        if self.monto_comprobante_bs > 0 or (self.txt_referencia.value or "").strip():
            self._evaluar_estado_pago(banco=self.banco_seleccionado, es_valido=True)
        else:
            mostrar_snackbar(self.page, f"🏦 Banco seleccionado: {self.banco_seleccionado}", "info")

    def _abrir_modal_todos_bancos(self, e: Optional[ft.ControlEvent] = None) -> None:
        """Abre un diálogo con los 25 bancos oficiales SUDEBAN de Venezuela."""
        items = []
        for cod, nom in sorted(BANCOS_VENEZUELA.items()):
            activo = self.codigo_banco_seleccionado == cod
            items.append(
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                    bgcolor="#EFF6FF" if activo else "#FFFFFF",
                    border=ft.Border.all(1, "#93C5FD" if activo else "#E2E8F0"),
                    border_radius=10,
                    ink=True,
                    on_click=lambda _, c=cod, n=nom: (
                        self.page.pop_dialog(),
                        self._seleccionar_banco_chip(c, n),
                    ),
                    content=ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Row(
                                spacing=8,
                                controls=[
                                    ft.Container(
                                        padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                                        bgcolor="#1E293B",
                                        border_radius=6,
                                        content=ft.Text(cod, size=11, weight=ft.FontWeight.W_800, color="#FFFFFF"),
                                    ),
                                    ft.Text(nom, size=13, weight=ft.FontWeight.W_600, color=COLOR_SLATE_DARK),
                                ],
                            ),
                            ft.Icon(
                                ft.Icons.CHECK_CIRCLE_ROUNDED if activo else ft.Icons.CHEVRON_RIGHT_ROUNDED,
                                size=18,
                                color="#2563EB" if activo else "#94A3B8",
                            ),
                        ],
                    ),
                )
            )

        dlg = ft.AlertDialog(
            modal=True,
            shape=ft.RoundedRectangleBorder(radius=20),
            title=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Row(
                        spacing=8,
                        controls=[
                            ft.Icon(ft.Icons.ACCOUNT_BALANCE_ROUNDED, color="#1E40AF", size=22),
                            ft.Text("Catálogo SUDEBAN (25 Bancos)", size=16, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                        ],
                    ),
                    ft.IconButton(icon=ft.Icons.CLOSE_ROUNDED, on_click=lambda _: self.page.pop_dialog()),
                ],
            ),
            content=ft.Container(
                width=360,
                height=400,
                content=ft.ListView(controls=items, spacing=6),
            ),
        )
        self.page.show_dialog(dlg)

    def _al_cambiar_monto_bs_manual(self, e: ft.ControlEvent) -> None:
        """Recalcula en tiempo real el vuelto o faltante al escribir el monto en Bs. manualmente."""
        val = (self.txt_monto_recibido_bs.value or "").strip()
        if not val:
            self.monto_comprobante_bs = 0.0
            self._actualizar_resumen_vuelto_tiempo_real()
            return
        monto = limpiar_monto_bs(val)
        self.monto_comprobante_bs = max(0.0, monto)
        if monto > 0:
            banco_actual = self.banco_seleccionado if self.banco_seleccionado != "Desconocido" else "Verificación Nativa"
            self._evaluar_estado_pago(banco=banco_actual, es_valido=True)
        self._actualizar_resumen_vuelto_tiempo_real()

    def _abrir_modal_pegar_sms_pago(self, e: Optional[ft.ControlEvent] = None) -> None:
        """Abre un asistente 100% nativo y offline para extraer datos desde un SMS o mensaje de WhatsApp."""
        tasa = self.obtener_tasa_actual()
        subtotal = sum(i["cantidad"] * i["precio_venta"] for i in self.carrito.values())
        total_bs_esperado = round((subtotal + self.costo_delivery) * tasa, 2)

        tf_sms = ft.TextField(
            label="Pega aquí el SMS bancario o texto de WhatsApp",
            hint_text=f"Ej: BDV Pago Movil recibido por Bs. {total_bs_esperado:,.2f} del 04141234567 Ref: 00489215",
            multiline=True,
            min_lines=3,
            max_lines=5,
            text_size=13,
            filled=True,
            fill_color="#F8FAFC",
            border=ft.OutlineInputBorder(border_radius=12),
        )

        def _procesar_sms(_):
            texto_ingresado = (tf_sms.value or "").strip()
            if not texto_ingresado:
                mostrar_snackbar(self.page, "Pega o escribe el texto del pago para analizarlo.", "advertencia")
                return
            datos = procesar_texto_comprobante(texto_ingresado, metodo="Motor Nativo SUDEBAN")
            self.page.pop_dialog()
            self._aplicar_datos_comprobante_en_ui(datos)

        dlg = ft.AlertDialog(
            modal=True,
            shape=ft.RoundedRectangleBorder(radius=20),
            title=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Row(
                        spacing=8,
                        controls=[
                            ft.Icon(ft.Icons.CONTENT_PASTE_GO_ROUNDED, color="#0D9488", size=22),
                            ft.Column(
                                spacing=1,
                                controls=[
                                    ft.Text("Verificador Nativo de Pago", size=16, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                                    ft.Text("100% Offline • Detecta Banco SUDEBAN, Ref y Monto", size=11, color="#0F766E", weight=ft.FontWeight.W_600),
                                ],
                            ),
                        ],
                    ),
                    ft.IconButton(icon=ft.Icons.CLOSE_ROUNDED, on_click=lambda _: self.page.pop_dialog()),
                ],
            ),
            content=ft.Container(
                width=360,
                content=ft.Column(
                    tight=True,
                    spacing=10,
                    controls=[
                        ft.Container(
                            padding=10,
                            bgcolor="#F0FDFA",
                            border=ft.Border.all(1, "#99F6E4"),
                            border_radius=10,
                            content=ft.Text(
                                "💡 Si no tienes internet para la IA, pega el SMS de confirmación o el mensaje de WhatsApp del cliente. El motor nativo extraerá la referencia, el banco y calculará el vuelto automáticamente.",
                                size=12,
                                color="#115E59",
                            ),
                        ),
                        tf_sms,
                    ],
                ),
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda _: self.page.pop_dialog()),
                ft.FilledButton(
                    "Extraer Datos Nativamente",
                    icon=ft.Icons.BOLT_ROUNDED,
                    style=ft.ButtonStyle(bgcolor="#0D9488"),
                    on_click=_procesar_sms,
                ),
            ],
        )
        self.page.show_dialog(dlg)

    def _actualizar_interfaz_carrito(self) -> None:
        """Recalcula subtotales, totales en $ y Bs, y actualiza los controles locales sin parpadeo."""
        tasa = self.obtener_tasa_actual()
        subtotal, desc, total_usd, total_bs, _, _, _ = self._calcular_totales_pedido()

        self.lbl_total_usd.value = f"$ {total_usd:,.2f}"
        self.lbl_total_bs.value = f"{total_bs:,.2f} Bs."
        self._actualizar_resumen_vuelto_tiempo_real()

        # Renglones del carrito
        filas = []
        if not self.carrito:
            filas.append(
                ft.Container(
                    padding=20,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Column(
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=6,
                        controls=[
                            ft.Icon(ft.Icons.SHOPPING_BAG_OUTLINED, size=38, color="#CBD5E1"),
                            ft.Text(
                                "El carrito está vacío\nToca cualquier producto arriba para agregarlo",
                                size=14,
                                color=COLOR_SLATE_MUTED,
                                text_align=ft.TextAlign.CENTER,
                                weight=ft.FontWeight.W_500,
                            ),
                        ],
                    ),
                )
            )
        else:
            for pid, it in self.carrito.items():
                cant = it["cantidad"]
                p_unit = it["precio_venta"]
                sub = cant * p_unit
                filas.append(
                    ft.Container(
                        bgcolor=COLOR_CARD,
                        border_radius=14,
                        padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                        border=ft.Border.all(1, COLOR_BORDER),
                        shadow=sombra_tarjeta(),
                        content=ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                # Nombre y desglose
                                ft.Column(
                                    spacing=2,
                                    expand=True,
                                    controls=[
                                        ft.Text(
                                            it["nombre"],
                                            size=15,
                                            weight=ft.FontWeight.W_700,
                                            color=COLOR_SLATE_DARK,
                                            max_lines=2,
                                            overflow=ft.TextOverflow.ELLIPSIS,
                                        ),
                                        ft.Text(
                                            f"{cant} x ${p_unit:,.2f} = ${sub:,.2f} ({sub * tasa:,.2f} Bs.)",
                                            size=13,
                                            color=COLOR_PRIMARY_DARK,
                                            weight=ft.FontWeight.W_600,
                                        ),
                                    ],
                                ),
                                # Controles circulares [-] cant [+]
                                ft.Row(
                                    spacing=2,
                                    controls=[
                                        ft.IconButton(
                                            icon=ft.Icons.REMOVE_CIRCLE_OUTLINE_ROUNDED,
                                            icon_size=28,
                                            icon_color="#EF4444",
                                            tooltip="Restar 1",
                                            on_click=lambda e, p=pid: self._modificar_cantidad(p, -1),
                                        ),
                                        ft.Container(
                                            padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                                            content=ft.Text(
                                                f"{cant}",
                                                size=16,
                                                weight=ft.FontWeight.W_800,
                                                color=COLOR_SLATE_DARK,
                                            ),
                                        ),
                                        ft.IconButton(
                                            icon=ft.Icons.ADD_CIRCLE_ROUNDED,
                                            icon_size=28,
                                            icon_color=COLOR_PRIMARY,
                                            tooltip="Sumar 1",
                                            on_click=lambda e, p=pid: self._modificar_cantidad(p, 1),
                                        ),
                                        ft.IconButton(
                                            icon=ft.Icons.DELETE_OUTLINE_ROUNDED,
                                            icon_size=22,
                                            icon_color="#94A3B8",
                                            tooltip="Eliminar",
                                            on_click=lambda e, p=pid: self._eliminar_item(p),
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    )
                )

        self.col_items_carrito.controls = filas

        # Actualizar estado y etiquetas de la barra flotante inferior
        total_items = sum(item["cantidad"] for item in self.carrito.values())
        if total_items > 0:
            self.lbl_flotante_items.value = f"{total_items} producto{'s' if total_items != 1 else ''}"
            self.lbl_flotante_subtotal.value = f"${total_usd:,.2f} / {total_bs:,.2f} Bs."
            self.barra_carrito_flotante.visible = True
        else:
            self.barra_carrito_flotante.visible = False

        # Actualización localizada para no provocar parpadeo ni reseteo de scroll
        try:
            self.col_items_carrito.update()
            self.lbl_total_usd.update()
            self.lbl_total_bs.update()
            self.barra_carrito_flotante.update()
        except Exception:
            pass

    def _enviar_whatsapp_pago(self, e: ft.ControlEvent) -> None:
        """Abre WhatsApp nativamente con el mensaje oficial mediante page.launch_url."""
        if not self.carrito:
            mostrar_snackbar(self.page, "Agrega productos al carrito primero.", "advertencia")
            return

        tasa = self.obtener_tasa_actual()
        subtotal = sum(i["cantidad"] * i["precio_venta"] for i in self.carrito.values())
        total_usd = round(subtotal + self.costo_delivery, 2)

        cfg = self.supabase_svc.obtener_configuracion()
        datos_pago = cfg.get(
            "datos_pago",
            (
                f"Pago Móvil: {getattr(config, 'PAGO_MOVIL_BANCO', '0102 - Banco de Venezuela')}\n"
                f"CI: {getattr(config, 'PAGO_MOVIL_CEDULA', 'V-00000000')}\n"
                f"Telf: {getattr(config, 'PAGO_MOVIL_TELEFONO', '0412-0000000')}"
            ),
        )

        msg = mensaje_datos_pago_movil(
            items=list(self.carrito.values()),
            total_usd=total_usd,
            tasa_bcv=tasa,
            delivery_usd=self.costo_delivery,
            datos_bancarios=datos_pago,
            cliente_nombre=self.txt_cliente_nombre.value or "",
        )

        abrir_whatsapp(self.page, self.txt_cliente_telf.value or "", msg)
        mostrar_snackbar(self.page, "Abriendo WhatsApp con datos de pago...", "info")

    def _confirmar_y_cobrar(self, e: Optional[ft.ControlEvent] = None) -> None:
        """Valida y procesa la venta con protección inmediata anti-doble clic."""
        if getattr(self, "_procesando_cobro", False):
            return

        # 1. Deshabilitar inmediatamente el botón de cobro e invocar self.page.update()
        self._procesando_cobro = True
        if hasattr(self, "btn_confirmar_venta") and self.btn_confirmar_venta is not None:
            self.btn_confirmar_venta.disabled = True
        if e and getattr(e, "control", None) is not None:
            e.control.disabled = True
        try:
            self.page.update()
        except Exception:
            pass

        def _restaurar_boton_cobro() -> None:
            self._procesando_cobro = False
            if hasattr(self, "btn_confirmar_venta") and self.btn_confirmar_venta is not None:
                self.btn_confirmar_venta.disabled = False
            if e and getattr(e, "control", None) is not None:
                e.control.disabled = False
            try:
                self.page.update()
            except Exception:
                pass

        if not self.carrito:
            _restaurar_boton_cobro()
            mostrar_snackbar(self.page, "El carrito de compras está vacío.", "advertencia")
            return

        ref = (self.txt_referencia.value or "").strip()
        if ref:
            es_val, msg_dup = self.supabase_svc.validar_referencia_unica(ref)
            if not es_val:
                _restaurar_boton_cobro()
                mostrar_snackbar(
                    self.page,
                    "⚠️ Pago ya registrado: Esta referencia ya fue ingresada previamente en el sistema.",
                    "error",
                )
                return

        tasa = self.obtener_tasa_actual()
        subtotal, desc_aplicado, total_usd, total_bs, efectivo_guardado, _, _ = self._calcular_totales_pedido()

        def _procesar():
            try:
                cliente_guardado = (self.txt_cliente_nombre.value or "").strip()
                telefono_guardado = (self.txt_cliente_telf.value or "").strip()
                direccion_guardada = (self.txt_direccion.value or "").strip()
                costo_delivery_guardado = self.costo_delivery
                ref_guardada = ref
                carrito_copia = dict(self.carrito)

                es_offline = False
                venta_id_str = ""

                try:
                    ticket = self.supabase_svc.registrar_venta(
                        carrito=carrito_copia,
                        tasa_bcv=tasa,
                        referencia=ref_guardada,
                        cliente_nombre=cliente_guardado,
                        cliente_telf=telefono_guardado,
                        delivery_usd=costo_delivery_guardado,
                        direccion=direccion_guardada,
                    )
                    venta_id_str = f"#{ticket.get('venta_id')}"
                    # Garantizar persistencia en SQLite local (si supabase_svc es un mock, también descuenta stock local)
                    try:
                        es_mock_svc = type(self.supabase_svc).__name__ != "SupabaseService"
                        self.db.registrar_venta_local_desde_pos(
                            carrito=carrito_copia,
                            tasa_bcv=tasa,
                            referencia=ref_guardada,
                            cliente_nombre=cliente_guardado,
                            cliente_telf=telefono_guardado,
                            delivery_usd=costo_delivery_guardado,
                            direccion=direccion_guardada,
                            nube_id=int(ticket.get("venta_id") or 0) or None,
                            descontar_stock=es_mock_svc,
                            fecha_hora=ticket.get("fecha_hora") if isinstance(ticket, dict) else None,
                        )
                    except Exception:
                        pass
                except ValueError as val_err:
                    # Validaciones estrictas de negocio (colisión de stock o pago duplicado)
                    msg_error = str(val_err)
                    mostrar_snackbar(self.page, msg_error, "error")
                    if "Inventario insuficiente" in msg_error or "stock" in msg_error.lower():
                        self.recargar_inventario_en_vivo()
                    return
                except Exception as ex:
                    # Falla de conexión o timeout -> Guardar venta en SQLite local (descontando stock) y en cola offline
                    print(f"Error registrando venta online, guardando offline: {ex}")
                    try:
                        self.db.registrar_venta_local_desde_pos(
                            carrito=carrito_copia,
                            tasa_bcv=tasa,
                            referencia=ref_guardada,
                            cliente_nombre=cliente_guardado,
                            cliente_telf=telefono_guardado,
                            delivery_usd=costo_delivery_guardado,
                            direccion=direccion_guardada,
                            descontar_stock=True,
                        )
                    except Exception as ex_db_off:
                        print(f"Aviso guardando venta offline en SQLite: {ex_db_off}")

                    payload_offline = {
                        "carrito": {str(k): v for k, v in carrito_copia.items()},
                        "tasa_bcv": tasa,
                        "referencia": ref_guardada,
                        "cliente_nombre": cliente_guardado,
                        "cliente_telf": telefono_guardado,
                        "delivery_usd": costo_delivery_guardado,
                        "direccion": direccion_guardada,
                        "fecha_offline": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    }
                    cola_offline = []
                    try:
                        if hasattr(self.page, "client_storage") and self.page.client_storage is not None:
                            cola_offline = self.page.client_storage.get("ventas_offline") or []
                    except Exception:
                        cola_offline = []

                    cola_offline.append(payload_offline)
                    try:
                        if hasattr(self.page, "client_storage") and self.page.client_storage is not None:
                            self.page.client_storage.set("ventas_offline", cola_offline)
                    except Exception as ex_st:
                        print(f"Error guardando en client_storage: {ex_st}")

                    es_offline = True
                    venta_id_str = "(Guardada Offline)"

                # Limpiar carrito y controles visuales para seguir operando sin interrupción
                banco_guardado = self.banco_seleccionado
                self.carrito.clear()
                self.costo_delivery = 0.0
                self.descuento_usd = 0.0
                self.modo_descuento = "NONE"
                self.valor_descuento = 0.0
                self.abono_efectivo_usd = 0.0
                self.monto_comprobante_bs = 0.0
                self.banco_seleccionado = "Desconocido"
                self.codigo_banco_seleccionado = ""
                self.txt_referencia.value = ""
                self.txt_monto_recibido_bs.value = ""
                self.txt_abono_efectivo_usd.value = ""
                self.tarjeta_pago_mixto.visible = False
                self._construir_chips_descuento()
                self._construir_chips_efectivo()
                self._construir_chips_bancos()
                self.txt_cliente_nombre.value = ""
                self.txt_cliente_telf.value = ""
                self.txt_direccion.value = ""
                self.txt_direccion.visible = False
                self.btn_datos_repartidor.visible = False
                self.btn_copiar_vuelto.visible = False
                self.tarjeta_estado_ia.visible = False
                self.chip_cliente_frecuente.visible = False

                try:
                    self.txt_referencia.update()
                    self.txt_cliente_nombre.update()
                    self.txt_cliente_telf.update()
                    self.txt_direccion.update()
                    self.btn_datos_repartidor.update()
                    self.btn_copiar_vuelto.update()
                    self.tarjeta_estado_ia.update()
                    self.chip_cliente_frecuente.update()
                except Exception:
                    pass

                self.recargar_catalogo(solo_local=True)
                self._construir_tarjetas_productos()
                try:
                    self.grid_productos.update()
                except Exception:
                    pass

                self._construir_chips_delivery()
                try:
                    self.fila_chips_delivery.update()
                except Exception:
                    pass

                self._actualizar_interfaz_carrito()
                self._cerrar_bottom_sheet()

                if es_offline:
                    mostrar_snackbar(
                        self.page,
                        "Sin conexión. Venta guardada en el dispositivo (Pendiente de sincronizar)",
                        "advertencia",
                    )
                else:
                    mostrar_snackbar(
                        self.page,
                        f"¡Venta {venta_id_str} procesada con éxito!",
                        "exito",
                    )

                if self.al_registrar_venta:
                    self.al_registrar_venta()

                # Generar Recibo Digital PNG en segundo plano y ofrecer acciones post-venta
                try:
                    generar_imagen_recibo_png(
                        orden_id=venta_id_str,
                        items=list(carrito_copia.values()),
                        total_usd=total_usd,
                        tasa_bcv=tasa,
                        cliente_nombre=cliente_guardado,
                        delivery_usd=costo_delivery_guardado,
                        descuento_usd=desc_aplicado,
                        abono_efectivo_usd=efectivo_guardado,
                        referencia=ref_guardada,
                        banco=banco_guardado,
                    )
                except Exception as ex_png:
                    print(f"Aviso generando PNG de recibo: {ex_png}")

                if costo_delivery_guardado > 0:
                    def _enviar_repartidor_post():
                        self._enviar_datos_repartidor_manual(
                            cliente=cliente_guardado or "Cliente",
                            telefono=telefono_guardado or "No especificado",
                            direccion=direccion_guardada or "A coordinar con cliente",
                            ref=ref_guardada,
                        )

                    confirmar_accion(
                        self.page,
                        titulo="🛵 Enviar a Repartidor",
                        mensaje="¿Deseas abrir WhatsApp con los datos de entrega listos para enviar al repartidor?",
                        al_confirmar=_enviar_repartidor_post,
                        texto_si="Sí, Enviar a Repartidor",
                        texto_no="No, Después",
                    )
                elif telefono_guardado:
                    def _enviar_recibo_cliente():
                        msg_rec = mensaje_recibo_compra(
                            orden_id=venta_id_str,
                            items=list(carrito_copia.values()),
                            total_usd=total_usd,
                            tasa_bcv=tasa,
                            cliente_nombre=cliente_guardado,
                            delivery_usd=costo_delivery_guardado,
                            descuento_usd=desc_aplicado,
                            abono_efectivo_usd=efectivo_guardado,
                            referencia=ref_guardada,
                            banco=banco_guardado,
                        )
                        abrir_whatsapp(self.page, telefono_guardado, msg_rec)

                    confirmar_accion(
                        self.page,
                        titulo="🧾 Enviar Nota de Entrega Digital",
                        mensaje=f"¿Deseas enviar el Recibo Digital de la orden {venta_id_str} al WhatsApp de {cliente_guardado or telefono_guardado}?",
                        al_confirmar=_enviar_recibo_cliente,
                        texto_si="Sí, Enviar Recibo",
                        texto_no="No, Gracias",
                    )
            finally:
                _restaurar_boton_cobro()

        confirmar_accion(
            self.page,
            titulo="Confirmar Pago y Venta",
            mensaje=(
                f"¿Deseas confirmar el cobro de $ {total_usd:,.2f} ({total_bs:,.2f} Bs.)?\n\n"
                f"Referencia: {ref if ref else '(Sin referencia)'}\n"
                f"Tasa BCV: {tasa:,.2f} Bs/$"
            ),
            al_confirmar=_procesar,
            texto_si="Sí, Registrar Venta",
            texto_no="No, Volver",
            al_cancelar=_restaurar_boton_cobro,
        )

    def _abrir_selector_comprobante(self, e: ft.ControlEvent) -> None:
        """Abre la galería o explorador de archivos para elegir comprobante de pago."""
        try:
            if hasattr(self.page, "run_task") and callable(self.page.run_task):
                self.page.run_task(
                    self.picker.pick_files,
                    dialog_title="Seleccionar Comprobante de Pago",
                    file_type=ft.FilePickerFileType.IMAGE,
                    allow_multiple=False,
                    allowed_extensions=["jpg", "jpeg", "png"],
                    with_data=True,
                )
            else:
                self.picker.pick_files(
                    dialog_title="Seleccionar Comprobante de Pago",
                    file_type=ft.FilePickerFileType.IMAGE,
                    allow_multiple=False,
                    allowed_extensions=["jpg", "jpeg", "png"],
                    with_data=True,
                )
        except Exception as ex:
            mostrar_snackbar(self.page, f"No se pudo abrir el selector: {ex}", "error")

    def _mostrar_progreso_ia(self, visible: bool) -> None:
        """Muestra u oculta la barra de progreso de IA."""
        self.indicador_ia.visible = visible
        try:
            self.indicador_ia.update()
        except Exception:
            try:
                self.page.update()
            except Exception:
                pass

    def _actualizar_estado_ocr(
        self,
        texto: str,
        color_fondo: str,
        color_borde: str,
        color_texto: str,
        icono: str,
        color_icono: str,
    ) -> None:
        """Actualiza el panel visual con el resultado del análisis de comprobante."""
        self.txt_estado_ia.value = texto
        self.txt_estado_ia.color = color_texto
        self.icono_estado_ia.name = icono
        self.icono_estado_ia.color = color_icono
        self.tarjeta_estado_ia.bgcolor = color_fondo
        self.tarjeta_estado_ia.border = ft.Border.all(1, color_borde)
        self.tarjeta_estado_ia.visible = True
        try:
            self.btn_copiar_vuelto.update()
        except Exception:
            pass
        try:
            self.tarjeta_estado_ia.update()
        except Exception:
            try:
                self.page.update()
            except Exception:
                pass

    def _on_comprobante_seleccionado(self, e: ft.FilePickerResultEvent):
        """Procesa la imagen seleccionada mediante Gemini AI o motor nativo SUDEBAN móvil en hilo desacoplado."""
        if not e.files or len(e.files) == 0:
            return

        archivo = e.files[0]
        self.btn_escanear.disabled = True
        self.btn_escanear.text = "Procesando comprobante..."
        self.btn_escanear.icon = None
        self.prg_escanear.visible = True
        try:
            self.btn_escanear.update()
            self.prg_escanear.update()
        except Exception:
            try:
                self.update()
            except Exception:
                pass

        def _hilo_procesamiento():
            try:
                bytes_img = getattr(archivo, "bytes", None)
                ruta_img = getattr(archivo, "path", None)

                # Si bytes llega vacío en Android, leer desde la ruta física en caché
                if not bytes_img and ruta_img:
                    if os.path.exists(ruta_img):
                        with open(ruta_img, "rb") as f:
                            bytes_img = f.read()

                if not bytes_img and not ruta_img:
                    raise Exception("No se pudo acceder a la imagen seleccionada.")

                datos = gemini_service.analizar_comprobante(imagen_bytes=bytes_img, ruta_imagen=ruta_img)
                self._aplicar_datos_comprobante_en_ui(datos)

            except Exception as ex:
                mostrar_snackbar(self.page, f"⚠️ Error al leer comprobante: {str(ex)[:90]}", "error")

            finally:
                self.btn_escanear.disabled = False
                self.btn_escanear.text = "Escanear Comprobante con IA"
                self.btn_escanear.icon = ft.Icons.AUTO_AWESOME_ROUNDED
                self.prg_escanear.visible = False
                try:
                    self.btn_escanear.update()
                    self.prg_escanear.update()
                except Exception:
                    try:
                        self.page.update()
                    except Exception:
                        pass

        t = threading.Thread(target=_hilo_procesamiento, daemon=True)
        t.start()

    def _aplicar_datos_comprobante_en_ui(self, datos: Dict[str, Any]) -> None:
        """Aplica en la interfaz los datos extraídos por IA, OCR local o Motor Nativo SUDEBAN."""
        es_valido = bool(datos.get("es_comprobante_valido", False))
        metodo = str(datos.get("metodo") or "OCR")
        banco_raw = str(datos.get("banco_origen") or datos.get("banco") or "Desconocido").strip()
        banco_norm = detectar_banco(banco_raw)
        banco = banco_norm if banco_norm != "Desconocido" else banco_raw
        cod_banco = str(datos.get("codigo_banco") or detectar_codigo_banco(banco) or "")

        if cod_banco and cod_banco in BANCOS_VENEZUELA:
            self.codigo_banco_seleccionado = cod_banco
            self.banco_seleccionado = f"{cod_banco} - {BANCOS_VENEZUELA[cod_banco]}"
            self._construir_chips_bancos()
        elif banco != "Desconocido":
            self.banco_seleccionado = banco

        # Si falló la IA o no hay conectividad en Android, activar guía visual del modo nativo
        if not es_valido or metodo == "MANUAL":
            msg_aviso = datos.get("mensaje") or "⚠️ Sin conexión con la IA. Usa el verificador nativo o ingresa los 4 dígitos."
            self.btn_copiar_vuelto.visible = False
            self._actualizar_estado_ocr(
                texto="📱 Modo Nativo Activo: Pega el SMS de pago, selecciona el banco SUDEBAN abajo o escribe la referencia.",
                color_fondo="#FFFBEB",
                color_borde="#FDE68A",
                color_texto="#92400E",
                icono=ft.Icons.BOLT_ROUNDED,
                color_icono="#D97706",
            )
            try:
                self.page.update()
            except Exception:
                pass
            mostrar_snackbar(self.page, msg_aviso, "advertencia")
            return

        # Autocompletar campos del formulario extrayendo 4 a 6 dígitos
        ref_raw = str(datos.get("referencia") or "").strip()
        ref_digits = "".join([c for c in ref_raw if c.isdigit()])
        ref_final = ref_digits[-6:] if len(ref_digits) > 6 else (ref_digits or ref_raw)
        if ref_final:
            self.txt_referencia.value = ref_final
            self.tf_referencia.value = ref_final

        monto_bs = limpiar_monto_bs(datos.get("monto_bs", 0.0))
        if monto_bs > 0:
            self.monto_comprobante_bs = monto_bs
            self.txt_monto_recibido_bs.value = f"{monto_bs:.2f}"

        self.resumen_seguridad_ocr = str(datos.get("resumen_seguridad") or "").strip()
        self.destino_verificado_ocr = datos.get("destino_verificado")
        banco_mostrar = self.banco_seleccionado if self.banco_seleccionado != "Desconocido" else banco
        self._evaluar_estado_pago(banco=banco_mostrar, es_valido=True)

        telefono = datos.get("telefono") or datos.get("telefono_origen")
        if telefono and not self.txt_telefono.value:
            tel_limpio = "".join(c for c in str(telefono) if c.isdigit())
            tel_tienda = "".join(c for c in str(getattr(config, "PAGO_MOVIL_TELEFONO", "04120000000")) if c.isdigit())
            if tel_limpio and tel_limpio != tel_tienda:
                self.txt_telefono.value = str(telefono)

        try:
            self.page.update()
        except Exception:
            try:
                self.update()
            except Exception:
                pass

        mostrar_snackbar(
            self.page,
            f"✅ Comprobante procesado ({metodo}): Ref {self.txt_referencia.value or 'N/A'} | {banco_mostrar}",
            "exito",
        )

    def _evaluar_estado_pago(self, banco: str = "Desconocido", es_valido: bool = True) -> None:
        """Evalúa el comprobante analizado frente al saldo restante del pedido (con descuentos y pago mixto) y calcula vueltos."""
        tasa = self.obtener_tasa_actual()
        _, _, total_usd, _, _, restante_usd, restante_bs = self._calcular_totales_pedido()
        total_bs = restante_bs
        monto_bs = float(self.monto_comprobante_bs or 0.0)
        telefono_cliente = (self.txt_cliente_telf.value or "").strip() or "No especificado"
        referencia = (self.txt_referencia.value or "").strip()

        nota_seguridad = f"\n{self.resumen_seguridad_ocr}" if getattr(self, "resumen_seguridad_ocr", "") else ""
        if getattr(self, "destino_verificado_ocr", None) is False:
            self.btn_copiar_vuelto.visible = False
            self._actualizar_estado_ocr(
                texto=f"🚨 ¡ALERTA ANTI-FRAUDE! {self.resumen_seguridad_ocr}",
                color_fondo="#FEF2F2",
                color_borde="#EF4444",
                color_texto="#991B1B",
                icono=ft.Icons.DANGEROUS_ROUNDED,
                color_icono="#DC2626",
            )
            mostrar_snackbar(
                self.page,
                "🚨 ¡CUIDADO! Los datos de destino del comprobante NO coinciden con el Pago Móvil de la tienda.",
                "error",
            )
            return

        if not es_valido:
            self.btn_copiar_vuelto.visible = False
            self._actualizar_estado_ocr(
                texto=f"Comprobante no reconocido o borroso (Banco: {banco})",
                color_fondo="#FEF2F2",
                color_borde="#FECACA",
                color_texto="#991B1B",
                icono=ft.Icons.WARNING_AMBER_ROUNDED,
                color_icono="#EF4444",
            )
            mostrar_snackbar(
                self.page,
                "La imagen no parece un comprobante válido de Pago Móvil.",
                "advertencia",
            )
        elif total_bs > 0 and monto_bs > (total_bs + 0.05):
            # El cliente pagó de más: calcular vuelto
            vuelto_bs = round(monto_bs - total_bs, 2)
            vuelto_usd = round(vuelto_bs / tasa, 2) if tasa > 0 else 0.0
            texto_pm_vuelto = f"Pago Móvil Vuelto: {telefono_cliente} | Monto: {vuelto_bs:.2f} Bs."

            self.btn_copiar_vuelto.visible = True

            def _copiar_datos_vuelto(e, txt=texto_pm_vuelto):
                copiar_al_portapapeles(self.page, txt)
                mostrar_snackbar(self.page, f"Copiado al portapapeles: {txt}", "exito")

            self.btn_copiar_vuelto.on_click = _copiar_datos_vuelto

            self._actualizar_estado_ocr(
                texto=f"🔵 ¡DAR VUELTO! Pago Cubierto | Vuelto a favor: {vuelto_bs:,.2f} Bs. (${vuelto_usd:.2f}){nota_seguridad}",
                color_fondo="#ECFDF5",
                color_borde="#6EE7B7",
                color_texto="#065F46",
                icono=ft.Icons.CHECK_CIRCLE_ROUNDED,
                color_icono="#10B981",
            )
            mostrar_snackbar(
                self.page,
                f"¡Pago cubierto! Debes entregar vuelto de {vuelto_bs:,.2f} Bs. (${vuelto_usd:.2f})",
                "exito",
            )
        elif total_bs > 0 and abs(monto_bs - total_bs) <= 0.05:
            # Pago exacto
            self.btn_copiar_vuelto.visible = False
            self._actualizar_estado_ocr(
                texto=f"🟢 ¡PAGO COMPLETO! Pago exacto verificado{nota_seguridad}",
                color_fondo="#ECFDF5",
                color_borde="#6EE7B7",
                color_texto="#065F46",
                icono=ft.Icons.CHECK_CIRCLE_ROUNDED,
                color_icono="#10B981",
            )
            mostrar_snackbar(
                self.page,
                f"¡Pago exacto verificado! {monto_bs:,.2f} Bs. ({banco})",
                "exito",
            )
        elif total_bs > 0 and monto_bs < (total_bs - 0.05):
            # Pago parcial / faltante
            self.btn_copiar_vuelto.visible = False
            diferencia = round(total_bs - monto_bs, 2)
            self._actualizar_estado_ocr(
                texto=f"🟡 ¡CUIDADO, FALTA DINERO! Monto parcial: {monto_bs:,.2f} Bs. ({banco}) | Faltan {diferencia:,.2f} Bs.{nota_seguridad}",
                color_fondo="#FFFBEB",
                color_borde="#FCD34D",
                color_texto="#92400E",
                icono=ft.Icons.WARNING_AMBER_ROUNDED,
                color_icono="#D97706",
            )
            mostrar_snackbar(
                self.page,
                f"Monto insuficiente: comprobante por {monto_bs:,.2f} Bs. Total es {total_bs:,.2f} Bs.",
                "advertencia",
            )
        else:
            self.btn_copiar_vuelto.visible = False
            self._actualizar_estado_ocr(
                texto=f"Datos extraídos: {monto_bs:,.2f} Bs. ({banco}) | Ref: {referencia}{nota_seguridad}",
                color_fondo="#EEF2FF",
                color_borde="#C7D2FE",
                color_texto="#3730A3",
                icono=ft.Icons.AUTO_AWESOME_ROUNDED,
                color_icono="#6366F1",
            )
            mostrar_snackbar(
                self.page,
                f"Comprobante: {monto_bs:,.2f} Bs. - Ref: {referencia}",
                "exito",
            )

    def _procesar_resultado_ocr(self, datos: Dict[str, Any]) -> None:
        """Aplica los datos extraídos por Gemini a los campos de la interfaz y calcula vueltos."""
        referencia = (datos.get("referencia") or "").strip()
        if referencia:
            self.txt_referencia.value = referencia
            try:
                self.txt_referencia.update()
            except Exception:
                pass

        telefono = datos.get("telefono_origen") or datos.get("telefono")
        if telefono and not self.txt_cliente_telf.value:
            self.txt_cliente_telf.value = str(telefono)
            if hasattr(self, "txt_telefono"):
                self.txt_telefono.value = str(telefono)
            try:
                self.txt_cliente_telf.update()
            except Exception:
                pass

        if datos.get("monto_bs") is not None:
            self.monto_comprobante_bs = float(datos.get("monto_bs") or 0.0)

        banco = str(datos.get("banco_origen") or datos.get("banco") or "Desconocido").strip()
        valido = bool(datos.get("es_comprobante_valido", True))
        self._evaluar_estado_pago(banco=banco, es_valido=valido)

    def _al_escribir_busqueda(self, e: ft.ControlEvent) -> None:
        """Filtra en vivo por texto ingresado en el buscador."""
        self.filtro_busqueda = (self.txt_buscar.value or "").strip()
        self.codigos_ia_filtrados = None
        self.filtro_ia_activo = False
        self.chip_filtro_ia.visible = False
        self._construir_tarjetas_productos()
        try:
            self.grid_productos.update()
            self.chip_filtro_ia.update()
        except Exception:
            pass

    def _ejecutar_busqueda_ia(self, e: ft.ControlEvent) -> None:
        """Ejecuta la búsqueda semántica basada en la necesidad del cliente usando Gemini."""
        q = (self.txt_buscar.value or "").strip()
        if not q:
            mostrar_snackbar(
                self.page,
                "Escribe una necesidad o palabra (ej: manchas, cara, cabello) para buscar con IA.",
                "advertencia",
            )
            return

        mostrar_snackbar(self.page, f"Buscando con IA para: '{q}'...", "info")

        def _hilo():
            try:
                codigos = buscar_productos_por_intencion(q, self.productos)
                self.codigos_ia_filtrados = codigos
                self.filtro_ia_activo = True
                self.chip_filtro_ia.visible = True
                self._construir_tarjetas_productos()
                try:
                    self.grid_productos.update()
                    self.chip_filtro_ia.update()
                except Exception:
                    try:
                        self.page.update()
                    except Exception:
                        pass
                mostrar_snackbar(
                    self.page,
                    f"¡IA encontró {len(codigos)} recomendación(es) para '{q}'!",
                    "exito",
                )
            except Exception as ex:
                mostrar_snackbar(self.page, f"Error en búsqueda con IA: {ex}", "error")

        t = threading.Thread(target=_hilo, daemon=True)
        t.start()


    def _limpiar_filtro_ia(self, e: ft.ControlEvent) -> None:
        """Restaura el catálogo completo y limpia los campos de búsqueda."""
        self.txt_buscar.value = ""
        self.filtro_busqueda = ""
        self.codigos_ia_filtrados = None
        self.filtro_ia_activo = False
        self.chip_filtro_ia.visible = False
        self._construir_tarjetas_productos()
        try:
            self.txt_buscar.update()
            self.chip_filtro_ia.update()
            self.grid_productos.update()
        except Exception:
            try:
                self.page.update()
            except Exception:
                pass
        mostrar_snackbar(self.page, "Catálogo completo restaurado", "info")

    def _abrir_modal_promo_ia(self, prod: Dict[str, Any]) -> None:
        """Genera y muestra 3 opciones de copys de WhatsApp para Estados con IA."""
        nom = prod.get("nombre", "Producto")
        p_usd = float(prod.get("precio_venta", 0.0))
        tasa = self.obtener_tasa_actual()
        p_bs = round(p_usd * tasa, 2)
        stock = int(prod.get("stock_actual", 0))

        mostrar_snackbar(self.page, f"Creando promos de WhatsApp para {nom} con IA...", "info")

        def _hilo():
            try:
                desc = prod.get("descripcion", "") if isinstance(prod, dict) else getattr(prod, "descripcion", "")
                promos = generar_promocion_whatsapp(
                    producto_nombre=nom,
                    precio_usd=p_usd,
                    precio_bs=p_bs,
                    stock_disponible=stock,
                    descripcion=desc or "",
                )
                img_url = prod.get("imagen_url") if isinstance(prod, dict) else getattr(prod, "imagen_url", None)
                mostrar_modal_promociones(self.page, promos, nom, imagen_url=img_url)
            except Exception as ex:
                mostrar_snackbar(self.page, f"Error generando promociones: {ex}", "error")

        t = threading.Thread(target=_hilo, daemon=True)
        t.start()


    def _cerrar_bottom_sheet(self) -> None:
        """Cierra el Bottom Sheet de cobro de forma segura sin resetear el catálogo."""
        try:
            if hasattr(self.page, "pop_dialog"):
                self.page.pop_dialog()
            elif self.bottom_sheet_cobro:
                self.bottom_sheet_cobro.open = False
                try:
                    self.bottom_sheet_cobro.update()
                except Exception:
                    try:
                        self.page.update()
                    except Exception:
                        pass
        except Exception:
            pass

    def _abrir_bottom_sheet_cobro(self, e: Optional[ft.ControlEvent] = None) -> None:
        """Abre el resumen, desglose de entrega y área de Pago Móvil dentro de un ft.BottomSheet."""
        if not self.carrito:
            mostrar_snackbar(self.page, "El carrito está vacío. Agrega productos primero.", "advertencia")
            return

        contenido_sheet = ft.Container(
            bgcolor="#FFFFFF",
            border_radius=ft.BorderRadius(top_left=24, top_right=24, bottom_left=0, bottom_right=0),
            padding=ft.Padding.only(left=16, right=16, top=14, bottom=16),
            height=640,
            content=ft.Column(
                scroll=ft.ScrollMode.ADAPTIVE,
                expand=True,
                spacing=12,
                controls=[
                    # Asa de arrastre visual
                    ft.Row(
                        alignment=ft.MainAxisAlignment.CENTER,
                        controls=[
                            ft.Container(
                                width=40,
                                height=5,
                                bgcolor="#CBD5E1",
                                border_radius=3,
                            )
                        ],
                    ),
                    # Cabecera del Bottom Sheet
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Row(
                                spacing=8,
                                controls=[
                                    ft.Icon(ft.Icons.SHOPPING_BAG_ROUNDED, color=COLOR_PRIMARY, size=24),
                                    ft.Text(
                                        "Resumen del Pedido",
                                        size=18,
                                        weight=ft.FontWeight.W_800,
                                        color=COLOR_SLATE_DARK,
                                    ),
                                ],
                            ),
                            ft.IconButton(
                                icon=ft.Icons.CLOSE_ROUNDED,
                                icon_size=24,
                                icon_color=COLOR_SLATE_MUTED,
                                tooltip="Cerrar y seguir en catálogo",
                                on_click=lambda _: self._cerrar_bottom_sheet(),
                            ),
                        ],
                    ),
                    ft.Divider(height=1, color=COLOR_BORDER),
                    # Carrito y Checkout
                    self.col_items_carrito,
                    # Descuentos y Combos Rápidos
                    ft.Text(
                        "Descuento Rápido / Combo",
                        size=14,
                        weight=ft.FontWeight.W_700,
                        color=COLOR_SLATE_DARK,
                    ),
                    self.fila_chips_descuento,
                    # Opciones de Delivery
                    ft.Text(
                        "Servicio de Entrega / Delivery",
                        size=15,
                        weight=ft.FontWeight.W_700,
                        color=COLOR_SLATE_DARK,
                    ),
                    self.fila_chips_delivery,
                    self.txt_direccion,
                    self.btn_datos_repartidor,
                    # Tarjeta de Total a Pagar + Tarjeta de Monto Recibido y Vuelto en Tiempo Real
                    self.caja_totales,
                    self.tarjeta_resumen_vuelto,
                    # Pago Mixto: Efectivo USD + Pago Móvil Bs.
                    ft.Text(
                        "Pago Mixto / Efectivo en Divisas ($)",
                        size=14,
                        weight=ft.FontWeight.W_700,
                        color=COLOR_SLATE_DARK,
                    ),
                    self.fila_chips_efectivo,
                    self.txt_abono_efectivo_usd,
                    self.tarjeta_pago_mixto,
                    # Escaneo de Comprobante con IA + Motor Nativo SUDEBAN
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Text(
                                "Comprobante de Pago",
                                size=16,
                                weight=ft.FontWeight.W_700,
                                color=COLOR_SLATE_DARK,
                            ),
                            ft.Container(
                                padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                                bgcolor="#ECFDF5",
                                border_radius=8,
                                content=ft.Text(
                                    "IA + Nativo SUDEBAN",
                                    size=10,
                                    weight=ft.FontWeight.W_800,
                                    color="#059669",
                                ),
                            ),
                        ],
                    ),
                    self.btn_escanear,
                    self.btn_pegar_sms_pago,
                    self.prg_escanear,
                    self.tarjeta_estado_ia,
                    # Confirmación de Pago Móvil con espaciado ergonómico inferior
                    ft.Container(
                        padding=ft.Padding.only(bottom=20),
                        content=ft.Column(
                            spacing=10,
                            controls=[
                                ft.Text(
                                    "Confirmación de Pago Móvil (Banco SUDEBAN)",
                                    size=15,
                                    weight=ft.FontWeight.W_700,
                                    color=COLOR_SLATE_DARK,
                                ),
                                self.fila_chips_bancos,
                                ft.Row(
                                    spacing=8,
                                    controls=[self.txt_referencia, self.txt_monto_recibido_bs],
                                ),
                                ft.Row(
                                    spacing=8,
                                    controls=[self.txt_cliente_nombre, self.txt_cliente_telf],
                                ),
                                self.chip_cliente_frecuente,
                            ],
                        ),
                    ),
                    # Botón WhatsApp Nativo y Botón Principal con espaciado inferior anti-teclado
                    ft.Container(
                        padding=ft.Padding.only(bottom=20),
                        content=ft.Column(
                            spacing=10,
                            controls=[
                                ft.OutlinedButton(
                                    content=ft.Row(
                                        alignment=ft.MainAxisAlignment.CENTER,
                                        spacing=8,
                                        controls=[
                                            ft.Icon(ft.Icons.CHAT_ROUNDED, color=COLOR_WHATSAPP, size=22),
                                            ft.Text(
                                                "Enviar Datos de Pago por WhatsApp",
                                                size=15,
                                                weight=ft.FontWeight.W_700,
                                                color=COLOR_SLATE_DARK,
                                            ),
                                        ],
                                    ),
                                    height=50,
                                    style=ft.ButtonStyle(
                                        side=ft.BorderSide(1.5, COLOR_WHATSAPP),
                                        shape=ft.RoundedRectangleBorder(radius=14),
                                        bgcolor="#F0FDF4",
                                    ),
                                    on_click=self._enviar_whatsapp_pago,
                                ),
                                self.btn_confirmar_venta,
                            ],
                        ),
                    ),
                    ft.Container(height=30),  # Margen táctil inferior para navegación Android
                ],
            ),
        )

        self.bottom_sheet_cobro = ft.BottomSheet(
            content=contenido_sheet,
            bgcolor="#FFFFFF",
            dismissible=True,
            show_drag_handle=False,
            open=True,
        )
        if hasattr(self.page, "show_dialog"):
            self.page.show_dialog(self.bottom_sheet_cobro)
        elif hasattr(self.page, "overlay"):
            self.bottom_sheet_cobro.open = True
            self.page.overlay.append(self.bottom_sheet_cobro)
            try:
                self.page.update()
            except Exception:
                pass

    def build(self) -> ft.Control:
        """Construye el catálogo a pantalla completa y la barra flotante de cobro."""
        if hasattr(self.page, "services") and self.page.services is not None:
            if self.picker not in self.page.services:
                self.page.services.append(self.picker)

        if self.vista_principal is not None:
            return self.vista_principal

        self._construir_tarjetas_productos()
        self._construir_chips_descuento()
        self._construir_chips_delivery()
        self._construir_chips_efectivo()
        self._construir_chips_bancos()
        self._actualizar_interfaz_carrito()

        # Tarjeta Dark Slate del Total (#0F172A)
        self.caja_totales = ft.Container(
            bgcolor=COLOR_SLATE_DARK,
            border_radius=18,
            padding=ft.Padding.symmetric(horizontal=16, vertical=14),
            shadow=[
                ft.BoxShadow(
                    spread_radius=0,
                    blur_radius=12,
                    color=ft.Colors.with_opacity(0.18, ft.Colors.BLACK),
                    offset=ft.Offset(0, 4),
                )
            ],
            content=ft.Column(
                spacing=2,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Text(
                        "TOTAL A PAGAR",
                        size=12,
                        weight=ft.FontWeight.W_700,
                        color="#94A3B8",
                        no_wrap=False,
                    ),
                    self.lbl_total_usd,
                    self.lbl_total_bs,
                    self.lbl_tasa_resumen_pago,
                ],
            ),
        )

        # Catálogo táctil a pantalla completa
        self.catalogo_scroll = ft.ListView(
            expand=True,
            spacing=16,
            padding=ft.Padding.symmetric(horizontal=14, vertical=12),
            controls=[
                # Cabecera de Catálogo con Tasa BCV, Copiar Pago Móvil, Historial y Vaciar
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Row(
                            spacing=6,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Text(
                                    "Catálogo",
                                    size=17,
                                    weight=ft.FontWeight.W_800,
                                    color=COLOR_SLATE_DARK,
                                ),
                                self.btn_copiar_pago_movil,
                                self.btn_lista_precios_wa,
                                self.btn_auto_pedido_wa,
                                self.btn_historial_ventas,
                            ],
                        ),
                        ft.IconButton(
                            icon=ft.Icons.CLEANING_SERVICES_ROUNDED,
                            icon_color="#EF4444",
                            icon_size=20,
                            tooltip="Vaciar Carrito",
                            on_click=lambda e: self._vaciar_carrito(),
                        ),
                    ],
                ),
                # Barra de búsqueda semántica con IA
                ft.Row(
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        self.txt_buscar,
                        self.btn_buscar_ia,
                    ],
                ),
                self.chip_filtro_ia,
                # Cuadrícula 2 Columnas
                self.grid_productos,
                ft.Container(height=80),  # Margen para no tapar productos con la barra flotante
            ],
        )

        self.vista_principal = ft.Column(
            expand=True,
            spacing=0,
            controls=[
                ft.Container(content=self.catalogo_scroll, expand=True),
                self.barra_carrito_flotante,
            ],
        )

        return self.vista_principal