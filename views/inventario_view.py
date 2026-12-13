"""
Vista Móvil de Gestión de Inventario (views/inventario_view.py)
--------------------------------------------------------------
Módulo de inventario 100% optimizado para smartphones (Android APK):
- Catálogo vertical táctil (Mobile Product Cards) en lugar de tablas anchas.
- Búsqueda en tiempo real por nombre, código o descripción.
- Chips de filtrado rápido: 'Todos', 'Bajo Stock' y 'Agotados'.
- Ajuste rápido de stock de un solo toque ([ - ] y [ + ]) directamente en la tarjeta.
- Modal deslizante (BottomSheet) táctil para Registrar y Editar productos con resguardo anti-teclado.
- Generador de promociones persuasivas con IA para Estados de WhatsApp.
- Sincronización bidireccional inmediata entre SQLite local y Supabase.
"""

import logging
import math
import threading
from typing import Any, Dict, List, Optional
import flet as ft
from database import DatabaseManager
from services.gemini_service import generar_promocion_whatsapp
from services.supabase_service import SupabaseService
from services.whatsapp_service import obtener_src_imagen_producto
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
    mostrar_modal_promociones,
    mostrar_snackbar,
    sombra_tarjeta,
)

logger = logging.getLogger("inventario_view")


class InventarioView:
    """
    Controlador y vista móvil táctil del módulo de Inventario.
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

        # Estado de datos y filtros
        self.filtro_texto: str = ""
        self.filtro_tipo: str = "TODOS"  # "TODOS", "BAJO_STOCK", "AGOTADOS"
        self.productos: List[Dict[str, Any]] = []
        self.producto_editando_id: Optional[int] = None
        self.bottom_sheet_form: Optional[ft.BottomSheet] = None

        # Buscador superior táctil
        self.txt_filtro = ft.TextField(
            hint_text="Buscar producto o código...",
            prefix_icon=ft.Icons.SEARCH_ROUNDED,
            dense=True,
            filled=True,
            fill_color="#F1F5F9",
            border=ft.OutlineInputBorder(border_radius=14),
            expand=True,
            on_change=self._al_escribir_filtro,
        )

        # Indicadores de resumen rápido
        self.lbl_resumen_total = ft.Text("0", size=13, weight=ft.FontWeight.W_800, color=COLOR_PRIMARY)
        self.lbl_resumen_bajo_stock = ft.Text("0", size=13, weight=ft.FontWeight.W_800, color="#D97706")
        self.lbl_resumen_agotados = ft.Text("0", size=13, weight=ft.FontWeight.W_800, color="#EF4444")

        # Controles de valoración financiera del inventario
        self.lbl_val_unidades = ft.Text("0 un.", size=12, weight=ft.FontWeight.W_700, color="#E2E8F0")
        self.lbl_val_venta_usd = ft.Text("$ 0.00", size=17, weight=ft.FontWeight.W_900, color="#34D399")
        self.lbl_val_venta_bs = ft.Text("0.00 Bs.", size=11, weight=ft.FontWeight.W_600, color="#38BDF8")
        self.lbl_val_costo_usd = ft.Text("$ 0.00", size=13, weight=ft.FontWeight.W_700, color="#E2E8F0")
        self.lbl_val_margen_usd = ft.Text("Margen: +$0.00", size=11, weight=ft.FontWeight.W_600, color="#A7F3D0")

        self.banner_valoracion = ft.Container(
            bgcolor=COLOR_SLATE_DARK,
            border_radius=16,
            padding=ft.Padding.symmetric(horizontal=14, vertical=12),
            shadow=sombra_tarjeta(),
            content=ft.Column(
                spacing=6,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Row(
                                spacing=6,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    ft.Icon(ft.Icons.ACCOUNT_BALANCE_WALLET_ROUNDED, size=16, color="#34D399"),
                                    ft.Text("VALORACIÓN DE STOCK", size=11, weight=ft.FontWeight.W_800, color="#94A3B8"),
                                ],
                            ),
                            self.lbl_val_unidades,
                        ],
                    ),
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.END,
                        controls=[
                            ft.Column(
                                spacing=1,
                                controls=[
                                    ft.Text("Valor en Venta ($ / Bs)", size=10, color="#94A3B8"),
                                    self.lbl_val_venta_usd,
                                    self.lbl_val_venta_bs,
                                ],
                            ),
                            ft.Column(
                                spacing=1,
                                horizontal_alignment=ft.CrossAxisAlignment.END,
                                controls=[
                                    ft.Text("Costo Invertido", size=10, color="#94A3B8"),
                                    self.lbl_val_costo_usd,
                                    self.lbl_val_margen_usd,
                                ],
                            ),
                        ],
                    ),
                ],
            ),
        )

        # Chips de filtro táctil
        self.chip_todos = ft.Chip(
            label=ft.Row([ft.Text("Todos"), self.lbl_resumen_total], spacing=4),
            selected=True,
            selected_color="#DCFCE7",
            on_select=lambda _: self._cambiar_filtro("TODOS"),
        )
        self.chip_bajo_stock = ft.Chip(
            label=ft.Row([ft.Text("Bajo Stock"), self.lbl_resumen_bajo_stock], spacing=4),
            selected=False,
            selected_color="#FEF3C7",
            on_select=lambda _: self._cambiar_filtro("BAJO_STOCK"),
        )
        self.chip_agotados = ft.Chip(
            label=ft.Row([ft.Text("Agotados"), self.lbl_resumen_agotados], spacing=4),
            selected=False,
            selected_color="#FEE2E2",
            on_select=lambda _: self._cambiar_filtro("AGOTADOS"),
        )

        # Lista de tarjetas de producto
        self.lista_productos = ft.ListView(
            spacing=10,
            expand=True,
            padding=ft.Padding.only(left=12, right=12, top=6, bottom=80),
        )

        # Campos del formulario de creación/edición
        self.txt_codigo = ft.TextField(
            label="Código de Barras *",
            prefix_icon=ft.Icons.QR_CODE_ROUNDED,
            dense=True,
            border=ft.OutlineInputBorder(border_radius=12),
        )
        self.txt_nombre = ft.TextField(
            label="Nombre del Producto *",
            prefix_icon=ft.Icons.INVENTORY_2_OUTLINED,
            dense=True,
            border=ft.OutlineInputBorder(border_radius=12),
        )
        self.txt_descripcion = ft.TextField(
            label="Descripción / Presentación (opcional)",
            prefix_icon=ft.Icons.NOTES_ROUNDED,
            dense=True,
            multiline=True,
            min_lines=1,
            max_lines=3,
            border=ft.OutlineInputBorder(border_radius=12),
        )
        self.txt_precio_costo = ft.TextField(
            label="Precio Costo ($)",
            value="0.00",
            prefix_icon=ft.Icons.ATTACH_MONEY_ROUNDED,
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
            border=ft.OutlineInputBorder(border_radius=12),
            expand=True,
        )
        self.txt_precio_venta = ft.TextField(
            label="Precio Venta ($) *",
            value="0.00",
            prefix_icon=ft.Icons.SELL_ROUNDED,
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
            border=ft.OutlineInputBorder(border_radius=12),
            expand=True,
        )
        self.txt_stock_actual = ft.TextField(
            label="Stock Actual *",
            value="0",
            prefix_icon=ft.Icons.NUMBERS_ROUNDED,
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
            border=ft.OutlineInputBorder(border_radius=12),
            expand=True,
        )
        self.txt_stock_minimo = ft.TextField(
            label="Stock Mínimo *",
            value="5",
            prefix_icon=ft.Icons.NOTIFICATION_IMPORTANT_ROUNDED,
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
            border=ft.OutlineInputBorder(border_radius=12),
            expand=True,
        )

        self.lbl_form_titulo = ft.Text("Nuevo Producto", size=17, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK)

    # =========================================================================
    # CARGA Y FILTRADO DE DATOS
    # =========================================================================

    def refrescar_datos(self) -> None:
        """
        Carga los productos desde la tabla `productos` de SQLite (`db_pos.db`),
        compartiendo la misma Fuente Única de Verdad con el Catálogo de Ventas.
        """
        try:
            prods_cat = self.db.obtener_productos_catalogo()
            if isinstance(prods_cat, list):
                self.productos = prods_cat
            else:
                prods, _ = self.db.listar_productos(filtro="", limit=1000, offset=0)
                self.productos = prods if isinstance(prods, list) else []
        except Exception as ex:
            logger.error(f"Error consultando productos locales: {ex}")
            try:
                prods, _ = self.db.listar_productos(filtro="", limit=1000, offset=0)
                self.productos = prods if isinstance(prods, list) else []
            except Exception:
                self.productos = []

        self._actualizar_contadores()
        self._construir_lista_visual()
        try:
            self.lista_productos.update()
        except Exception:
            pass

    def actualizar_precios_tasa(self) -> None:
        """Actualiza los precios en Bs. tras una nueva tasa sin recargar BD."""
        self._construir_lista_visual()
        try:
            self.lista_productos.update()
        except Exception:
            pass

    def _actualizar_contadores(self) -> None:
        total = len(self.productos)
        bajo = sum(1 for p in self.productos if 0 < int(p.get("stock_actual", 0)) <= int(p.get("stock_minimo", 5)))
        agotados = sum(1 for p in self.productos if int(p.get("stock_actual", 0)) <= 0)

        self.lbl_resumen_total.value = str(total)
        self.lbl_resumen_bajo_stock.value = str(bajo)
        self.lbl_resumen_agotados.value = str(agotados)

        # Cálculo dinámico de valoración financiera del inventario
        tasa = self.obtener_tasa_fn()
        unidades = sum(max(0, int(p.get("stock_actual", 0))) for p in self.productos)
        costo_total = sum(max(0, int(p.get("stock_actual", 0))) * float(p.get("precio_costo", 0.0) or 0.0) for p in self.productos)
        venta_total = sum(max(0, int(p.get("stock_actual", 0))) * float(p.get("precio_venta", 0.0) or 0.0) for p in self.productos)
        margen = max(0.0, venta_total - costo_total)
        venta_bs = round(venta_total * tasa, 2)

        self.lbl_val_unidades.value = f"{unidades:,} unidades"
        self.lbl_val_venta_usd.value = f"$ {venta_total:,.2f}"
        self.lbl_val_venta_bs.value = f"{venta_bs:,.2f} Bs."
        self.lbl_val_costo_usd.value = f"$ {costo_total:,.2f}"
        self.lbl_val_margen_usd.value = f"Margen: +${margen:,.2f}"

        try:
            self.lbl_val_unidades.update()
            self.lbl_val_venta_usd.update()
            self.lbl_val_venta_bs.update()
            self.lbl_val_costo_usd.update()
            self.lbl_val_margen_usd.update()
        except Exception:
            pass

    def _al_escribir_filtro(self, e: ft.ControlEvent) -> None:
        self.filtro_texto = (self.txt_filtro.value or "").strip().lower()
        self._construir_lista_visual()

    def _cambiar_filtro(self, tipo: str) -> None:
        self.filtro_tipo = tipo
        self.chip_todos.selected = tipo == "TODOS"
        self.chip_bajo_stock.selected = tipo == "BAJO_STOCK"
        self.chip_agotados.selected = tipo == "AGOTADOS"
        try:
            self.chip_todos.update()
            self.chip_bajo_stock.update()
            self.chip_agotados.update()
        except Exception:
            pass
        self._construir_lista_visual()

    # =========================================================================
    # CONSTRUCCIÓN DE LA LISTA TÁCTIL (MOBILE PRODUCT CARDS)
    # =========================================================================

    def _construir_lista_visual(self) -> None:
        self.lista_productos.controls.clear()
        tasa = self.obtener_tasa_fn()

        # Filtrar lista en memoria
        prods_filtrados = []
        for p in self.productos:
            stock = int(p.get("stock_actual", 0))
            stock_min = int(p.get("stock_minimo", 5))

            if self.filtro_tipo == "BAJO_STOCK" and not (0 < stock <= stock_min):
                continue
            if self.filtro_tipo == "AGOTADOS" and stock > 0:
                continue

            if self.filtro_texto:
                nom = str(p.get("nombre", "")).lower()
                cod = str(p.get("codigo_barras", "")).lower()
                desc = str(p.get("descripcion", "")).lower()
                if (
                    self.filtro_texto not in nom
                    and self.filtro_texto not in cod
                    and self.filtro_texto not in desc
                ):
                    continue

            prods_filtrados.append(p)

        if not prods_filtrados:
            self.lista_productos.controls.append(
                ft.Container(
                    alignment=ft.Alignment(0, 0),
                    padding=40,
                    content=ft.Column(
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=10,
                        controls=[
                            ft.Icon(ft.Icons.INVENTORY_2_OUTLINED, size=52, color="#94A3B8"),
                            ft.Text("No se encontraron productos", size=16, weight=ft.FontWeight.W_700, color=COLOR_SLATE_MUTED),
                            ft.Text("Presiona '+ Nuevo Producto' para registrar uno.", size=13, color="#94A3B8"),
                        ],
                    ),
                )
            )
            try:
                self.lista_productos.update()
            except Exception:
                pass
            return

        for p in prods_filtrados:
            pid = int(p.get("id", 0))
            stock = int(p.get("stock_actual", 0))
            stock_min = int(p.get("stock_minimo", 5))
            p_venta = float(p.get("precio_venta", 0.0))
            p_costo = float(p.get("precio_costo", 0.0))
            p_bs = round(p_venta * tasa, 2)

            # Badge semántico de stock
            if stock <= 0:
                color_badge_bg = "#FEE2E2"
                color_badge_txt = "#DC2626"
                txt_badge = "Agotado (0 un.)"
            elif stock <= stock_min:
                color_badge_bg = "#FEF3C7"
                color_badge_txt = "#D97706"
                txt_badge = f"Bajo stock ({stock} un.)"
            else:
                color_badge_bg = "#DCFCE7"
                color_badge_txt = "#15803D"
                txt_badge = f"{stock} disp."

            badge_stock = ft.Container(
                bgcolor=color_badge_bg,
                padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                border_radius=8,
                content=ft.Text(txt_badge, size=11, weight=ft.FontWeight.W_700, color=color_badge_txt),
            )

            # Tarjeta de Producto Móvil
            tarjeta = ft.Container(
                bgcolor=COLOR_CARD,
                border_radius=16,
                border=ft.Border.all(1, COLOR_BORDER),
                shadow=sombra_tarjeta(),
                padding=ft.Padding.all(12),
                content=ft.Column(
                    spacing=8,
                    controls=[
                        # Fila 1: Miniatura 75x75 optimizada (4GB RAM) + Nombre + Badge Stock
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Row(
                                    spacing=8,
                                    expand=True,
                                    controls=[
                                        ft.Container(
                                            width=75,
                                            height=75,
                                            bgcolor="#EFF6FF",
                                            border_radius=8,
                                            alignment=ft.Alignment(0, 0),
                                            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                                            content=ft.Image(
                                                src=obtener_src_imagen_producto(p.get("imagen_url")),
                                                width=75,
                                                height=75,
                                                fit=getattr(getattr(ft, "ImageFit", ft.BoxFit), "COVER", "cover"),
                                                border_radius=8,
                                                error_content=ft.Icon(
                                                    ft.Icons.IMAGE_NOT_SUPPORTED,
                                                    size=24,
                                                    color=COLOR_SLATE_MUTED,
                                                ),
                                            ),
                                        ),
                                        ft.Column(
                                            spacing=2,
                                            expand=True,
                                            controls=[
                                                ft.Text(
                                                    p.get("nombre", "Sin Nombre"),
                                                    size=14,
                                                    weight=ft.FontWeight.W_800,
                                                    color=COLOR_SLATE_DARK,
                                                    max_lines=2,
                                                    overflow=ft.TextOverflow.ELLIPSIS,
                                                    no_wrap=False,
                                                ),
                                                ft.Text(
                                                    f"Cod: {p.get('codigo_barras', 'S/C')}",
                                                    size=11,
                                                    color=COLOR_SLATE_MUTED,
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                                badge_stock,
                            ],
                        ),
                        ft.Divider(height=1, color="#F1F5F9"),
                        # Fila 2: Precios ($ y Bs) y Costo
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Row(
                                    spacing=8,
                                    controls=[
                                        ft.Text(
                                            f"$ {p_venta:,.2f}",
                                            size=16,
                                            weight=ft.FontWeight.W_800,
                                            color=COLOR_PRIMARY_DARK,
                                        ),
                                        ft.Text(
                                            f"({p_bs:,.2f} Bs.)",
                                            size=12,
                                            weight=ft.FontWeight.W_700,
                                            color=COLOR_SECONDARY,
                                        ),
                                    ],
                                ),
                                ft.Text(
                                    f"Costo: ${p_costo:,.2f}",
                                    size=11,
                                    color=COLOR_SLATE_MUTED,
                                ),
                            ],
                        ),
                        # Fila 3: Ajustador rápido táctil + Botones de Acción
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                # Ajustador rápido de stock (- 1 / + 1)
                                ft.Container(
                                    bgcolor="#F8FAFC",
                                    border_radius=10,
                                    border=ft.Border.all(1, "#E2E8F0"),
                                    padding=ft.Padding.symmetric(horizontal=4, vertical=2),
                                    content=ft.Row(
                                        spacing=2,
                                        controls=[
                                            ft.IconButton(
                                                icon=ft.Icons.REMOVE_ROUNDED,
                                                icon_size=16,
                                                icon_color=COLOR_SLATE_DARK,
                                                tooltip="-1 Stock",
                                                on_click=lambda e, prod=p: self._ajustar_stock_rapido(prod, -1),
                                            ),
                                            ft.Text(f"{stock}", size=13, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                                            ft.IconButton(
                                                icon=ft.Icons.ADD_ROUNDED,
                                                icon_size=16,
                                                icon_color=COLOR_PRIMARY,
                                                tooltip="+1 Stock",
                                                on_click=lambda e, prod=p: self._ajustar_stock_rapido(prod, 1),
                                            ),
                                        ],
                                    ),
                                ),
                                # Acciones: Editar, Promo WhatsApp, Eliminar
                                ft.Row(
                                    spacing=4,
                                    controls=[
                                        ft.IconButton(
                                            icon=ft.Icons.ADD_BOX_ROUNDED,
                                            icon_size=19,
                                            icon_color="#0D9488",
                                            tooltip="Entrada de Lote / Abastecer",
                                            on_click=lambda e, prod=p: self._abrir_modal_entrada_lote(prod),
                                        ),
                                        ft.IconButton(
                                            icon=ft.Icons.ROCKET_LAUNCH_ROUNDED,
                                            icon_size=19,
                                            icon_color="#8B5CF6",
                                            tooltip="Promo WhatsApp con IA",
                                            on_click=lambda e, prod=p: self._abrir_modal_promo_ia(prod),
                                        ),
                                        ft.IconButton(
                                            icon=ft.Icons.EDIT_ROUNDED,
                                            icon_size=19,
                                            icon_color=COLOR_SECONDARY,
                                            tooltip="Editar Producto",
                                            on_click=lambda e, prod=p: self._abrir_modal_producto(prod),
                                        ),
                                        ft.IconButton(
                                            icon=ft.Icons.DELETE_OUTLINE_ROUNDED,
                                            icon_size=19,
                                            icon_color="#EF4444",
                                            tooltip="Eliminar Producto",
                                            on_click=lambda e, prod=p: self._confirmar_eliminar(prod),
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    ],
                ),
            )
            self.lista_productos.controls.append(tarjeta)

        try:
            self.lista_productos.update()
        except Exception:
            pass

    # =========================================================================
    # AJUSTE RÁPIDO DE STOCK Y PROMOCIÓN CON IA
    # =========================================================================

    def _ajustar_stock_rapido(self, prod: Dict[str, Any], delta: int) -> None:
        pid = int(prod["id"])
        stock_ant = int(prod.get("stock_actual", 0))
        nuevo_stock = max(0, stock_ant + delta)
        if nuevo_stock == stock_ant:
            return

        try:
            # 1. Base local
            self.db.actualizar_producto(
                producto_id=pid,
                codigo_barras=prod.get("codigo_barras", ""),
                nombre=prod.get("nombre", ""),
                descripcion=prod.get("descripcion", ""),
                precio_costo=float(prod.get("precio_costo", 0.0)),
                precio_venta=float(prod.get("precio_venta", 0.0)),
                stock_actual=nuevo_stock,
                stock_minimo=int(prod.get("stock_minimo", 5)),
            )
            # 2. Sincronización asíncrona hacia Supabase (cero bloqueo en UI móvil)
            threading.Thread(
                target=self._sincronizar_stock_background,
                args=(pid, nuevo_stock),
                daemon=True,
            ).start()

            try:
                self.db.registrar_movimiento_inventario(
                    producto_id=pid,
                    producto_nombre=prod.get("nombre", ""),
                    tipo_movimiento="ENTRADA" if delta > 0 else "SALIDA",
                    cantidad=abs(delta),
                    stock_anterior=stock_ant,
                    stock_nuevo=nuevo_stock,
                    costo_unitario=float(prod.get("precio_costo", 0.0)),
                    nota=f"Ajuste rápido ({'+1' if delta > 0 else '-1'})",
                )
            except Exception as e_k:
                logger.warning(f"Aviso Kardex: {e_k}")

            prod["stock_actual"] = nuevo_stock
            self._actualizar_contadores()
            self._construir_lista_visual()
            mostrar_snackbar(self.page, f"Stock de {prod['nombre']}: {nuevo_stock} un.", "info")
        except Exception as ex:
            mostrar_snackbar(self.page, f"Error al ajustar stock: {ex}", "error")

    def _sincronizar_stock_background(self, pid: int, nuevo_stock: int) -> None:
        try:
            self.supabase_svc.actualizar_stock_producto(pid, nuevo_stock)
        except Exception as e_supa:
            logger.warning(f"No se pudo sincronizar stock en Supabase: {e_supa}")

    def _abrir_modal_entrada_lote(self, prod: Dict[str, Any]) -> None:
        """Abre un diálogo rápido para registrar entrada de lote / abastecimiento con registro en Kardex."""
        pid = int(prod["id"])
        nom = str(prod.get("nombre", "Producto"))
        stock_ant = int(prod.get("stock_actual", 0))
        costo_ant = float(prod.get("precio_costo", 0.0))

        tf_cantidad = ft.TextField(
            label="Unidades que ingresan *",
            value="12",
            keyboard_type=ft.KeyboardType.NUMBER,
            prefix_icon=ft.Icons.ADD_BOX_ROUNDED,
            dense=True,
            border=ft.OutlineInputBorder(border_radius=12),
        )
        tf_costo = ft.TextField(
            label="Costo Unitario del Lote ($)",
            value=f"{costo_ant:.2f}",
            keyboard_type=ft.KeyboardType.NUMBER,
            prefix_icon=ft.Icons.ATTACH_MONEY_ROUNDED,
            dense=True,
            border=ft.OutlineInputBorder(border_radius=12),
        )
        tf_nota = ft.TextField(
            label="Nota / Proveedor / Factura (opcional)",
            hint_text="Ej: Lote #04 - Distribuidora Central",
            prefix_icon=ft.Icons.RECEIPT_ROUNDED,
            dense=True,
            border=ft.OutlineInputBorder(border_radius=12),
        )

        def _confirmar_lote(_):
            try:
                cant_ingreso = int((tf_cantidad.value or "0").strip())
                nuevo_costo = float((tf_costo.value or "0").replace(",", ".").strip())
            except ValueError:
                mostrar_snackbar(self.page, "Ingresa una cantidad y costo válidos.", "error")
                return

            if cant_ingreso <= 0:
                mostrar_snackbar(self.page, "La cantidad de entrada debe ser mayor a 0.", "advertencia")
                return

            nuevo_stock = stock_ant + cant_ingreso
            nota_lote = (tf_nota.value or "").strip() or "Abastecimiento de mercancía"

            try:
                self.db.actualizar_producto(
                    producto_id=pid,
                    codigo_barras=prod.get("codigo_barras", ""),
                    nombre=nom,
                    descripcion=prod.get("descripcion", ""),
                    precio_costo=nuevo_costo,
                    precio_venta=float(prod.get("precio_venta", 0.0)),
                    stock_actual=nuevo_stock,
                    stock_minimo=int(prod.get("stock_minimo", 5)),
                )
                self.db.registrar_movimiento_inventario(
                    producto_id=pid,
                    producto_nombre=nom,
                    tipo_movimiento="ENTRADA",
                    cantidad=cant_ingreso,
                    stock_anterior=stock_ant,
                    stock_nuevo=nuevo_stock,
                    costo_unitario=nuevo_costo,
                    nota=nota_lote,
                )
                threading.Thread(
                    target=self._sincronizar_stock_background,
                    args=(pid, nuevo_stock),
                    daemon=True,
                ).start()
                self.page.pop_dialog()
                self.refrescar_datos()
                mostrar_snackbar(
                    self.page,
                    f"✅ Lote registrado: +{cant_ingreso} un. de '{nom}' (Stock: {nuevo_stock} un.)",
                    "exito",
                )
            except Exception as ex_l:
                mostrar_snackbar(self.page, f"Error registrando lote: {ex_l}", "error")

        dlg = ft.AlertDialog(
            modal=True,
            shape=ft.RoundedRectangleBorder(radius=20),
            title=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Row(
                        spacing=8,
                        controls=[
                            ft.Icon(ft.Icons.ADD_BOX_ROUNDED, color="#0D9488", size=22),
                            ft.Column(
                                spacing=1,
                                controls=[
                                    ft.Text("Entrada de Lote", size=16, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                                    ft.Text(f"{nom[:28]} (Actual: {stock_ant} un.)", size=11, color=COLOR_SLATE_MUTED),
                                ],
                            ),
                        ],
                    ),
                    ft.IconButton(icon=ft.Icons.CLOSE_ROUNDED, on_click=lambda _: self.page.pop_dialog()),
                ],
            ),
            content=ft.Container(
                width=350,
                content=ft.Column(
                    tight=True,
                    spacing=10,
                    controls=[tf_cantidad, tf_costo, tf_nota],
                ),
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda _: self.page.pop_dialog()),
                ft.FilledButton(
                    "Sumar Lote al Kardex",
                    icon=ft.Icons.CHECK_CIRCLE_ROUNDED,
                    style=ft.ButtonStyle(bgcolor="#0D9488"),
                    on_click=_confirmar_lote,
                ),
            ],
        )
        self.page.show_dialog(dlg)

    def _abrir_modal_kardex(self, e: Optional[ft.ControlEvent] = None) -> None:
        """Abre el historial auditable de movimientos de inventario (Kardex)."""
        try:
            movs = self.db.obtener_movimientos_inventario(limite=60)
        except Exception as ex:
            logger.error(f"Error consultando Kardex: {ex}")
            movs = []

        tarjetas_mov = []
        if not movs:
            tarjetas_mov.append(
                ft.Container(
                    padding=30,
                    alignment=ft.Alignment(0, 0),
                    content=ft.Column(
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=8,
                        controls=[
                            ft.Icon(ft.Icons.HISTORY_EDU_ROUNDED, size=42, color="#94A3B8"),
                            ft.Text(
                                "Aún no hay movimientos en el Kardex.\nUsa [+]/[-] o el botón de Entrada de Lote para registrar movimientos.",
                                size=13,
                                color=COLOR_SLATE_MUTED,
                                text_align=ft.TextAlign.CENTER,
                            ),
                        ],
                    ),
                )
            )
        else:
            for m in movs:
                tipo = str(m.get("tipo_movimiento", "AJUSTE")).upper()
                es_entrada = tipo == "ENTRADA" or int(m.get("stock_nuevo", 0)) >= int(m.get("stock_anterior", 0))
                color_bg = "#DCFCE7" if es_entrada else "#FEE2E2"
                color_txt = "#059669" if es_entrada else "#DC2626"
                signo = "+" if es_entrada else "-"
                cant = abs(int(m.get("cantidad", 0)))
                fh = str(m.get("fecha_hora", ""))[:16]
                nota = str(m.get("nota", "") or "Movimiento de stock")

                tarjetas_mov.append(
                    ft.Container(
                        bgcolor="#FFFFFF",
                        border=ft.Border.all(1, "#E2E8F0"),
                        border_radius=12,
                        padding=10,
                        content=ft.Column(
                            spacing=4,
                            controls=[
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    controls=[
                                        ft.Text(
                                            str(m.get("producto_nombre", "Producto")),
                                            size=13,
                                            weight=ft.FontWeight.W_800,
                                            color=COLOR_SLATE_DARK,
                                            expand=True,
                                            max_lines=1,
                                            overflow=ft.TextOverflow.ELLIPSIS,
                                        ),
                                        ft.Container(
                                            padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                                            bgcolor=color_bg,
                                            border_radius=6,
                                            content=ft.Text(
                                                f"{tipo} ({signo}{cant})",
                                                size=10,
                                                weight=ft.FontWeight.W_800,
                                                color=color_txt,
                                            ),
                                        ),
                                    ],
                                ),
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    controls=[
                                        ft.Text(
                                            f"Stock: {m.get('stock_anterior', 0)} ➔ {m.get('stock_nuevo', 0)} un.",
                                            size=12,
                                            weight=ft.FontWeight.W_700,
                                            color=COLOR_SECONDARY,
                                        ),
                                        ft.Text(fh, size=11, color="#64748B"),
                                    ],
                                ),
                                ft.Text(f"📝 {nota}", size=11, color=COLOR_SLATE_MUTED),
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
                            ft.Icon(ft.Icons.HISTORY_EDU_ROUNDED, color="#0D9488", size=24),
                            ft.Column(
                                spacing=1,
                                controls=[
                                    ft.Text("Entradas y Salidas (Kardex)", size=17, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                                    ft.Text(f"{len(movs)} movimientos auditados", size=11, color=COLOR_SLATE_MUTED),
                                ],
                            ),
                        ],
                    ),
                    ft.IconButton(icon=ft.Icons.CLOSE_ROUNDED, on_click=lambda _: self.page.pop_dialog()),
                ],
            ),
            content=ft.Container(
                width=370,
                height=430,
                content=ft.ListView(controls=tarjetas_mov, spacing=8),
            ),
            actions=[
                ft.FilledButton(
                    "Cerrar",
                    style=ft.ButtonStyle(bgcolor=COLOR_SLATE_DARK),
                    on_click=lambda _: self.page.pop_dialog(),
                ),
            ],
        )
        self.page.show_dialog(dlg)

    def _abrir_modal_promo_ia(self, prod: Dict[str, Any]) -> None:
        nom = prod.get("nombre", "Producto")
        p_usd = float(prod.get("precio_venta", 0.0))
        tasa = self.obtener_tasa_fn()
        p_bs = round(p_usd * tasa, 2)
        stock = int(prod.get("stock_actual", 0))
        desc = prod.get("descripcion", "")

        mostrar_snackbar(self.page, f"Creando promos de WhatsApp para {nom} con IA...", "info")
        mostrar_snackbar(self.page, f"Creando promos de WhatsApp para {nom} con IA...", "info")

        def _hilo():
            try:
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
                mostrar_snackbar(self.page, f"Error al generar promociones: {ex}", "error")

        threading.Thread(target=_hilo, daemon=True).start()

    # =========================================================================
    # FORMULARIO MODAL DESLIZANTE (CREAR / EDITAR PRODUCTO)
    # =========================================================================

    def _abrir_modal_producto(self, prod: Optional[Dict[str, Any]] = None) -> None:
        """Abre un BottomSheet táctil para crear o editar un producto."""
        if prod:
            self.producto_editando_id = int(prod["id"])
            self.lbl_form_titulo.value = "Editar Producto"
            self.txt_codigo.value = str(prod.get("codigo_barras", ""))
            self.txt_nombre.value = str(prod.get("nombre", ""))
            self.txt_descripcion.value = str(prod.get("descripcion", "") or "")
            self.txt_precio_costo.value = f"{float(prod.get('precio_costo', 0.0)):.2f}"
            self.txt_precio_venta.value = f"{float(prod.get('precio_venta', 0.0)):.2f}"
            self.txt_stock_actual.value = str(prod.get("stock_actual", 0))
            self.txt_stock_minimo.value = str(prod.get("stock_minimo", 5))
        else:
            self.producto_editando_id = None
            self.lbl_form_titulo.value = "Registrar Nuevo Producto"
            self.txt_codigo.value = ""
            self.txt_nombre.value = ""
            self.txt_descripcion.value = ""
            self.txt_precio_costo.value = "0.00"
            self.txt_precio_venta.value = "0.00"
            self.txt_stock_actual.value = "10"
            self.txt_stock_minimo.value = "5"

        contenido_form = ft.Container(
            bgcolor="#FFFFFF",
            border_radius=ft.BorderRadius(top_left=24, top_right=24, bottom_left=0, bottom_right=0),
            padding=ft.Padding.only(left=16, right=16, top=14, bottom=24),
            height=620,
            content=ft.Column(
                scroll=ft.ScrollMode.ADAPTIVE,
                expand=True,
                spacing=12,
                controls=[
                    # Asa de arrastre
                    ft.Row(
                        alignment=ft.MainAxisAlignment.CENTER,
                        controls=[
                            ft.Container(width=40, height=5, bgcolor="#CBD5E1", border_radius=3)
                        ],
                    ),
                    # Cabecera
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            self.lbl_form_titulo,
                            ft.IconButton(
                                icon=ft.Icons.CLOSE_ROUNDED,
                                icon_size=24,
                                on_click=lambda _: self._cerrar_modal_form(),
                            ),
                        ],
                    ),
                    ft.Divider(height=1, color=COLOR_BORDER),
                    self.txt_codigo,
                    self.txt_nombre,
                    self.txt_descripcion,
                    ft.Row(spacing=10, controls=[self.txt_precio_costo, self.txt_precio_venta]),
                    ft.Row(spacing=10, controls=[self.txt_stock_actual, self.txt_stock_minimo]),
                    ft.Container(height=10),
                    # Botón Guardar con padding inferior anti-teclado
                    ft.Container(
                        padding=ft.Padding.only(bottom=24),
                        content=boton_confirmar(
                            "Guardar Producto",
                            icono=ft.Icons.SAVE_ROUNDED,
                            on_click=self._guardar_producto,
                            expand=True,
                            height=52,
                        ),
                    ),
                    ft.Container(height=30),  # Margen táctil inferior
                ],
            ),
        )

        self.bottom_sheet_form = ft.BottomSheet(
            content=contenido_form,
            bgcolor="#FFFFFF",
            dismissible=True,
            open=True,
        )
        if hasattr(self.page, "show_dialog"):
            self.page.show_dialog(self.bottom_sheet_form)
        elif hasattr(self.page, "overlay"):
            self.page.overlay.append(self.bottom_sheet_form)
            try:
                self.page.update()
            except Exception:
                pass

    def _cerrar_modal_form(self) -> None:
        try:
            if hasattr(self.page, "pop_dialog"):
                self.page.pop_dialog()
            elif self.bottom_sheet_form:
                self.bottom_sheet_form.open = False
                self.bottom_sheet_form.update()
        except Exception:
            pass

    def _guardar_producto(self, e: ft.ControlEvent) -> None:
        codigo = (self.txt_codigo.value or "").strip()
        nombre = (self.txt_nombre.value or "").strip()
        descripcion = (self.txt_descripcion.value or "").strip()

        if not codigo or not nombre:
            mostrar_snackbar(self.page, "El código y el nombre son obligatorios.", "advertencia")
            return

        try:
            p_costo = float((self.txt_precio_costo.value or "0").replace(",", "."))
            p_venta = float((self.txt_precio_venta.value or "0").replace(",", "."))
            s_act = int((self.txt_stock_actual.value or "0").strip())
            s_min = int((self.txt_stock_minimo.value or "5").strip())
        except ValueError:
            mostrar_snackbar(self.page, "Los precios y el stock deben ser numéricos.", "error")
            return

        try:
            if self.producto_editando_id is None:
                self.db.crear_producto(
                    codigo_barras=codigo,
                    nombre=nombre,
                    descripcion=descripcion,
                    precio_costo=p_costo,
                    precio_venta=p_venta,
                    stock_actual=s_act,
                    stock_minimo=s_min,
                )
                mostrar_snackbar(self.page, f"Producto '{nombre}' registrado.", "exito")
            else:
                self.db.actualizar_producto(
                    producto_id=self.producto_editando_id,
                    codigo_barras=codigo,
                    nombre=nombre,
                    descripcion=descripcion,
                    precio_costo=p_costo,
                    precio_venta=p_venta,
                    stock_actual=s_act,
                    stock_minimo=s_min,
                )
                try:
                    self.supabase_svc.actualizar_producto(
                        producto_id=self.producto_editando_id,
                        stock_actual=s_act,
                        precio_venta=p_venta,
                        precio_costo=p_costo,
                        nombre=nombre,
                        descripcion=descripcion,
                        codigo_barras=codigo,
                    )
                except Exception as e_supa:
                    logger.warning(f"Error sincronizando en Supabase: {e_supa}")

                mostrar_snackbar(self.page, f"Producto '{nombre}' actualizado.", "exito")

            self._cerrar_modal_form()
            self.refrescar_datos()
            try:
                self.page.update()
            except Exception:
                pass
        except Exception as ex:
            mostrar_snackbar(self.page, f"Error al guardar: {ex}", "error")

    def _confirmar_eliminar(self, prod: Dict[str, Any]) -> None:
        def _eliminar(ev):
            self.page.pop_dialog()
            try:
                self.db.eliminar_producto(int(prod["id"]))
                self.refrescar_datos()
                try:
                    self.page.update()
                except Exception:
                    pass
                mostrar_snackbar(self.page, f"Producto '{prod['nombre']}' eliminado.", "exito")
            except Exception as ex:
                mostrar_snackbar(self.page, f"Error al eliminar: {ex}", "error")

        self.page.show_dialog(
            ft.AlertDialog(
                modal=True,
                title=ft.Row([
                    ft.Icon(ft.Icons.DELETE_FOREVER_ROUNDED, color="#EF4444"),
                    ft.Text("Eliminar Producto", weight=ft.FontWeight.W_800),
                ], spacing=8),
                content=ft.Text(f"¿Deseas eliminar permanentemente '{prod['nombre']}'?"),
                actions=[
                    boton_volver("Cancelar", on_click=lambda e: self.page.pop_dialog()),
                    boton_confirmar("Eliminar", icono=ft.Icons.DELETE, on_click=_eliminar),
                ],
            )
        )

    # =========================================================================
    # BUILD DEL MÓDULO MÓVIL
    # =========================================================================

    def build(self) -> ft.Control:
        """Construye la vista móvil completa de Inventario con layout vertical táctil."""
        self.refrescar_datos()

        return ft.Container(
            expand=True,
            bgcolor=COLOR_BG,
            content=ft.Column(
                expand=True,
                spacing=8,
                controls=[
                    # Cabecera superior y Buscador
                    ft.Container(
                        content=ft.Column(
                            spacing=8,
                            controls=[
                                # Título y Botón + Nuevo Producto
                                ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                    controls=[
                                        ft.Row(
                                            spacing=8,
                                            controls=[
                                                ft.Icon(ft.Icons.INVENTORY_2_ROUNDED, color=COLOR_PRIMARY, size=24),
                                                ft.Text("Inventario", size=18, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                                            ],
                                        ),
                                        ft.Row(
                                            spacing=6,
                                            controls=[
                                                ft.OutlinedButton(
                                                    content=ft.Row(
                                                        spacing=4,
                                                        controls=[
                                                            ft.Icon(ft.Icons.HISTORY_EDU_ROUNDED, size=16, color="#0D9488"),
                                                            ft.Text("Movimientos", size=12, weight=ft.FontWeight.W_800, color="#0F766E"),
                                                        ],
                                                    ),
                                                    style=ft.ButtonStyle(
                                                        side=ft.BorderSide(1.2, "#99F6E4"),
                                                        bgcolor="#F0FDFA",
                                                        shape=ft.RoundedRectangleBorder(radius=12),
                                                        padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                                                    ),
                                                    on_click=self._abrir_modal_kardex,
                                                ),
                                                ft.FilledButton(
                                                    content=ft.Row(
                                                        spacing=4,
                                                        controls=[
                                                            ft.Icon(ft.Icons.ADD_ROUNDED, size=18, color="#FFFFFF"),
                                                            ft.Text("Nuevo", size=13, weight=ft.FontWeight.W_700, color="#FFFFFF"),
                                                        ],
                                                    ),
                                                    style=ft.ButtonStyle(
                                                        bgcolor=COLOR_PRIMARY,
                                                        shape=ft.RoundedRectangleBorder(radius=12),
                                                        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                                                    ),
                                                    on_click=lambda _: self._abrir_modal_producto(None),
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                                # Tarjeta de Valoración Financiera
                                self.banner_valoracion,
                                # Buscador rápido
                                self.txt_filtro,
                                # Chips de filtro táctil
                                ft.Row(
                                    spacing=8,
                                    scroll=ft.ScrollMode.ADAPTIVE,
                                    controls=[
                                        self.chip_todos,
                                        self.chip_bajo_stock,
                                        self.chip_agotados,
                                    ],
                                ),
                            ],
                        ),
                    ),
                    ft.Divider(height=1, color=COLOR_BORDER),
                    # Lista vertical de tarjetas de productos
                    self.lista_productos,
                ],
            ),
        )