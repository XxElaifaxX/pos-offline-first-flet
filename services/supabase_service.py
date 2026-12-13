"""
Capa de Datos y Servicios de Supabase (services/supabase_service.py)
-------------------------------------------------------------------
Maneja las operaciones CRUD contra las tablas relacionales de Supabase (PostgreSQL):
- productos
- clientes
- ventas
- pagos_venta
- detalle_ventas
- apartados
- detalle_apartados
- abonos_apartados
- entregas_apartados
- metas_ventas
- configuracion
"""

from datetime import datetime, date, timedelta
from utils.logger import get_logger

logger = get_logger("supabase_service")
import threading
from typing import Any, Dict, List, Optional, Tuple
from supabase import Client, create_client

import config
from config import (
    SUPABASE_URL,
    SUPABASE_KEY,
    META_VENTAS_DIARIA_USD,
    META_VENTAS_MENSUAL_USD,
    CATALOGO_OFICIAL,
    METODO_PAGO_MOVIL,
    METODO_EFECTIVO_USD,
)


class SupabaseService:
    """Servicio singleton para interactuar con la base de datos Supabase."""

    _instancia: Optional["SupabaseService"] = None

    def __new__(cls) -> "SupabaseService":
        if cls._instancia is None:
            cls._instancia = super(SupabaseService, cls).__new__(cls)
            cls._instancia._inicializar()
        return cls._instancia

    def _inicializar(self) -> None:
        """Inicializa el cliente de Supabase si existen credenciales configuradas."""
        self.client: Optional[Client] = None
        if SUPABASE_URL and SUPABASE_KEY:
            try:
                self.client = create_client(SUPABASE_URL, SUPABASE_KEY)
            except Exception as exc:
                logger.warning(f"No se pudo inicializar cliente Supabase (modo offline): {exc}")
                self.client = None

    # =========================================================================
    # CONFIGURACIÓN
    # =========================================================================

    def obtener_configuracion(self) -> Dict[str, str]:
        """Obtiene todas las variables de configuración desde Supabase."""
        try:
            res = self.client.table("configuracion").select("clave, valor").execute()
            if res.data:
                return {item["clave"]: item["valor"] for item in res.data}
            return {}
        except Exception as e:
            logger.warning("Error al obtener configuración de Supabase: %s", e)
            return {}

    def guardar_configuracion(self, clave: str, valor: str) -> bool:
        """Guarda o actualiza un valor de configuración."""
        try:
            self.client.table("configuracion").upsert(
                {"clave": clave, "valor": str(valor).strip()}
            ).execute()
            return True
        except Exception as e:
            logger.warning("Error al guardar configuración: %s", e)
            return False

    # =========================================================================
    # PRODUCTOS E INVENTARIO
    # =========================================================================

    def obtener_productos(self) -> List[Dict[str, Any]]:
        """
        Carga los productos de la tabla 'productos' ordenados por 'id' y sincroniza la tabla
        `productos` de SQLite (`db_pos.db`) como Fuente Única de Verdad.
        Si no hay conexión a internet, devuelve el catálogo desde SQLite (`db_pos.db`),
        eliminando cualquier diccionario hardcodeado con stock de 50 unidades.
        """
        from database import DatabaseManager

        db_local = DatabaseManager()
        try:
            res = (
                self.client.table("productos")
                .select("*")
                .order("id")
                .execute()
            )
            productos = res.data or []
            if productos:
                for p in productos:
                    if "imagen_url" not in p:
                        p["imagen_url"] = None
                db_local.sincronizar_productos_desde_nube(productos)
                return db_local.obtener_productos_catalogo()
        except Exception as e:
            logger.warning("Aviso al consultar productos en Supabase (usando SQLite local): %s", e)

        return db_local.obtener_productos_catalogo()

    def actualizar_producto(
        self,
        producto_id: int,
        stock_actual: Optional[int] = None,
        precio_venta: Optional[float] = None,
        precio_costo: Optional[float] = None,
        nombre: Optional[str] = None,
        descripcion: Optional[str] = None,
        codigo_barras: Optional[str] = None,
        imagen_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Actualiza stock_actual, precios y campos de un producto en SQLite local (inmediato)
        y en Supabase (tabla 'productos').
        """
        payload: Dict[str, Any] = {}
        if stock_actual is not None:
            payload["stock_actual"] = int(stock_actual)
        if precio_venta is not None:
            payload["precio_venta"] = float(precio_venta)
        if precio_costo is not None:
            payload["precio_costo"] = float(precio_costo)
        if nombre is not None:
            payload["nombre"] = str(nombre).strip()
        if descripcion is not None:
            payload["descripcion"] = str(descripcion).strip()
        if codigo_barras is not None:
            payload["codigo_barras"] = str(codigo_barras).strip()
        if imagen_url is not None:
            payload["imagen_url"] = str(imagen_url).strip()

        if not payload:
            return {}

        # Actualizar primero la Fuente Única de Verdad en SQLite (`db_pos.db`)
        try:
            from database import DatabaseManager
            db_local = DatabaseManager()
            if stock_actual is not None and len(payload) == 1:
                db_local.ajustar_stock_directo(int(producto_id), absoluto_actual=int(stock_actual))
            else:
                conn = db_local.obtener_conexion()
                try:
                    sets = ", ".join(f"{k} = ?" for k in payload.keys())
                    vals = list(payload.values()) + [int(producto_id)]
                    conn.execute(f"UPDATE productos SET {sets} WHERE id = ?;", vals)
                    conn.commit()
                finally:
                    conn.close()
        except Exception as ex_loc:
            logger.warning("Aviso actualizando producto en SQLite local: %s", ex_loc)

        res = (
            self.client.table("productos")
            .update(payload)
            .eq("id", int(producto_id))
            .execute()
        )
        return (res.data or [{}])[0]

    def actualizar_stock_producto(
        self, producto_id: int, delta_actual: int = 0, delta_reservado: int = 0
    ) -> None:
        """
        Ajusta el stock_actual y/o stock_reservado de un producto tanto en SQLite local
        como en Supabase. Valida que el stock_actual no sea negativo si se descuenta.
        """
        try:
            from database import DatabaseManager
            DatabaseManager().ajustar_stock_directo(
                int(producto_id),
                delta_actual=int(delta_actual),
                delta_reservado=int(delta_reservado),
            )
        except Exception:
            pass

        # Intentar RPC atómico si existe en Supabase
        if delta_actual < 0 and delta_reservado == 0:
            try:
                res_rpc = self.client.rpc("descontar_stock_atomico", {
                    "p_producto_id": producto_id,
                    "p_cantidad": abs(delta_actual),
                }).execute()
                if res_rpc.data is True:
                    return
            except Exception:
                pass

        res = (
            self.client.table("productos")
            .select("stock_actual, stock_reservado, nombre")
            .eq("id", producto_id)
            .limit(1)
            .execute()
        )
        if not res.data:
            return

        prod = res.data[0]
        actual = int(prod.get("stock_actual", 0))
        if delta_actual < 0 and actual < abs(delta_actual):
            nombre_p = prod.get("nombre", f"#{producto_id}")
            raise ValueError(
                f"Inventario insuficiente: El producto {nombre_p} acaba de agotarse."
            )

        nuevo_actual = max(0, actual + delta_actual)
        nuevo_reservado = max(0, int(prod.get("stock_reservado", 0)) + delta_reservado)

        self.client.table("productos").update({
            "stock_actual": nuevo_actual,
            "stock_reservado": nuevo_reservado,
        }).eq("id", producto_id).execute()

    # =========================================================================
    # CLIENTES
    # =========================================================================

    def upsert_cliente(self, nombre: str, telefono: str, direccion: str = "") -> None:
        """Registra o actualiza un cliente en la tabla 'clientes'."""
        nom = (nombre or "").strip()
        tel = (telefono or "").strip()
        direc = (direccion or "").strip()
        if not nom or not tel:
            return

        try:
            ahora = datetime.now().isoformat()
            # Buscar si ya existe por teléfono
            existe = (
                self.client.table("clientes")
                .select("id, direccion")
                .eq("telefono", tel)
                .limit(1)
                .execute()
            )
            payload = {
                "nombre": nom,
                "ultima_actualizacion": ahora,
            }
            if direc:
                payload["direccion"] = direc

            if existe.data:
                cid = existe.data[0]["id"]
                self.client.table("clientes").update(payload).eq("id", cid).execute()
            else:
                payload["telefono"] = tel
                self.client.table("clientes").insert(payload).execute()
        except Exception as e:
            # Fallback en caso de que la columna 'direccion' no esté presente en Supabase
            try:
                payload_seguro = {
                    "nombre": nom,
                    "ultima_actualizacion": datetime.now().isoformat(),
                }
                if existe.data:
                    self.client.table("clientes").update(payload_seguro).eq("id", existe.data[0]["id"]).execute()
                else:
                    payload_seguro["telefono"] = tel
                    self.client.table("clientes").insert(payload_seguro).execute()
            except Exception as e2:
                logger.warning("Error en upsert_cliente: %s", e2)

    def buscar_cliente(self, criterio: str) -> Optional[Dict[str, Any]]:
        """
        Busca un cliente frecuente por teléfono o nombre en 'clientes' o 'ventas'.
        Retorna diccionario con 'nombre', 'telefono', 'direccion' si encuentra coincidencia.
        """
        crit = (criterio or "").strip()
        if not crit or len(crit) < 3:
            return None

        # 1. Buscar en la tabla 'clientes'
        try:
            res = (
                self.client.table("clientes")
                .select("*")
                .or_(f"telefono.ilike.%{crit}%,nombre.ilike.%{crit}%")
                .order("id", desc=True)
                .limit(1)
                .execute()
            )
            if res.data:
                cli = res.data[0]
                dir_habitual = cli.get("direccion") or ""
                # Si no tiene dirección en clientes, buscar si hay alguna venta con delivery reciente
                if not dir_habitual:
                    res_v = (
                        self.client.table("ventas")
                        .select("notas")
                        .eq("cliente_telefono", cli.get("telefono", ""))
                        .order("id", desc=True)
                        .limit(3)
                        .execute()
                    )
                    for v in (res_v.data or []):
                        notas = v.get("notas") or ""
                        if "Dirección:" in notas:
                            dir_habitual = notas.split("Dirección:")[1].split("\n")[0].strip()
                            break

                return {
                    "id": cli.get("id"),
                    "nombre": cli.get("nombre", ""),
                    "telefono": cli.get("telefono", ""),
                    "direccion": dir_habitual,
                }
        except Exception as e:
            logger.warning("Error buscando cliente en Supabase clientes: %s", e)

        # 2. Fallback: buscar en ventas recientes
        try:
            res_v = (
                self.client.table("ventas")
                .select("cliente_nombre, cliente_telefono, notas")
                .or_(f"cliente_telefono.ilike.%{crit}%,cliente_nombre.ilike.%{crit}%")
                .order("id", desc=True)
                .limit(1)
                .execute()
            )
            if res_v.data:
                v = res_v.data[0]
                dir_hab = ""
                notas = v.get("notas") or ""
                if "Dirección:" in notas:
                    dir_hab = notas.split("Dirección:")[1].split("\n")[0].strip()
                return {
                    "nombre": v.get("cliente_nombre", ""),
                    "telefono": v.get("cliente_telefono", ""),
                    "direccion": dir_hab,
                }
        except Exception:
            pass

        return None


    def obtener_ultima_compra_cliente(self, criterio: str) -> List[Dict[str, Any]]:
        """
        Obtiene los productos y cantidades del último pedido activo de un cliente frecuente
        para el botón '🔄 Repetir su última compra' en 1 toque.
        """
        crit = (criterio or "").strip()
        if not crit or len(crit) < 3:
            return []
        try:
            res_v = (
                self.client.table("ventas")
                .select("id, estado, detalle_ventas(producto_id, cantidad, precio_unitario, productos(nombre, precio_venta, stock_actual))")
                .or_(f"cliente_telefono.ilike.%{crit}%,cliente_nombre.ilike.%{crit}%")
                .eq("estado", "ACTIVA")
                .order("id", desc=True)
                .limit(1)
                .execute()
            )
            if not res_v.data:
                return []
            venta = res_v.data[0]
            detalles = venta.get("detalle_ventas") or []
            items = []
            for d in detalles:
                p_info = d.get("productos") if isinstance(d.get("productos"), dict) else {}
                pid = int(d.get("producto_id", 0) or 0)
                if pid <= 0:
                    continue
                items.append({
                    "producto_id": pid,
                    "nombre": (p_info or {}).get("nombre") or f"Producto #{pid}",
                    "precio_venta": float((p_info or {}).get("precio_venta") or d.get("precio_unitario") or 0.0),
                    "stock_actual": int((p_info or {}).get("stock_actual", 99) or 99),
                    "cantidad": max(1, int(d.get("cantidad", 1) or 1)),
                })
            return items
        except Exception as e:
            logger.debug(f"Aviso consultando última compra del cliente: {e}")
            return []

    # =========================================================================
    # VALIDACIÓN DE REFERENCIA ÚNICA
    # =========================================================================

    def validar_referencia_unica(self, referencia: str) -> Tuple[bool, str]:
        """
        Verifica si el número de referencia bancaria ya existe en 'pagos_venta', 'ventas'
        o 'abonos_apartados' con fecha reciente para evitar cobros duplicados en entornos multiusuario.
        Retorna (es_valida, mensaje_error).
        """
        ref = (referencia or "").strip()
        if not ref or ref.lower() in ("abono inicial", "efectivo", "s/r", "0"):
            return True, ""

        hace_7_dias = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")

        try:
            # 1. Verificar en pagos_venta (con ventas recientes activas)
            res_pagos = (
                self.client.table("pagos_venta")
                .select("id, venta_id, referencia, ventas(fecha_hora, estado)")
                .eq("referencia", ref)
                .order("id", desc=True)
                .limit(5)
                .execute()
            )
            for p in (res_pagos.data or []):
                v_info = p.get("ventas") or {}
                f_hora = str(v_info.get("fecha_hora", ""))
                estado = v_info.get("estado", "ACTIVA")
                if estado == "ACTIVA" and (not f_hora or f_hora[:10] >= hace_7_dias):
                    return (
                        False,
                        "⚠️ Pago ya registrado: Esta referencia ya fue ingresada previamente en el sistema.",
                    )

            # 2. Verificar directamente en la tabla 'ventas' (si existe columna referencia)
            try:
                res_v = (
                    self.client.table("ventas")
                    .select("id, fecha_hora, estado")
                    .eq("referencia", ref)
                    .order("id", desc=True)
                    .limit(5)
                    .execute()
                )
                for v in (res_v.data or []):
                    f_hora = str(v.get("fecha_hora", ""))
                    if v.get("estado", "ACTIVA") == "ACTIVA" and (not f_hora or f_hora[:10] >= hace_7_dias):
                        return (
                            False,
                            "⚠️ Pago ya registrado: Esta referencia ya fue ingresada previamente en el sistema.",
                        )
            except Exception:
                pass

            # 3. Verificar en abonos_apartados
            res_abonos = (
                self.client.table("abonos_apartados")
                .select("id, apartado_id, fecha_hora, referencia")
                .eq("referencia", ref)
                .order("id", desc=True)
                .limit(5)
                .execute()
            )
            for a in (res_abonos.data or []):
                f_hora = str(a.get("fecha_hora", ""))
                if not f_hora or f_hora[:10] >= hace_7_dias:
                    return (
                        False,
                        "⚠️ Pago ya registrado: Esta referencia ya fue ingresada previamente en el sistema.",
                    )

            return True, ""
        except Exception as e:
            logger.warning("Error al validar referencia en Supabase: %s", e)
            return True, ""
        except Exception as e:
            logger.warning("Error al validar referencia en Supabase: %s", e)
            return True, ""

    # =========================================================================
    # VENTAS Y COBROS
    # =========================================================================

    def registrar_venta(
        self,
        carrito: Dict[int, Dict[str, Any]],
        tasa_bcv: float,
        referencia: str = "",
        cliente_nombre: str = "",
        cliente_telf: str = "",
        delivery_usd: float = 0.0,
        metodo_pago: str = METODO_PAGO_MOVIL,
        direccion: str = "",
    ) -> Dict[str, Any]:
        """
        Registra una venta completa en Supabase:
        1. Valida que la referencia no esté duplicada hoy.
        2. Inserta la cabecera en 'ventas'.
        3. Inserta los renglones en 'detalle_ventas'.
        4. Registra el cobro en 'pagos_venta' (calculando montos en Bs al BCV).
        5. Descuenta el 'stock_actual' en 'productos'.
        6. Si se ingresó cliente, realiza upsert en 'clientes'.
        """
        if not carrito:
            raise ValueError("El carrito de compras está vacío.")

        ref_limpia = (referencia or "").strip()
        if ref_limpia and metodo_pago == METODO_PAGO_MOVIL:
            es_valida, msg = self.validar_referencia_unica(ref_limpia)
            if not es_valida:
                raise ValueError(msg)

        # 1. Calcular subtotales
        subtotal_prods = 0.0
        detalles_preparados = []
        for pid, item in carrito.items():
            cant = int(item["cantidad"])
            if cant <= 0:
                continue
            precio = round(float(item["precio_venta"]), 2)
            sub = round(cant * precio, 2)
            subtotal_prods = round(subtotal_prods + sub, 2)
            detalles_preparados.append({
                "producto_id": int(pid),
                "cantidad": cant,
                "precio_unitario": precio,
                "subtotal": sub,
                "nombre": item.get("nombre", f"Producto #{pid}"),
            })

        if not detalles_preparados:
            raise ValueError("No hay productos válidos con cantidad mayor a cero.")

        # 1.5 Validación estricta en tiempo real de stock en Supabase antes de confirmar la venta
        ids_productos = [d["producto_id"] for d in detalles_preparados]
        try:
            res_prods = (
                self.client.table("productos")
                .select("id, nombre, stock_actual")
                .in_("id", ids_productos)
                .execute()
            )
            stocks_actuales = {p["id"]: p for p in (res_prods.data or [])}

            for det in detalles_preparados:
                pid = det["producto_id"]
                cant_pedida = det["cantidad"]
                p_info = stocks_actuales.get(pid)
                nom_p = p_info.get("nombre") if p_info else det["nombre"]
                stk_disp = int(p_info.get("stock_actual") or 0) if p_info else 0

                if stk_disp < cant_pedida:
                    raise ValueError(
                        f"Inventario insuficiente: El producto {nom_p} acaba de agotarse."
                    )
        except ValueError:
            raise
        except Exception as e_stock:
            logger.warning("Advertencia al pre-validar stock en tiempo real: %s", e_stock)

        costo_del = round(max(0.0, float(delivery_usd or 0.0)), 2)
        total_usd = round(subtotal_prods + costo_del, 2)
        monto_bs = round(total_usd * tasa_bcv, 2)
        moneda = "USD" if metodo_pago == METODO_EFECTIVO_USD else "VES"
        monto_original = total_usd if moneda == "USD" else monto_bs
        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        cli_nom = (cliente_nombre or "").strip()
        cli_tel = (cliente_telf or "").strip()
        direc = (direccion or "").strip()

        # 2. Insertar cabecera de venta
        datos_venta = {
            "fecha_hora": ahora,
            "total_venta": total_usd,
            "metodo_pago": metodo_pago,
            "tasa_cambio": tasa_bcv,
            "estado": "ACTIVA",
            "costo_delivery_usd": costo_del,
            "cliente_nombre": cli_nom,
            "cliente_telefono": cli_tel,
        }
        if direc:
            datos_venta["notas"] = f"Dirección: {direc}"

        res_v = self.client.table("ventas").insert(datos_venta).execute()
        if not res_v.data:
            raise RuntimeError("No se pudo insertar la venta en Supabase.")

        venta_id = int(res_v.data[0]["id"])

        # 3. Insertar detalle_ventas y descontar stock
        filas_detalle = []
        for det in detalles_preparados:
            filas_detalle.append({
                "venta_id": venta_id,
                "producto_id": det["producto_id"],
                "cantidad": det["cantidad"],
                "precio_unitario": det["precio_unitario"],
                "subtotal": det["subtotal"],
            })
            # Descontar stock_actual
            self.actualizar_stock_producto(
                producto_id=det["producto_id"],
                delta_actual=-det["cantidad"],
                delta_reservado=0,
            )

        self.client.table("detalle_ventas").insert(filas_detalle).execute()

        # 4. Insertar pago en pagos_venta
        datos_pago = {
            "venta_id": venta_id,
            "metodo_pago": metodo_pago,
            "moneda": moneda,
            "monto_usd": total_usd,
            "monto_bs": monto_bs,
            "monto_original": monto_original,
            "tasa_cambio": tasa_bcv,
            "referencia": ref_limpia,
        }
        self.client.table("pagos_venta").insert(datos_pago).execute()

        # 5. Upsert de cliente si aplica
        if cli_nom and cli_tel:
            self.upsert_cliente(cli_nom, cli_tel, direccion=direc)

        # 6. Persistir también en SQLite local (`db_pos.db`) sin volver a descontar stock (ya descontado en paso 3)
        try:
            from database import DatabaseManager
            DatabaseManager().registrar_venta_local_desde_pos(
                carrito=carrito,
                tasa_bcv=tasa_bcv,
                referencia=ref_limpia,
                cliente_nombre=cli_nom,
                cliente_telf=cli_tel,
                delivery_usd=costo_del,
                metodo_pago=metodo_pago,
                direccion=direc,
                nube_id=venta_id,
                descontar_stock=False,
                fecha_hora=ahora,
            )
        except Exception as ex_loc_v:
            logger.warning("Aviso registrando venta en SQLite local: %s", ex_loc_v)

        return {
            "venta_id": venta_id,
            "fecha_hora": ahora,
            "subtotal_productos": subtotal_prods,
            "costo_delivery_usd": costo_del,
            "total_venta": total_usd,
            "total_bs": monto_bs,
            "metodo_pago": metodo_pago,
            "tasa_cambio": tasa_bcv,
            "referencia": ref_limpia,
            "cliente_nombre": cli_nom,
            "cliente_telefono": cli_tel,
            "direccion": direc,
            "items": detalles_preparados,
        }

    def listar_ventas_rango(self, dias: int = 35) -> List[Dict[str, Any]]:
        """
        Consulta las ventas de los últimos `dias` días en Supabase y las sincroniza
        hacia SQLite (`db_pos.db`) para que Reportes y Meta Mensual coincidan siempre.
        """
        try:
            fecha_inicio = (date.today() - timedelta(days=max(1, int(dias)))).isoformat()
            res = (
                self.client.table("ventas")
                .select("*, detalle_ventas(*, productos(nombre)), pagos_venta(*)")
                .gte("fecha_hora", f"{fecha_inicio} 00:00:00")
                .order("fecha_hora", desc=True)
                .limit(200)
                .execute()
            )
            data = res.data or []
            if data:
                try:
                    from database import DatabaseManager
                    DatabaseManager().sincronizar_ventas_desde_nube(data)
                except Exception:
                    pass
            return data
        except Exception as e:
            logger.debug(f"Aviso consultando ventas por rango en Supabase: {e}")
            return []

    def listar_ventas_del_dia(self, fecha: Any = None) -> List[Dict[str, Any]]:
        """
        Consulta optimizada del historial de ventas del día utilizando los índices creados
        y evitando dependencias de relaciones foráneas hacia clientes (0 errores PGRST200).
        """
        try:
            if not fecha:
                fecha_str = date.today().isoformat()
            elif isinstance(fecha, (datetime, date)):
                fecha_str = fecha.isoformat() if isinstance(fecha, date) else fecha.date().isoformat()
            else:
                fecha_str = str(fecha)[:10]

            inicio_t = f"{fecha_str}T00:00:00"
            fin_t = f"{fecha_str}T23:59:59"

            res = (
                self.client.table("ventas")
                .select("*, detalle_ventas(*, productos(nombre)), pagos_venta(*)")
                .gte("fecha_hora", inicio_t)
                .lte("fecha_hora", fin_t)
                .order("fecha_hora", desc=True)
                .execute()
            )
            data = res.data or []
            if not data:
                # Intento alternativo con espacio en caso de formato YYYY-MM-DD HH:MM:SS
                res_sp = (
                    self.client.table("ventas")
                    .select("*, detalle_ventas(*, productos(nombre)), pagos_venta(*)")
                    .gte("fecha_hora", f"{fecha_str} 00:00:00")
                    .lte("fecha_hora", f"{fecha_str} 23:59:59")
                    .order("fecha_hora", desc=True)
                    .execute()
                )
                data = res_sp.data or []
            return data
        except Exception as e:
            logger.error(f"Error consultando historial de ventas: {e}")
            return []

    def anular_venta(self, venta_id: int, motivo: str = "Corrección de cobro") -> bool:
        """
        Anula una venta en Supabase y devuelve automáticamente las unidades vendidas al stock.
        """
        try:
            vid = int(venta_id)
            res_v = (
                self.client.table("ventas")
                .select("id, estado")
                .eq("id", vid)
                .limit(1)
                .execute()
            )
            if res_v.data and str(res_v.data[0].get("estado", "")).upper() == "ANULADA":
                return True

            # Obtener renglones para restituir stock
            res_det = (
                self.client.table("detalle_ventas")
                .select("producto_id, cantidad")
                .eq("venta_id", vid)
                .execute()
            )
            for det in (res_det.data or []):
                pid = int(det.get("producto_id", 0))
                cant = int(det.get("cantidad", 0))
                if pid > 0 and cant > 0:
                    try:
                        self.actualizar_stock_producto(pid, delta_actual=cant, delta_reservado=0)
                    except Exception as ex_stk:
                        logger.warning(f"Aviso restituyendo stock en Supabase para producto #{pid}: {ex_stk}")

            self.client.table("ventas").update({"estado": "ANULADA"}).eq("id", vid).execute()
            return True
        except Exception as e:
            logger.error(f"Error anulando venta #{venta_id} en Supabase: {e}")
            return False

    # =========================================================================
    # GESTIÓN DE APARTADOS / ENTREGAS PARCIALES
    # =========================================================================

    def listar_apartados(self, filtro_estado: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Retorna la lista de apartados enriquecida con sus productos, abonos y entregas.
        """
        try:
            query = self.client.table("apartados").select(
                "*, detalle_apartados(*, productos(nombre, codigo_barras)), abonos_apartados(*), entregas_apartados(*)"
            ).order("id", desc=True)

            if filtro_estado and filtro_estado != "Todos":
                query = query.eq("estado", filtro_estado)

            res = query.execute()
            apartados = res.data or []

            resultado = []
            for ap in apartados:
                total_usd = float(ap.get("total_usd") or 0.0)
                abonos = ap.get("abonos_apartados") or []
                detalles = ap.get("detalle_apartados") or []

                pagado_usd = sum(float(ab.get("monto_usd") or 0.0) for ab in abonos)
                saldo_usd = max(0.0, round(total_usd - pagado_usd, 2))

                unidades_total = sum(int(d.get("cantidad") or 0) for d in detalles)
                unidades_entregadas = sum(int(d.get("cantidad_entregada") or 0) for d in detalles)
                unidades_retenidas = max(0, unidades_total - unidades_entregadas)

                # Formatear lista de productos dentro de detalles
                detalles_fmt = []
                for d in detalles:
                    prod_info = d.get("productos") or {}
                    detalles_fmt.append({
                        "id": d["id"],
                        "producto_id": d["producto_id"],
                        "nombre": prod_info.get("nombre", f"Producto #{d['producto_id']}"),
                        "codigo_barras": prod_info.get("codigo_barras", ""),
                        "cantidad": int(d["cantidad"]),
                        "cantidad_entregada": int(d.get("cantidad_entregada") or 0),
                        "pendientes": int(d["cantidad"]) - int(d.get("cantidad_entregada") or 0),
                        "precio_unitario": float(d["precio_unitario"]),
                        "subtotal": float(d["subtotal"]),
                    })

                resultado.append({
                    "id": ap["id"],
                    "cliente_nombre": ap.get("cliente_nombre", ""),
                    "cliente_telefono": ap.get("cliente_telefono", ""),
                    "fecha_creacion": ap.get("fecha_creacion", ""),
                    "fecha_limite": ap.get("fecha_limite", ""),
                    "estado": ap.get("estado", "Pendiente"),
                    "total_usd": total_usd,
                    "pagado_usd": round(pagado_usd, 2),
                    "saldo_usd": saldo_usd,
                    "unidades_total": unidades_total,
                    "unidades_entregadas": unidades_entregadas,
                    "unidades_retenidas": unidades_retenidas,
                    "notas": ap.get("notas", ""),
                    "detalles": detalles_fmt,
                    "abonos": abonos,
                    "entregas": ap.get("entregas_apartados") or [],
                })
            return resultado
        except Exception as e:
            logger.warning("Error al listar apartados: %s", e)
            return []

    def crear_apartado(
        self,
        cliente_nombre: str,
        cliente_telefono: str,
        fecha_limite: str,
        items: List[Dict[str, Any]],
        notas: str = "",
        abono_inicial_usd: float = 0.0,
        ref_abono: str = "",
        tasa_bcv: float = 0.0,
        metodo_abono: str = METODO_PAGO_MOVIL,
    ) -> int:
        """
        Crea un nuevo apartado:
        1. Inserta en 'apartados' y 'detalle_apartados'.
        2. Aumenta 'stock_reservado' y descuenta 'stock_actual' en 'productos'.
        3. Si hay abono inicial, lo registra en 'abonos_apartados'.
        4. Upsert en 'clientes'.
        """
        nombre = (cliente_nombre or "").strip()
        telefono = (cliente_telefono or "").strip()
        if not nombre or not telefono:
            raise ValueError("El nombre y teléfono del cliente son requeridos.")
        if not items:
            raise ValueError("Debe incluir al menos un producto en el apartado.")

        # Calcular total
        total_usd = 0.0
        lineas = []
        for it in items:
            cant = int(it["cantidad"])
            if cant <= 0:
                continue
            precio = round(float(it["precio_venta"]), 2)
            sub = round(cant * precio, 2)
            total_usd = round(total_usd + sub, 2)
            lineas.append({
                "producto_id": int(it["producto_id"]),
                "cantidad": cant,
                "cantidad_entregada": 0,
                "precio_unitario": precio,
                "subtotal": sub,
            })

        if not lineas:
            raise ValueError("Las cantidades deben ser mayores a cero.")

        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # 1. Insertar apartado
        res_ap = self.client.table("apartados").insert({
            "cliente_nombre": nombre,
            "cliente_telefono": telefono,
            "fecha_creacion": ahora,
            "fecha_limite": fecha_limite,
            "estado": "Pendiente",
            "total_usd": total_usd,
            "notas": (notas or "").strip(),
        }).execute()
        if not res_ap.data:
            raise RuntimeError("Error al crear el registro del apartado.")

        apartado_id = int(res_ap.data[0]["id"])

        # 2. Insertar detalles y reservar stock
        for lin in lineas:
            lin["apartado_id"] = apartado_id
            self.actualizar_stock_producto(
                producto_id=lin["producto_id"],
                delta_actual=-lin["cantidad"],
                delta_reservado=lin["cantidad"],
            )

        self.client.table("detalle_apartados").insert(lineas).execute()

        # 3. Registrar abono inicial si aplica
        if abono_inicial_usd > 0:
            self.registrar_abono(
                apartado_id=apartado_id,
                monto_usd=abono_inicial_usd,
                tasa_bcv=tasa_bcv,
                metodo_pago=metodo_abono,
                referencia=ref_abono or "Abono Inicial",
            )

        # 4. Upsert cliente
        self.upsert_cliente(nombre, telefono)

        return apartado_id

    def registrar_abono(
        self,
        apartado_id: int,
        monto_usd: float,
        tasa_bcv: float,
        metodo_pago: str = METODO_PAGO_MOVIL,
        referencia: str = "",
        monto_bs: Optional[float] = None,
        moneda: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Registra un abono para un apartado.
        Si la suma de abonos cubre el total, actualiza el estado según corresponda.
        """
        monto = round(float(monto_usd), 2)
        if monto <= 0:
            raise ValueError("El monto del abono debe ser mayor a 0.")

        ref = (referencia or "").strip()
        if ref and metodo_pago == METODO_PAGO_MOVIL:
            es_val, msg = self.validar_referencia_unica(ref)
            if not es_val:
                raise ValueError(msg)

        # Consultar total y abonos previos
        res_ap = (
            self.client.table("apartados")
            .select("total_usd, estado")
            .eq("id", apartado_id)
            .limit(1)
            .execute()
        )
        if not res_ap.data:
            raise ValueError("El apartado no existe.")

        total_apartado = float(res_ap.data[0]["total_usd"])
        estado_actual = res_ap.data[0]["estado"]

        if estado_actual in ("Cancelado", "Completado"):
            raise ValueError(f"No se pueden registrar abonos en un apartado {estado_actual.lower()}.")

        res_prev = (
            self.client.table("abonos_apartados")
            .select("monto_usd")
            .eq("apartado_id", apartado_id)
            .execute()
        )
        pagado_previo = sum(float(x.get("monto_usd") or 0.0) for x in (res_prev.data or []))
        saldo_pendiente = max(0.0, round(total_apartado - pagado_previo, 2))

        if monto > saldo_pendiente + 0.01:
            monto = saldo_pendiente  # Ajuste al saldo exacto

        moneda_final = moneda or ("USD" if metodo_pago == METODO_EFECTIVO_USD else "VES")
        if monto_bs is None:
            monto_bs_final = round(monto * tasa_bcv, 2)
        else:
            monto_bs_final = round(float(monto_bs), 2)
        monto_orig = monto if moneda_final == "USD" else monto_bs_final
        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # Insertar abono con soporte multimoneda
        self.client.table("abonos_apartados").insert({
            "apartado_id": apartado_id,
            "fecha_hora": ahora,
            "metodo_pago": metodo_pago,
            "moneda": moneda_final,
            "monto_usd": monto,
            "monto_bs": monto_bs_final,
            "monto_original": monto_orig,
            "tasa_cambio": tasa_bcv,
            "referencia": ref,
        }).execute()

        nuevo_pagado = round(pagado_previo + monto, 2)
        nuevo_saldo = max(0.0, round(total_apartado - nuevo_pagado, 2))

        # Recalcular estado
        self._actualizar_estado_apartado(apartado_id, nuevo_saldo)

        return {
            "apartado_id": apartado_id,
            "monto_usd": monto,
            "monto_bs": monto_bs,
            "saldo_usd": nuevo_saldo,
            "referencia": ref,
        }

    def registrar_entrega_fisica(
        self, apartado_id: int, detalle_id: int, cantidad_a_entregar: int
    ) -> None:
        """
        Registra la entrega física de unidades de un producto:
        1. Aumenta 'cantidad_entregada' en 'detalle_apartados'.
        2. Descuenta del 'stock_reservado' en 'productos'.
        3. Inserta registro en 'entregas_apartados'.
        4. Recalcula el estado general del apartado.
        """
        cant = int(cantidad_a_entregar)
        if cant <= 0:
            raise ValueError("La cantidad a entregar debe ser mayor a 0.")

        res_det = (
            self.client.table("detalle_apartados")
            .select("producto_id, cantidad, cantidad_entregada")
            .eq("id", detalle_id)
            .eq("apartado_id", apartado_id)
            .limit(1)
            .execute()
        )
        if not res_det.data:
            raise ValueError("Renglón del apartado no encontrado.")

        d = res_det.data[0]
        prod_id = int(d["producto_id"])
        tot_cant = int(d["cantidad"])
        ya_entregadas = int(d.get("cantidad_entregada") or 0)
        retenidas = tot_cant - ya_entregadas

        if cant > retenidas:
            raise ValueError(f"No puede entregar más de {retenidas} unidad(es) retenidas.")

        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # Actualizar cantidad_entregada
        self.client.table("detalle_apartados").update({
            "cantidad_entregada": ya_entregadas + cant
        }).eq("id", detalle_id).execute()

        # Descontar stock_reservado
        self.actualizar_stock_producto(
            producto_id=prod_id,
            delta_actual=0,
            delta_reservado=-cant,
        )

        # Registrar en entregas_apartados
        self.client.table("entregas_apartados").insert({
            "apartado_id": apartado_id,
            "detalle_id": detalle_id,
            "cantidad": cant,
            "fecha_hora": ahora,
        }).execute()

        # Recalcular estado
        self._actualizar_estado_apartado(apartado_id)

    def cancelar_apartado(self, apartado_id: int, motivo: str = "Cancelación por cliente") -> None:
        """
        Cancela un apartado:
        - Las unidades NO entregadas vuelven automáticamente a 'stock_actual'.
        - Se descuenta el 'stock_reservado'.
        - Estado cambia a 'Cancelado'.
        """
        res_ap = (
            self.client.table("apartados")
            .select("estado")
            .eq("id", apartado_id)
            .limit(1)
            .execute()
        )
        if not res_ap.data:
            raise ValueError("El apartado no existe.")
        if res_ap.data[0]["estado"] in ("Cancelado", "Completado"):
            raise ValueError(f"No se puede cancelar un apartado {res_ap.data[0]['estado'].lower()}.")

        # Devolver stock de unidades no entregadas
        res_det = (
            self.client.table("detalle_apartados")
            .select("producto_id, cantidad, cantidad_entregada")
            .eq("apartado_id", apartado_id)
            .execute()
        )
        for d in (res_det.data or []):
            cant_total = int(d["cantidad"])
            cant_entregada = int(d.get("cantidad_entregada") or 0)
            no_entregadas = max(0, cant_total - cant_entregada)
            if no_entregadas > 0:
                self.actualizar_stock_producto(
                    producto_id=int(d["producto_id"]),
                    delta_actual=no_entregadas,
                    delta_reservado=-no_entregadas,
                )

        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.client.table("apartados").update({
            "estado": "Cancelado",
            "motivo_cancelacion": motivo,
            "fecha_cancelacion": ahora,
        }).eq("id", apartado_id).execute()

    def liberar_apartado(self, apartado_id: int) -> Dict[str, Any]:
        """
        Libera un apartado vencido (+7 días) y restituye las unidades retenidas al inventario.
        Retorna la información del cliente y los productos liberados.
        """
        res_ap = (
            self.client.table("apartados")
            .select("id, cliente_nombre, cliente_telefono, estado, detalle_apartados(id, producto_id, cantidad, cantidad_entregada, productos(nombre))")
            .eq("id", apartado_id)
            .limit(1)
            .execute()
        )
        if not res_ap.data:
            raise ValueError(f"El apartado #{apartado_id} no existe.")

        ap = res_ap.data[0]
        if ap.get("estado") in ("Cancelado", "Completado"):
            raise ValueError(f"El apartado #{apartado_id} ya se encuentra {ap['estado'].lower()}.")

        detalles = ap.get("detalle_apartados") or []
        prods_liberados = []

        for d in detalles:
            prod_id = int(d["producto_id"])
            cant_tot = int(d["cantidad"])
            cant_ent = int(d.get("cantidad_entregada") or 0)
            retenidas = max(0, cant_tot - cant_ent)
            if retenidas > 0:
                self.actualizar_stock_producto(
                    producto_id=prod_id,
                    delta_actual=retenidas,
                    delta_reservado=-retenidas,
                )
                nombre_prod = (d.get("productos") or {}).get("nombre", f"Producto #{prod_id}")
                prods_liberados.append({
                    "producto_id": prod_id,
                    "nombre": nombre_prod,
                    "cantidad": retenidas,
                })

        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.client.table("apartados").update({
            "estado": "Cancelado",
            "motivo_cancelacion": "Liberado al Inventario por Vencimiento (+7 días)",
            "fecha_cancelacion": ahora,
        }).eq("id", apartado_id).execute()

        return {
            "apartado_id": apartado_id,
            "cliente_nombre": ap.get("cliente_nombre", ""),
            "cliente_telefono": ap.get("cliente_telefono", ""),
            "productos": prods_liberados,
        }

    def _actualizar_estado_apartado(self, apartado_id: int, saldo_usd: Optional[float] = None) -> str:
        """Determina y guarda el nuevo estado de un apartado."""
        res_ap = self.client.table("apartados").select("total_usd, estado").eq("id", apartado_id).limit(1).execute()
        if not res_ap.data or res_ap.data[0]["estado"] == "Cancelado":
            return "Cancelado"

        total_usd = float(res_ap.data[0]["total_usd"])

        if saldo_usd is None:
            res_ab = self.client.table("abonos_apartados").select("monto_usd").eq("apartado_id", apartado_id).execute()
            pagado = sum(float(x.get("monto_usd") or 0.0) for x in (res_ab.data or []))
            saldo_usd = max(0.0, round(total_usd - pagado, 2))

        res_det = self.client.table("detalle_apartados").select("cantidad, cantidad_entregada").eq("apartado_id", apartado_id).execute()
        tot_u = sum(int(d["cantidad"]) for d in (res_det.data or []))
        ent_u = sum(int(d.get("cantidad_entregada") or 0) for d in (res_det.data or []))

        if ent_u == 0:
            nuevo_estado = "Pendiente"
        elif ent_u >= tot_u and saldo_usd <= 0.01:
            nuevo_estado = "Completado"
        else:
            nuevo_estado = "Entregado Parcial"

        self.client.table("apartados").update({"estado": nuevo_estado}).eq("id", apartado_id).execute()
        return nuevo_estado

    # =========================================================================
    # META DE VENTAS
    # =========================================================================

    def progreso_meta_mensual(self) -> Dict[str, Any]:
        """
        Calcula el progreso de la meta mensual ($365.00) sumando las ventas activas
        y abonos del mes en curso.
        """
        meta = float(getattr(config, "META_VENTAS_MENSUAL_USD", META_VENTAS_MENSUAL_USD))
        ahora = datetime.now()
        mes_clave = ahora.strftime("%Y-%m")
        inicio_mes = f"{mes_clave}-01 00:00:00"

        try:
            # Ventas con estado = 'ACTIVA' del mes en curso
            res_ventas = (
                self.client.table("ventas")
                .select("total_venta")
                .eq("estado", "ACTIVA")
                .gte("fecha_hora", inicio_mes)
                .execute()
            )
            total_ventas = sum(float(v.get("total_venta") or 0.0) for v in (res_ventas.data or []))

            # Abonos registrados del mes en curso
            res_abonos = (
                self.client.table("abonos_apartados")
                .select("monto_usd")
                .gte("fecha_hora", inicio_mes)
                .execute()
            )
            total_abonos = sum(float(a.get("monto_usd") or 0.0) for a in (res_abonos.data or []))

            alcanzado = round(total_ventas + total_abonos, 2)
            faltan = max(0.0, round(meta - alcanzado, 2))
            porcentaje = round((alcanzado / meta * 100) if meta > 0 else 0.0, 1)
            cumplida = alcanzado >= meta

            por_notificar = False
            try:
                res_meta = (
                    self.client.table("metas_ventas")
                    .select("*")
                    .eq("periodo", "mensual")
                    .eq("clave", mes_clave)
                    .limit(1)
                    .execute()
                )
                if not res_meta.data:
                    self.client.table("metas_ventas").insert({
                        "periodo": "mensual",
                        "clave": mes_clave,
                        "meta_usd": meta,
                        "alcanzada": 1 if cumplida else 0,
                        "notificada": 0,
                    }).execute()
                    por_notificar = cumplida
                else:
                    m_row = res_meta.data[0]
                    ya_notificada = bool(m_row.get("notificada", 0))
                    if cumplida and not ya_notificada:
                        por_notificar = True
            except Exception:
                pass

            return {
                "periodo": "mensual",
                "clave": mes_clave,
                "meta": meta,
                "alcanzado": alcanzado,
                "faltan": faltan,
                "porcentaje": porcentaje,
                "cumplida": cumplida,
                "por_notificar": por_notificar,
                "total_dia": alcanzado,
                "meta_diaria": meta,
            }
        except Exception as e:
            logger.warning("Error al calcular meta mensual: %s", e)
            return {
                "periodo": "mensual",
                "clave": mes_clave,
                "meta": meta,
                "alcanzado": 0.0,
                "faltan": meta,
                "porcentaje": 0.0,
                "cumplida": False,
                "por_notificar": False,
                "total_dia": 0.0,
                "meta_diaria": meta,
            }

    def progreso_meta_diaria(self) -> Dict[str, Any]:
        """Redirige a la meta mensual unificada."""
        return self.progreso_meta_mensual()

    def _progreso_meta_diaria_legacy(self) -> Dict[str, Any]:
        """
        Compara las ventas activas de hoy (ventas + abonos en USD) contra la meta de $370.00.
        Registra el ciclo en 'metas_ventas' para controlar notificaciones y celebraciones.
        """
        meta = META_VENTAS_DIARIA_USD
        hoy = datetime.now().strftime("%Y-%m-%d")

        try:
            # Obtener ventas activas de hoy
            res_ventas = (
                self.client.table("ventas")
                .select("total_venta")
                .eq("estado", "ACTIVA")
                .gte("fecha_hora", f"{hoy} 00:00:00")
                .lte("fecha_hora", f"{hoy} 23:59:59")
                .execute()
            )
            total_ventas = sum(float(v.get("total_venta") or 0.0) for v in (res_ventas.data or []))

            # Obtener abonos de apartados de hoy
            res_abonos = (
                self.client.table("abonos_apartados")
                .select("monto_usd")
                .gte("fecha_hora", f"{hoy} 00:00:00")
                .lte("fecha_hora", f"{hoy} 23:59:59")
                .execute()
            )
            total_abonos = sum(float(a.get("monto_usd") or 0.0) for a in (res_abonos.data or []))

            alcanzado = round(total_ventas + total_abonos, 2)
            faltan = max(0.0, round(meta - alcanzado, 2))
            porcentaje = round((alcanzado / meta * 100) if meta > 0 else 0.0, 1)
            cumplida = alcanzado >= meta

            # Control en tabla metas_ventas
            por_notificar = False
            res_meta = (
                self.client.table("metas_ventas")
                .select("*")
                .eq("periodo", "diaria")
                .eq("clave", hoy)
                .limit(1)
                .execute()
            )
            if not res_meta.data:
                self.client.table("metas_ventas").insert({
                    "periodo": "diaria",
                    "clave": hoy,
                    "meta_usd": meta,
                    "alcanzada": 1 if cumplida else 0,
                    "notificada": 0,
                }).execute()
                por_notificar = cumplida
            else:
                m_row = res_meta.data[0]
                ya_notificada = bool(m_row.get("notificada", 0))
                if cumplida and not ya_notificada:
                    por_notificar = True

            return {
                "periodo": "diaria",
                "clave": hoy,
                "meta": meta,
                "alcanzado": alcanzado,
                "faltan": faltan,
                "porcentaje": porcentaje,
                "cumplida": cumplida,
                "por_notificar": por_notificar,
            }
        except Exception as e:
            logger.warning("Error al calcular meta diaria: %s", e)
            return {
                "periodo": "diaria",
                "clave": hoy,
                "meta": meta,
                "alcanzado": 0.0,
                "faltan": meta,
                "porcentaje": 0.0,
                "cumplida": False,
                "por_notificar": False,
            }

    def marcar_meta_notificada(self, clave: str) -> None:
        """Marca en Supabase que el diálogo de felicitación ya fue mostrado para no repetirlo."""
        try:
            self.client.table("metas_ventas").update({
                "notificada": 1,
                "alcanzada": 1,
                "fecha_alcanzada": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }).eq("periodo", "diaria").eq("clave", clave).execute()
        except Exception as e:
            logger.warning("Error al marcar meta notificada: %s", e)


# =============================================================================
# COLA OFFLINE Y SINCRONIZACIÓN AUTOMÁTICA
# =============================================================================

_SYNC_LOCK = threading.Lock()


def sincronizar_ventas_pendientes(page: Any, supabase_svc: SupabaseService) -> int:
    """
    Sincroniza en segundo plano las ventas acumuladas offline en page.client_storage.
    Sube cada venta a Supabase y la retira de la cola local.
    Retorna la cantidad de ventas sincronizadas con éxito.
    """
    if not page or not hasattr(page, "client_storage") or page.client_storage is None:
        return 0

    if not _SYNC_LOCK.acquire(blocking=False):
        return 0

    try:
        ventas_pendientes = page.client_storage.get("ventas_offline") or []
        if not ventas_pendientes:
            return 0

        sincronizadas = 0
        pendientes_restantes = []

        for v in list(ventas_pendientes):
            try:
                raw_carrito = v.get("carrito") or {}
                carrito_fmt = {}
                for k, item in raw_carrito.items():
                    carrito_fmt[int(k)] = item

                supabase_svc.registrar_venta(
                    carrito=carrito_fmt,
                    tasa_bcv=float(v.get("tasa_bcv", 0.0)),
                    referencia=v.get("referencia", ""),
                    cliente_nombre=v.get("cliente_nombre", ""),
                    cliente_telf=v.get("cliente_telf", ""),
                    delivery_usd=float(v.get("delivery_usd", 0.0)),
                    direccion=v.get("direccion", ""),
                )
                sincronizadas += 1
            except Exception as ex:
                logger.warning("Error sincronizando venta offline a Supabase: %s", ex)
                pendientes_restantes.append(v)

        page.client_storage.set("ventas_offline", pendientes_restantes)

        if sincronizadas > 0:
            try:
                from views.ui_helpers import mostrar_snackbar
                mostrar_snackbar(
                    page,
                    f"✅ {sincronizadas} venta(s) sincronizada(s) con éxito con el servidor",
                    "exito",
                )
            except Exception:
                pass

        return sincronizadas
    finally:
        _SYNC_LOCK.release()