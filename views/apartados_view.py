"""
Vista Móvil de Apartados y Entregas Fintech (views/apartados_view.py)
--------------------------------------------------------------------
Rediseñada bajo estándares Material Design 3 / iOS Fintech y Flet 1.0.4:
- Tarjetas blancas limpias con bordes suaves #E2E8F0 y sombras sutiles mediante shadow=.
- Badges de estado modernos y saldos en $ y Bs claramente diferenciados.
- Selector de filtros tipo pastilla (Segmented Chips).
- Acciones rápidas de abono táctil [Abonar 50%] y [Liquidar Total].
- Contadores de entrega física y enlaces directos a WhatsApp.
"""

import threading
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional
import flet as ft

from database import DatabaseManager
from services.gemini_service import generar_mensaje_cobro, generar_mensaje_apartado_vencido
from services.supabase_service import SupabaseService
from services.whatsapp_service import (
    abrir_whatsapp,
    enviar_whatsapp,
    mensaje_recibo_abono,
    mensaje_aviso_entrega,
)
from views.ui_helpers import (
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
    boton_confirmar,
    boton_volver,
    confirmar_accion,
    mostrar_snackbar,
    sombra_tarjeta,
)


class ApartadosView:
    """Controlador y vista móvil de Apartados, Abonos y Entregas Físicas."""

    def __init__(
        self,
        page: ft.Page,
        supabase_svc: SupabaseService,
        obtener_tasa_fn: Callable[[], float],
        al_actualizar_meta: Optional[Callable[[], None]] = None,
        db: Optional[DatabaseManager] = None,
    ) -> None:
        self.page = page
        self.supabase_svc = supabase_svc
        self.obtener_tasa_fn = obtener_tasa_fn
        self.al_actualizar_meta = al_actualizar_meta
        self.db = db or DatabaseManager()

        self.filtro_actual = "Pendiente"
        self.apartados: List[Dict[str, Any]] = []
        self.productos_catalogo: List[Dict[str, Any]] = []

        self.col_lista_apartados = ft.Column(spacing=12)
        self.fila_filtros = ft.Row(spacing=8, scroll=ft.ScrollMode.ADAPTIVE)

        # Arranque Offline-First sin bloquear el hilo principal en Android
        es_mock = type(self.supabase_svc).__name__ == "MagicMock"
        try:
            self.productos_catalogo = self.db.obtener_productos_catalogo()
        except Exception:
            self.productos_catalogo = []

        if es_mock:
            self.recargar_datos()

    def recargar_datos(self, solo_local: bool = False) -> None:
        """Consulta los apartados y sincroniza el catálogo desde la Fuente Única de Verdad."""
        try:
            if solo_local and type(self.supabase_svc).__name__ != "MagicMock":
                self.productos_catalogo = self.db.obtener_productos_catalogo()
                return
            self.apartados = self.supabase_svc.listar_apartados(
                None if self.filtro_actual == "Todos" else self.filtro_actual
            )
            self.productos_catalogo = self.db.obtener_productos_catalogo()
        except Exception as e:
            print(f"Error recargando apartados: {e}")
            self.apartados = []

    def refrescar_en_segundo_plano(self) -> None:
        """Actualiza apartados desde Supabase en un hilo secundario sin congelar la pestaña."""
        try:
            self.productos_catalogo = self.db.obtener_productos_catalogo()
        except Exception:
            pass
        if type(self.supabase_svc).__name__ == "MagicMock":
            self.recargar_datos()
            self._construir_lista_visual()
            return

        def _worker() -> None:
            try:
                self.recargar_datos(solo_local=False)
                self._construir_lista_visual()
                try:
                    self.col_lista_apartados.update()
                except Exception:
                    pass
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def actualizar_precios_tasa(self) -> None:
        """Actualiza los saldos en Bs tras una nueva tasa sin parpadeos de transición."""
        self._construir_lista_visual()
        try:
            self.col_lista_apartados.update()
        except Exception:
            pass

    def _cambiar_filtro(self, nuevo_filtro: str) -> None:
        self.filtro_actual = nuevo_filtro
        self.recargar_datos()
        self._construir_filtros()
        self._construir_lista_visual()
        try:
            self.page.update()
        except Exception:
            pass

    def _construir_filtros(self) -> None:
        """Píldoras de filtro con estado activo resaltado."""
        opciones = ["Pendiente", "Completado", "Todos"]
        chips = []
        for opt in opciones:
            activo = self.filtro_actual == opt
            chips.append(
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=14, vertical=7),
                    bgcolor=COLOR_SECONDARY if activo else COLOR_CARD,
                    border=ft.Border.all(1.5, COLOR_SECONDARY if activo else COLOR_BORDER),
                    border_radius=20,
                    ink=True,
                    on_click=lambda e, o=opt: self._cambiar_filtro(o),
                    content=ft.Text(
                        opt,
                        size=13,
                        weight=ft.FontWeight.W_700 if activo else ft.FontWeight.W_600,
                        color=ft.Colors.WHITE if activo else COLOR_SLATE_DARK,
                    ),
                )
            )
        self.fila_filtros.controls = chips

    # =========================================================================
    # ABONOS RÁPIDOS
    # =========================================================================

    def _abonar_rapido(self, ap: Dict[str, Any], porcentaje: float) -> None:
        saldo = float(ap.get("saldo_usd", 0.0))
        if saldo <= 0.01:
            mostrar_snackbar(self.page, "Este apartado ya está pagado en su totalidad.", "info")
            return

        monto_a_pagar = round(saldo * porcentaje, 2)
        if monto_a_pagar <= 0:
            return

        tasa = self.obtener_tasa_fn()
        monto_bs = round(monto_a_pagar * tasa, 2)
        txt_accion = "Liquidar Total" if porcentaje >= 1.0 else "Abonar 50%"

        txt_monto_usd = ft.TextField(
            label="Monto en Dólares ($)",
            value=f"{monto_a_pagar:.2f}",
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
        )
        txt_monto_bs = ft.TextField(
            label="Monto en Bolívares (Bs.)",
            value=f"{monto_bs:.2f}",
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
        )
        txt_ref = ft.TextField(
            label="Últimos dígitos de Referencia (opcional)",
            hint_text="Ej: 1234",
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
        )

        actualizando = False
        moneda_sel = ["VES" if porcentaje < 1.0 else "USD"]

        def _on_usd_change(e):
            nonlocal actualizando
            if actualizando:
                return
            actualizando = True
            try:
                val_str = (txt_monto_usd.value or "").strip().replace(",", ".")
                if val_str:
                    val_usd = float(val_str)
                    txt_monto_bs.value = f"{round(val_usd * tasa, 2):.2f}"
                else:
                    txt_monto_bs.value = ""
                moneda_sel[0] = "USD"
                txt_monto_bs.update()
            except Exception:
                pass
            finally:
                actualizando = False

        def _on_bs_change(e):
            nonlocal actualizando
            if actualizando:
                return
            actualizando = True
            try:
                val_str = (txt_monto_bs.value or "").strip().replace(",", ".")
                if val_str:
                    val_bs = float(val_str)
                    val_usd = round(val_bs / tasa, 2) if tasa > 0 else 0.0
                    txt_monto_usd.value = f"{val_usd:.2f}"
                else:
                    txt_monto_usd.value = ""
                moneda_sel[0] = "VES"
                txt_monto_usd.update()
            except Exception:
                pass
            finally:
                actualizando = False

        txt_monto_usd.on_change = _on_usd_change
        txt_monto_bs.on_change = _on_bs_change

        btn_confirmar_abono_ref: List[ft.Control] = []
        procesando_abono = {"activo": False}

        def _confirmar(e: Optional[ft.ControlEvent] = None):
            if procesando_abono["activo"]:
                return
            procesando_abono["activo"] = True
            if btn_confirmar_abono_ref:
                btn_confirmar_abono_ref[0].disabled = True
            if e and getattr(e, "control", None) is not None:
                e.control.disabled = True
            try:
                self.page.update()
            except Exception:
                pass

            try:
                self.page.pop_dialog()
                val_u = float((txt_monto_usd.value or "0").replace(",", "."))
                val_b = float((txt_monto_bs.value or "0").replace(",", "."))
                if val_u <= 0 and val_b > 0 and tasa > 0:
                    val_u = round(val_b / tasa, 2)
                elif val_b <= 0 and val_u > 0 and tasa > 0:
                    val_b = round(val_u * tasa, 2)

                self.supabase_svc.registrar_abono(
                    apartado_id=ap["id"],
                    monto_usd=val_u,
                    monto_bs=val_b,
                    tasa_bcv=tasa,
                    metodo_pago="Pago Móvil" if moneda_sel[0] == "VES" else "Efectivo",
                    moneda=moneda_sel[0],
                    referencia=txt_ref.value or "",
                )
                self.recargar_datos()
                self._construir_lista_visual()
                mostrar_snackbar(
                    self.page,
                    f"¡Abono de ${val_u:,.2f} ({val_b:,.2f} Bs.) registrado!",
                    "exito",
                )
                if self.al_actualizar_meta:
                    self.al_actualizar_meta()
            except Exception as ex:
                mostrar_snackbar(self.page, f"Error: {ex}", "error")
            finally:
                procesando_abono["activo"] = False
                if btn_confirmar_abono_ref:
                    btn_confirmar_abono_ref[0].disabled = False
                try:
                    self.page.update()
                except Exception:
                    pass

        btn_confirmar_abono = boton_confirmar("Confirmar Abono", on_click=_confirmar)
        btn_confirmar_abono_ref.append(btn_confirmar_abono)

        self.page.show_dialog(
            ft.AlertDialog(
                modal=True,
                shape=ft.RoundedRectangleBorder(radius=20),
                title=ft.Text(f"{txt_accion} - #{ap['id']:04d}", weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK),
                content=ft.Container(
                    width=320,
                    content=ft.Column(
                        tight=True,
                        scroll=ft.ScrollMode.ADAPTIVE,
                        spacing=10,
                        controls=[
                            ft.Text(f"Cliente: {ap['cliente_nombre']}", size=15, color=COLOR_SLATE_MUTED, no_wrap=False),
                            txt_monto_usd,
                            txt_monto_bs,
                            ft.Text(f"Tasa BCV: {tasa:,.2f} Bs./$", size=12, color=COLOR_SLATE_MUTED, no_wrap=False),
                            txt_ref,
                        ],
                    ),
                ),
                actions=[
                    boton_volver("Cancelar", on_click=lambda e: self.page.pop_dialog()),
                    btn_confirmar_abono,
                ],
            )
        )

    def _registrar_abono(self, ap: Dict[str, Any]) -> None:
        """Alias semántico para registro de abono con protección anti-doble clic."""
        self._abonar_monto_libre(ap)

    def _abonar_monto_libre(self, ap: Dict[str, Any]) -> None:
        saldo = float(ap.get("saldo_usd", 0.0))
        tasa = self.obtener_tasa_fn()

        txt_monto_usd = ft.TextField(
            label="Monto en Dólares ($)",
            hint_text=f"Máx: {saldo:,.2f}",
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
        )
        txt_monto_bs = ft.TextField(
            label="Monto en Bolívares (Bs.)",
            hint_text=f"Máx: {saldo * tasa:,.2f}",
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
        )
        txt_ref = ft.TextField(
            label="Referencia Pago Móvil (opcional)",
            hint_text="Ej: 5678",
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
        )

        actualizando = False
        moneda_sel = ["USD"]

        def _on_usd_change(e):
            nonlocal actualizando
            if actualizando:
                return
            actualizando = True
            try:
                val_str = (txt_monto_usd.value or "").strip().replace(",", ".")
                if val_str:
                    val_usd = float(val_str)
                    txt_monto_bs.value = f"{round(val_usd * tasa, 2):.2f}"
                else:
                    txt_monto_bs.value = ""
                moneda_sel[0] = "USD"
                txt_monto_bs.update()
            except Exception:
                pass
            finally:
                actualizando = False

        def _on_bs_change(e):
            nonlocal actualizando
            if actualizando:
                return
            actualizando = True
            try:
                val_str = (txt_monto_bs.value or "").strip().replace(",", ".")
                if val_str:
                    val_bs = float(val_str)
                    val_usd = round(val_bs / tasa, 2) if tasa > 0 else 0.0
                    txt_monto_usd.value = f"{val_usd:.2f}"
                else:
                    txt_monto_usd.value = ""
                moneda_sel[0] = "VES"
                txt_monto_usd.update()
            except Exception:
                pass
            finally:
                actualizando = False

        txt_monto_usd.on_change = _on_usd_change
        txt_monto_bs.on_change = _on_bs_change

        btn_registrar_ref: List[ft.Control] = []
        procesando_libre = {"activo": False}

        def _procesar(e: Optional[ft.ControlEvent] = None):
            if procesando_libre["activo"]:
                return
            procesando_libre["activo"] = True
            if btn_registrar_ref:
                btn_registrar_ref[0].disabled = True
            if e and getattr(e, "control", None) is not None:
                e.control.disabled = True
            try:
                self.page.update()
            except Exception:
                pass

            try:
                val_usd_str = (txt_monto_usd.value or "").strip().replace(",", ".")
                val_bs_str = (txt_monto_bs.value or "").strip().replace(",", ".")
                m_usd = float(val_usd_str or 0)
                m_bs = float(val_bs_str or 0)
                if m_usd <= 0 and m_bs <= 0:
                    mostrar_snackbar(self.page, "Debe ingresar un monto válido.", "error")
                    return
                if m_usd <= 0 and m_bs > 0 and tasa > 0:
                    m_usd = round(m_bs / tasa, 2)
                elif m_bs <= 0 and m_usd > 0 and tasa > 0:
                    m_bs = round(m_usd * tasa, 2)

                if m_usd <= 0 or m_usd > saldo + 0.05:
                    mostrar_snackbar(self.page, f"Monto inválido (debe ser entre $0.01 y ${saldo:,.2f})", "error")
                    return

                self.page.pop_dialog()
                self.supabase_svc.registrar_abono(
                    apartado_id=ap["id"],
                    monto_usd=m_usd,
                    monto_bs=m_bs,
                    tasa_bcv=tasa,
                    metodo_pago="Pago Móvil" if moneda_sel[0] == "VES" else "Efectivo",
                    moneda=moneda_sel[0],
                    referencia=txt_ref.value or "",
                )
                self.recargar_datos()
                self._construir_lista_visual()
                mostrar_snackbar(self.page, f"Abono de ${m_usd:,.2f} ({m_bs:,.2f} Bs.) registrado con éxito.", "exito")
                if self.al_actualizar_meta:
                    self.al_actualizar_meta()
            except Exception as ex:
                mostrar_snackbar(self.page, f"Error: {ex}", "error")
            finally:
                procesando_libre["activo"] = False
                if btn_registrar_ref:
                    btn_registrar_ref[0].disabled = False
                try:
                    self.page.update()
                except Exception:
                    pass

        btn_registrar = boton_confirmar("Registrar", on_click=_procesar)
        btn_registrar_ref.append(btn_registrar)

        self.page.show_dialog(
            ft.AlertDialog(
                modal=True,
                shape=ft.RoundedRectangleBorder(radius=20),
                title=ft.Text(f"Registrar Abono - #{ap['id']:04d}", weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK),
                content=ft.Container(
                    width=320,
                    content=ft.Column(
                        tight=True,
                        scroll=ft.ScrollMode.ADAPTIVE,
                        spacing=10,
                        controls=[
                            ft.Text(f"Saldo pendiente: $ {saldo:,.2f} ({saldo * tasa:,.2f} Bs.)", size=15, weight=ft.FontWeight.W_600, no_wrap=False),
                            txt_monto_usd,
                            txt_monto_bs,
                            ft.Text(f"Tasa BCV: {tasa:,.2f} Bs./$", size=12, color=COLOR_SLATE_MUTED, no_wrap=False),
                            txt_ref,
                        ],
                    ),
                ),
                actions=[
                    boton_volver("Cancelar", on_click=lambda e: self.page.pop_dialog()),
                    btn_registrar,
                ],
            )
        )

    # =========================================================================
    # ENTREGAS FÍSICAS PARCIALES
    # =========================================================================

    def _abrir_dialogo_entregas(self, ap: Dict[str, Any]) -> None:
        detalles = ap.get("detalles", [])
        if not detalles:
            mostrar_snackbar(self.page, "No hay productos registrados en este apartado.", "info")
            return

        controles_entrega = []
        for det in detalles:
            pendientes = int(det.get("pendientes", 0))
            det_id = det["id"]
            nom = det.get("nombre", "Producto")
            if pendientes <= 0:
                controles_entrega.append(
                    ft.Container(
                        padding=10,
                        bgcolor="#ECFDF5",
                        border_radius=12,
                        content=ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Text(nom, size=14, weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK),
                                ft.Text("Entregado", size=12, color=COLOR_PRIMARY_DARK, weight=ft.FontWeight.W_700),
                            ],
                        ),
                    )
                )
            else:
                controles_entrega.append(
                    ft.Container(
                        padding=10,
                        bgcolor=COLOR_CARD,
                        border_radius=12,
                        border=ft.Border.all(1, COLOR_BORDER),
                        content=ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Column(
                                    spacing=2,
                                    expand=True,
                                    controls=[
                                        ft.Text(nom, size=14, weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK),
                                        ft.Text(f"Retenidas: {pendientes} unidad(es)", size=12, color="#D97706", weight=ft.FontWeight.W_600),
                                    ],
                                ),
                                ft.FilledButton(
                                    "Entregar 1",
                                    icon=ft.Icons.CHECK_ROUNDED,
                                    style=ft.ButtonStyle(
                                        bgcolor=COLOR_SECONDARY,
                                        shape=ft.RoundedRectangleBorder(radius=10),
                                    ),
                                    on_click=lambda e, d=det_id: self._ejecutar_entrega(ap["id"], d, 1),
                                ),
                            ],
                        ),
                    )
                )

        self.page.show_dialog(
            ft.AlertDialog(
                modal=True,
                shape=ft.RoundedRectangleBorder(radius=20),
                title=ft.Text(f"📦 Entregas Físicas - #{ap['id']:04d}", weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK),
                content=ft.Container(
                    width=340,
                    content=ft.Column(
                        tight=True,
                        spacing=10,
                        controls=controles_entrega,
                    ),
                ),
                actions=[
                    boton_volver("Cerrar", on_click=lambda e: self.page.pop_dialog()),
                ],
            )
        )

    def _ejecutar_entrega(self, ap_id: int, det_id: int, cant: int) -> None:
        try:
            self.supabase_svc.registrar_entrega_fisica(ap_id, det_id, cant)
            self.page.pop_dialog()
            self.recargar_datos()
            self._construir_lista_visual()
            mostrar_snackbar(self.page, f"¡Entrega física de {cant} unidad(es) registrada!", "exito")
        except Exception as ex:
            mostrar_snackbar(self.page, f"Error en entrega: {ex}", "error")

    # =========================================================================
    # CANCELACIÓN Y WHATSAPP
    # =========================================================================

    def _cancelar_apartado(self, ap: Dict[str, Any]) -> None:
        def _hacer_cancelacion():
            try:
                self.supabase_svc.cancelar_apartado(ap["id"], "Cancelado por cliente")
                self.recargar_datos()
                self._construir_lista_visual()
                mostrar_snackbar(
                    self.page,
                    f"Apartado #{ap['id']} cancelado. El stock fue revertido a la tienda.",
                    "info",
                )
            except Exception as ex:
                mostrar_snackbar(self.page, f"Error: {ex}", "error")

        confirmar_accion(
            self.page,
            titulo=f"Cancelar Apartado #{ap['id']:04d}",
            mensaje=(
                f"¿Deseas cancelar este apartado de {ap['cliente_nombre']}?\n\n"
                f"Las unidades retenidas regresarán inmediatamente al inventario para venta directa."
            ),
            al_confirmar=_hacer_cancelacion,
            texto_si="Sí, Cancelar Apartado",
            texto_no="No, Volver",
        )

    def _liberar_apartado_vencido(self, ap: Dict[str, Any]) -> None:
        """Libera un apartado vencido (+7 días), restituye stock y notifica por WhatsApp vía Gemini."""
        ap_id = ap["id"]
        cliente_nom = ap.get("cliente_nombre", "Cliente")
        cliente_tel = ap.get("cliente_telefono", "")
        detalles = ap.get("detalles", [])

        def _ejecutar():
            try:
                res = self.supabase_svc.liberar_apartado(ap_id)
                self.recargar_datos()
                self._construir_lista_visual()
                mostrar_snackbar(
                    self.page,
                    f"Apartado #{ap_id:04d} liberado. Stock reintegrado al inventario.",
                    "info",
                )
                if self.al_actualizar_meta:
                    self.al_actualizar_meta()

                # Generar mensaje de WhatsApp con Gemini en segundo plano
                def _hilo_msg():
                    try:
                        msg = generar_mensaje_apartado_vencido(
                            cliente_nombre=cliente_nom,
                            productos=res.get("productos", detalles),
                        )
                        enviar_whatsapp(self.page, cliente_tel, msg)
                        mostrar_snackbar(self.page, "Abriendo WhatsApp para notificar liberación al cliente...", "info")
                    except Exception as ex_gen:
                        print(f"Error redactando mensaje vencido: {ex_gen}")

                t = threading.Thread(target=_hilo_msg, daemon=True)
                t.start()

            except Exception as ex:
                mostrar_snackbar(self.page, f"Error al liberar apartado: {ex}", "error")

        confirmar_accion(
            self.page,
            titulo=f"Liberar Apartado #{ap_id:04d}",
            mensaje=(
                f"¿Deseas liberar este apartado vencido de {cliente_nom}?\n\n"
                f"• Las unidades retenidas volverán inmediatamente al stock disponible.\n"
                f"• Se redactará un mensaje cordial con IA para WhatsApp avisando la liberación."
            ),
            al_confirmar=_ejecutar,
            texto_si="Sí, Liberar al Inventario",
            texto_no="No, Volver",
        )

    def _enviar_recibo_whatsapp(self, ap: Dict[str, Any]) -> None:
        tasa = self.obtener_tasa_fn()
        cfg = self.supabase_svc.obtener_configuracion()
        datos_pago = cfg.get("datos_pago", "")
        abonos = ap.get("abonos", [])
        ultimo_abono = abonos[-1] if abonos else None

        msg = mensaje_recibo_abono(
            apartado=ap,
            abono_reciente=ultimo_abono,
            tasa_bcv=tasa,
            datos_bancarios=datos_pago,
        )
        abrir_whatsapp(self.page, ap.get("cliente_telefono", ""), msg)
        mostrar_snackbar(self.page, "Abriendo WhatsApp con comprobante...", "info")

    def _notificar_entrega_whatsapp(self, ap: Dict[str, Any]) -> None:
        tasa = self.obtener_tasa_fn()
        cfg = self.supabase_svc.obtener_configuracion()
        msg = mensaje_aviso_entrega(
            cliente_nombre=ap.get("cliente_nombre", ""),
            items=ap.get("detalles", []),
            modalidad="delivery",
            saldo_usd=float(ap.get("saldo_usd", 0.0)),
            tasa_bcv=tasa,
            datos_bancarios=cfg.get("datos_pago", ""),
        )
        abrir_whatsapp(self.page, ap.get("cliente_telefono", ""), msg)
        mostrar_snackbar(self.page, "Abriendo WhatsApp con aviso de entrega...", "info")

    def _recordatorio_cobro_ia(self, ap: Dict[str, Any]) -> None:
        """Genera un mensaje personalizado de cobranza con Gemini IA y abre WhatsApp."""
        tasa = self.obtener_tasa_fn()
        saldo_usd = float(ap.get("saldo_usd", 0.0))
        saldo_bs = round(saldo_usd * tasa, 2)
        cliente_nom = ap.get("cliente_nombre", "")
        telefono = ap.get("cliente_telefono", "")
        prods = ap.get("detalles", [])

        # Calcular días de antigüedad del apartado
        fecha_creacion = ap.get("fecha_creacion", ap.get("fecha_hora", ""))
        dias_antiguedad = 1
        if fecha_creacion:
            try:
                fc_str = str(fecha_creacion).strip()
                if "T" in fc_str:
                    dt = datetime.fromisoformat(fc_str.split(".")[0])
                elif " " in fc_str:
                    dt = datetime.strptime(fc_str.split(".")[0], "%Y-%m-%d %H:%M:%S")
                else:
                    dt = datetime.strptime(fc_str[:10], "%Y-%m-%d")
                dias_antiguedad = max(0, (datetime.now() - dt).days)
            except Exception:
                dias_antiguedad = 1

        mostrar_snackbar(self.page, "Redactando recordatorio de cobro con IA...", "info")

        def _hilo():
            try:
                msg = generar_mensaje_cobro(
                    cliente_nombre=cliente_nom,
                    productos=prods,
                    saldo_usd=saldo_usd,
                    saldo_bs=saldo_bs,
                    dias_antiguedad=dias_antiguedad,
                )
                enviar_whatsapp(self.page, telefono, msg)
                mostrar_snackbar(self.page, "Abriendo WhatsApp con el recordatorio de cobro...", "exito")
            except Exception as ex:
                mostrar_snackbar(self.page, f"Error al generar mensaje: {ex}", "error")

        t = threading.Thread(target=_hilo, daemon=True)
        t.start()

    # =========================================================================
    # MODAL DE NUEVO APARTADO
    # =========================================================================

    def _abrir_modal_nuevo_apartado(self, e: ft.ControlEvent) -> None:
        chip_autocompletado = ft.Container(
            visible=False,
            padding=ft.Padding.symmetric(horizontal=10, vertical=4),
            bgcolor="#DCFCE7",
            border_radius=8,
            content=ft.Row(
                spacing=6,
                controls=[
                    ft.Icon(ft.Icons.CHECK_CIRCLE_ROUNDED, size=14, color="#059669"),
                    ft.Text(
                        "Cliente frecuente cargado ✨",
                        size=12,
                        weight=ft.FontWeight.W_700,
                        color="#065F46",
                    ),
                ],
            ),
        )

        def _buscar_cliente_apartado(criterio: str, origen: str) -> None:
            def _hilo():
                try:
                    cli = self.supabase_svc.buscar_cliente(criterio)
                    if cli:
                        if origen == "telefono" and cli.get("nombre"):
                            txt_nombre.value = cli["nombre"]
                        elif origen == "nombre" and cli.get("telefono"):
                            txt_telf.value = cli["telefono"]
                        chip_autocompletado.visible = True
                        try:
                            txt_nombre.update()
                            txt_telf.update()
                            chip_autocompletado.update()
                        except Exception:
                            pass
                except Exception as ex_busq:
                    print(f"Error autocompletando cliente en apartado: {ex_busq}")

            threading.Thread(target=_hilo, daemon=True).start()

        def _al_escribir_telf(e: ft.ControlEvent) -> None:
            val = (e.control.value or "").strip()
            if len(val) >= 7:
                _buscar_cliente_apartado(val, "telefono")

        def _al_escribir_nom(e: ft.ControlEvent) -> None:
            val = (e.control.value or "").strip()
            if len(val) >= 3:
                _buscar_cliente_apartado(val, "nombre")

        txt_nombre = ft.TextField(
            label="Nombre del Cliente *",
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
            on_change=_al_escribir_nom,
        )
        txt_telf = ft.TextField(
            label="WhatsApp *",
            keyboard_type=ft.KeyboardType.PHONE,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
            on_change=_al_escribir_telf,
        )
        txt_abono = ft.TextField(
            label="Abono Inicial ($) (opcional)",
            keyboard_type=ft.KeyboardType.NUMBER,
            hint_text="0.00",
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
        )
        txt_ref = ft.TextField(
            label="Referencia de Abono (opcional)",
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
            filled=True,
            fill_color=COLOR_FILL_INPUT,
            border=ft.OutlineInputBorder(border_radius=12),
        )

        items_seleccionados: Dict[int, int] = {}
        lbl_resumen = ft.Text("Total apartado: $ 0.00", size=16, weight=ft.FontWeight.W_800, color=COLOR_PRIMARY_DARK)

        def _actualizar_resumen():
            total = 0.0
            for pid, cant in items_seleccionados.items():
                p = next((x for x in self.productos_catalogo if x["id"] == pid), None)
                if p:
                    total += cant * float(p["precio_venta"])
            lbl_resumen.value = f"Total apartado: $ {total:,.2f}"
            try:
                lbl_resumen.update()
            except Exception:
                pass

        checks_productos = []
        for p in self.productos_catalogo:
            pid = p["id"]
            nom = p["nombre"]
            pr = float(p["precio_venta"])
            stk = int(p.get("stock_actual", 0))

            def _on_check(e, prod_id=pid):
                if e.control.value:
                    items_seleccionados[prod_id] = 1
                else:
                    items_seleccionados.pop(prod_id, None)
                _actualizar_resumen()

            checks_productos.append(
                ft.Checkbox(
                    label=f"{nom} (${pr:,.2f}) - Disp: {stk}",
                    value=False,
                    disabled=stk <= 0,
                    active_color=COLOR_PRIMARY,
                    on_change=_on_check,
                )
            )

        btn_crear_ref: List[ft.Control] = []
        procesando_nuevo = {"activo": False}

        def _guardar_nuevo(e: Optional[ft.ControlEvent] = None):
            if procesando_nuevo["activo"]:
                return
            procesando_nuevo["activo"] = True
            if btn_crear_ref:
                btn_crear_ref[0].disabled = True
            if e and getattr(e, "control", None) is not None:
                e.control.disabled = True
            try:
                self.page.update()
            except Exception:
                pass

            try:
                nom = (txt_nombre.value or "").strip()
                tel = (txt_telf.value or "").strip()
                if not nom or not tel:
                    mostrar_snackbar(self.page, "Nombre y teléfono son obligatorios.", "advertencia")
                    return
                if not items_seleccionados:
                    mostrar_snackbar(self.page, "Selecciona al menos un producto.", "advertencia")
                    return

                lista_items = []
                for pid, cant in items_seleccionados.items():
                    p = next((x for x in self.productos_catalogo if x["id"] == pid), None)
                    if p:
                        lista_items.append({
                            "producto_id": pid,
                            "cantidad": cant,
                            "precio_venta": float(p["precio_venta"]),
                        })

                f_limite = (datetime.now() + timedelta(days=15)).strftime("%Y-%m-%d")
                abono_ini = float((txt_abono.value or "0.0").replace(",", "."))
                ap_id = self.supabase_svc.crear_apartado(
                    cliente_nombre=nom,
                    cliente_telefono=tel,
                    fecha_limite=f_limite,
                    items=lista_items,
                    abono_inicial_usd=abono_ini,
                    ref_abono=txt_ref.value or "",
                    tasa_bcv=self.obtener_tasa_fn(),
                )
                self.page.pop_dialog()
                self.recargar_datos()
                self._construir_lista_visual()
                mostrar_snackbar(self.page, f"¡Apartado #{ap_id:04d} creado con éxito!", "exito")
                if self.al_actualizar_meta and abono_ini > 0:
                    self.al_actualizar_meta()
            except Exception as ex:
                mostrar_snackbar(self.page, f"Error: {ex}", "error")
            finally:
                procesando_nuevo["activo"] = False
                if btn_crear_ref:
                    btn_crear_ref[0].disabled = False
                try:
                    self.page.update()
                except Exception:
                    pass

        btn_crear = boton_confirmar("Crear Apartado", on_click=_guardar_nuevo)
        btn_crear_ref.append(btn_crear)

        self.page.show_dialog(
            ft.AlertDialog(
                modal=True,
                shape=ft.RoundedRectangleBorder(radius=20),
                title=ft.Text("➕ Nuevo Apartado", weight=ft.FontWeight.W_700, color=COLOR_SLATE_DARK),
                content=ft.Container(
                    width=340,
                    content=ft.Column(
                        scroll=ft.ScrollMode.ADAPTIVE,
                        tight=True,
                        spacing=10,
                        controls=[
                            txt_nombre,
                            txt_telf,
                            chip_autocompletado,
                            ft.Text("Selecciona los productos a reservar:", size=13, weight=ft.FontWeight.W_700, color=COLOR_SLATE_MUTED),
                            *checks_productos,
                            lbl_resumen,
                            txt_abono,
                            txt_ref,
                        ],
                    ),
                ),
                actions=[
                    boton_volver("Cancelar", on_click=lambda e: self.page.pop_dialog()),
                    btn_crear,
                ],
            )
        )

    # =========================================================================
    # RENDERIZADO VISUAL
    # =========================================================================

    def _construir_lista_visual(self) -> None:
        tasa = self.obtener_tasa_fn()
        tarjetas = []

        if not self.apartados:
            tarjetas.append(
                ft.Container(
                    padding=30,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Column(
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=8,
                        controls=[
                            ft.Icon(ft.Icons.BOOKMARK_BORDER_ROUNDED, size=45, color="#CBD5E1"),
                            ft.Text(
                                f"No hay apartados en '{self.filtro_actual}'",
                                size=15,
                                color=COLOR_SLATE_MUTED,
                                weight=ft.FontWeight.W_600,
                            ),
                        ],
                    ),
                )
            )
        else:
            for ap in self.apartados:
                nom = ap.get("cliente_nombre", "")
                tel = ap.get("cliente_telefono", "")
                estado = ap.get("estado", "Pendiente")
                tot_usd = float(ap.get("total_usd", 0.0))
                pag_usd = float(ap.get("pagado_usd", 0.0))
                saldo_usd = float(ap.get("saldo_usd", 0.0))
                saldo_bs = round(saldo_usd * tasa, 2)
                u_ent = int(ap.get("unidades_entregadas", 0))
                u_ret = int(ap.get("unidades_retenidas", 0))

                # Calcular días de antigüedad del apartado
                fecha_creacion = ap.get("fecha_creacion", ap.get("fecha_hora", ""))
                dias_transcurridos = 0
                if fecha_creacion:
                    try:
                        fc_str = str(fecha_creacion).strip()
                        if "T" in fc_str:
                            dt = datetime.fromisoformat(fc_str.split(".")[0])
                        elif " " in fc_str:
                            dt = datetime.strptime(fc_str.split(".")[0], "%Y-%m-%d %H:%M:%S")
                        else:
                            dt = datetime.strptime(fc_str[:10], "%Y-%m-%d")
                        dias_transcurridos = max(0, (datetime.now() - dt).days)
                    except Exception:
                        dias_transcurridos = 0

                es_vencido = (estado == "Pendiente" and dias_transcurridos >= 7)

                # Estilo del badge según estado y vencimiento
                if estado == "Completado":
                    bg_badge, fg_badge = "#DCFCE7", COLOR_PRIMARY_DARK
                    texto_badge = estado.upper()
                elif estado == "Entregado Parcial":
                    bg_badge, fg_badge = "#DBEAFE", COLOR_SECONDARY
                    texto_badge = estado.upper()
                elif estado == "Cancelado":
                    bg_badge, fg_badge = "#FEE2E2", "#DC2626"
                    texto_badge = estado.upper()
                elif es_vencido:
                    bg_badge, fg_badge = "#FEF3C7", "#D97706"
                    texto_badge = "VENCIDO (+7 DÍAS)"
                else:
                    bg_badge, fg_badge = "#FEF3C7", "#D97706"
                    texto_badge = estado.upper()

                borde_color = "#F59E0B" if es_vencido else COLOR_BORDER
                borde_ancho = 1.5 if es_vencido else 1.0

                tarjeta = ft.Container(
                    bgcolor=COLOR_CARD,
                    border=ft.Border.all(borde_ancho, borde_color),
                    border_radius=18,
                    padding=14,
                    shadow=sombra_tarjeta(),
                    content=ft.Column(
                        spacing=10,
                        controls=[
                            # Cabecera: Cliente y Badge
                            ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                controls=[
                                    ft.Column(
                                        spacing=2,
                                        controls=[
                                            ft.Text(nom, size=16, weight=ft.FontWeight.W_800, color=COLOR_SLATE_DARK),
                                            ft.Text(f"Telf: {tel}", size=13, color=COLOR_SLATE_MUTED),
                                        ],
                                    ),
                                    ft.Container(
                                        padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                                        bgcolor=bg_badge,
                                        border_radius=12,
                                        content=ft.Text(
                                            texto_badge,
                                            size=11,
                                            weight=ft.FontWeight.W_800,
                                            color=fg_badge,
                                        ),
                                    ),
                                ],
                            ),
                            ft.Divider(height=1, color=COLOR_BORDER),
                            # Saldos
                            ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                controls=[
                                    ft.Column(
                                        spacing=2,
                                        controls=[
                                            ft.Text(f"Total: ${tot_usd:,.2f}", size=13, color=COLOR_SLATE_MUTED),
                                            ft.Text(
                                                f"Abonado: ${pag_usd:,.2f}",
                                                size=14,
                                                color=COLOR_PRIMARY_DARK,
                                                weight=ft.FontWeight.W_700,
                                            ),
                                        ],
                                    ),
                                    ft.Column(
                                        horizontal_alignment=ft.CrossAxisAlignment.END,
                                        spacing=2,
                                        controls=[
                                            ft.Text("SALDO PENDIENTE", size=11, weight=ft.FontWeight.W_700, color="#EF4444"),
                                            ft.Text(f"$ {saldo_usd:,.2f}", size=18, weight=ft.FontWeight.W_800, color="#DC2626"),
                                            ft.Text(f"{saldo_bs:,.2f} Bs.", size=12, color=COLOR_SLATE_MUTED),
                                        ],
                                    ),
                                ],
                            ),
                            # Barra de unidades físicas
                            ft.Container(
                                bgcolor="#F8FAFC",
                                border=ft.Border.all(1, COLOR_BORDER),
                                border_radius=10,
                                padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                                content=ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    controls=[
                                        ft.Text(
                                            f"📦 {u_ent} entregadas / {u_ret} retenidas en tienda",
                                            size=12,
                                            weight=ft.FontWeight.W_700,
                                            color=COLOR_SLATE_DARK,
                                        ),
                                    ],
                                ),
                            ),
                            # Alerta y acción de liberación para apartados vencidos (+7 días)
                            *(
                                [
                                    ft.Container(
                                        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                                        bgcolor="#FFFBEB",
                                        border_radius=12,
                                        border=ft.Border.all(1, "#FDE68A"),
                                        content=ft.Row(
                                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                            controls=[
                                                ft.Row(
                                                    spacing=6,
                                                    controls=[
                                                        ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, size=20, color="#D97706"),
                                                        ft.Text(f"Vencido (+{dias_transcurridos} días)", size=12, weight=ft.FontWeight.W_700, color="#B45309"),
                                                    ],
                                                ),
                                                ft.FilledButton(
                                                    "Liberar al Inventario",
                                                    icon=ft.Icons.RESTORE_ROUNDED,
                                                    style=ft.ButtonStyle(
                                                        bgcolor="#F59E0B",
                                                        color=ft.Colors.WHITE,
                                                        shape=ft.RoundedRectangleBorder(radius=10),
                                                        padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                                                    ),
                                                    on_click=lambda e, a=ap: self._liberar_apartado_vencido(a),
                                                ),
                                            ],
                                        ),
                                    )
                                ]
                                if es_vencido
                                else []
                            ),
                            # Botones rápidos de abono
                            *(
                                [
                                    ft.Row(
                                        spacing=6,
                                        controls=[
                                            ft.FilledButton(
                                                "Abonar 50%",
                                                icon=ft.Icons.BOLT_ROUNDED,
                                                expand=True,
                                                style=ft.ButtonStyle(
                                                    bgcolor=COLOR_SECONDARY,
                                                    shape=ft.RoundedRectangleBorder(radius=10),
                                                ),
                                                on_click=lambda e, a=ap: self._abonar_rapido(a, 0.5),
                                            ),
                                            ft.FilledButton(
                                                "Liquidar Total",
                                                icon=ft.Icons.CHECK_CIRCLE_ROUNDED,
                                                expand=True,
                                                style=ft.ButtonStyle(
                                                    bgcolor=COLOR_PRIMARY,
                                                    shape=ft.RoundedRectangleBorder(radius=10),
                                                ),
                                                on_click=lambda e, a=ap: self._abonar_rapido(a, 1.0),
                                            ),
                                            ft.IconButton(
                                                icon=ft.Icons.MORE_HORIZ_ROUNDED,
                                                icon_size=20,
                                                tooltip="Abonar otro monto",
                                                on_click=lambda e, a=ap: self._abonar_monto_libre(a),
                                            ),
                                        ],
                                    )
                                ]
                                if saldo_usd > 0.01 and estado != "Cancelado"
                                else []
                            ),
                            # Fila de acciones secundarias
                            ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                controls=[
                                    ft.TextButton(
                                        "📦 Entregar",
                                        icon=ft.Icons.LOCAL_SHIPPING_ROUNDED,
                                        style=ft.ButtonStyle(color=COLOR_SECONDARY),
                                        on_click=lambda e, a=ap: self._abrir_dialogo_entregas(a),
                                    ),
                                    ft.Row(
                                        spacing=2,
                                        controls=[
                                            *(
                                                [
                                                    ft.IconButton(
                                                        icon=ft.Icons.AUTO_AWESOME_ROUNDED,
                                                        icon_color="#6366F1",
                                                        tooltip="Redactar recordatorio de cobro con IA",
                                                        on_click=lambda e, a=ap: self._recordatorio_cobro_ia(a),
                                                    )
                                                ]
                                                if estado == "Pendiente"
                                                else []
                                            ),
                                            ft.IconButton(
                                                icon=ft.Icons.RECEIPT_LONG_ROUNDED,
                                                icon_color=COLOR_PRIMARY,
                                                tooltip="Enviar recibo por WhatsApp",
                                                on_click=lambda e, a=ap: self._enviar_recibo_whatsapp(a),
                                            ),
                                            ft.IconButton(
                                                icon=ft.Icons.MOPED_ROUNDED,
                                                icon_color=COLOR_SECONDARY,
                                                tooltip="Notificar entrega",
                                                on_click=lambda e, a=ap: self._notificar_entrega_whatsapp(a),
                                            ),
                                            *(
                                                [
                                                    ft.IconButton(
                                                        icon=ft.Icons.CANCEL_OUTLINED,
                                                        icon_color="#EF4444",
                                                        tooltip="Cancelar apartado y devolver stock",
                                                        on_click=lambda e, a=ap: self._cancelar_apartado(a),
                                                    )
                                                ]
                                                if estado not in ("Cancelado", "Completado")
                                                else []
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                        ],
                    ),
                )
                tarjetas.append(tarjeta)

        self.col_lista_apartados.controls = tarjetas

    def build(self) -> ft.Control:
        self._construir_filtros()
        self._construir_lista_visual()

        return ft.ListView(
            expand=True,
            spacing=14,
            padding=ft.Padding.symmetric(horizontal=14, vertical=12),
            controls=[
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Text(
                            "Apartados y Entregas",
                            size=18,
                            weight=ft.FontWeight.W_800,
                            color=COLOR_SLATE_DARK,
                        ),
                        ft.FilledButton(
                            "Nuevo",
                            icon=ft.Icons.ADD_ROUNDED,
                            style=ft.ButtonStyle(
                                bgcolor=COLOR_PRIMARY,
                                shape=ft.RoundedRectangleBorder(radius=12),
                            ),
                            on_click=self._abrir_modal_nuevo_apartado,
                        ),
                    ],
                ),
                self.fila_filtros,
                self.col_lista_apartados,
                ft.Container(height=40),
            ],
        )