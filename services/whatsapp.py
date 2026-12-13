"""
Automatización con WhatsApp (services/whatsapp.py)
--------------------------------------------------
Genera mensajes limpios, cordiales y listos para enviar con un solo clic mediante https://wa.me/
sin que la operadora tenga que redactar manualmente:
1. Enviar Datos de Pago (desglose del pedido + total en $ y Bs. + datos de Pago Móvil).
2. Enviar Recibo de Apartado / Cobro (productos, abono recibido, saldo pendiente en $ y Bs. a tasa BCV).
3. Notificar Entrega (aviso de pedido listo para entrega personal o en camino por delivery).
"""

import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote


def normalizar_telefono(telefono: str, codigo_pais: str = "58") -> str:
    """
    Deja solo dígitos en formato internacional. Ej.: '0414-123 4567' -> '584141234567'.
    Devuelve '' si el teléfono no es utilizable.
    """
    digitos = re.sub(r"\D", "", telefono or "")
    if not digitos:
        return ""
    if digitos.startswith("00"):
        digitos = digitos[2:]
    if digitos.startswith("0"):
        digitos = codigo_pais + digitos[1:]
    elif len(digitos) <= 10:  # número local sin 0 inicial
        digitos = codigo_pais + digitos
    return digitos if 10 <= len(digitos) <= 15 else ""


def url_whatsapp(mensaje: str, telefono: Optional[str] = None) -> str:
    """Enlace wa.me con el texto codificado. Sin teléfono válido abre el selector de contacto."""
    tel = normalizar_telefono(telefono or "")
    return f"https://wa.me/{tel}?text={quote(mensaje)}" if tel else f"https://wa.me/?text={quote(mensaje)}"


def _fmt(monto: float, simbolo: str) -> str:
    return f"{simbolo} {monto:,.2f}"


def mensaje_datos_pago(
    items: List[Dict[str, Any]],
    cfg: Dict[str, str],
    tasa: float,
    costo_delivery_usd: float = 0.0,
    cliente_nombre: str = "",
) -> str:
    """
    1. Botón 'Enviar Datos de Pago':
    Genera un mensaje con el desglose del pedido, el total en $ y Bs. (tasa BCV del día),
    y los datos bancarios del Pago Móvil preconfigurados.
    """
    sb = cfg.get("simbolo_moneda_base", "$")
    sl = cfg.get("simbolo_moneda_local", "Bs.")
    comercio = cfg.get("nombre_comercio", "Mi Comercio")
    saludo = f"¡Hola {cliente_nombre.strip()}! " if (cliente_nombre or "").strip() else "¡Hola! "

    lineas = [
        f"*{comercio}*",
        f"{saludo}Aquí tienes el resumen de tu pedido y los datos para realizar el Pago Móvil:",
        "",
        "*Detalle del Pedido:*",
    ]
    subtotal_usd = 0.0
    for it in items:
        cant = int(it.get("cantidad", 1))
        precio = float(it.get("precio_unitario", it.get("precio", 0.0)))
        sub = round(cant * precio, 2)
        subtotal_usd = round(subtotal_usd + sub, 2)
        lineas.append(f"• {cant}x {it['nombre']} — {_fmt(sub, sb)} ({_fmt(sub * tasa, sl)})")

    delivery = round(max(0.0, float(costo_delivery_usd or 0.0)), 2)
    if delivery > 0:
        lineas.append(f"• Servicio de Delivery — {_fmt(delivery, sb)} ({_fmt(delivery * tasa, sl)})")

    total_usd = round(subtotal_usd + delivery, 2)
    total_bs = round(total_usd * tasa, 2)
    lineas += [
        "",
        f"*TOTAL A PAGAR: {_fmt(total_usd, sb)}*",
        f"*MONTO EN BOLÍVARES: {_fmt(total_bs, sl)}*",
        f"_(Calculado a tasa BCV del día: {tasa:,.2f} {sl}/{sb})_",
    ]
    datos_pago = (cfg.get("datos_pago") or "").strip()
    if datos_pago:
        lineas += [
            "",
            "*Datos de Pago Móvil:*",
            datos_pago,
        ]
    lineas += [
        "",
        "Por favor envíanos el comprobante o los últimos 4 dígitos de la referencia al realizar tu pago. ¡Muchas gracias!",
    ]
    return "\n".join(lineas)


def mensaje_apartado(ap: Dict[str, Any], cfg: Dict[str, str], tasa: float) -> str:
    """
    2. Botón 'Enviar Recibo de Apartado / Cobro':
    Mensaje con los productos apartados, el abono recibido, el saldo pendiente (en $ y Bs. al BCV del día)
    y un recordatorio cordial con los datos de Pago Móvil.
    """
    sb, sl = cfg.get("simbolo_moneda_base", "$"), cfg.get("simbolo_moneda_local", "Bs.")
    comercio = cfg.get("nombre_comercio", "Mi Comercio")
    l = [
        f"*{comercio}*",
        f"📋 *Recibo de Apartado #{ap['id']:04d}*",
        f"Cliente: {ap['cliente_nombre']}",
        f"Estado: *{ap['estado']}*",
        "",
        "*Productos Apartados:*",
    ]
    for d in ap["detalles"]:
        l.append(
            f"• {d['cantidad']}x {d['nombre']} — {_fmt(d['subtotal'], sb)} "
            f"(Entregadas: {d['cantidad_entregada']} | Por entregar: {d['pendientes']})"
        )
    if ap.get("abonos"):
        ultimo = ap["abonos"][-1]
        ref_txt = f" (Ref: {ultimo['referencia']})" if ultimo.get("referencia") else ""
        l += [
            "",
            f"✅ *Último abono recibido:* {_fmt(ultimo['monto_usd'], sb)} ({_fmt(ultimo['monto_bs'], sl)}){ref_txt}",
        ]
    l += [
        "",
        f"Total del apartado: {_fmt(ap['total_usd'], sb)}",
        f"Total abonado a la fecha: {_fmt(ap['pagado_usd'], sb)}",
        f"*Saldo pendiente: {_fmt(ap['saldo_usd'], sb)}  ({_fmt(ap['saldo_usd'] * tasa, sl)})*",
        f"_(Tasa BCV del día: {tasa:,.2f} {sl}/{sb})_",
        f"Fecha límite acordada: {ap['fecha_limite']}",
    ]
    if ap.get("vencido"):
        l.append(f"⚠ *Nota:* Este apartado venció hace {ap['dias_vencido']} día(s).")
    if ap["saldo_usd"] > 0.005:
        l += [
            "",
            "Te recordamos cordialmente que puedes realizar tu próximo abono o liquidar tu apartado mediante Pago Móvil:",
        ]
        if cfg.get("datos_pago"):
            l.append(cfg["datos_pago"])
    else:
        l += ["", "🎉 *¡Tu apartado está totalmente pagado!*"]
    l += ["", "¡Muchas gracias por tu compra y confianza!"]
    return "\n".join(l)


def mensaje_venta(ticket: Dict[str, Any], cfg: Dict[str, str]) -> str:
    """
    2b. Recibo de Cobro / Venta Directa:
    Resumen de la venta con productos, delivery (si aplica), pagos, referencia y equivalente en Bs.
    """
    sb, sl = cfg.get("simbolo_moneda_base", "$"), cfg.get("simbolo_moneda_local", "Bs.")
    tasa = float(ticket.get("tasa_cambio") or 0)
    l = [
        f"*{cfg.get('nombre_comercio', 'Mi Comercio')}*",
        f"🧾 *Recibo de Compra #{ticket['venta_id']:05d}*",
        f"Fecha: {ticket['fecha_hora']}",
    ]
    if ticket.get("cliente_nombre"):
        l.append(f"Cliente: {ticket['cliente_nombre']}")
    l += ["", "*Productos:*"]
    for it in ticket["items"]:
        l.append(f"• {it['cantidad']}x {it['nombre']} — {_fmt(it['subtotal'], sb)}")
    delivery = float(ticket.get("costo_delivery_usd") or 0.0)
    if delivery > 0:
        l.append(f"• Servicio de Delivery — {_fmt(delivery, sb)}")
    total = float(ticket["total_venta"])
    l += [
        "",
        f"*TOTAL PAGADO: {_fmt(total, sb)}  ({_fmt(total * tasa, sl)})*",
        f"Tasa BCV aplicada: {tasa:,.2f} {sl}/{sb}",
    ]
    for p in ticket.get("pagos", []):
        monto_txt = _fmt(p["monto_usd"], sb) if p["moneda"] == "USD" else _fmt(p["monto_bs"], sl)
        ref_txt = f" (Ref: {p['referencia']})" if p.get("referencia") else ""
        l.append(f"Pago {p['metodo_pago']}: {monto_txt}{ref_txt}")
    l += ["", cfg.get("mensaje_ticket", "¡Gracias por su compra!")]
    return "\n".join(l)


def mensaje_notificar_entrega(
    cliente_nombre: str,
    items: List[Dict[str, Any]],
    cfg: Dict[str, str],
    modalidad: str = "delivery",
    saldo_usd: float = 0.0,
    tasa: float = 0.0,
) -> str:
    """
    3. Botón 'Notificar Entrega':
    Aviso cordial de que el pedido está listo para entrega personal o en camino por delivery.
    """
    sb = cfg.get("simbolo_moneda_base", "$")
    sl = cfg.get("simbolo_moneda_local", "Bs.")
    comercio = cfg.get("nombre_comercio", "Mi Comercio")
    saludo = f"¡Hola {cliente_nombre.strip()}!" if (cliente_nombre or "").strip() else "¡Hola!"

    if modalidad == "retiro":
        estado_entrega = "📦 *¡Tu pedido ya está listo para entrega personal!*"
    else:
        estado_entrega = "🛵 *¡Tu pedido ya está listo / en camino con el servicio de Delivery!*"

    lineas = [
        f"*{comercio}*",
        saludo,
        estado_entrega,
        "",
        "*Productos de tu pedido:*",
    ]
    for it in items:
        cant = int(it.get("cantidad", 1))
        entregadas = int(it.get("cantidad_entregada", 0))
        pendientes = int(it.get("pendientes", cant))
        if "pendientes" in it:
            lineas.append(f"• { it['nombre'] } — {pendientes} por entregar (de {cant} apartadas)")
        else:
            lineas.append(f"• {cant}x {it['nombre']}")

    if saldo_usd > 0.005 and tasa > 0:
        lineas += [
            "",
            f"📌 *Saldo pendiente al recibir:* {_fmt(saldo_usd, sb)} ({_fmt(saldo_usd * tasa, sl)})",
        ]
        if cfg.get("datos_pago"):
            lineas += ["*Datos de Pago Móvil:*", cfg["datos_pago"]]

    lineas += [
        "",
        "Por favor confírmanos por esta vía para coordinar la recepción. ¡Muchas gracias por tu compra!",
    ]
    return "\n".join(lineas)