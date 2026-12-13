"""
Motor Nativo Determinista Móvil para Comprobantes de Pago Móvil y Pedidos WhatsApp
(services/ocr_local_service.py)
---------------------------------------------------------------------------------------------
Motor 100% nativo para dispositivos móviles Android (puro Python estándar, cero dependencias de PC,
cero binarios externos, cero librerías de compilación C como PIL/Pillow o Tesseract).
Optimizado para comprobantes de Pago Móvil venezolano y códigos bancarios oficiales SUDEBAN.
"""

import logging
import os
import re
import struct
import unicodedata
import zlib
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import config
from utils.logger import get_logger

logger = get_logger("ocr_local_service")

# -----------------------------------------------------------------------------
# 1. Mapeo Oficial de Códigos Bancarios de 4 Dígitos (SUDEBAN Venezuela)
# -----------------------------------------------------------------------------
BANCOS_VENEZUELA: Dict[str, str] = {
    "0102": "Banco de Venezuela",
    "0134": "Banesco",
    "0105": "Banco Mercantil",
    "0108": "BBVA Provincial",
    "0191": "Banco Nacional de Crédito (BNC)",
    "0172": "Bancamiga",
    "0114": "Bancaribe",
    "0163": "Banco del Tesoro",
    "0175": "Banco Digital de los Trabajadores",
    "0156": "100% Banco",
    "0171": "Banco Activo",
    "0128": "Banco Caroní",
    "0115": "Banco Exterior",
    "0151": "BFC Banco Fondo Común",
    "0138": "Banco Plaza",
    "0137": "Banco Sofitasa",
    "0104": "Banco Venezolano de Crédito",
    "0168": "Bancrecer",
    "0177": "BANFANB",
    "0146": "Bangente",
    "0174": "Banplus",
    "0157": "DelSur",
    "0601": "IMCP",
    "0178": "N58 Banco Digital",
    "0169": "R4 / Mi Banco",
}

BANCOS_PRINCIPALES: List[Tuple[str, str]] = [
    ("0102", "Banco de Venezuela"),
    ("0134", "Banesco"),
    ("0105", "Banco Mercantil"),
    ("0108", "BBVA Provincial"),
    ("0172", "Bancamiga"),
    ("0191", "Banco Nacional de Crédito (BNC)"),
    ("0114", "Bancaribe"),
    ("0163", "Banco del Tesoro"),
]


def obtener_catalogo_bancos() -> List[Dict[str, str]]:
    """Retorna la lista completa de bancos SUDEBAN con sus códigos de 4 dígitos."""
    vistos = set()
    resultado = []
    for cod, nom in BANCOS_PRINCIPALES:
        vistos.add(cod)
        resultado.append({"codigo": cod, "nombre": nom, "etiqueta": f"{cod} - {nom}"})
    for cod, nom in BANCOS_VENEZUELA.items():
        if cod not in vistos:
            resultado.append({"codigo": cod, "nombre": nom, "etiqueta": f"{cod} - {nom}"})
    return resultado


def detectar_codigo_banco(texto_o_banco: str) -> Optional[str]:
    """Obtiene el código SUDEBAN de 4 dígitos a partir del nombre del banco o texto."""
    if not texto_o_banco:
        return None
    s = texto_o_banco.strip()
    if s in BANCOS_VENEZUELA:
        return s
    for cod, nom in BANCOS_VENEZUELA.items():
        if cod in s or nom.lower() == s.lower():
            return cod
    banco_detectado = detectar_banco(s)
    if banco_detectado != "Desconocido":
        for cod, nom in BANCOS_VENEZUELA.items():
            if nom == banco_detectado:
                return cod
    return None


# -----------------------------------------------------------------------------
# 3. Utilidades de Extracción y Normalización Determinista
# -----------------------------------------------------------------------------
def limpiar_monto_bs(monto_str: Any) -> float:
    """Convierte cadenas monetarias venezolanas (ej: 7.100,00 o 1,250.50 o 350,00) a float limpio."""
    if monto_str is None:
        return 0.0
    if isinstance(monto_str, (int, float)):
        return round(float(monto_str), 2)
    s = (
        str(monto_str)
        .strip()
        .replace("Bs.S", "")
        .replace("Bs.", "")
        .replace("Bs", "")
        .replace("VES", "")
        .replace("bs.", "")
        .replace("bs", "")
        .replace("$", "")
        .strip()
    )
    if not s:
        return 0.0
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            # Formato estándar venezolano: 7.100,00
            s = s.replace(".", "").replace(",", ".")
        else:
            # Formato internacional: 7,100.00
            s = s.replace(",", "")
    elif "," in s:
        # e.g.: 7100,00 o 125,50
        partes = s.split(",")
        if len(partes) == 2 and len(partes[1]) == 3 and len(partes[0]) <= 3:
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif "." in s:
        partes = s.split(".")
        if len(partes) > 2:
            s = "".join(partes[:-1]) + "." + partes[-1]
        elif len(partes) == 2 and len(partes[1]) == 3:
            s = s.replace(".", "")
    try:
        return round(float(s), 2)
    except Exception:
        return 0.0


def detectar_banco(texto: str) -> str:
    """
    Identifica el banco emisor o receptor en el texto OCR o cadena por:
    1. Código exacto o patrón SUDEBAN de 4 dígitos (ej: 0102, 0102****1812 o '0102 - BANCO DE VENEZUELA').
    2. Nombre comercial o palabras clave de bancos venezolanos.
    """
    if not texto:
        return "Desconocido"
    t_strip = texto.strip()
    if t_strip in BANCOS_VENEZUELA:
        return BANCOS_VENEZUELA[t_strip]

    # 1. Búsqueda por código numérico de 4 dígitos (SUDEBAN)
    for cod, nombre in BANCOS_VENEZUELA.items():
        patron_codigo = rf"(?:^|\b|\(){cod}(?:\d{{10,16}}|[\s\*\.\-\)]+\d*|\s*-\s*[A-Za-z]|\b|\))"
        if re.search(patron_codigo, texto, re.IGNORECASE):
            return nombre

    # 2. Coincidencias específicas frecuentes primero
    t_lower = texto.lower()
    if "venezuela" in t_lower or "bdv" in t_lower or "pagomovilbdv" in t_lower:
        return "Banco de Venezuela"
    if "banesco" in t_lower:
        return "Banesco"
    if "mercantil" in t_lower:
        return "Banco Mercantil"
    if "provincial" in t_lower or "bbva" in t_lower:
        return "BBVA Provincial"
    if "bnc" in t_lower or "nacional de credito" in t_lower or "nacional de crédito" in t_lower:
        return "Banco Nacional de Crédito (BNC)"
    if "bancamiga" in t_lower:
        return "Bancamiga"
    if "bancaribe" in t_lower:
        return "Bancaribe"
    if "tesoro" in t_lower:
        return "Banco del Tesoro"
    if "bicentenario" in t_lower or "trabajadores" in t_lower:
        return "Banco Digital de los Trabajadores"
    if "bancrecer" in t_lower:
        return "Bancrecer"
    if "banplus" in t_lower:
        return "Banplus"
    if "exterior" in t_lower:
        return "Banco Exterior"
    if "sofitasa" in t_lower:
        return "Banco Sofitasa"
    if "plaza" in t_lower:
        return "Banco Plaza"
    if "caroni" in t_lower or "caroní" in t_lower:
        return "Banco Caroní"
    if "fondo comun" in t_lower or "fondo común" in t_lower or "bfc" in t_lower:
        return "BFC Banco Fondo Común"
    if "banfanb" in t_lower:
        return "BANFANB"

    # 3. Búsqueda general por coincidencia de nombre en el diccionario SUDEBAN
    for cod, nombre in BANCOS_VENEZUELA.items():
        nom_limpio = (
            nombre.lower()
            .replace("banco de", "")
            .replace("banco", "")
            .replace("bbva", "")
            .replace("(", "")
            .replace(")", "")
            .strip()
        )
        if len(nom_limpio) >= 4 and nom_limpio in t_lower:
            return nombre

    return "Desconocido"


def extraer_referencia(texto: str) -> Tuple[str, str]:
    """
    Captura secuencias numéricas tras etiquetas como Operación, Referencia, Ref, Nro,
    o busca secuencias largas aisladas de 6 a 14 dígitos.
    Retorna: (referencia_4_6_digitos, referencia_completa).
    """
    if not texto:
        return "", ""

    # Búsqueda etiquetada prioritaria (con límite de palabra \b para no confundir 'destino:' con 'no:')
    patron_etiquetado = (
        r"\b(?:operaci[oó]n|referencia|ref\.?|nro\.?|no\.?|secuencia|aprobaci[oó]n|transacci[oó]n|recibo|comprobante)\b"
        r"(?:\s+de\s+pago|\s+bancaria|\s+nro\.?)?[:\s#\-]*([0-9]{4,16})"
    )
    for match_etiqueta in re.finditer(patron_etiquetado, texto, re.IGNORECASE):
        ref_full = match_etiqueta.group(1).strip()
        if ref_full in BANCOS_VENEZUELA:
            continue
        ref_final = ref_full[-6:] if len(ref_full) > 6 else ref_full
        return ref_final, ref_full

    # Búsqueda de secuencias numéricas largas independientes (8 a 14 dígitos, ej: 007809567628)
    secuencias = re.findall(r"\b([0-9]{8,14})\b", texto)
    if secuencias:
        for s in secuencias:
            if not s.startswith(("0414", "0424", "0412", "0416", "0426", "5841", "5842", "2024", "2025", "2026")):
                ref_final = s[-6:] if len(s) > 6 else s
                return ref_final, s

    # Fallback con números de 5 a 7 dígitos (evitando códigos de banco SUDEBAN de 4 dígitos y años)
    sec_cortas = re.findall(r"\b([0-9]{4,7})\b", texto)
    for s in sec_cortas:
        if s in BANCOS_VENEZUELA:
            continue
        if s in ("2024", "2025", "2026", "2027"):
            continue
        return (s[-6:] if len(s) > 6 else s), s

    return "", ""


def extraer_monto_bs(texto: str) -> float:
    """Extrae el monto monetario en bolívares de un comprobante o mensaje de Pago Móvil."""
    if not texto:
        return 0.0

    # Patrón 1: Monto precedido o sucedido explícitamente por Bs / VES / Monto
    patron_con_etiqueta = (
        r"(?:monto|total|importe|pagado|cantidad|por)\s*[:\s]*?(?:Bs\.?\s*S?|VES)?\s*[:\s]*?"
        r"([0-9]{1,3}(?:\.[0-9]{3})*,[0-9]{2}|[0-9]{1,3}(?:,[0-9]{3})*\.[0-9]{2}|[0-9]+,[0-9]{2}|[0-9]+\.[0-9]{2})"
    )
    for m in re.finditer(patron_con_etiqueta, texto, re.IGNORECASE):
        monto = limpiar_monto_bs(m.group(1))
        if monto > 0:
            return monto

    # Patrón 2: Símbolo Bs / VES explícito antes o después de un número (con o sin decimales)
    patron_simbolo = (
        r"(?:Bs\.?\s*S?|VES)\s*([0-9]{1,3}(?:\.[0-9]{3})*(?:,[0-9]{2})?|[0-9]+(?:[\.,][0-9]{2})?)"
        r"|([0-9]{1,3}(?:\.[0-9]{3})*(?:,[0-9]{2})?|[0-9]+(?:[\.,][0-9]{2})?)\s*(?:Bs\.?\s*S?|VES)\b"
    )
    for m in re.finditer(patron_simbolo, texto, re.IGNORECASE):
        val_str = m.group(1) or m.group(2)
        monto = limpiar_monto_bs(val_str)
        if monto > 0:
            return monto

    # Patrón 3: Cualquier formato monetario con decimales venezolanos (ej: 7.100,00)
    patron_generico = r"\b([0-9]{1,3}(?:\.[0-9]{3})*,[0-9]{2}|[0-9]+,[0-9]{2})\b"
    match_gen = re.search(patron_generico, texto)
    if match_gen:
        monto = limpiar_monto_bs(match_gen.group(1))
        if monto > 0:
            return monto

    return 0.0


def extraer_telefono(texto: str) -> Optional[str]:
    """Extrae un número celular venezolano si está presente (0414, 0424, 0412, 0416, 0426)."""
    if not texto:
        return None
    match = re.search(r"\b(0414|0424|0412|0416|0426)[\-\s]?(\d{7})\b", texto)
    if match:
        return f"{match.group(1)}{match.group(2)}"
    match_intl = re.search(r"\b58(414|424|412|416|426)[\-\s]?(\d{7})\b", texto)
    if match_intl:
        return f"0{match_intl.group(1)}{match_intl.group(2)}"
    return None


def extraer_fecha(texto: str) -> Optional[str]:
    """Extrae una fecha en formato DD/MM/YYYY o YYYY-MM-DD."""
    if not texto:
        return None
    m_ddmmyyyy = re.search(r"\b([0-3]?[0-9][/-][0-1]?[0-9][/-][12][0-9]{3})\b", texto)
    if m_ddmmyyyy:
        return m_ddmmyyyy.group(1)
    m_yyyymmdd = re.search(r"\b([12][0-9]{3}[/-][0-1]?[0-9][/-][0-3]?[0-9])\b", texto)
    return m_yyyymmdd.group(1) if m_yyyymmdd else None


# -----------------------------------------------------------------------------
# 4. Motor Nativo Determinista de Texto / SMS / WhatsApp (100% Móvil Offline)
# -----------------------------------------------------------------------------
def procesar_texto_comprobante(
    texto: str,
    metodo: str = "Motor Nativo SUDEBAN",
) -> Dict[str, Any]:
    """
    Analiza de forma 100% nativa y determinista cualquier texto de comprobante
    (SMS bancario, notificación de Pago Móvil, mensaje de WhatsApp o salida OCR)
    usando el diccionario oficial SUDEBAN (`BANCOS_VENEZUELA`).
    """
    texto_limpio = (texto or "").strip()
    if not texto_limpio:
        return {
            "referencia": "",
            "referencia_completa": "",
            "monto_bs": 0.0,
            "banco": "Desconocido",
            "banco_origen": "Desconocido",
            "codigo_banco": None,
            "telefono": None,
            "telefono_origen": None,
            "fecha": None,
            "es_comprobante_valido": False,
            "metodo": metodo,
            "texto_ocr": "",
        }

    banco = detectar_banco(texto_limpio)
    codigo_banco = detectar_codigo_banco(banco if banco != "Desconocido" else texto_limpio)
    ref_final, ref_completa = extraer_referencia(texto_limpio)
    monto_bs = extraer_monto_bs(texto_limpio)
    telefono = extraer_telefono(texto_limpio)
    fecha = extraer_fecha(texto_limpio)

    es_valido = bool(ref_final or monto_bs > 0 or banco != "Desconocido")
    seguridad = verificar_seguridad_comprobante(texto_ocr=texto_limpio, fecha_extraida=fecha)

    return {
        "referencia": ref_final,
        "referencia_completa": ref_completa,
        "monto_bs": monto_bs,
        "banco": banco,
        "banco_origen": banco,
        "codigo_banco": codigo_banco,
        "telefono": telefono,
        "telefono_origen": telefono,
        "fecha": fecha,
        "es_comprobante_valido": es_valido,
        "metodo": metodo,
        "texto_ocr": texto_limpio,
        **seguridad,
    }


def _extraer_textos_binarios_imagen(datos: bytes) -> List[str]:
    """
    Extrae cadenas de texto y metadatos embebidos (chunks PNG tEXt/zTXt/iTXt y cadenas EXIF/ASCII)
    directamente desde el flujo binario utilizando 100% Python estándar (struct, zlib, re) sin PIL.
    """
    textos: List[str] = []
    if not datos:
        return textos

    # 1. Si es un archivo PNG, parsear chunks tEXt, zTXt e iTXt nativamente
    if datos.startswith(b"\x89PNG\r\n\x1a\n"):
        pos = 8
        longitud_total = len(datos)
        while pos + 8 <= longitud_total:
            try:
                length, chunk_type = struct.unpack(">I4s", datos[pos : pos + 8])
                chunk_data = datos[pos + 8 : pos + 8 + length]
                pos += 12 + length
                if chunk_type == b"tEXt":
                    partes = chunk_data.split(b"\x00", 1)
                    val = partes[-1].decode("utf-8", errors="ignore").strip()
                    if len(val) > 3:
                        textos.append(val)
                elif chunk_type == b"zTXt":
                    partes = chunk_data.split(b"\x00", 1)
                    if len(partes) == 2 and len(partes[1]) > 1:
                        decomp = zlib.decompress(partes[1][1:]).decode("utf-8", errors="ignore").strip()
                        if len(decomp) > 3:
                            textos.append(decomp)
                elif chunk_type == b"iTXt":
                    val = chunk_data.replace(b"\x00", b" ").decode("utf-8", errors="ignore").strip()
                    if len(val) > 3:
                        textos.append(val)
                elif chunk_type == b"IEND":
                    break
            except Exception:
                break

    # 2. Escanear secuencias legibles ASCII/UTF-8 en cabeceras EXIF/comentarios si contienen términos bancarios
    if not textos:
        try:
            candidatos = re.findall(rb"[ -~\xc0-\xff]{6,}", datos[:65536])
            claves = ("ref", "operaci", "bdv", "banesco", "mercantil", "provincial", "bancamiga", "0102", "0134", "0105", "0108", "bs", "pago")
            for cand in candidatos:
                s = cand.decode("latin-1", errors="ignore").strip()
                s_low = s.lower()
                if any(k in s_low for k in claves):
                    textos.append(s)
        except Exception:
            pass

    return textos


def extraer_datos_nativos_imagen(
    imagen_bytes: Optional[bytes] = None,
    ruta_imagen: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Extractor 100% nativo para Android (puro Python estándar sin PIL ni binarios externos):
    Inspecciona metadatos embebidos en la imagen (chunks PNG/EXIF) y el nombre del archivo
    para extraer banco SUDEBAN, referencia y monto si están presentes.
    """
    fragmentos_texto: List[str] = []

    if ruta_imagen:
        nombre_archivo = os.path.basename(ruta_imagen)
        if any(
            k in nombre_archivo.lower()
            for k in ("ref", "bdv", "banesco", "mercantil", "pago", "0102", "0134", "0105", "0108", "bs")
        ):
            fragmentos_texto.append(nombre_archivo)

    datos_binarios = imagen_bytes
    if not datos_binarios and ruta_imagen and os.path.exists(ruta_imagen):
        try:
            with open(ruta_imagen, "rb") as f:
                datos_binarios = f.read()
        except Exception:
            datos_binarios = None

    if datos_binarios:
        fragmentos_texto.extend(_extraer_textos_binarios_imagen(datos_binarios))

    if not fragmentos_texto:
        return None

    texto_combinado = "\n".join(fragmentos_texto)
    resultado = procesar_texto_comprobante(texto_combinado, metodo="Motor Nativo Móvil (SUDEBAN)")
    if resultado.get("es_comprobante_valido") and (
        resultado.get("referencia") or resultado.get("monto_bs", 0.0) > 0
    ):
        return resultado
    return None


# -----------------------------------------------------------------------------
# 5. Función de Extracción Determinista Móvil (100% Nativa sin dependencias PC)
# -----------------------------------------------------------------------------
def extraer_datos_comprobante_local(
    ruta_imagen: Optional[str] = None,
    imagen_bytes: Optional[bytes] = None,
) -> Dict[str, Any]:
    """
    Procesa los metadatos y texto nativo de la imagen usando el motor determinista SUDEBAN
    100% móvil (sin PIL ni Tesseract).
    """
    if not imagen_bytes and (not ruta_imagen or not os.path.exists(ruta_imagen)):
        raise ValueError("No se proporcionó una ruta de imagen ni búfer binario válido.")

    resultado = extraer_datos_nativos_imagen(imagen_bytes=imagen_bytes, ruta_imagen=ruta_imagen)
    if not resultado:
        raise ValueError("La imagen no contiene metadatos textuales legibles en modo offline.")

    return resultado



def _quitar_acentos(s: str) -> str:
    """Elimina tildes y diacríticos para comparaciones tolerantes de nombres de productos."""
    if not s:
        return ""
    return "".join(
        c for c in unicodedata.normalize("NFD", str(s)) if unicodedata.category(c) != "Mn"
    ).lower()


def verificar_seguridad_comprobante(
    texto_ocr: str = "",
    fecha_extraida: Optional[str] = None,
    telefono_destino: Optional[str] = None,
    cedula_destino: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Detector Anti-Fraude Automático para Captures de Pago Móvil (Negocio 100% Online):
    1. Verifica si el teléfono o cédula destino visibles en el comprobante coinciden con
       los datos oficiales del comercio (`config.PAGO_MOVIL_TELEFONO`, `config.PAGO_MOVIL_CEDULA`).
    2. Verifica si la fecha del comprobante corresponde al día de hoy o si es de una fecha pasada.
    """
    tel_comercio_raw = getattr(config, "PAGO_MOVIL_TELEFONO", "0412-0000000")
    ci_comercio_raw = getattr(config, "PAGO_MOVIL_CEDULA", "V-00000000")
    tel_comercio = re.sub(r"\D", "", str(tel_comercio_raw))[-10:]
    ci_comercio = re.sub(r"\D", "", str(ci_comercio_raw))

    txt = texto_ocr or ""

    # Extraer teléfono destino si no fue provisto explícitamente
    tel_dest_detectado = re.sub(r"\D", "", str(telefono_destino or ""))
    if not tel_dest_detectado and txt:
        m_dest = re.search(
            r"(?:destino|receptor|beneficiario|al\s+telefono|a\s+favor\s+de)[:\s]*([0-9\-\s]{10,15})",
            txt,
            re.IGNORECASE,
        )
        if m_dest:
            tel_dest_detectado = re.sub(r"\D", "", m_dest.group(1))
        elif tel_comercio and tel_comercio in re.sub(r"\D", "", txt):
            tel_dest_detectado = tel_comercio

    # Extraer cédula/identificación destino si no fue provista explícitamente
    ci_dest_detectada = re.sub(r"\D", "", str(cedula_destino or ""))
    if not ci_dest_detectada and txt:
        m_ci = re.search(
            r"(?:identificaci[oó]n|c[eé]dula|rif|ci|documento)[:\s]*[VJEGPvjegp\-\s]*([0-9\.]{6,11})",
            txt,
            re.IGNORECASE,
        )
        if m_ci:
            ci_dest_detectada = re.sub(r"\D", "", m_ci.group(1))
        elif ci_comercio and ci_comercio in re.sub(r"\D", "", txt):
            ci_dest_detectada = ci_comercio

    tel_coincide: Optional[bool] = None
    if len(tel_dest_detectado) >= 10 and tel_comercio:
        tel_coincide = (tel_dest_detectado[-10:] == tel_comercio[-10:])

    ci_coincide: Optional[bool] = None
    if len(ci_dest_detectada) >= 6 and ci_comercio:
        ci_coincide = (ci_dest_detectada == ci_comercio)

    if tel_coincide is False or ci_coincide is False:
        destino_verificado: Optional[bool] = False
    elif tel_coincide is True or ci_coincide is True:
        destino_verificado = True
    else:
        destino_verificado = None

    # Evaluar si la fecha del comprobante corresponde al día de hoy
    es_fecha_hoy: Optional[bool] = None
    fecha_norm = (fecha_extraida or "").strip()
    if not fecha_norm and txt:
        fecha_norm = extraer_fecha(txt) or ""

    hoy_dt = datetime.now().date()
    if fecha_norm:
        for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d", "%d/%m/%y"):
            try:
                f_parsed = datetime.strptime(fecha_norm, fmt).date()
                es_fecha_hoy = (f_parsed == hoy_dt)
                break
            except ValueError:
                continue

    alertas: List[str] = []
    if destino_verificado is False:
        if tel_coincide is False:
            alertas.append(
                f"🔴 ¡ALERTA DE DESTINO! El teléfono destino ({tel_dest_detectado}) NO coincide con tu Pago Móvil ({tel_comercio_raw})."
            )
        if ci_coincide is False:
            alertas.append(
                f"🔴 ¡ALERTA DE CÉDULA! La cédula destino ({ci_dest_detectada}) NO coincide con la tuya ({ci_comercio_raw})."
            )
    elif destino_verificado is True:
        detalles_ok = []
        if tel_coincide:
            detalles_ok.append(f"Telf {tel_comercio_raw}")
        if ci_coincide:
            detalles_ok.append(f"CI {ci_comercio_raw}")
        alertas.append(f"🛡️ Destino verificado ({', '.join(detalles_ok)})")

    if es_fecha_hoy is False and fecha_norm:
        alertas.append(f"📅 OJO: Fecha del comprobante ({fecha_norm}) no es de hoy ({hoy_dt.strftime('%d/%m/%Y')})")
    elif es_fecha_hoy is True and fecha_norm:
        alertas.append(f"📅 Fecha de hoy verificada ({fecha_norm})")

    return {
        "destino_verificado": destino_verificado,
        "telefono_destino_detectado": tel_dest_detectado or None,
        "cedula_destino_detectada": ci_dest_detectada or None,
        "es_fecha_hoy": es_fecha_hoy,
        "fecha_evaluada": fecha_norm or None,
        "alertas_seguridad": alertas,
        "resumen_seguridad": " • ".join(alertas) if alertas else "",
    }



def armar_pedido_desde_texto_whatsapp(
    texto: str,
    catalogo: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Automatización 100% Nativa para Negocios Online:
    Analiza un mensaje de WhatsApp enviado por un cliente (o notificación de pago) y:
    1. Si es un comprobante/SMS de Pago Móvil, lo identifica automáticamente (`es_pago_movil=True`).
    2. Extrae los productos del catálogo mencionados y sus cantidades (ej. '2 shampoos sin sal y 1 baño de crema').
    3. Extrae teléfono del cliente, nombre (si se presenta) y dirección de entrega / delivery.
    """
    texto_limpio = (texto or "").strip()
    if not texto_limpio:
        return {
            "es_pago_movil": False,
            "items_detectados": [],
            "cliente_nombre": "",
            "cliente_telefono": "",
            "direccion": "",
            "quiere_delivery": False,
            "datos_pago": {},
        }

    # 1. Detectar si el mensaje es principalmente un SMS/notificación de Pago Móvil
    datos_pm = procesar_texto_comprobante(texto_limpio)
    palabras_pago = ("pagomovil", "pago movil", "operacion", "referencia", "ref:", "ref ", "transaccion", "comprobante")
    txt_norm_global = _quitar_acentos(texto_limpio)
    parece_pago = any(k in txt_norm_global for k in palabras_pago) and (
        bool(datos_pm.get("referencia")) and float(datos_pm.get("monto_bs") or 0.0) > 0
    )

    # 2. Extraer teléfono del cliente (ignorando el teléfono propio de la tienda)
    tel_tienda = re.sub(r"\D", "", getattr(config, "PAGO_MOVIL_TELEFONO", "04120000000"))[-10:]
    telefonos_hallados = re.findall(r"\b(?:58|0)?(4(?:14|24|12|16|26)[\-\s]?\d{7})\b", texto_limpio)
    cliente_telefono = ""
    for t_raw in telefonos_hallados:
        t_dig = re.sub(r"\D", "", t_raw)
        if t_dig[-10:] != tel_tienda:
            cliente_telefono = "0" + t_dig[-10:]
            break

    # 3. Extraer nombre del cliente si viene etiquetado o en saludo ("Soy María Pérez", "Nombre: Ana Gómez")
    cliente_nombre = ""
    patrones_nombre = [
        r"(?:nombre|cliente|recibe|para)[:\s]+([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){0,2})",
        r"(?:hola\s+)?(?:soy|mi\s+nombre\s+es)\s+([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){0,2})",
    ]
    for pat in patrones_nombre:
        m_nom = re.search(pat, texto_limpio, re.IGNORECASE)
        if m_nom:
            cand = m_nom.group(1).strip()
            # Cortar palabras que no forman parte del nombre
            for stop_w in ("quiero", "quisiera", "necesito", "me", "para", "con", "direccion", "telefono", "telf", "cel"):
                cand = re.split(rf"\b{stop_w}\b", cand, flags=re.IGNORECASE)[0].strip()
            if len(cand) >= 2:
                cliente_nombre = cand.title()
                break

    # 4. Extraer dirección de entrega / delivery
    direccion = ""
    patrones_dir = [
        r"(?:direcci[oó]n(?:\s+de\s+entrega)?|entregar\s+en|enviar\s+a|ubicaci[oó]n|delivery\s+a|delivery\s+en)[:\s]+([^\n\r\.]+)",
        r"\b((?:urb\.?|urbanizaci[oó]n|av\.?|avenida|calle|sector|residencias|res\.?|conjunto|cc|centro\s+comercial)\s+[^\n\r]{5,80})",
    ]
    for pat_d in patrones_dir:
        m_dir = re.search(pat_d, texto_limpio, re.IGNORECASE)
        if m_dir:
            direccion = m_dir.group(1).strip(" .,-;")
            break

    quiere_delivery = bool(direccion) or any(
        w in txt_norm_global for w in ("delivery", "domicilio", "envio", "motorizado", "entregar en")
    )

    # 5. Emparejar productos del catálogo oficial con cantidades
    MAPA_NUMEROS = {
        "un": 1, "una": 1, "uno": 1,
        "dos": 2, "par": 2,
        "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6,
    }
    STOPWORDS_PROD = {"de", "para", "con", "el", "la", "los", "las", "en", "y", "o", "295ml", "500ml", "ml"}

    items_detectados: List[Dict[str, Any]] = []
    pids_vistos = set()
    # Ordenar catálogo dando prioridad a nombres más específicos (ej. "Mini Kit Higiene" antes que "Kit Higiene")
    catalogo_ordenado = sorted(
        catalogo or [],
        key=lambda p: len(str(p.get("nombre", ""))),
        reverse=True,
    )

    texto_trabajo = txt_norm_global
    for prod in catalogo_ordenado:
        pid = int(prod.get("id", 0))
        nombre_original = str(prod.get("nombre", "")).strip()
        if not nombre_original:
            continue

        # Limpiar paréntesis como (295ml) para facilitar el match natural en WhatsApp
        nombre_sin_paren = re.sub(r"\([^)]*\)", "", nombre_original).strip()
        norm_nombre = _quitar_acentos(nombre_sin_paren)

        # Generar frases alias naturales para cada producto
        aliases = [norm_nombre]
        if "/" in norm_nombre:
            for parte in norm_nombre.split("/"):
                p_clean = parte.strip()
                if len(p_clean) >= 4:
                    aliases.append(p_clean)
        # Alias adicionales comunes en Venezuela (shampoo <-> champu)
        for al in list(aliases):
            if "champu" in al:
                aliases.append(al.replace("champu", "shampoo"))
                aliases.append(al.replace("champu", "shampo"))
            if "sin sal" in al:
                aliases.append("sin sal")
            if "bano de crema" in al:
                aliases.append("bano de crema")
            if "hidratacion" in al:
                aliases.append("hidratacion")
            if "alisado" in al:
                aliases.append("alisado organico")
                aliases.append("alisado")
            if "acondicionador" in al:
                aliases.append("acondicionador")
            if "ninos" in al:
                aliases.append("champu de ninos")
                aliases.append("shampoo de ninos")
                aliases.append("champu infantil")
            if "intimo" in al:
                aliases.append("jabon intimo")
                aliases.append("gel intimo")
            if "corporal" in al:
                aliases.append("crema corporal")
                aliases.append("crema hidratante")

        # Ordenar aliases por longitud descendente
        aliases = sorted(set(a for a in aliases if len(a) >= 4), key=len, reverse=True)

        match_hallado = None
        alias_usado = ""
        for al in aliases:
            m_al = re.search(rf"\b{re.escape(al)}s?\b", texto_trabajo)
            if m_al:
                match_hallado = m_al
                alias_usado = al
                break

        if match_hallado and pid not in pids_vistos:
            # Buscar cantidad justo antes o después de la mención del producto
            inicio_m = match_hallado.start()
            contexto_previo = texto_trabajo[max(0, inicio_m - 18) : inicio_m]
            cantidad = 1

            m_num = re.search(r"(\d+)\s*(?:x|unidades?|uds?|potes?|frascos?)?\s*$", contexto_previo)
            if m_num:
                cantidad = max(1, min(50, int(m_num.group(1))))
            else:
                m_pal = re.search(r"\b(un|una|uno|dos|par|tres|cuatro|cinco|seis)\s+(?:de\s+)?$", contexto_previo)
                if m_pal:
                    cantidad = MAPA_NUMEROS.get(m_pal.group(1), 1)

            pids_vistos.add(pid)
            items_detectados.append({
                "producto_id": pid,
                "nombre": nombre_original,
                "precio_venta": float(prod.get("precio_venta", 0.0)),
                "stock_actual": int(prod.get("stock_actual", 99)),
                "cantidad": cantidad,
            })
            # Enmascarar el fragmento encontrado para no duplicar con sub-nombres (ej. "Kit Higiene" tras "Mini Kit Higiene")
            texto_trabajo = (
                texto_trabajo[: match_hallado.start()]
                + (" " * (match_hallado.end() - match_hallado.start()))
                + texto_trabajo[match_hallado.end() :]
            )

    return {
        "es_pago_movil": parece_pago and len(items_detectados) == 0,
        "items_detectados": items_detectados,
        "cliente_nombre": cliente_nombre,
        "cliente_telefono": cliente_telefono,
        "direccion": direccion,
        "quiere_delivery": quiere_delivery,
        "datos_pago": datos_pm if (datos_pm.get("referencia") or datos_pm.get("monto_bs", 0) > 0) else {},
    }
