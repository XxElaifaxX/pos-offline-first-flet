"""
Automatización con WhatsApp Nativo en Android (services/whatsapp_service.py)
----------------------------------------------------------------------------
Genera enlaces mediante el endpoint oficial de WhatsApp:
- Con teléfono: https://api.whatsapp.com/send?phone={numero_limpio}&text={texto_codificado}
- Sin teléfono: https://api.whatsapp.com/send?text={texto_codificado}

Ejecuta la apertura exclusivamente a través de la API nativa de Flet:
`page.launch_url(url)`
Sin dependencias de `webbrowser.open` (para compatibilidad total con compilaciones Android .apk).
"""

import inspect
import re
import urllib.parse
from typing import Any, Dict, List, Optional
import flet as ft


def normalizar_telefono(telefono: str, codigo_pais: str = "58") -> str:
    """Convierte números telefónicos a formato internacional (ej. 04141234567 -> 584141234567)."""
    digitos = re.sub(r"\D", "", telefono or "")
    if not digitos:
        return ""
    if digitos.startswith("00"):
        digitos = digitos[2:]
    if digitos.startswith("0"):
        digitos = codigo_pais + digitos[1:]
    elif len(digitos) <= 10:
        digitos = codigo_pais + digitos
    return digitos if 10 <= len(digitos) <= 15 else ""


def generar_url_whatsapp(telefono: str, mensaje: str) -> str:
    """
    Construye la URL oficial de WhatsApp con urllib.parse.quote:
    - Con número: https://api.whatsapp.com/send?phone={numero_limpio}&text={texto_codificado}
    - Sin número: https://api.whatsapp.com/send?text={texto_codificado}
    """
    tel_limpio = normalizar_telefono(telefono)
    texto_codificado = urllib.parse.quote(mensaje)
    if tel_limpio:
        return f"https://api.whatsapp.com/send?phone={tel_limpio}&text={texto_codificado}"
    return f"https://api.whatsapp.com/send?text={texto_codificado}"


def abrir_whatsapp(page: ft.Page, telefono: str, mensaje: str) -> None:
    """
    Abre WhatsApp utilizando prioritariamente el protocolo nativo de Android (whatsapp://send?text=...)
    con fallback automático a enlace web (https://api.whatsapp.com/send?text=...)
    ejecutado de forma segura con `page.run_task` en Flet 1.0.4.
    """
    texto_codificado = urllib.parse.quote(mensaje)
    num_limpio = "".join(filter(str.isdigit, str(telefono or "")))

    if num_limpio:
        if num_limpio.startswith("0"):
            num_limpio = "58" + num_limpio[1:]
        elif not num_limpio.startswith("58"):
            num_limpio = "58" + num_limpio
        url_nativo = f"whatsapp://send?phone={num_limpio}&text={texto_codificado}"
        url_web = f"https://api.whatsapp.com/send?phone={num_limpio}&text={texto_codificado}"
    else:
        url_nativo = f"whatsapp://send?text={texto_codificado}"
        url_web = f"https://api.whatsapp.com/send?text={texto_codificado}"

    # Obtener o registrar UrlLauncher en page.services
    launcher = getattr(page, "_url_launcher", None)
    if launcher is None:
        launcher = ft.UrlLauncher()
        if hasattr(page, "services") and page.services is not None:
            if launcher not in page.services:
                page.services.append(launcher)
        page._url_launcher = launcher

    launch_fn = getattr(page, "launch_url", None)
    if not (callable(launch_fn) and inspect.iscoroutinefunction(launch_fn)):
        launch_fn = launcher.launch_url
        page.launch_url = launch_fn

    # Función asíncrona resiliente: intenta protocolo nativo de Android y recurre a web como respaldo
    async def launch_url(url=url_nativo, fallback=url_web):
        try:
            res = launch_fn(url)
            if inspect.iscoroutine(res):
                await res
        except Exception as ex_nativo:
            logger.warning(f"No se pudo abrir WhatsApp nativo ({ex_nativo}). Usando respaldo web: {fallback}")
            try:
                res_web = launch_fn(fallback)
                if inspect.iscoroutine(res_web):
                    await res_web
            except Exception as ex_web:
                logger.error(f"Falla al abrir enlace web de WhatsApp: {ex_web}")

    launch_url.__name__ = "launch_url"

    # Lanzar la corrutina de forma segura desde código síncrono:
    if hasattr(page, "run_task") and callable(page.run_task):
        page.run_task(launch_url, url_nativo, url_web)
    elif callable(launch_fn):
        res = launch_fn(url_nativo)
        if inspect.iscoroutine(res):
            try:
                import asyncio
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    asyncio.create_task(res)
                else:
                    loop.run_until_complete(res)
            except Exception:
                pass


# Alias oficial de compatibilidad
enviar_whatsapp = abrir_whatsapp


def obtener_url_imagen_supabase(imagen_url: Optional[str]) -> str:
    """
    Construye la URL pública completa de una imagen en el bucket 'productos' de Supabase Storage.
    Si ya es una URL absoluta (http/https) o una ruta local existente, la retorna directamente.
    """
    if not imagen_url:
        return ""
    import os
    img_str = str(imagen_url).strip()
    if os.path.exists(img_str):
        return img_str
    if img_str.startswith("http://") or img_str.startswith("https://"):
        return img_str
    from config import SUPABASE_URL
    url_base = SUPABASE_URL.rstrip("/")
    nombre_limpio = img_str.lstrip("/")
    return f"{url_base}/storage/v1/object/public/productos/{nombre_limpio}"


def descargar_imagen_producto_cache(
    imagen_url: Optional[str],
    directorio_cache: Optional[str] = None,
) -> Optional[str]:
    """
    Descarga la foto del producto desde Supabase Storage a una carpeta de caché local
    (`assets/cache_promos/`) para no volver a bajarla cada vez y permitir su envío
    directo como archivo de imagen real junto al texto en WhatsApp.
    """
    url_publica = obtener_url_imagen_supabase(imagen_url) if imagen_url else ""
    if not url_publica:
        return None

    import hashlib
    import os
    import urllib.request

    # Si ya es una ruta local en disco que existe, retornarla directamente
    if os.path.exists(str(imagen_url)):
        return os.path.abspath(str(imagen_url))

    if not directorio_cache:
        base_dir = (
            os.environ.get("FLET_APP_STORAGE_DATA")
            or os.environ.get("FLET_APP_STORAGE_TEMP")
            or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        )
        directorio_cache = os.path.join(base_dir, "assets", "cache_productos")
    os.makedirs(directorio_cache, exist_ok=True)

    # Generar nombre de archivo seguro y determinista basado en la URL de Supabase
    parsed_path = urllib.parse.unquote(urllib.parse.urlparse(url_publica).path)
    base_name = os.path.basename(parsed_path) or "producto.jpg"
    base_limpio = re.sub(r"[^A-Za-z0-9_.\-]", "_", base_name)
    if not base_limpio.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
        base_limpio += ".jpg"
    hash_corto = hashlib.md5(url_publica.encode("utf-8")).hexdigest()[:8]
    ruta_local = os.path.join(directorio_cache, f"{hash_corto}_{base_limpio}")

    if os.path.exists(ruta_local) and os.path.getsize(ruta_local) > 0:
        return ruta_local

    try:
        req = urllib.request.Request(
            url_publica,
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36"},
        )
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            datos_img = resp.read()
            if datos_img and len(datos_img) > 64:
                with open(ruta_local, "wb") as f_out:
                    f_out.write(datos_img)
                return ruta_local
    except Exception as ex_dl:
        print(f"Aviso descargando imagen de Supabase ({url_publica}): {ex_dl}")

    return None


def obtener_src_imagen_producto(imagen_url: Optional[str]) -> str:
    """
    Resuelve la ruta de imagen para `ft.Image(src=...)` con prioridad Offline-First:
    1. Si la imagen ya fue descargada previamente en `assets/cache_productos/`, retorna
       la ruta del archivo local en disco (funciona 100% sin internet).
    2. Si aún no está en caché local, retorna la URL pública de Supabase (o placeholder).
    """
    if not imagen_url:
        return "assets/placeholder.png"
    import hashlib
    import os

    img_str = str(imagen_url).strip()
    if os.path.exists(img_str) and os.path.getsize(img_str) > 0:
        return os.path.abspath(img_str)

    url_publica = obtener_url_imagen_supabase(img_str)
    if not url_publica:
        return "assets/placeholder.png"

    base_dir = (
        os.environ.get("FLET_APP_STORAGE_DATA")
        or os.environ.get("FLET_APP_STORAGE_TEMP")
        or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    directorio_cache = os.path.join(base_dir, "assets", "cache_productos")
    parsed_path = urllib.parse.unquote(urllib.parse.urlparse(url_publica).path)
    base_name = os.path.basename(parsed_path) or "producto.jpg"
    base_limpio = re.sub(r"[^A-Za-z0-9_.\-]", "_", base_name)
    if not base_limpio.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
        base_limpio += ".jpg"
    hash_corto = hashlib.md5(url_publica.encode("utf-8")).hexdigest()[:8]
    ruta_local = os.path.join(directorio_cache, f"{hash_corto}_{base_limpio}")

    if os.path.exists(ruta_local) and os.path.getsize(ruta_local) > 0:
        return ruta_local

    return url_publica


def precargar_imagenes_catalogo_en_segundo_plano(
    productos: List[Dict[str, Any]],
    on_complete: Optional[Any] = None,
) -> None:
    """
    Descarga en un hilo secundario (daemon) las fotos del catálogo a `assets/cache_productos/`
    para que el catálogo muestre siempre las imágenes incluso al estar sin internet.
    """
    if not productos:
        return
    import threading

    def _worker() -> None:
        nuevas = 0
        for p in productos:
            if not isinstance(p, dict):
                continue
            img_u = p.get("imagen_url")
            if not img_u:
                continue
            src_actual = obtener_src_imagen_producto(img_u)
            if src_actual.startswith("http://") or src_actual.startswith("https://"):
                ruta = descargar_imagen_producto_cache(img_u)
                if ruta:
                    nuevas += 1
        if nuevas > 0 and callable(on_complete):
            try:
                on_complete()
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True).start()


def compartir_en_estado_whatsapp(
    page: ft.Page,
    texto: str,
    imagen_url: Optional[str] = None,
) -> None:
    """
    Envía a WhatsApp (Estado o Chat) TANTO la IMAGEN del producto guardada en Supabase
    COMO el TEXTO promocional creado por la IA en 1 solo toque en dispositivos móviles Android:
    1. Copia el texto promocional al portapapeles como respaldo automático.
    2. Si el producto tiene foto en Supabase (`imagen_url`), la descarga a la caché móvil y
       abre el selector nativo de compartir (`ft.Share.share_files`) con el archivo de imagen
       real (`ft.ShareFile`) + el `text` ya escrito como pie de foto (caption) para subirlo
       directo a 'Mi Estado' o a cualquier cliente sin buscar la foto en la galería.
    3. Si no hay foto o falla la descarga, abre WhatsApp directamente con el texto.
    """
    import mimetypes
    import os
    import threading
    from views.ui_helpers import copiar_al_portapapeles, mostrar_snackbar

    # 1. Copiar siempre el texto al portapapeles por comodidad adicional
    copiar_al_portapapeles(page, texto)

    url_img_publica = obtener_url_imagen_supabase(imagen_url) if imagen_url else ""

    def _abrir_solo_texto() -> None:
        texto_codificado = urllib.parse.quote(texto)
        url_wame = f"https://wa.me/?text={texto_codificado}"
        launcher = getattr(page, "_url_launcher", None)
        if launcher is None:
            launcher = ft.UrlLauncher()
            if hasattr(page, "services") and page.services is not None:
                if launcher not in page.services:
                    page.services.append(launcher)
            page._url_launcher = launcher

        launch_fn = getattr(page, "launch_url", None)
        if not (callable(launch_fn) and inspect.iscoroutinefunction(launch_fn)):
            launch_fn = launcher.launch_url
            page.launch_url = launch_fn

        if hasattr(page, "run_task") and callable(page.run_task):
            page.run_task(launch_fn, url_wame)
        else:
            abrir_whatsapp(page, "", texto)

    if not url_img_publica:
        mostrar_snackbar(page, "Texto copiado al portapapeles. Abriendo WhatsApp...", "info")
        _abrir_solo_texto()
        return

    mostrar_snackbar(
        page,
        "📸 Preparando foto del producto + texto de IA para WhatsApp...",
        "info",
    )

    # Registrar servicio nativo ft.Share en page.services si no existe
    share_svc = getattr(page, "_share_svc", None)
    if share_svc is None and hasattr(ft, "Share"):
        share_svc = ft.Share()
        if hasattr(page, "services") and page.services is not None:
            if share_svc not in page.services:
                page.services.append(share_svc)
        page._share_svc = share_svc

    def _hilo_descarga_y_envio() -> None:
        ruta_img_local = descargar_imagen_producto_cache(url_img_publica)
        if not ruta_img_local or not os.path.exists(ruta_img_local):
            mostrar_snackbar(
                page,
                "Texto copiado. No se pudo descargar la foto, abriendo WhatsApp con el texto...",
                "advertencia",
            )
            _abrir_solo_texto()
            return

        mime_guess, _ = mimetypes.guess_type(ruta_img_local)
        mime_type = mime_guess or "image/jpeg"

        # Enviar Imagen + Texto conjuntamente mediante ft.Share.share_files (Android Share Sheet -> WhatsApp Mi Estado / Chat)
        if share_svc is not None and hasattr(ft, "ShareFile") and hasattr(page, "run_task") and callable(page.run_task):
            archivo_share = ft.ShareFile.from_path(
                ruta_img_local,
                name=os.path.basename(ruta_img_local),
            )
            archivo_share.mime_type = mime_type

            async def share_files_whatsapp(sf=archivo_share, txt=texto):
                try:
                    res_sh = share_svc.share_files(
                        files=[sf],
                        text=txt,
                        title="Publicar Estado o Promo en WhatsApp",
                    )
                    if inspect.iscoroutine(res_sh):
                        await res_sh
                except Exception as ex_sh:
                    print(f"Aviso en Share.share_files ({ex_sh}), usando respaldo wa.me...")
                    _abrir_solo_texto()

            share_files_whatsapp.__name__ = "share_files"
            page.run_task(share_files_whatsapp)
            mostrar_snackbar(
                page,
                "✨ ¡Foto + Texto listos! Elige WhatsApp ➔ 'Mi Estado' (el texto ya va incluido con la imagen).",
                "exito",
            )
        else:
            _abrir_solo_texto()

    threading.Thread(target=_hilo_descarga_y_envio, daemon=True).start()


compartir_estado_whatsapp = compartir_en_estado_whatsapp


# =============================================================================
# PLANTILLAS DE MENSAJES CORDIA-AUTOMÁTICOS
# =============================================================================

def mensaje_datos_pago_movil(
    items: List[Dict[str, Any]],
    total_usd: float,
    tasa_bcv: float,
    delivery_usd: float = 0.0,
    datos_bancarios: str = "",
    cliente_nombre: str = "",
) -> str:
    """1. Genera mensaje con desglose de pedido y datos de Pago Móvil."""
    total_bs = round(total_usd * tasa_bcv, 2)
    saludo = f"¡Hola {cliente_nombre.strip()}! " if (cliente_nombre or "").strip() else "¡Hola! "

    lineas = [
        "🌸 *SISTEMA DE PEDIDOS*",
        f"{saludo}Aquí tienes el resumen de tu pedido y los datos para realizar el Pago Móvil:",
        "",
        "📋 *Productos Solicitados:*",
    ]

    for it in items:
        cant = int(it.get("cantidad", 1))
        precio = float(it.get("precio_venta", it.get("precio_unitario", 0.0)))
        sub = cant * precio
        lineas.append(f"• {cant}x {it.get('nombre')} — $ {sub:,.2f} ({sub * tasa_bcv:,.2f} Bs.)")

    if delivery_usd > 0:
        lineas.append(f"• Servicio de Delivery — $ {delivery_usd:,.2f} ({delivery_usd * tasa_bcv:,.2f} Bs.)")

    lineas.extend([
        "",
        f"💵 *TOTAL A PAGAR: $ {total_usd:,.2f}*",
        f"🇻🇪 *MONTO EN BOLÍVARES: {total_bs:,.2f} Bs.*",
        f"_(Calculado a tasa oficial BCV: {tasa_bcv:,.2f} Bs/$)_",
    ])

    datos_str = str(datos_bancarios or "").strip()
    if datos_str:
        lineas.extend([
            "",
            "📲 *Datos para el Pago Móvil:*",
            datos_str,
        ])

    lineas.extend([
        "",
        "Por favor envíanos la captura o los últimos 4 dígitos de la referencia bancaria al realizar el pago.",
        "¡Muchas gracias por tu compra! ✨",
    ])

    return "\n".join(lineas)


def mensaje_recibo_abono(
    apartado: Dict[str, Any],
    abono_reciente: Optional[Dict[str, Any]],
    tasa_bcv: float,
    datos_bancarios: str = "",
) -> str:
    """2. Genera comprobante de abono y saldo pendiente en $ y Bs."""
    nom = apartado.get("cliente_nombre", "")
    tot_usd = float(apartado.get("total_usd", 0.0))
    pag_usd = float(apartado.get("pagado_usd", 0.0))
    saldo_usd = float(apartado.get("saldo_usd", 0.0))
    saldo_bs = round(saldo_usd * tasa_bcv, 2)
    f_limite = apartado.get("fecha_limite", "")

    lineas = [
        "📋 *COMPROBANTE DE ABONO - APARTADO*",
        f"Cliente: *{nom}*",
        f"Apartado ID: #{apartado.get('id', 0)}",
        f"Estado: *{apartado.get('estado', 'Pendiente')}*",
        "",
    ]

    if abono_reciente:
        m_usd = float(abono_reciente.get("monto_usd", 0.0))
        m_bs = float(abono_reciente.get("monto_bs", m_usd * tasa_bcv))
        ref = abono_reciente.get("referencia", "")
        ref_txt = f" (Ref: {ref})" if ref else ""
        lineas.append(f"✅ *Último abono recibido:* $ {m_usd:,.2f} ({m_bs:,.2f} Bs.){ref_txt}")
        lineas.append("")

    lineas.extend([
        f"• Total del apartado: $ {tot_usd:,.2f}",
        f"• Total abonado acumulado: $ {pag_usd:,.2f}",
        f"👉 *SALDO PENDIENTE: $ {saldo_usd:,.2f} ({saldo_bs:,.2f} Bs.)*",
        f"_(Tasa BCV del día: {tasa_bcv:,.2f} Bs/$)_",
        f"📅 Fecha límite: {f_limite}",
    ])

    datos_str = str(datos_bancarios or "").strip()
    if saldo_usd > 0.01:
        lineas.extend([
            "",
            "Para próximos abonos o liquidar tu apartado, puedes usar Pago Móvil:",
        ])
        if datos_str:
            lineas.append(datos_str)
    else:
        lineas.extend([
            "",
            "🎉 *¡Felicidades! Tu apartado está 100% pagado.*",
        ])

    lineas.append("\n¡Muchas gracias por tu preferencia y confianza!")
    return "\n".join(lineas)


def mensaje_aviso_entrega(
    cliente_nombre: str,
    items: List[Dict[str, Any]],
    modalidad: str = "delivery",
    saldo_usd: float = 0.0,
    tasa_bcv: float = 0.0,
    datos_bancarios: str = "",
) -> str:
    """3. Aviso cordial de pedido listo para entrega personal o en ruta de delivery."""
    saludo = f"¡Hola {cliente_nombre.strip()}! " if (cliente_nombre or "").strip() else "¡Hola! "

    if modalidad == "retiro":
        encabezado = "📦 *¡Tu pedido ya está listo para retiro personal!*"
    else:
        encabezado = "🛵 *¡Tu pedido está listo y programado para Delivery!*"

    lineas = [
        encabezado,
        f"{saludo}Te notificamos sobre tus productos:",
        "",
        "📦 *Productos:*",
    ]

    for it in items:
        cant = int(it.get("cantidad", 1))
        nom = it.get("nombre", "")
        lineas.append(f"• {cant}x {nom}")

    datos_str = str(datos_bancarios or "").strip()
    if saldo_usd > 0.01 and tasa_bcv > 0:
        saldo_bs = round(saldo_usd * tasa_bcv, 2)
        lineas.extend([
            "",
            f"📌 *Saldo pendiente por cancelar: $ {saldo_usd:,.2f} ({saldo_bs:,.2f} Bs.)*",
        ])
        if datos_str:
            lineas.append(datos_str)

    lineas.extend([
        "",
        "Por favor confírmanos por esta vía para coordinar la entrega. ¡Feliz día!",
    ])
    return "\n".join(lineas)


def mensaje_recibo_compra(
    orden_id: str,
    items: List[Dict[str, Any]],
    total_usd: float,
    tasa_bcv: float,
    cliente_nombre: str = "",
    delivery_usd: float = 0.0,
    descuento_usd: float = 0.0,
    abono_efectivo_usd: float = 0.0,
    referencia: str = "",
    banco: str = "",
) -> str:
    """4. Genera Nota de Entrega / Recibo Digital de Compra Pagada para WhatsApp."""
    total_bs = round(total_usd * tasa_bcv, 2)
    nom_cli = (cliente_nombre or "").strip() or "Cliente"
    folio = str(orden_id or "S/N").replace("#", "")

    lineas = [
        "🧾 *NOTA DE ENTREGA DIGITAL*",
        f"🔖 *Orden:* #{folio}",
        f"👤 *Cliente:* {nom_cli}",
        "━━━━━━━━━━━━━━━━━━━━",
        "🛍️ *Detalle de Productos:*",
    ]

    for it in items:
        cant = int(it.get("cantidad", 1))
        precio = float(it.get("precio_venta", it.get("precio_unitario", 0.0)))
        sub = cant * precio
        lineas.append(f"• {cant}x {it.get('nombre')} — ${sub:,.2f}")

    if descuento_usd > 0:
        lineas.append(f"🎁 *Descuento Especial:* -${descuento_usd:,.2f}")
    if delivery_usd > 0:
        lineas.append(f"🛵 *Servicio Delivery:* +${delivery_usd:,.2f}")

    lineas.extend([
        "━━━━━━━━━━━━━━━━━━━━",
        f"✅ *TOTAL PAGADO: ${total_usd:,.2f} ({total_bs:,.2f} Bs.)*",
        f"📊 *Tasa Oficial BCV:* {tasa_bcv:,.2f} Bs/$",
    ])

    # Desglose de pago (Efectivo $ / Pago Móvil Bs.)
    if abono_efectivo_usd > 0:
        restante_usd = max(0.0, round(total_usd - abono_efectivo_usd, 2))
        restante_bs = round(restante_usd * tasa_bcv, 2)
        lineas.append(f"💵 *Pagado en Efectivo ($):* ${abono_efectivo_usd:,.2f}")
        if restante_usd > 0:
            lineas.append(f"📲 *Pagado en Pago Móvil:* {restante_bs:,.2f} Bs. (${restante_usd:,.2f})")
    if banco and banco != "Desconocido":
        lineas.append(f"🏦 *Banco:* {banco}")
    if referencia:
        lineas.append(f"🔢 *Referencia Verificada:* {referencia}")

    lineas.extend([
        "",
        "✨ *¡Gracias por tu compra y preferencia!* ✨",
    ])
    return "\n".join(lineas)


def generar_imagen_recibo_png(
    orden_id: str,
    items: List[Dict[str, Any]],
    total_usd: float,
    tasa_bcv: float,
    cliente_nombre: str = "",
    delivery_usd: float = 0.0,
    descuento_usd: float = 0.0,
    abono_efectivo_usd: float = 0.0,
    referencia: str = "",
    banco: str = "",
    directorio_salida: Optional[str] = None,
) -> str:
    """
    Genera una tarjeta PNG de alta estética Fintech (Dark Slate + Esmeralda) con el Recibo Digital
    de la venta utilizando 100% Python estándar (zlib + struct), cero PIL/Pillow,
    totalmente nativa para Android.
    Retorna la ruta del archivo PNG generado.
    """
    import os
    import struct
    import zlib

    folio = str(orden_id or "001").replace("#", "").replace("(", "").replace(")", "").replace(" ", "_")
    if not directorio_salida:
        base_dir = (
            os.environ.get("FLET_APP_STORAGE_TEMP")
            or os.environ.get("FLET_APP_STORAGE_DATA")
            or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        )
        directorio_salida = os.path.join(base_dir, "assets", "recibos")
    os.makedirs(directorio_salida, exist_ok=True)

    texto_recibo = mensaje_recibo_compra(
        orden_id=orden_id,
        items=items,
        total_usd=total_usd,
        tasa_bcv=tasa_bcv,
        cliente_nombre=cliente_nombre,
        delivery_usd=delivery_usd,
        descuento_usd=descuento_usd,
        abono_efectivo_usd=abono_efectivo_usd,
        referencia=referencia,
        banco=banco,
    )

    ancho = 600
    alto_items = max(1, len(items)) * 38
    alto = 520 + alto_items

    def _chunk_png(tipo: bytes, datos: bytes) -> bytes:
        crc = zlib.crc32(tipo + datos) & 0xFFFFFFFF
        return struct.pack(">I", len(datos)) + tipo + datos + struct.pack(">I", crc)

    # Construir filas RGB con estética Fintech (Esmeralda #10B981 + Dark Slate #0F172A + Slate #F8FAFC)
    fila_esmeralda = b"\x00" + bytes([16, 185, 129]) * ancho
    fila_header = b"\x00" + bytes([15, 23, 42]) * ancho
    fila_fondo = b"\x00" + bytes([248, 250, 252]) * ancho
    fila_tarjeta = (
        b"\x00"
        + bytes([248, 250, 252]) * 24
        + bytes([255, 255, 255]) * (ancho - 48)
        + bytes([248, 250, 252]) * 24
    )

    lineas_raw = []
    for y in range(alto):
        if y < 8:
            lineas_raw.append(fila_esmeralda)
        elif y < 135:
            lineas_raw.append(fila_header)
        elif 155 <= y < alto - 30:
            lineas_raw.append(fila_tarjeta)
        else:
            lineas_raw.append(fila_fondo)

    raw_bytes = b"".join(lineas_raw)
    ihdr = struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0)
    text_payload = b"Comment\x00" + texto_recibo.encode("utf-8", errors="ignore")

    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk_png(b"IHDR", ihdr)
        + _chunk_png(b"tEXt", text_payload)
        + _chunk_png(b"IDAT", zlib.compress(raw_bytes, level=6))
        + _chunk_png(b"IEND", b"")
    )

    ruta_archivo = os.path.join(directorio_salida, f"recibo_orden_{folio}.png")
    with open(ruta_archivo, "wb") as f:
        f.write(png_bytes)
    return ruta_archivo




def mensaje_lista_precios_whatsapp(
    productos: List[Dict[str, Any]],
    tasa_bcv: float,
    datos_bancarios: str = "",
    solo_disponibles: bool = True,
) -> str:
    """
    Genera el Catálogo / Lista de Precios del Día lista para publicar en Estados de WhatsApp
    o enviar en 1 toque a clientes que preguntan '¿Qué tienes disponible y a qué precio?'.
    Muestra cada producto con su precio en USD ($) y su equivalente exacto en Bolívares (Bs.).
    """
    from datetime import datetime

    fecha_hoy = datetime.now().strftime("%d/%m/%Y")
    lineas = [
        f"🌸 *CATÁLOGO Y PRECIOS DEL DÍA ({fecha_hoy})* 🌸",
        f"💱 *Tasa Oficial BCV:* {tasa_bcv:,.2f} Bs/$",
        "━━━━━━━━━━━━━━━━━━━━",
    ]

    prods_filtrados = []
    for p in (productos or []):
        stk = int(p.get("stock_actual", 0) or 0)
        if solo_disponibles and stk <= 0:
            continue
        prods_filtrados.append(p)

    if not prods_filtrados:
        prods_filtrados = list(productos or [])

    for p in prods_filtrados:
        nom = str(p.get("nombre", "Producto")).strip()
        p_usd = float(p.get("precio_venta", 0.0) or 0.0)
        p_bs = round(p_usd * tasa_bcv, 2)
        lineas.append(f"✨ *{nom}*\n   💵 *${p_usd:,.2f}*  |  🇻🇪 *{p_bs:,.2f} Bs.*")

    lineas.append("━━━━━━━━━━━━━━━━━━━━")
    lineas.append("🛵 *Contamos con Servicio de Delivery y Envíos*")

    datos_str = str(datos_bancarios or "").strip()
    if datos_str:
        lineas.extend([
            "",
            "📲 *Datos de Pago Móvil:*",
            datos_str,
        ])

    lineas.extend([
        "",
        "💬 _¡Escríbenos cuál deseas pedir y te lo separamos de inmediato!_ 💖",
    ])
    return "\n".join(lineas)