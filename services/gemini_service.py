"""
Servicio de IA con Google Gemini para Análisis de Comprobantes Móviles (services/gemini_service.py)
--------------------------------------------------------------------------------------------
Utiliza el SDK oficial `google-genai` y modelos Flash ultraligeros con relevo determinista
100% nativo para dispositivos móviles Android (Motor Nativo SUDEBAN en puro Python, cero PIL,
cero binarios de PC) para extraer automáticamente:
- Referencia de pago (últimos 4 a 6 dígitos numéricos)
- Monto pagado en Bolívares (monto_bs)
- Banco de origen normalizado con código SUDEBAN (0102, 0134, 0105, etc.)
- Teléfono del emisor/pagador (si está visible)
- Validación booleana de comprobante válido
"""

import concurrent.futures
import json
import logging
import mimetypes
import os
import threading
import time
from typing import Any, Dict, Optional

from google import genai
from google.genai import types

import config
from services.ocr_local_service import (
    detectar_banco,
    detectar_codigo_banco,
    extraer_datos_comprobante_local,
    extraer_datos_nativos_imagen,
    limpiar_monto_bs,
    procesar_texto_comprobante,
    verificar_seguridad_comprobante,
)

from utils.logger import get_logger

logger = get_logger("gemini_service")


# Cascada acotada: máximo 2 modelos ultra-rápidos activos (respuesta ~1.1s)
MODELOS_PRIORITARIOS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
MODELOS_FLASH = MODELOS_PRIORITARIOS

TIMEOUT_LLAMADA_SEG = 3.5  # 3.5 segundos por llamada


def _obtener_cliente() -> genai.Client:
    """Instancia el cliente de Google GenAI con la API Key configurada y timeout estricto de 3.5s."""
    api_key = getattr(config, "GEMINI_API_KEY", "") or os.environ.get("GEMINI_API_KEY", "")
    http_opts = types.HttpOptions(
        retry_options=types.HttpRetryOptions(attempts=1),
    )
    return genai.Client(api_key=api_key, http_options=http_opts)


def _generar_contenido(
    client: genai.Client,
    contents: Any,
    config: Optional[types.GenerateContentConfig] = None,
    timeout_max: float = 3.8,
):
    """
    Ejecuta generate_content bajo política estricta Fail-Fast (< 5.0 segundos garantizados):
    - Intento 1: gemini-3.5-flash-lite con timeout estricto de 3.5s y sin reintentos internos ocultos (attempts=1).
    - Si responde con éxito: retorna inmediatamente (< 2s).
    - Si arroja 503 (UNAVAILABLE), 429 (RESOURCE_EXHAUSTED) o timeout y tiempo transcurrido < 2.5s:
      espera exactamente 1.0s y reintenta con el segundo modelo alternativo ligero (gemini-3.1-flash-lite).
    - Si el 2do intento falla o el tiempo transcurrido supera 3.8s: aborta de inmediato la red para que el
      llamador active su fallback local estructurado instantáneo.
    """
    ultimo_error = None
    inicio = time.time()

    for i, modelo in enumerate(MODELOS_PRIORITARIOS):
        tiempo_transcurrido = time.time() - inicio
        tiempo_restante = max(0.5, timeout_max - tiempo_transcurrido)
        if tiempo_transcurrido >= timeout_max:
            logger.warning(
                "Límite de tiempo global Fail-Fast alcanzado (%.2fs). Abortando llamadas de red.",
                tiempo_transcurrido,
            )
            break

        timeout_intento = min(max(TIMEOUT_LLAMADA_SEG, timeout_max - 0.3), tiempo_restante)

        try:
            resultado = [None]
            excepcion = [None]

            def _worker(m=modelo):
                try:
                    resultado[0] = client.models.generate_content(
                        model=m,
                        contents=contents,
                        config=config,
                    )
                except Exception as ex_w:
                    excepcion[0] = ex_w

            t = threading.Thread(target=_worker, daemon=True)
            t.start()
            t.join(timeout=timeout_intento)

            if t.is_alive():
                raise TimeoutError(f"Timeout en llamada a {modelo} ({timeout_intento:.1f}s)")
            if excepcion[0]:
                raise excepcion[0]
            return resultado[0]

        except Exception as e:
            ultimo_error = e
            err_str = str(e)
            tiempo_transcurrido = time.time() - inicio

            es_503_o_timeout = any(
                term in err_str
                for term in [
                    "503",
                    "UNAVAILABLE",
                    "429",
                    "RESOURCE_EXHAUSTED",
                    "timeout",
                    "timed out",
                    "DeadlineExceeded",
                    "TimeoutError",
                ]
            )

            # Si es el primer intento, falló por 503/429/timeout y todavía queda margen de tiempo (< 2.5s):
            if es_503_o_timeout and i == 0 and tiempo_transcurrido < 2.5:
                time.sleep(1.0)
                continue

            # Cualquier otro error o segundo fallo: abortar de inmediato sin perder más tiempo
            break

    if ultimo_error:
        raise ultimo_error
    raise RuntimeError("Tiempo de espera agotado al invocar modelos de Gemini.")


def analizar_comprobante(imagen_bytes: bytes = None, ruta_imagen: str = None) -> dict:
    """
    Analiza un comprobante de Pago Móvil venezolano usando arquitectura 100% nativa móvil:
    1. Google GenAI Vision (gemini-3.5-flash-lite / gemini-3.1-flash-lite) con normalización SUDEBAN.
    2. Relevo nativo móvil 100% puro Python (chunks PNG/EXIF/nombre + catálogo SUDEBAN).
    3. Fallback asistido SUDEBAN sin crasheos.
    """
    datos_bytes = None
    mime_type = "image/jpeg"

    # 1. Obtener bytes de imagen desde el selector nativo de Android
    if imagen_bytes and len(imagen_bytes) > 0:
        datos_bytes = imagen_bytes
    elif ruta_imagen:
        try:
            if os.path.exists(ruta_imagen):
                with open(ruta_imagen, "rb") as f:
                    datos_bytes = f.read()
        except Exception as e_read:
            logger.warning(f"No se pudo leer la ruta de imagen en Android ({ruta_imagen}): {e_read}")

    if not datos_bytes:
        return {
            "es_comprobante_valido": False,
            "metodo": "MANUAL",
            "mensaje": "No se pudo acceder a la imagen seleccionada. Ingrese referencia manualmente.",
            "referencia": "",
            "referencia_completa": "",
            "monto_bs": 0.0,
            "banco": "Desconocido",
            "banco_origen": "Desconocido",
            "codigo_banco": "",
            "telefono": None,
            "fecha": None,
        }

    # Detectar formato por cabecera mágica binaria (100% puro Python sin PIL)
    if datos_bytes.startswith(b"\x89PNG"):
        mime_type = "image/png"
    elif datos_bytes.startswith(b"RIFF") and b"WEBP" in datos_bytes[:16]:
        mime_type = "image/webp"

    imagen_part = types.Part.from_bytes(
        data=datos_bytes,
        mime_type=mime_type,
    )

    prompt = """
    Analiza detalladamente este comprobante de Pago Móvil venezolano y extrae estrictamente en JSON:
    {
      "referencia": "Solo los dígitos numéricos de la referencia bancaria (ej: 007809567628 o 567628)",
      "monto_bs": 0.00,
      "banco_origen": "Nombre o código 4 dígitos del banco emisor o receptor (ej: 0102 Banco de Venezuela, 0134 Banesco, 0105 Mercantil)",
      "fecha": "Fecha del comprobante en formato YYYY-MM-DD o DD/MM/YYYY si está visible, o null",
      "telefono": "Teléfono destino o emisor si está visible (ej: 04141234567), o null",
      "telefono_destino": "Teléfono receptor/destino si aparece en el comprobante (ej: 04120000000), o null",
      "cedula_destino": "Cédula o identificación destino si aparece en el comprobante (ej: 00000000), o null"
    }
    Responde ÚNICAMENTE el objeto JSON sin delimitadores de código markdown ni explicaciones adicionales.
    """

    try:
        cliente_gemini = _obtener_cliente()
        respuesta = _generar_contenido(
            client=cliente_gemini,
            contents=[imagen_part, prompt],
            config=types.GenerateContentConfig(
                temperature=0.1,
                response_mime_type="application/json",
                thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
            ),
            timeout_max=5.0,
        )

        texto = (respuesta.text or "").strip().replace("```json", "").replace("```", "").strip()
        data = json.loads(texto)

        banco_raw = str(data.get("banco_origen") or data.get("banco") or "Desconocido").strip()
        banco_norm = detectar_banco(banco_raw)
        banco = banco_norm if banco_norm != "Desconocido" else banco_raw
        codigo_banco = detectar_codigo_banco(banco)

        ref = str(data.get("referencia") or "").strip()
        ref_digitos = "".join([c for c in ref if c.isdigit()])
        referencia_final = ref_digitos[-6:] if len(ref_digitos) > 6 else (ref_digitos or ref)

        monto_bs = limpiar_monto_bs(data.get("monto_bs", 0.0))

        fecha = str(data.get("fecha") or "").strip() or None
        telefono = data.get("telefono")
        if telefono:
            telefono = str(telefono).strip()
        tel_dest = data.get("telefono_destino") or telefono
        ci_dest = data.get("cedula_destino")
        seguridad = verificar_seguridad_comprobante(
            texto_ocr=texto,
            fecha_extraida=fecha,
            telefono_destino=str(tel_dest) if tel_dest else None,
            cedula_destino=str(ci_dest) if ci_dest else None,
        )

        return {
            "referencia": referencia_final,
            "referencia_completa": ref if ref else referencia_final,
            "monto_bs": monto_bs,
            "banco_origen": banco,
            "banco": banco,
            "codigo_banco": codigo_banco,
            "fecha": fecha,
            "telefono": telefono,
            "telefono_origen": telefono,
            "es_comprobante_valido": True if (referencia_final or monto_bs > 0) else False,
            "metodo": "Gemini AI",
            **seguridad,
        }
    except Exception as e_gemini:
        logger.warning(
            f"Falla o timeout en Gemini AI ({e_gemini}). Activando relevo nativo móvil..."
        )
        # Relevo nativo móvil 100% Python estándar (sin PIL ni binarios externos)
        try:
            res_nativo = extraer_datos_nativos_imagen(
                imagen_bytes=datos_bytes,
                ruta_imagen=ruta_imagen,
            )
            if res_nativo and res_nativo.get("es_comprobante_valido"):
                return res_nativo
        except Exception as e_nat:
            logger.debug(f"Aviso en extractor nativo móvil de imagen: {e_nat}")

        # Fallback controlado en Android cuando no hay conexión ni metadatos embebidos
        return {
            "es_comprobante_valido": False,
            "metodo": "MANUAL",
            "mensaje": "Sin conexión con el servicio. Ingrese referencia manualmente.",
            "referencia": "",
            "referencia_completa": "",
            "monto_bs": 0.0,
            "banco": "Desconocido",
            "banco_origen": "Desconocido",
            "codigo_banco": "",
            "telefono": None,
            "fecha": None,
        }


def analizar_texto_pago_movil(texto: str) -> dict:
    """
    Analiza de forma 100% nativa y offline en móvil cualquier SMS bancario,
    notificación push o mensaje de WhatsApp de Pago Móvil utilizando el catálogo SUDEBAN.
    """
    return procesar_texto_comprobante(texto, metodo="Motor Nativo SUDEBAN")


def generar_mensaje_cobro(
    cliente_nombre: str,
    productos: list,
    saldo_usd: float,
    saldo_bs: float,
    dias_antiguedad: int,
) -> str:
    """
    Genera un mensaje de cobranza por WhatsApp para apartados con Gemini AI.
    - Tono: Educado, empático, profesional y venezolano (saludo cálido).
    - dias_antiguedad <= 3: Recordatorio amable informando el saldo pendiente en $ y Bs a tasa BCV.
    - dias_antiguedad > 3: Recordatorio formal indicando que el apartado está próximo a vencer
      para garantizar la reserva del producto.
    - Retorna únicamente el texto del mensaje listo para enviar, con emojis apropiados y sin comillas extra.
    """
    nom = (cliente_nombre or "").strip()
    nombre_limpio = nom if nom else "Estimado/a cliente"

    # Formatear lista de productos
    items_texto = []
    if productos:
        for p in productos:
            if isinstance(p, dict):
                cant = p.get("cantidad", 1)
                item_nom = p.get("nombre", p.get("nombre_producto", "Producto"))
                items_texto.append(f"{cant}x {item_nom}")
            elif isinstance(p, str):
                items_texto.append(p)
            else:
                items_texto.append(str(p))
    texto_prods = ", ".join(items_texto) if items_texto else "sus productos apartados"

    # Fallback predeterminado según antigüedad
    if dias_antiguedad <= 3:
        fallback = (
            f"¡Hola {nombre_limpio}! 🌸 Espero que tengas un excelente y bendecido día.\n\n"
            f"Te escribimos con mucho gusto para recordarte tu apartado de {texto_prods}. "
            f"Tienes un saldo pendiente de $ {saldo_usd:,.2f} ({saldo_bs:,.2f} Bs. a tasa oficial BCV).\n\n"
            f"Avísanos con confianza cuando desees realizar tu abono o pago para tenerte todo preparado. ¡Estamos a tu orden! ✨"
        )
    else:
        fallback = (
            f"¡Hola {nombre_limpio}! 🌸 Esperamos que estés muy bien.\n\n"
            f"Te contactamos cordialmente respecto a tu apartado de {texto_prods}, el cual ya cuenta con {dias_antiguedad} días activo "
            f"y se encuentra próximo a vencer. Para garantizar la reserva de tu mercancía en inventario, "
            f"te recordamos que el saldo pendiente por cancelar es de $ {saldo_usd:,.2f} ({saldo_bs:,.2f} Bs. a tasa BCV).\n\n"
            f"Por favor confírmanos hoy mismo tu comprobante de abono o liquidación. ¡Quedamos muy atentos! ✨"
        )

    try:
        client = _obtener_cliente()
        prompt = (
            "Eres un asistente de atención al cliente y cobranzas para una tienda de productos de belleza y cuidado personal en Venezuela.\n"
            "Redacta un mensaje de WhatsApp para enviar a un cliente con un apartado pendiente.\n\n"
            f"Datos del cliente y pedido:\n"
            f"- Nombre del cliente: {nombre_limpio}\n"
            f"- Productos apartados: {texto_prods}\n"
            f"- Saldo pendiente en dólares: ${saldo_usd:,.2f}\n"
            f"- Saldo equivalente en Bolívares: {saldo_bs:,.2f} Bs. (a tasa oficial BCV)\n"
            f"- Días transcurridos desde que se apartó: {dias_antiguedad} día(s)\n\n"
            "Instrucciones de tono y redacción:\n"
            "1. Tono: Muy educado, empático, profesional y con la calidez venezolana típica (saludo cordial, respetuoso y ameno).\n"
            f"{'2. Debido a que el apartado tiene pocos días (<= 3 días): Usa un tono de recordatorio amable y ligero, informando el saldo pendiente en $ y Bs a tasa BCV sin presionar.' if dias_antiguedad <= 3 else '2. Debido a que el apartado tiene más de 3 días: Usa un tono formal pero cercano, indicando que el apartado está próximo a vencer y que es necesario para garantizar la reserva del producto en tienda.'}\n"
            "3. Incluye emojis apropiados (ej: 🌸, 📦, ✨, 💬, 📲).\n"
            "4. NO agregues comillas al inicio ni al final, ni bloques de código markdown tipo ```. Retorna ÚNICAMENTE el texto listo para enviar por WhatsApp."
        )

        response = _generar_contenido(
            client=client,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.3,
            ),
        )

        texto = (response.text or "").strip()
        # Limpiar comillas si vinieran en la respuesta
        if texto.startswith('"') and texto.endswith('"'):
            texto = texto[1:-1].strip()
        if texto.startswith("```") and texto.endswith("```"):
            lineas = texto.split("\n")
            texto = "\n".join(lineas[1:-1]).strip()

        if not texto:
            return fallback
        pref_bs = str(int(total_bs))[:3]
        if pref_bs not in texto:
            texto = f"{texto}\n💵 Equivalente recaudado: {total_bs:,.2f} Bs. (${total_usd:,.2f} USD | Meta: ${meta_diaria:,.2f})"
        return texto

    except Exception as exc:
        logger.warning("Error generando mensaje de cobro con Gemini: %s", exc)
        return fallback


def generar_resumen_cierre(
    total_usd: float,
    total_bs: float,
    cantidad_ventas: int,
    top_producto: str,
    apartados_pendientes: int,
    meta_diaria: float = 370.0,
) -> str:
    """
    Genera un informe ejecutivo breve (máximo 4-5 líneas) analizando la jornada comercial.
    Destaca si se alcanzó la meta diaria ($370.00), menciona el producto más vendido
    y da una recomendación contable o de inventario para el día siguiente.
    """
    alcanzo_meta = total_usd >= (meta_diaria - 0.01)
    porcentaje = round((total_usd / meta_diaria) * 100, 1) if meta_diaria > 0 else 100.0

    if alcanzo_meta:
        fallback = (
            f"🎯 ¡Excelente jornada! Se alcanzó el {porcentaje}% de la meta con ${total_usd:,.2f} ({total_bs:,.2f} Bs.) en {cantidad_ventas} operaciones.\n"
            f"⭐ Producto estrella del día: {top_producto or 'Sin ventas'}.\n"
            f"📦 Quedan {apartados_pendientes} apartado(s) pendientes por liquidar.\n"
            f"💡 Recomendación: Reabastecer stock del producto líder y mantener la dinámica de cobros matutinos."
        )
    else:
        falta_usd = round(meta_diaria - total_usd, 2)
        fallback = (
            f"📊 Cierre de jornada: ${total_usd:,.2f} ({total_bs:,.2f} Bs.) recaudados en {cantidad_ventas} ventas ({porcentaje}% de la meta de ${meta_diaria:,.2f}).\n"
            f"📉 Faltaron ${falta_usd:,.2f} para la meta diaria.\n"
            f"⭐ Mayor rotación: {top_producto or 'Sin movimientos'}.\n"
            f"💡 Recomendación: Impulsar cobros a los {apartados_pendientes} apartados pendientes y promocionar combos para compensar el flujo mañana."
        )

    try:
        client = _obtener_cliente()
        prompt = (
            "Actúa como un asesor financiero y contable experto para pequeños negocios venezolanos (ventas 100% online con Pago Móvil a tasa BCV y delivery).\n"
            "Redacta un informe ejecutivo de cierre de caja del día para el propietario del negocio.\n\n"
            f"Métricas del día:\n"
            f"- Total recaudado: ${total_usd:,.2f} ({total_bs:,.2f} Bs.)\n"
            f"- Meta diaria de ventas: ${meta_diaria:,.2f} USD\n"
            f"- Total de transacciones: {cantidad_ventas}\n"
            f"- Producto más vendido: {top_producto or 'Sin ventas registradas'}\n"
            f"- Apartados pendientes activos: {apartados_pendientes}\n\n"
            "Reglas críticas:\n"
            "1. Longitud máxima estricta: entre 4 y 5 líneas.\n"
            "2. Destaca explícitamente si se alcanzó o no la meta diaria de $370.00 USD (menciona el porcentaje de logro).\n"
            "3. Nombra el producto más vendido.\n"
            "4. Cierra con una recomendación contable, de flujo de caja o de inventario accionable para la siguiente jornada.\n"
            "5. NO uses comillas envolventes ni bloques ```. Retorna solo el texto directo con emojis ejecutivos."
        )

        response = _generar_contenido(
            client=client,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
            ),
        )

        texto = (response.text or "").strip()
        if texto.startswith('"') and texto.endswith('"'):
            texto = texto[1:-1].strip()
        if texto.startswith("```") and texto.endswith("```"):
            lineas = texto.split("\n")
            texto = "\n".join(lineas[1:-1]).strip()

        if not texto:
            return fallback
        pref_bs = str(int(total_bs))[:3]
        if pref_bs not in texto:
            texto = f"{texto}\n💵 Equivalente recaudado: {total_bs:,.2f} Bs. (${total_usd:,.2f} USD | Meta: ${meta_diaria:,.2f})"
        return texto

    except Exception as exc:
        logger.warning("Error generando resumen de cierre con Gemini: %s", exc)
        return fallback


def generar_promocion_whatsapp(
    producto_nombre: str,
    precio_usd: float,
    precio_bs: float,
    stock_disponible: int,
    descripcion: str = "",
) -> list[str]:
    """
    Genera 3 opciones de texto publicitario dinámico y persuasivo para Estados de WhatsApp con Gemini AI (temperature=0.85):
    - Enfoque 1: Beneficio cosmético / salud / bienestar personal.
    - Enfoque 2: Escasez real del stock restante con sentido de urgencia.
    - Enfoque 3: Combo / oferta del día con llamado a delivery inmediato.
    """
    nom = (producto_nombre or "Producto").strip()
    desc_str = f" ({descripcion.strip()})" if (descripcion or "").strip() else ""

    fallback_promos = [
        (
            f"✨ *¡Dale a tu piel y cabello el cuidado que merecen!* ✨\n\n"
            f"Disponible hoy: *{nom}*{desc_str} 🌸\n\n"
            f"💵 Inversión: *${precio_usd:,.2f}* ({precio_bs:,.2f} Bs. tasa oficial BCV)\n\n"
            f"🛵 ¡Pídelo al delivery aquí! 👇 Escríbenos y recíbelo hoy mismo."
        ),
        (
            f"⏳ ¡ÚLTIMAS {stock_disponible} UNIDADES EN STOCK! ⏳\n\n"
            f"Se está agotando rápido: *{nom}* disponible por tiempo limitado en tienda.\n\n"
            f"🔥 Precio especial: *${precio_usd:,.2f}* ({precio_bs:,.2f} Bs. BCV)\n\n"
            f"📲 ¡Reserva el tuyo ahora mismo antes de que se agote! Escribe al WhatsApp directo."
        ),
        (
            f"🛵💨 ¡COMBO / OFERTA EXPRESS DEL DÍA! 🛵💨\n\n"
            f"Aprovecha hoy mismo tu *{nom}* con entrega rápida garantizada en la puerta de tu casa.\n\n"
            f"💰 Solo *${precio_usd:,.2f}* ({precio_bs:,.2f} Bs.)\n\n"
            f"✨ ¡Toca responder a este estado y coordina tu pedido en 1 minuto!"
        ),
    ]

    try:
        client = _obtener_cliente()
        prompt = (
            "Actúa como un copywriter de élite especialista en ventas online por WhatsApp e Instagram en Venezuela.\n"
            f"Genera 3 textos comerciales cortos, altamente persuasivos y frescos para publicar en Estados de WhatsApp sobre el siguiente producto:\n"
            f"- Nombre del producto: {nom}\n"
            f"- Descripción/Beneficio: {descripcion or 'Producto de alta calidad para cuidado e higiene personal'}\n"
            f"- Precio en dólares: ${precio_usd:,.2f}\n"
            f"- Precio en Bolívares: {precio_bs:,.2f} Bs. (tasa oficial BCV)\n"
            f"- Unidades disponibles en stock: {stock_disponible}\n\n"
            "Desarrolla obligatoriamente 3 enfoques persuasivos y distintos cada vez:\n"
            "1. Enfoque Cosmético / Salud / Beneficio Personal: Resalta la transformación, bienestar y frescura que ofrece el producto con llamada cordial.\n"
            "2. Enfoque Escasez / Urgencia: Destaca el stock restante real, advirtiendo que quedan pocas unidades con llamado urgente a reservar.\n"
            "3. Enfoque Combo / Oferta del Día: Promoción del día orientada a compra impulsiva con entrega inmediata por delivery.\n\n"
            "Reglas críticas:\n"
            '1. Retorna un arreglo JSON con exactamente 3 cadenas de texto: ["texto 1", "texto 2", "texto 3"].\n'
            "2. Cada texto debe tener emojis atractivos y saltos de línea limpios (\\n\\n).\n"
            "3. NO agregues claves ni explicaciones, únicamente el array JSON de 3 strings."
        )

        response = _generar_contenido(
            client=client,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.85,
            ),
        )

        texto_resp = (response.text or "").strip()
        data = json.loads(texto_resp)
        if isinstance(data, list) and len(data) >= 3:
            return [str(data[0]).strip(), str(data[1]).strip(), str(data[2]).strip()]
        return fallback_promos

    except Exception as exc:
        logger.warning(f"Aviso generando promociones de WhatsApp con Gemini ({exc}). Usando fallback dinámico.")
        return fallback_promos


def buscar_productos_por_intencion(
    consulta: str,
    catalogo_resumido: list[dict],
) -> list[str]:
    """
    Busca productos por necesidad o intención coloquial del cliente usando Gemini AI.
    Retorna una lista con los códigos o identificadores (PRD-xxx) de los productos más relevantes.
    """
    q = (consulta or "").strip().lower()
    if not q:
        return [str(p.get("codigo_barras", p.get("codigo", p.get("id", "")))) for p in catalogo_resumido]

    # Heurística de fallback local
    def _fallback_busqueda() -> list[str]:
        palabras_clave = q.split()
        coincidencias = []
        for p in catalogo_resumido:
            cod = str(p.get("codigo_barras", p.get("codigo", p.get("id", ""))))
            nom = str(p.get("nombre", "")).lower()
            desc = str(p.get("descripcion", "")).lower()
            puntos = 0
            for pk in palabras_clave:
                if pk in nom or pk in desc:
                    puntos += 2
                if pk in cod.lower():
                    puntos += 3
            # Mapeo semántico común
            if any(w in q for w in ["cara", "rostro", "facial"]) and any(w in nom for w in ["facial", "solar", "glicerina"]):
                puntos += 5
            if any(w in q for w in ["pelo", "cabello", "alisado"]) and any(w in nom for w in ["champú", "acondicionador", "alisado"]):
                puntos += 5
            if any(w in q for w in ["sol", "solar", "playa", "protector"]) and "solar" in nom:
                puntos += 5
            if any(w in q for w in ["limpieza", "higiene", "aseo"]) and any(w in nom for w in ["higiene", "lavado", "limpiador", "jabón"]):
                puntos += 5
            if puntos > 0:
                coincidencias.append((puntos, cod))
        coincidencias.sort(key=lambda x: x[0], reverse=True)
        return [c[1] for c in coincidencias]

    try:
        client = _obtener_cliente()
        prods_prompt = []
        for p in catalogo_resumido:
            cod = str(p.get("codigo_barras", p.get("codigo", p.get("id", ""))))
            nom = str(p.get("nombre", ""))
            precio = float(p.get("precio_venta", p.get("precio", 0.0)))
            prods_prompt.append(f"- Código: {cod} | Producto: {nom} | Precio: ${precio:.2f}")

        texto_catalogo = "\n".join(prods_prompt)

        prompt = (
            "Eres un motor de búsqueda semántica e inteligente para una tienda de belleza, cuidado personal y limpieza en Venezuela.\n"
            f"El usuario busca: \"{consulta}\"\n\n"
            "Catálogo disponible de la tienda:\n"
            f"{texto_catalogo}\n\n"
            "Instrucciones:\n"
            "1. Analiza la intención del usuario y encuentra qué productos satisfacen su necesidad (ej: si busca 'para el cabello' recomienda champú, acondicionador, alisado; si busca 'para la cara' recomienda protector solar, jabón facial, etc.).\n"
            "2. Retorna un arreglo JSON de cadenas (strings) que contenga ÚNICAMENTE los códigos (ej: [\"PRD-001\", \"PRD-003\"]) ordenados de mayor a menor relevancia.\n"
            "3. Si ningún producto se relaciona con la búsqueda, retorna una lista vacía [].\n"
            "4. Responde en formato JSON estricto tipo [\"PRD-xxx\", ...]."
        )

        response = _generar_contenido(
            client=client,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )

        texto_resp = (response.text or "").strip()
        data = json.loads(texto_resp)
        if isinstance(data, list):
            res_ids = [str(x).strip() for x in data if x]
            return res_ids if res_ids else _fallback_busqueda()
        return _fallback_busqueda()

    except Exception as exc:
        logger.warning("Error en búsqueda semántica con Gemini: %s", exc)
        return _fallback_busqueda()


def generar_mensaje_apartado_vencido(cliente_nombre: str, productos: list) -> str:
    """
    Genera un mensaje cordial de WhatsApp para notificar la liberación de un apartado
    vencido (+7 días) y la reintegración de los productos al inventario general.
    """
    nombre_limpio = (cliente_nombre or "").strip() or "estimado/a cliente"

    items_texto = []
    if productos:
        for p in productos:
            if isinstance(p, dict):
                cant = p.get("cantidad", 1)
                item_nom = p.get("nombre", p.get("nombre_producto", "Producto"))
                items_texto.append(f"{cant}x {item_nom}")
            elif isinstance(p, str):
                items_texto.append(p)
            else:
                items_texto.append(str(p))
    texto_prods = ", ".join(items_texto) if items_texto else "sus productos reservados"

    fallback = (
        f"¡Hola {nombre_limpio}! 🌸 Esperamos que te encuentres muy bien.\n\n"
        f"Te escribimos con mucho cariño para informarte que, debido a que se cumplió el período de 7 días "
        f"para la reserva de {texto_prods}, hemos procedido a liberar los artículos nuevamente al inventario de la tienda.\n\n"
        "Si aún deseas adquirir alguno de estos productos o deseas consultar disponibilidad, "
        "con muchísimo gusto te atenderemos por aquí cuando gustes. ¡Siempre a tu orden y feliz día! ✨"
    )

    try:
        client = _obtener_cliente()
        prompt = (
            "Eres un asistente cordial y empático de una tienda de productos de belleza y cuidado personal en Venezuela.\n"
            "Redacta un mensaje de WhatsApp para un cliente cuyo apartado cumplió 7 días y ha sido liberado al inventario.\n\n"
            f"Datos:\n"
            f"- Nombre del cliente: {nombre_limpio}\n"
            f"- Productos liberados: {texto_prods}\n\n"
            "Instrucciones:\n"
            "1. Tono: Respetuoso, cálido, empático y comprensivo (estilo venezolano amable, sin reclamos ni asperezas).\n"
            "2. Explica que se cumplió el plazo de 7 días y los productos regresaron al inventario, pero que si en el futuro desea adquirirlos nuevamente, con mucho gusto estamos a su disposición.\n"
            "3. Incluye emojis apropiados (🌸, ✨, 📦, 💬).\n"
            "4. Retorna ÚNICAMENTE el texto listo para enviar por WhatsApp sin comillas ni markdown."
        )

        response = _generar_contenido(
            client=client,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.3),
        )

        texto = (response.text or "").strip()
        if texto.startswith('"') and texto.endswith('"'):
            texto = texto[1:-1].strip()
        if texto.startswith("```") and texto.endswith("```"):
            lineas = texto.split("\n")
            texto = "\n".join(lineas[1:-1]).strip()

        return texto if texto else fallback

    except Exception as exc:
        logger.warning("Error generando mensaje de apartado vencido con Gemini: %s", exc)
        return fallback


def buscar_producto_inteligente(consulta: str, catalogo_resumido: Optional[list] = None) -> Any:
    """
    Alias/envoltorio para búsqueda inteligente de productos.
    Soporta llamada con catálogo (retorna lista de IDs) o solo texto de consulta.
    """
    if catalogo_resumido is not None:
        return buscar_productos_por_intencion(consulta, catalogo_resumido)
    return (consulta or "").strip()



