"""
Utilidades de Interfaz y Diseño UI/UX Fintech (views/ui_helpers.py)
-------------------------------------------------------------------
Diseñado bajo especificación estricta de Flet 1.0.4 (Material Design 3 / iOS Fintech):
- Superficies limpias en #FFFFFF con bordes #E2E8F0 y sombras sutiles mediante shadow=.
- Paleta moderna: Esmeralda (#10B981) para acciones y confirmación,
  Slate oscuro (#0F172A) para títulos y contraste, Zafiro (#2563EB) para acentos.
- Botones de 54 pt de altura con esquinas redondeadas (radius=14).
- Alta legibilidad y accesibilidad para adultos mayores (56+ años).
"""

import inspect
from typing import Any, Callable, Optional
import flet as ft
import config

from services.whatsapp_service import (
    enviar_whatsapp,
    compartir_en_estado_whatsapp,
    obtener_src_imagen_producto,
    obtener_url_imagen_supabase,
)

# Jerarquía tipográfica accesible
TAM_ETIQUETA = 14
TAM_TEXTO = 16
TAM_BOTON = 17
TAM_TITULO = 20
TAM_TOTAL = 28

# Colores del Sistema (Fintech Palette)
COLOR_BG = "#F8FAFC"
COLOR_CARD = "#FFFFFF"
COLOR_BORDER = "#E2E8F0"
COLOR_PRIMARY = "#10B981"  # Verde esmeralda
COLOR_PRIMARY_DARK = "#059669"
COLOR_SECONDARY = "#2563EB"  # Azul zafiro
COLOR_SLATE_DARK = "#0F172A"  # Texto principal
COLOR_SLATE_MUTED = "#64748B"  # Texto secundario
COLOR_FILL_INPUT = "#F1F5F9"
COLOR_WHATSAPP = "#25D366"


def sombra_tarjeta() -> list[ft.BoxShadow]:
    """Retorna una sombra difusa y sutil compatible con shadow= de Flet 1.0.4."""
    return [
        ft.BoxShadow(
            spread_radius=0,
            blur_radius=8,
            color=ft.Colors.with_opacity(0.08, ft.Colors.BLACK),
            offset=ft.Offset(0, 2),
        )
    ]


def boton_confirmar(
    texto: str = "Sí, Confirmar",
    on_click: Optional[Callable] = None,
    icono=ft.Icons.CHECK_CIRCLE_ROUNDED,
    expand: bool = False,
    height: Optional[int] = 54,
    color_bg: str = COLOR_PRIMARY,
) -> ft.FilledButton:
    """Botón principal estilo Fintech: verde esmeralda con esquinas redondeadas."""
    return ft.FilledButton(
        content=ft.Row(
            controls=[
                ft.Icon(icono, color=ft.Colors.WHITE, size=22),
                ft.Text(
                    texto,
                    size=TAM_BOTON,
                    weight=ft.FontWeight.W_700,
                    color=ft.Colors.WHITE,
                    no_wrap=False,
                    text_align=ft.TextAlign.CENTER,
                ),
            ],
            alignment=ft.MainAxisAlignment.CENTER,
            spacing=10,
        ),
        height=height,
        expand=expand,
        style=ft.ButtonStyle(
            bgcolor=color_bg,
            color=ft.Colors.WHITE,
            padding=ft.Padding.symmetric(horizontal=16, vertical=10),
            shape=ft.RoundedRectangleBorder(radius=14),
            elevation=2,
        ),
        on_click=on_click,
    )


def boton_volver(
    texto: str = "No, Volver",
    on_click: Optional[Callable] = None,
    icono=ft.Icons.ARROW_BACK_ROUNDED,
    rojo: bool = False,
    expand: bool = False,
    height: Optional[int] = 54,
) -> ft.OutlinedButton:
    """Botón secundario elegante con borde suave y texto Slate."""
    color_borde = "#EF4444" if rojo else "#94A3B8"
    color_texto = "#DC2626" if rojo else COLOR_SLATE_DARK
    return ft.OutlinedButton(
        content=ft.Row(
            controls=[
                ft.Icon(icono, color=color_texto, size=20),
                ft.Text(
                    texto,
                    size=TAM_BOTON,
                    weight=ft.FontWeight.W_600,
                    color=color_texto,
                    no_wrap=False,
                    text_align=ft.TextAlign.CENTER,
                ),
            ],
            alignment=ft.MainAxisAlignment.CENTER,
            spacing=8,
        ),
        height=height,
        expand=expand,
        style=ft.ButtonStyle(
            side=ft.BorderSide(1.5, color_borde),
            padding=ft.Padding.symmetric(horizontal=16, vertical=10),
            shape=ft.RoundedRectangleBorder(radius=14),
        ),
        on_click=on_click,
    )


def confirmar_accion(
    page: ft.Page,
    titulo: str,
    mensaje: str,
    al_confirmar: Callable[[], None],
    texto_si: str = "Sí, Confirmar",
    texto_no: str = "No, Volver",
    al_cancelar: Optional[Callable[[], None]] = None,
) -> None:
    """Modal de confirmación refinado con tarjeta blanca y botones de alta visibilidad (anti-doble clic)."""
    procesado = {"ejecutado": False}
    btn_si_ref: list[ft.Control] = []

    def _si(e: ft.ControlEvent) -> None:
        if procesado["ejecutado"]:
            return
        procesado["ejecutado"] = True
        if btn_si_ref:
            btn_si_ref[0].disabled = True
        if e and getattr(e, "control", None) is not None:
            e.control.disabled = True
        try:
            page.update()
        except Exception:
            pass
        page.pop_dialog()
        try:
            al_confirmar()
        finally:
            if btn_si_ref:
                btn_si_ref[0].disabled = False

    def _no(_: ft.ControlEvent) -> None:
        page.pop_dialog()
        if al_cancelar:
            al_cancelar()

    btn_si = boton_confirmar(texto_si, on_click=_si, expand=True)
    btn_si_ref.append(btn_si)

    page.show_dialog(
        ft.AlertDialog(
            modal=True,
            shape=ft.RoundedRectangleBorder(radius=20),
            title=ft.Row(
                spacing=10,
                controls=[
                    ft.Container(
                        padding=8,
                        border_radius=12,
                        bgcolor="#FEF3C7",
                        content=ft.Icon(ft.Icons.HELP_OUTLINE_ROUNDED, color="#D97706", size=24),
                    ),
                    ft.Text(titulo, size=TAM_TITULO, weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK, expand=True, no_wrap=False),
                ],
            ),
            content=ft.Container(
                width=340,
                content=ft.Text(
                    mensaje,
                    size=TAM_TEXTO,
                    weight=ft.FontWeight.W_500,
                    color=COLOR_SLATE_MUTED,
                    no_wrap=False,
                ),
            ),
            actions=[
                ft.Column(
                    spacing=10,
                    controls=[
                        btn_si,
                        boton_volver(texto_no, on_click=_no, expand=True),
                    ],
                )
            ],
            actions_alignment=ft.MainAxisAlignment.CENTER,
        )
    )


def mostrar_snackbar(
    page: ft.Page,
    mensaje: str,
    tipo: str = "info",
) -> None:
    """Notificación flotante moderna (SnackBar) con estilo tipo cápsula."""
    colores = {
        "exito": ("#064E3B", "#10B981", ft.Icons.CHECK_CIRCLE_ROUNDED),
        "error": ("#7F1D1D", "#EF4444", ft.Icons.ERROR_OUTLINE_ROUNDED),
        "advertencia": ("#78350F", "#F59E0B", ft.Icons.WARNING_AMBER_ROUNDED),
        "info": ("#0F172A", "#38BDF8", ft.Icons.INFO_OUTLINE_ROUNDED),
    }
    bg_color, icon_color, icono = colores.get(tipo, colores["info"])

    snack = ft.SnackBar(
        content=ft.Row(
            controls=[
                ft.Icon(icono, color=icon_color, size=24),
                ft.Text(
                    mensaje,
                    color=ft.Colors.WHITE,
                    weight=ft.FontWeight.W_600,
                    size=15,
                    expand=True,
                ),
            ],
            spacing=10,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        bgcolor=bg_color,
        behavior=ft.SnackBarBehavior.FLOATING,
        duration=3500,
        show_close_icon=True,
        close_icon_color=ft.Colors.WHITE,
        shape=ft.RoundedRectangleBorder(radius=14),
    )
    if hasattr(page, "overlay"):
        if snack not in page.overlay:
            page.overlay.append(snack)
        snack.open = True
        try:
            snack.update()
        except Exception:
            try:
                page.overlay.update()
            except Exception:
                pass
    elif hasattr(page, "show_dialog"):
        page.show_dialog(snack)


def mostrar_celebracion_meta(
    page: ft.Page,
    meta_info: dict,
    on_cerrar: Optional[Callable] = None,
) -> None:
    """Ventana interactiva festiva estilo Fintech al cruzar la meta diaria de $370.00."""
    alcanzado = float(meta_info.get("alcanzado", 0.0))
    meta = float(meta_info.get("meta", 370.0))
    porc = float(meta_info.get("porcentaje", 100.0))

    def _cerrar(_: ft.ControlEvent) -> None:
        page.pop_dialog()
        if on_cerrar:
            on_cerrar()

    page.show_dialog(
        ft.AlertDialog(
            modal=True,
            shape=ft.RoundedRectangleBorder(radius=24),
            content=ft.Container(
                width=340,
                padding=ft.Padding.all(10),
                content=ft.Column(
                    tight=True,
                    spacing=14,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Container(
                            padding=18,
                            border_radius=50,
                            bgcolor="#DCFCE7",
                            content=ft.Text("🏆", size=50),
                        ),
                        ft.Text(
                            "¡Meta Diaria Superada!",
                            weight=ft.FontWeight.W_800,
                            size=22,
                            color=COLOR_SLATE_DARK,
                            text_align=ft.TextAlign.CENTER,
                        ),
                        ft.Text(
                            f"Total vendido hoy:\n$ {alcanzado:,.2f} / $ {meta:,.2f} ({porc:.0f}%)",
                            text_align=ft.TextAlign.CENTER,
                            size=16,
                            weight=ft.FontWeight.W_600,
                            color=COLOR_PRIMARY_DARK,
                        ),
                        ft.ProgressBar(
                            value=1.0,
                            color=COLOR_PRIMARY,
                            bgcolor=COLOR_BORDER,
                            height=10,
                            border_radius=5,
                        ),
                        ft.Text(
                            "¡Excelente desempeño en las ventas de hoy!",
                            size=14,
                            color=COLOR_SLATE_MUTED,
                            text_align=ft.TextAlign.CENTER,
                        ),
                        ft.Container(height=6),
                        boton_confirmar(
                            "Continuar Vendiendo",
                            icono=ft.Icons.CELEBRATION_ROUNDED,
                            on_click=_cerrar,
                            expand=True,
                        ),
                    ],
                ),
            ),
        )
    )


def copiar_al_portapapeles(page: ft.Page, texto: str) -> None:
    """
    Copia texto al portapapeles de forma multiplataforma y segura en Flet 1.0.4.
    Ejecuta Clipboard.set como corrutina mediante `page.run_task` para evitar
    'coroutine was never awaited'.
    """
    copiado = False

    clip = getattr(page, "_clipboard_svc", None)
    if clip is None:
        clip = ft.Clipboard()
        if hasattr(page, "services") and page.services is not None:
            if clip not in page.services:
                page.services.append(clip)
        page._clipboard_svc = clip

    # En Flet 1.0+, las llamadas al portapapeles son corrutinas asíncronas
    if hasattr(page, "run_task") and callable(page.run_task):
        try:
            if hasattr(page, "set_clipboard") and callable(page.set_clipboard) and inspect.iscoroutinefunction(page.set_clipboard):
                page.run_task(page.set_clipboard, texto)
                copiado = True
            elif hasattr(clip, "set") and callable(clip.set) and inspect.iscoroutinefunction(clip.set):
                page.run_task(clip.set, texto)
                copiado = True
        except Exception:
            pass

    if not copiado:
        try:
            if hasattr(page, "set_clipboard") and callable(page.set_clipboard):
                res = page.set_clipboard(texto)
                if inspect.iscoroutine(res) and hasattr(page, "run_task") and callable(page.run_task):
                    async def _await_clip():
                        await res
                    page.run_task(_await_clip)
                copiado = True
            elif hasattr(clip, "set") and callable(clip.set):
                res = clip.set(texto)
                if inspect.iscoroutine(res) and hasattr(page, "run_task") and callable(page.run_task):
                    async def _await_clip2():
                        await res
                    page.run_task(_await_clip2)
                copiado = True
        except Exception:
            pass

    mostrar_snackbar(page, "¡Texto copiado al portapapeles!", "exito")


def mostrar_modal_promociones(
    page: ft.Page,
    promos: list[str],
    producto_nombre: str,
    imagen_url: Optional[str] = None,
) -> None:
    """Despliega un diálogo accesible con las 3 opciones de copys de WhatsApp listas para copiar o compartir."""
    titulos_opciones = [
        ("Opción 1: Directa / Oferta", "#2563EB", "#DBEAFE"),
        ("Opción 2: Problema / Solución", "#059669", "#DCFCE7"),
        ("Opción 3: Escasez / Urgencia", "#D97706", "#FEF3C7"),
    ]

    tarjetas = []
    for idx, texto in enumerate(promos):
        tit, col_text, col_bg = (
            titulos_opciones[idx]
            if idx < len(titulos_opciones)
            else ("Opción", "#0F172A", "#F1F5F9")
        )
        tarjetas.append(
            ft.Container(
                bgcolor=COLOR_CARD,
                border=ft.Border.all(1, COLOR_BORDER),
                border_radius=14,
                padding=14,
                shadow=sombra_tarjeta(),
                content=ft.Column(
                    spacing=10,
                    controls=[
                        ft.Container(
                            padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                            bgcolor=col_bg,
                            border_radius=8,
                            content=ft.Text(
                                tit,
                                size=12,
                                weight=ft.FontWeight.W_800,
                                color=col_text,
                            ),
                        ),
                        ft.Text(
                            texto,
                            size=13,
                            weight=ft.FontWeight.W_500,
                            color=COLOR_SLATE_DARK,
                            selectable=True,
                        ),
                        ft.Row(
                            alignment=ft.MainAxisAlignment.END,
                            spacing=8,
                            controls=[
                                ft.IconButton(
                                    icon=ft.Icons.COPY_ALL_ROUNDED,
                                    icon_color="#4F46E5",
                                    tooltip="Copiar texto",
                                    on_click=lambda e, t=texto: copiar_al_portapapeles(page, t),
                                ),
                                ft.FilledButton(
                                    "Enviar Foto + Texto" if imagen_url else "Publicar en Estado",
                                    icon=ft.Icons.ADD_PHOTO_ALTERNATE_ROUNDED if imagen_url else ft.Icons.SHARE_ROUNDED,
                                    tooltip="Envía la foto del producto guardada en Supabase junto con este texto directo a tu Estado o Chat de WhatsApp",
                                    style=ft.ButtonStyle(
                                        bgcolor=COLOR_WHATSAPP,
                                        shape=ft.RoundedRectangleBorder(radius=10),
                                    ),
                                    on_click=lambda e, t=texto, img=imagen_url: compartir_en_estado_whatsapp(page, t, img),
                                ),
                            ],
                        ),
                    ],
                ),
            )
        )

    url_img_publica = obtener_src_imagen_producto(imagen_url) if imagen_url else ""
    lista_controles = []
    if url_img_publica:
        lista_controles.append(
            ft.Container(
                bgcolor="#F0FDF4",
                border=ft.Border.all(1, "#BBF7D0"),
                border_radius=14,
                padding=10,
                margin=ft.Padding.only(bottom=6),
                content=ft.Column(
                    spacing=6,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Image(
                            src=url_img_publica,
                            height=130,
                            fit=getattr(ft.BoxFit, "COVER", "cover"),
                            border_radius=12,
                            error_content=ft.Icon(ft.Icons.IMAGE_OUTLINED, color=ft.Colors.GREY_400, size=32),
                        ),
                        ft.Row(
                            alignment=ft.MainAxisAlignment.CENTER,
                            spacing=6,
                            controls=[
                                ft.Icon(ft.Icons.CHECK_CIRCLE_ROUNDED, size=15, color="#059669"),
                                ft.Text(
                                    "📸 Esta foto de Supabase se enviará junto con el texto",
                                    size=11,
                                    weight=ft.FontWeight.W_700,
                                    color="#065F46",
                                ),
                            ],
                        ),
                    ],
                ),
            )
        )
    lista_controles.extend(tarjetas)

    page.show_dialog(
        ft.AlertDialog(
            modal=True,
            shape=ft.RoundedRectangleBorder(radius=20),
            title=ft.Row(
                spacing=8,
                controls=[
                    ft.Icon(ft.Icons.CAMPAIGN_ROUNDED, color="#6366F1", size=24),
                    ft.Column(
                        spacing=1,
                        expand=True,
                        controls=[
                            ft.Text(
                                "Promos para Estados",
                                size=17,
                                weight=ft.FontWeight.W_800,
                                color=COLOR_SLATE_DARK,
                            ),
                            ft.Text(producto_nombre, size=12, color=COLOR_SLATE_MUTED),
                        ],
                    ),
                ],
            ),
            content=ft.Container(
                width=360,
                content=ft.Column(
                    scroll=ft.ScrollMode.ADAPTIVE,
                    expand=True,
                    spacing=12,
                    controls=lista_controles,
                ),
            ),
            actions=[
                ft.TextButton("Cerrar", on_click=lambda e: page.pop_dialog()),
            ],
        )
    )


# =============================================================================
# ACCESIBILIDAD Y HERRAMIENTAS PARA ADULTOS (58+ AÑOS):
# 1. Modo Vista Cómoda / Letra Grande (Aa+)
# 2. Calculadora Rápida BCV ($ <-> Bs.) y de Vuelto
# 3. Tarjeta Gigante "Mi Pago Móvil" (Mostrar en Pantalla o Enviar en 1 Toque)
# 4. Guía Rápida Paso a Paso sin Tecnicismos
# =============================================================================

MODO_LECTURA_COMODA: bool = False


def es_modo_comodo(page: Optional[ft.Page] = None) -> bool:
    """Indica si el Modo Lectura Cómoda (Letra Grande + Alto Contraste) está activo."""
    global MODO_LECTURA_COMODA
    if page is not None and hasattr(page, "_modo_lectura_comoda"):
        return bool(getattr(page, "_modo_lectura_comoda"))
    return MODO_LECTURA_COMODA


def aplicar_escala_accesibilidad(control: Any, activar: bool, delta: int = 3) -> None:
    """
    Recorre recursivamente el árbol de controles Flet y ajusta el tamaño de fuente (+3pt)
    y el contraste de los textos secundarios para facilitar la lectura sin lentes (presbicia).
    Es 100% idempotente gracias al atributo `_tam_base_original`.
    """
    if control is None:
        return

    try:
        if isinstance(control, ft.Text):
            tam_actual = getattr(control, "size", None) or 14
            if not hasattr(control, "_tam_base_original"):
                control._tam_base_original = int(tam_actual)
            if not hasattr(control, "_color_base_original"):
                control._color_base_original = getattr(control, "color", None)

            base = int(control._tam_base_original)
            control.size = (base + delta) if activar else base
            if activar:
                control.no_wrap = False

            # Oscurecer grises claros para alto contraste en Modo Cómodo
            col_orig = control._color_base_original
            if activar and col_orig in ("#64748B", "#94A3B8"):
                control.color = "#1E293B"
            elif not activar and col_orig is not None:
                control.color = col_orig

        elif isinstance(control, ft.TextField):
            tam_tf = getattr(control, "text_size", None) or 14
            if not hasattr(control, "_tam_tf_original"):
                control._tam_tf_original = int(tam_tf)
            base_tf = int(control._tam_tf_original)
            control.text_size = (base_tf + delta) if activar else base_tf
    except Exception:
        pass

    # Recorrer hijos recursivamente
    for attr in ("content", "title", "subtitle", "leading", "trailing"):
        hijo = getattr(control, attr, None)
        if hijo is not None:
            aplicar_escala_accesibilidad(hijo, activar, delta)

    for lista_attr in ("controls", "actions"):
        hijos = getattr(control, lista_attr, None)
        if isinstance(hijos, (list, tuple)):
            for c in hijos:
                aplicar_escala_accesibilidad(c, activar, delta)


def alternar_modo_comodo(page: ft.Page, raiz_control: Any = None) -> bool:
    """Activa o desactiva el Modo Lectura Cómoda (Aa+) y escala los controles en vivo."""
    global MODO_LECTURA_COMODA
    nuevo_estado = not es_modo_comodo(page)
    MODO_LECTURA_COMODA = nuevo_estado
    if page is not None:
        page._modo_lectura_comoda = nuevo_estado
        try:
            if hasattr(page, "client_storage") and page.client_storage is not None:
                page.client_storage.set("modo_lectura_comoda", nuevo_estado)
        except Exception:
            pass

    if raiz_control is not None:
        aplicar_escala_accesibilidad(raiz_control, nuevo_estado)
    elif page is not None and hasattr(page, "controls"):
        for ctrl in (page.controls or []):
            aplicar_escala_accesibilidad(ctrl, nuevo_estado)

    if page is not None:
        try:
            page.update()
        except Exception:
            pass
    return nuevo_estado


def abrir_calculadora_bcv(page: ft.Page, tasa_bcv: float) -> None:
    """
    Abre una Calculadora Rápida BCV ($ <-> Bs.) y de Vuelto con números gigantes,
    pensada para sacar cuentas rápidas sin tener que armar un carrito ni salir de la app.
    """
    tasa = max(0.01, float(tasa_bcv or 1.0))
    actualizando = {"bloqueado": False}
    billete_recibido = {"usd": 0.0}

    tf_usd = ft.TextField(
        label="Monto en Dólares ($ USD)",
        value="1.00",
        prefix_icon=ft.Icons.ATTACH_MONEY_ROUNDED,
        keyboard_type=ft.KeyboardType.NUMBER,
        text_size=22,
        text_style=ft.TextStyle(weight=ft.FontWeight.W_900, color=COLOR_PRIMARY_DARK),
        filled=True,
        fill_color="#F0FDF4",
        border=ft.OutlineInputBorder(border_radius=14),
    )

    tf_bs = ft.TextField(
        label="Equivalente en Bolívares (Bs.)",
        value=f"{tasa:.2f}",
        prefix_icon=ft.Icons.CURRENCY_EXCHANGE_ROUNDED,
        keyboard_type=ft.KeyboardType.NUMBER,
        text_size=22,
        text_style=ft.TextStyle(weight=ft.FontWeight.W_900, color=COLOR_SECONDARY),
        filled=True,
        fill_color="#EFF6FF",
        border=ft.OutlineInputBorder(border_radius=14),
    )

    lbl_vuelto_titulo = ft.Text(
        "Toca abajo con qué billete paga el cliente para ver el vuelto:",
        size=13,
        weight=ft.FontWeight.W_700,
        color=COLOR_SLATE_DARK,
    )
    lbl_vuelto_usd = ft.Text(
        "Vuelto: $ 0.00",
        size=19,
        weight=ft.FontWeight.W_900,
        color="#065F46",
    )
    lbl_vuelto_bs = ft.Text(
        "En Pago Móvil: 0.00 Bs.",
        size=17,
        weight=ft.FontWeight.W_800,
        color="#1D4ED8",
    )

    caja_vuelto = ft.Container(
        padding=12,
        bgcolor="#ECFDF5",
        border=ft.Border.all(1.5, "#6EE7B7"),
        border_radius=14,
        content=ft.Column(
            spacing=4,
            controls=[
                lbl_vuelto_titulo,
                lbl_vuelto_usd,
                lbl_vuelto_bs,
            ],
        ),
    )

    def _obtener_usd_actual() -> float:
        try:
            limpio = (tf_usd.value or "0").replace(",", ".").strip()
            return max(0.0, float(limpio or 0.0))
        except Exception:
            return 0.0

    def _recalcular_vuelto() -> None:
        monto_cobrar = _obtener_usd_actual()
        billete = billete_recibido["usd"]
        if billete <= 0:
            lbl_vuelto_titulo.value = "Toca con qué billete paga el cliente para calcular su vuelto:"
            lbl_vuelto_usd.value = f"Total a cobrar: $ {monto_cobrar:,.2f}"
            lbl_vuelto_bs.value = f"En Bolívares: {monto_cobrar * tasa:,.2f} Bs."
            caja_vuelto.bgcolor = "#F8FAFC"
        elif billete < monto_cobrar:
            falta_usd = round(monto_cobrar - billete, 2)
            falta_bs = round(falta_usd * tasa, 2)
            lbl_vuelto_titulo.value = f"⚠️ Con un billete de ${billete:.0f} FALTA DINERO:"
            lbl_vuelto_usd.value = f"Faltan: $ {falta_usd:,.2f}"
            lbl_vuelto_bs.value = f"Equivalente en Pago Móvil: {falta_bs:,.2f} Bs."
            caja_vuelto.bgcolor = "#FEF3C7"
        else:
            v_usd = round(billete - monto_cobrar, 2)
            v_bs = round(v_usd * tasa, 2)
            lbl_vuelto_titulo.value = f"✅ Si paga con billete de ${billete:.0f}, dale de vuelto:"
            lbl_vuelto_usd.value = f"Vuelto en Dólares: $ {v_usd:,.2f}"
            lbl_vuelto_bs.value = f"Vuelto en Pago Móvil: {v_bs:,.2f} Bs."
            caja_vuelto.bgcolor = "#ECFDF5"

    def _al_cambiar_usd(e=None) -> None:
        if actualizando["bloqueado"]:
            return
        actualizando["bloqueado"] = True
        try:
            val_usd = _obtener_usd_actual()
            tf_bs.value = f"{val_usd * tasa:.2f}"
            _recalcular_vuelto()
            page.update()
        finally:
            actualizando["bloqueado"] = False

    def _al_cambiar_bs(e=None) -> None:
        if actualizando["bloqueado"]:
            return
        actualizando["bloqueado"] = True
        try:
            limpio = (tf_bs.value or "0").replace(",", ".").strip()
            val_bs = max(0.0, float(limpio or 0.0))
            val_usd = round(val_bs / tasa, 2) if tasa > 0 else 0.0
            tf_usd.value = f"{val_usd:.2f}"
            _recalcular_vuelto()
            page.update()
        except Exception:
            pass
        finally:
            actualizando["bloqueado"] = False

    tf_usd.on_change = _al_cambiar_usd
    tf_bs.on_change = _al_cambiar_bs

    def _fijar_monto_rapido(usd_val: float) -> None:
        tf_usd.value = f"{usd_val:.2f}"
        _al_cambiar_usd()

    def _fijar_billete(billete_val: float) -> None:
        billete_recibido["usd"] = billete_val
        _recalcular_vuelto()
        page.update()

    def _copiar_bs(e) -> None:
        val_bs = (tf_bs.value or "0.00").strip()
        copiar_al_portapapeles(page, val_bs)
        mostrar_snackbar(page, f"✅ Monto copiado: {val_bs} Bs.", "exito")

    botones_montos = ft.Row(
        spacing=6,
        scroll=ft.ScrollMode.ADAPTIVE,
        controls=[
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                bgcolor="#F1F5F9",
                border=ft.Border.all(1, "#CBD5E1"),
                border_radius=12,
                on_click=lambda e, v=m: _fijar_monto_rapido(v),
                content=ft.Text(f"${m}", size=14, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
            )
            for m in (1, 5, 10, 15, 20, 50)
        ],
    )

    botones_billetes = ft.Row(
        spacing=6,
        scroll=ft.ScrollMode.ADAPTIVE,
        controls=[
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                bgcolor="#DCFCE7",
                border=ft.Border.all(1, "#86EFAC"),
                border_radius=12,
                on_click=lambda e, b=bill: _fijar_billete(b),
                content=ft.Text(f"Billete ${bill}", size=13, weight=ft.FontWeight.W_800, color="#065F46"),
            )
            for bill in (5, 10, 20, 50, 100)
        ],
    )

    _recalcular_vuelto()

    page.show_dialog(
        ft.AlertDialog(
            modal=True,
            shape=ft.RoundedRectangleBorder(radius=20),
            title=ft.Row(
                spacing=8,
                controls=[
                    ft.Icon(ft.Icons.CALCULATE_ROUNDED, color=COLOR_PRIMARY_DARK, size=26),
                    ft.Column(
                        spacing=1,
                        controls=[
                            ft.Text("Calculadora Rápida BCV", size=18, weight=ft.FontWeight.W_900, color=COLOR_SLATE_DARK),
                            ft.Text(f"Tasa del día: {tasa:,.2f} Bs/$", size=13, weight=ft.FontWeight.W_700, color=COLOR_PRIMARY_DARK),
                        ],
                    ),
                ],
            ),
            content=ft.Container(
                width=360,
                content=ft.Column(
                    scroll=ft.ScrollMode.ADAPTIVE,
                    expand=True,
                    spacing=12,
                    controls=[
                        ft.Text("1. Escribe en Dólares o en Bolívares:", size=13, weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK),
                        botones_montos,
                        tf_usd,
                        tf_bs,
                        ft.Divider(height=1, color=COLOR_BORDER),
                        ft.Text("2. ¿Con qué billete te paga el cliente?", size=13, weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK),
                        botones_billetes,
                        caja_vuelto,
                    ],
                ),
            ),
            actions=[
                ft.TextButton("Cerrar", on_click=lambda e: page.pop_dialog()),
                ft.FilledButton(
                    "Copiar Bolívares",
                    icon=ft.Icons.COPY_ROUNDED,
                    style=ft.ButtonStyle(bgcolor=COLOR_SECONDARY, shape=ft.RoundedRectangleBorder(radius=12)),
                    on_click=_copiar_bs,
                ),
            ],
        )
    )


def abrir_modal_mi_pago_movil(page: ft.Page, supabase_svc: Any = None, tasa_bcv: float = 0.0) -> None:
    """
    Muestra los datos de Pago Móvil del negocio en LETRA GIGANTE para mostrárselos al cliente
    en persona, copiarlos al portapapeles o enviarlos por WhatsApp en un solo toque.
    """
    datos_default = (
        f"Banco: {getattr(config, 'PAGO_MOVIL_BANCO', '0102 - Banco de Venezuela')}\n"
        f"Cédula: {getattr(config, 'PAGO_MOVIL_CEDULA', 'V-00000000')}\n"
        f"Teléfono: {getattr(config, 'PAGO_MOVIL_TELEFONO', '0412-0000000')}"
    )
    datos_actuales = datos_default

    if supabase_svc is not None:
        try:
            cfg = supabase_svc.obtener_configuracion() or {}
            if cfg.get("datos_pago"):
                datos_actuales = str(cfg.get("datos_pago")).strip()
        except Exception:
            pass

    tf_editar_datos = ft.TextField(
        label="Datos de tu Pago Móvil (Puedes editarlos aquí)",
        value=datos_actuales,
        multiline=True,
        min_lines=3,
        max_lines=5,
        text_size=16,
        text_style=ft.TextStyle(weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
        filled=True,
        fill_color="#F8FAFC",
        border=ft.OutlineInputBorder(border_radius=14),
    )

    lbl_vista_gigante = ft.Text(
        datos_actuales,
        size=20,
        weight=ft.FontWeight.W_900,
        color="#0F172A",
        selectable=True,
    )

    def _al_editar(e) -> None:
        lbl_vista_gigante.value = (tf_editar_datos.value or "").strip()
        if supabase_svc is not None and hasattr(supabase_svc, "guardar_configuracion"):
            try:
                supabase_svc.guardar_configuracion("datos_pago", lbl_vista_gigante.value)
            except Exception:
                pass
        page.update()

    tf_editar_datos.on_change = _al_editar

    def _copiar(e) -> None:
        texto = (tf_editar_datos.value or datos_actuales).strip()
        if tasa_bcv > 0:
            texto_completo = f"📲 *DATOS DE PAGO MÓVIL*\n\n{texto}\n\n💱 *Tasa BCV:* {tasa_bcv:,.2f} Bs/$"
        else:
            texto_completo = f"📲 *DATOS DE PAGO MÓVIL*\n\n{texto}"
        copiar_al_portapapeles(page, texto_completo)

    def _enviar_wa(e) -> None:
        texto = (tf_editar_datos.value or datos_actuales).strip()
        if tasa_bcv > 0:
            texto_completo = f"📲 *DATOS PARA PAGO MÓVIL*\n\n{texto}\n\n💱 *Tasa Oficial BCV:* {tasa_bcv:,.2f} Bs/$\n¡Muchas gracias por tu compra! ✨"
        else:
            texto_completo = f"📲 *DATOS PARA PAGO MÓVIL*\n\n{texto}\n¡Muchas gracias por tu compra! ✨"
        page.pop_dialog()
        enviar_whatsapp(page, "", texto_completo)

    page.show_dialog(
        ft.AlertDialog(
            modal=True,
            shape=ft.RoundedRectangleBorder(radius=22),
            title=ft.Row(
                spacing=8,
                controls=[
                    ft.Icon(ft.Icons.QR_CODE_2_ROUNDED, color=COLOR_PRIMARY_DARK, size=28),
                    ft.Text(
                        "Mis Datos de Pago Móvil",
                        size=18,
                        weight=ft.FontWeight.W_900,
                        color=COLOR_SLATE_DARK,
                        expand=True,
                        no_wrap=False,
                    ),
                ],
            ),
            content=ft.Container(
                width=360,
                content=ft.Column(
                    scroll=ft.ScrollMode.ADAPTIVE,
                    expand=True,
                    spacing=12,
                    controls=[
                        ft.Text(
                            "Muéstrale esta pantalla al cliente o envíale los datos con los botones de abajo:",
                            size=14,
                            weight=ft.FontWeight.W_600,
                            color="#334155",
                            no_wrap=False,
                        ),
                        ft.Container(
                            padding=16,
                            bgcolor="#F0FDF4",
                            border=ft.Border.all(2, "#10B981"),
                            border_radius=16,
                            content=ft.Column(
                                spacing=8,
                                controls=[
                                    lbl_vista_gigante,
                                    ft.Text(
                                        f"💱 Tasa BCV del día: {tasa_bcv:,.2f} Bs/$" if tasa_bcv > 0 else "",
                                        size=15,
                                        weight=ft.FontWeight.W_800,
                                        color=COLOR_PRIMARY_DARK,
                                        no_wrap=False,
                                    ),
                                ],
                            ),
                        ),
                        tf_editar_datos,
                        boton_confirmar(
                            "📋 Copiar Mis Datos",
                            icono=ft.Icons.COPY_ROUNDED,
                            color_bg=COLOR_SECONDARY,
                            on_click=_copiar,
                            expand=True,
                        ),
                        boton_confirmar(
                            "💬 Enviar por WhatsApp",
                            icono=ft.Icons.CHAT_ROUNDED,
                            color_bg=COLOR_WHATSAPP,
                            on_click=_enviar_wa,
                            expand=True,
                        ),
                    ],
                ),
            ),
            actions=[
                boton_volver("Cerrar", on_click=lambda e: page.pop_dialog(), expand=True),
            ],
        )
    )


def abrir_guia_rapida(page: ft.Page) -> None:
    """
    Muestra una Guía Rápida Paso a Paso en lenguaje claro, cálido y sin tecnicismos,
    ideal para recordar rápidamente cómo hacer cualquier operación.
    """
    pasos = [
        (
            "🛒 1. Cómo Cobrar una Venta",
            "#ECFDF5",
            "#10B981",
            "• Toca los productos que lleva el cliente.\n"
            "• Abajo verás el botón verde con el Total: tócalo para abrir la cuenta.\n"
            "• Si te paga una parte en dólares en efectivo, toca cuánto te dio en Efectivo ($) y el sistema te dirá cuánto falta en Bolívares.",
        ),
        (
            "📲 2. Cómo Revisar el Pago Móvil",
            "#EFF6FF",
            "#2563EB",
            "Tienes 3 formas muy fáciles:\n"
            "• Toca 'Escanear Comprobante' para elegir la foto del pago.\n"
            "• O toca 'Pegar SMS / Texto' si te mandaron el mensaje por WhatsApp.\n"
            "• O simplemente toca el Banco del cliente y escribe los últimos 4 números de la referencia.",
        ),
        (
            "🧮 3. Sacar Cuentas Rápidas o Vueltos",
            "#FEF3C7",
            "#D97706",
            "• Arriba tienes el botón '🧮 Calc. BCV': tócalo cuando alguien te pregunte cuánto cuesta algo en Bolívares o cuánto debes darle de vuelto por un billete de $10, $20 o $50.\n"
            "• También tienes el botón '📲 Mi Pago' arriba para mostrar o enviar tus datos bancarios en 1 toque.",
        ),
        (
            "↩️ 4. ¿Te Equivocaste en una Venta?",
            "#FEE2E2",
            "#DC2626",
            "• ¡No te preocupes! Todo tiene arreglo.\n"
            "• Entra abajo en la pestaña 'Reportes', busca la venta en la lista y toca el botón '↩️ Anular'.\n"
            "• El sistema anula el cobro y devuelve los productos al inventario automáticamente.",
        ),
    ]

    tarjetas = []
    for titulo, bg, borde, cuerpo in pasos:
        tarjetas.append(
            ft.Container(
                padding=14,
                bgcolor=bg,
                border=ft.Border.all(1.5, borde),
                border_radius=14,
                content=ft.Column(
                    spacing=6,
                    controls=[
                        ft.Text(titulo, size=16, weight=ft.FontWeight.W_900, color=COLOR_SLATE_DARK),
                        ft.Text(cuerpo, size=14, weight=ft.FontWeight.W_500, color="#1E293B"),
                    ],
                ),
            )
        )

    page.show_dialog(
        ft.AlertDialog(
            modal=True,
            shape=ft.RoundedRectangleBorder(radius=22),
            title=ft.Row(
                spacing=8,
                controls=[
                    ft.Icon(ft.Icons.HELP_ROUNDED, color="#2563EB", size=28),
                    ft.Text(
                        "Guía Rápida Paso a Paso",
                        size=18,
                        weight=ft.FontWeight.W_900,
                        color=COLOR_SLATE_DARK,
                        expand=True,
                        no_wrap=False,
                    ),
                ],
            ),
            content=ft.Container(
                width=360,
                content=ft.Column(
                    spacing=10,
                    scroll=ft.ScrollMode.ADAPTIVE,
                    expand=True,
                    controls=tarjetas,
                ),
            ),
            actions=[
                boton_confirmar("¡Entendido, Gracias!", on_click=lambda e: page.pop_dialog(), expand=True),
            ],
        )
    )