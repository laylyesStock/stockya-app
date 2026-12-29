import streamlit as st
from supabase import create_client
import pandas as pd
import os
import re

# 1. Configuración de página
st.set_page_config(page_title="StockYa", page_icon="PiraB.PNG", layout="centered")

# --- LISTA OFICIAL DE TALLAS TEXTILES ---
ORDEN_TALLAS_LETRAS = ["XS", "S", "M", "L", "XL", "XXL", "XXXL"]

# --- COLUMNAS EXACTAS NECESARIAS EN tblExistencias (sin c_coddeposito) ---
COLS_EXISTENCIAS = (
    "name_tienda,c_codarticulo,c_Modelo,c_descripcion,"
    "c_Marca,n_Precio1,n_cantidad,es_nuevo"
)


# --- UTILIDADES DE CONVERSIÓN Y FILTROS SEGUROS ---
def a_entero_no_negativo(valor):
    if valor is None or pd.isna(valor):
        return 0
    try:
        num = int(float(valor))
        return num if num > 0 else 0
    except (ValueError, TypeError):
        return 0


def escapar_like(texto):
    # Evita que '%' o '_' escritos en una referencia actúen como comodines
    return texto.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def citar_valor_or(valor):
    escapado = valor.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escapado}"'


def dividir_lotes(items, tamano=50):
    return [items[i : i + tamano] for i in range(0, len(items), tamano)]


# --- CONEXIÓN Y CACHÉ DE BITÁCORA ---
@st.cache_resource
def get_supabase_client():
    return create_client(st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_KEY"])


@st.cache_data(ttl=120, show_spinner=False)
def cargar_control_existencias(_supabase):
    res = (
        _supabase.table("tblcontrolexistencias")
        .select("tienda, ultimaactualizacion")
        .execute()
    )
    return res.data or []


def consultar_stock_principal(supabase, cod):
    cod_limpio = cod.strip()
    if cod_limpio.isdigit():
        # 1) Golpea directo el índice B-tree idx_existencias_codarticulo (sin OR)
        res = (
            supabase.table("tblExistencias")
            .select(COLS_EXISTENCIAS)
            .eq("c_codarticulo", cod_limpio)
            .execute()
        )
        if res.data:
            return res.data

        # 2) Solo si no existe como código, busca coincidencia exacta en c_Modelo
        res_mod = (
            supabase.table("tblExistencias")
            .select(COLS_EXISTENCIAS)
            .ilike("c_Modelo", escapar_like(cod_limpio))
            .execute()
        )
        return res_mod.data or []

    # Búsqueda parcial por referencia (sin mínimo de caracteres)
    res = (
        supabase.table("tblExistencias")
        .select(COLS_EXISTENCIAS)
        .ilike("c_Modelo", f"%{escapar_like(cod_limpio)}%")
        .execute()
    )
    return res.data or []


def cargar_ventas_lote(supabase, codigos_articulo):
    ventas_por_cod = {}
    codigos_unicos = list(
        dict.fromkeys(str(c).strip() for c in codigos_articulo if str(c).strip())
    )
    if not codigos_unicos:
        return ventas_por_cod, None

    try:
        for lote in dividir_lotes(codigos_unicos, tamano=80):
            res = (
                supabase.table("tblventas30d")
                .select("c_codarticulo, name_tienda, cant_vendida_30d")
                .in_("c_codarticulo", lote)
                .execute()
            )
            lote_data = res.data or []
            for fila in lote_data:
                k = str(fila.get("c_codarticulo", "")).strip()
                ventas_por_cod.setdefault(k, []).append(fila)
            if len(lote_data) >= 1000:
                return ventas_por_cod, (
                    "Las ventas recientes superaron 1000 filas y se truncaron; "
                    "se muestran datos parciales."
                )
        return ventas_por_cod, None
    except Exception as e:
        return ventas_por_cod, f"No se pudieron cargar ventas recientes ({type(e).__name__}): {e}"


def cargar_hermanas_lote(supabase, prefijos):
    hermanas_por_prefijo = {}
    prefijos_unicos = list(
        dict.fromkeys(str(p).strip() for p in prefijos if str(p).strip())
    )
    if not prefijos_unicos:
        return hermanas_por_prefijo, None

    try:
        filas_totales = []
        # Lotes pequeños para cuidar longitud de URL y el tope de 1000 filas de PostgREST
        for lote in dividir_lotes(prefijos_unicos, tamano=5):
            if len(lote) == 1:
                res = (
                    supabase.table("tblExistencias")
                    .select("c_Modelo, n_cantidad, name_tienda")
                    .gt("n_cantidad", 0)
                    .ilike("c_Modelo", f"{escapar_like(lote[0])}%")
                    .execute()
                )
            else:
                filtros_or = ",".join(
                    f"c_Modelo.ilike.{citar_valor_or(escapar_like(p) + '%')}"
                    for p in lote
                )
                res = (
                    supabase.table("tblExistencias")
                    .select("c_Modelo, n_cantidad, name_tienda")
                    .gt("n_cantidad", 0)
                    .or_(filtros_or)
                    .execute()
                )
            lote_data = res.data or []
            if len(lote_data) >= 1000:
                return {}, (
                    "La corrida de tallas superó 1000 filas y se truncó; "
                    "se omite para no mostrar datos incompletos."
                )
            filas_totales.extend(lote_data)

        for p in prefijos_unicos:
            p_upper = p.upper()
            hermanas_por_prefijo[p] = [
                f
                for f in filas_totales
                if f.get("c_Modelo") is not None
                and str(f.get("c_Modelo")).strip().upper().startswith(p_upper)
            ]
        return hermanas_por_prefijo, None
    except Exception as e:
        return {}, f"No se pudo cargar la corrida de tallas ({type(e).__name__}): {e}"


# --- CARGA DEL CATÁLOGO DE COLORES EN MEMORIA (UNA SOLA VEZ) ---
@st.cache_data
def cargar_catalogo_colores(nombre_archivo="colores.txt"):
    diccionario_colores = {}

    directorio_actual = os.path.dirname(os.path.abspath(__file__))
    ruta_txt = os.path.join(directorio_actual, nombre_archivo)

    if not os.path.exists(ruta_txt):
        ruta_txt = nombre_archivo

    if not os.path.exists(ruta_txt):
        return {}, []

    with open(ruta_txt, "r", encoding="utf-8") as f:
        for linea in f:
            linea = linea.strip()
            if not linea or "|" not in linea:
                continue
            partes = linea.split("|", 1)
            cod_col = partes[0].strip().upper()
            nombre = partes[1].strip().upper()
            if cod_col:
                diccionario_colores[cod_col] = nombre

    colores_ordenados = sorted(diccionario_colores.keys(), key=len, reverse=True)
    return diccionario_colores, colores_ordenados


DICT_COLORES, LISTA_COLORES_ORDENADOS = cargar_catalogo_colores("colores.txt")


def descomponer_modelo(modelo_raw, colores_ordenados):
    if modelo_raw is None or pd.isna(modelo_raw):
        return None, None, None

    modelo = str(modelo_raw).strip().upper()
    if not modelo:
        return None, None, None

    # 1. Exclusión estricta de Surtidos
    if "STSUR" in modelo or "STSU" in modelo:
        return None, None, None

    # 2. Extraer talla al extremo derecho (primero letras, luego números de 2 dígitos)
    talla_detectada = None
    texto_sin_talla = modelo

    tallas_letras_por_longitud = sorted(ORDEN_TALLAS_LETRAS, key=len, reverse=True)
    for t_letra in tallas_letras_por_longitud:
        if modelo.endswith(t_letra):
            talla_detectada = t_letra
            texto_sin_talla = modelo[: -len(t_letra)]
            break

    if not talla_detectada:
        match_num = re.search(r"(\d{2})$", modelo)
        if match_num:
            talla_detectada = match_num.group(1)
            texto_sin_talla = modelo[:-2]

    if not talla_detectada:
        return None, None, None

    # 3. Extraer color por coincidencia con catálogo oficial
    color_detectado = None
    raiz_modelo = None

    for col in colores_ordenados:
        if texto_sin_talla.endswith(col):
            color_detectado = col
            raiz_modelo = texto_sin_talla[: -len(col)]
            break

    if not color_detectado or not raiz_modelo:
        return None, None, None

    return raiz_modelo, color_detectado, talla_detectada


def criterio_orden_talla(talla):
    talla_str = str(talla).strip().upper()
    if talla_str in ORDEN_TALLAS_LETRAS:
        return (0, ORDEN_TALLAS_LETRAS.index(talla_str))
    try:
        return (1, int(talla_str))
    except ValueError:
        return (2, talla_str)


def sugerir_traslado(tiendas_data, dict_ventas):
    tiendas_necesitadas = []
    tiendas_candidatas = []

    for t_key, info in tiendas_data.items():
        if not t_key or "DISTRIBUIDORA" in t_key:
            continue

        t_nom = info["nombre"]
        stock = info["cant"]
        ventas = dict_ventas.get(t_key, 0)

        if stock <= 0:
            tiendas_necesitadas.append(t_nom)
        elif stock > 2:  # Proteger exhibición (mínimo 2 unidades)
            estancamiento = stock / (ventas + 1)
            tiendas_candidatas.append(
                {"tienda": t_nom, "stock": stock, "estancamiento": estancamiento}
            )

    if not tiendas_necesitadas or not tiendas_candidatas:
        return ""

    # Elegir mejor origen (Mayor estancamiento)
    tiendas_candidatas.sort(key=lambda x: x["estancamiento"], reverse=True)
    mejor_origen = tiendas_candidatas[0]

    destino = tiendas_necesitadas[0]
    origen = mejor_origen["tienda"]
    cant_sugerida = min(int(mejor_origen["stock"] / 2), 3)  # Máximo 3 por envío

    if cant_sugerida < 1:
        return ""

    return (
        f"💡 <b>Sugerencia de Reposición:</b> Trasladar <b>{cant_sugerida} und</b> "
        f"desde <b>{origen}</b> hacia <b>{destino}</b>."
    )


# 2. LIMPIEZA TOTAL DE INTERFAZ Y ADAPTACIÓN A MODO OSCURO / CLARO
st.markdown(
    """
    <style>
    .stDeployButton, #stDecoration { display: none !important; }
    div[data-testid="stToolbar"] { display: none !important; }
    header { background-color: transparent !important; height: 1rem !important; }
    .block-container { padding-top: 1rem !important; }

    /* Tarjetas adaptables automáticamente según el tema del teléfono */
    .card-producto {
        background-color: var(--secondary-background-color);
        color: var(--text-color);
        padding: 15px;
        border: 1px solid var(--border-color);
        border-radius: 10px 10px 0 0;
        margin-top: 20px;
        font-family: sans-serif;
    }
    .card-existencia {
        background-color: var(--secondary-background-color);
        color: var(--text-color);
        padding: 15px;
        border: 1px solid var(--border-color);
        border-top: none;
        margin-bottom: 2px;
        font-family: sans-serif;
    }
    .subtexto {
        font-weight: bold;
        opacity: 0.7;
        font-size: 0.85em;
        margin-bottom: 8px;
    }
    .tienda-highlight {
        color: #1E88E5 !important;
        font-weight: bold;
        font-size: 1.1em;
    }
    .footer-sinc {
        margin-top: 10px;
        font-size: 0.85em;
        opacity: 0.6;
        border-top: 1px dashed var(--border-color);
        padding-top: 5px;
    }
    .badge-rotacion {
        display: inline-block;
        padding: 4px 10px;
        border-radius: 6px;
        font-size: 0.88em;
        font-weight: bold;
        margin-top: 8px;
        background-color: rgba(30, 136, 229, 0.15);
        border: 1px solid rgba(30, 136, 229, 0.35);
    }
    /* Estilos de la Corrida Horizontal de Tallas */
    .contenedor-corrida {
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
        margin: 12px 0 6px 0;
    }
    .caja-talla {
        background-color: var(--background-color);
        border: 1px solid var(--border-color);
        border-radius: 8px;
        padding: 6px 12px;
        text-align: center;
        min-width: 58px;
    }
    .caja-talla-activa {
        border: 2px solid #1E88E5 !important;
        background-color: rgba(30, 136, 229, 0.12) !important;
    }
    .talla-label {
        font-size: 0.82em;
        font-weight: bold;
    }
    .talla-cant {
        font-size: 0.95em;
        font-weight: bold;
        color: #1E88E5;
    }
    .talla-agotada {
        opacity: 0.45;
    }
    .talla-agotada .talla-cant {
        color: inherit !important;
    }
    </style>
""",
    unsafe_allow_html=True,
)

# 3. Cliente Supabase cacheado
supabase = get_supabase_client()

st.title("StockYa ⚡")

if os.path.exists("PiraB.PNG"):
    st.image("PiraB.PNG", width=180)
elif os.path.exists("PiraB.png"):
    st.image("PiraB.png", width=180)

st.markdown("---")

with st.form("form_busqueda_stockya", clear_on_submit=False):
    col1, col2 = st.columns([4, 1])
    with col1:
        cod_raw = st.text_input(
            "Buscar...",
            label_visibility="collapsed",
            placeholder="Código o Referencia",
            help="ℹ️ Solo se muestra mercancía con existencia física activa (> 0) o ventas recientes.",
        )
    with col2:
        buscar = st.form_submit_button("🔍", use_container_width=True)

cod = (cod_raw or "").strip().upper()

if buscar and not cod:
    st.info("Ingresa un código o referencia para buscar.")

if cod:
    try:
        # A. Bitácora de sincronización cacheada (si falla no bloquea la búsqueda)
        dict_sinc = {}
        try:
            ctrl_data = cargar_control_existencias(supabase)
            dict_sinc = {
                str(t["tienda"]).strip().upper(): t["ultimaactualizacion"]
                for t in ctrl_data
                if t.get("tienda") is not None
            }
        except Exception as e_ctrl:
            st.warning(
                f"No se pudo leer la bitácora de sincronización "
                f"({type(e_ctrl).__name__}): {e_ctrl}"
            )

        # B. Búsqueda principal separando código y modelo (sin filtro n_cantidad > 0: opción B)
        filas_stock = consultar_stock_principal(supabase, cod)

        if filas_stock:
            df_final = pd.DataFrame(filas_stock)
            df_final["c_codarticulo"] = df_final["c_codarticulo"].astype(str).str.strip()
            grupos_cod = list(df_final.groupby("c_codarticulo"))

            # C. Precarga en lote fuera del bucle (elimina consultas N+1)
            meta_por_cod = {}
            codigos_exactos = []
            prefijos_por_cod = {}

            for cod_art, grupo in grupos_cod:
                primero = grupo.iloc[0]
                modelo_raw = primero.get("c_Modelo")
                referencia = (
                    "N/A"
                    if modelo_raw is None or pd.isna(modelo_raw)
                    else str(modelo_raw).strip()
                )
                ref_limpia = referencia.upper()
                es_exacto = cod.isdigit() or (cod == ref_limpia)

                raiz_mod, cod_color, talla_actual = descomponer_modelo(
                    referencia, LISTA_COLORES_ORDENADOS
                )
                prefijo_busqueda = (
                    f"{raiz_mod}{cod_color}"
                    if (raiz_mod and cod_color and es_exacto)
                    else None
                )

                meta_por_cod[cod_art] = {
                    "referencia": referencia,
                    "es_exacto": es_exacto,
                    "raiz_mod": raiz_mod,
                    "cod_color": cod_color,
                    "talla_actual": talla_actual,
                    "prefijo_busqueda": prefijo_busqueda,
                }

                if es_exacto:
                    codigos_exactos.append(cod_art)
                    if prefijo_busqueda:
                        prefijos_por_cod[cod_art] = prefijo_busqueda

            ventas_por_cod, error_ventas = cargar_ventas_lote(supabase, codigos_exactos)
            hermanas_por_prefijo, error_hermanas = cargar_hermanas_lote(
                supabase, list(prefijos_por_cod.values())
            )

            if error_ventas:
                st.warning(error_ventas)
            if error_hermanas:
                st.warning(error_hermanas)

            dias_semana = ["LUN", "MAR", "MIE", "JUE", "VIE", "SAB", "DOM"]
            productos_mostrados = 0

            for cod_art, grupo in grupos_cod:
                primero = grupo.iloc[0]
                meta = meta_por_cod[cod_art]
                referencia = meta["referencia"]
                es_exacto = meta["es_exacto"]
                raiz_mod = meta["raiz_mod"]
                cod_color = meta["cod_color"]
                talla_actual = meta["talla_actual"]
                prefijo_busqueda = meta["prefijo_busqueda"]

                desc_raw = primero.get("c_descripcion")
                descripcion = (
                    "N/A"
                    if desc_raw is None or pd.isna(desc_raw)
                    else str(desc_raw).strip()
                )
                marca_raw = primero.get("c_Marca")
                marca = (
                    "N/A"
                    if marca_raw is None or pd.isna(marca_raw)
                    else str(marca_raw).strip().upper()
                )

                try:
                    val_precio = primero.get("n_Precio1")
                    precio = (
                        float(val_precio)
                        if val_precio is not None and not pd.isna(val_precio)
                        else 0.0
                    )
                except (ValueError, TypeError):
                    precio = 0.0

                # --- VENTAS PRECARGADAS (tblventas30d) ---
                dict_ventas_tienda = {}
                nombres_tienda = {}
                total_cadena = 0
                ritmo_cadena = 0.0

                if es_exacto:
                    for v in ventas_por_cod.get(cod_art, []):
                        t_nom = str(v.get("name_tienda", "")).strip()
                        t_key = t_nom.upper()
                        if not t_key or "DISTRIBUIDORA" in t_key:
                            continue
                        c_v = a_entero_no_negativo(v.get("cant_vendida_30d", 0))
                        dict_ventas_tienda[t_key] = dict_ventas_tienda.get(t_key, 0) + c_v
                        if t_key not in nombres_tienda:
                            nombres_tienda[t_key] = t_nom
                        total_cadena += c_v
                    if total_cadena > 0:
                        ritmo_cadena = round(total_cadena / 15.0, 1)

                # --- CONSOLIDACIÓN DE TIENDAS (Stock >= 0, sin negativos ni sobrescritura) ---
                tiendas_data = {}
                for _, fila in grupo.iterrows():
                    t_nom = str(fila.get("name_tienda", "")).strip()
                    t_key = t_nom.upper()
                    if not t_key:
                        continue
                    cant_disp = a_entero_no_negativo(fila.get("n_cantidad", 0))
                    cod_barra = str(fila.get("c_codarticulo", "N/A")).strip()
                    if t_key not in tiendas_data:
                        tiendas_data[t_key] = {
                            "nombre": t_nom,
                            "cant": 0,
                            "codigo_barras": cod_barra,
                        }
                    tiendas_data[t_key]["cant"] += cant_disp

                # Agregar tiendas que hicieron ventas pero tienen 0 stock (o no vinieron en la consulta)
                for t_key, c_v in dict_ventas_tienda.items():
                    if t_key not in tiendas_data and c_v > 0:
                        tiendas_data[t_key] = {
                            "nombre": nombres_tienda.get(t_key, t_key),
                            "cant": 0,
                            "codigo_barras": cod_art,
                        }

                # Filtrar lista final (Stock > 0 O Ventas > 0)
                tiendas_a_mostrar = {
                    k: v
                    for k, v in tiendas_data.items()
                    if v["cant"] > 0 or dict_ventas_tienda.get(k, 0) > 0
                }

                if not tiendas_a_mostrar:
                    continue

                productos_mostrados += 1

                # --- KPIS GLOBALES ---
                tienda_lider = None
                porcentaje_lider = 0.0
                html_rotacion_global = ""

                if es_exacto:
                    stock_tiendas = sum(
                        info["cant"]
                        for t_key, info in tiendas_data.items()
                        if "DISTRIBUIDORA" not in t_key
                    )
                    universo_global = total_cadena + stock_tiendas
                    efectividad_global = (
                        round((total_cadena / universo_global) * 100, 1)
                        if universo_global > 0
                        else 0.0
                    )

                    if dict_ventas_tienda and total_cadena > 0:
                        tienda_lider = max(
                            dict_ventas_tienda, key=dict_ventas_tienda.get
                        )
                        porcentaje_lider = round(
                            (dict_ventas_tienda[tienda_lider] / total_cadena) * 100, 1
                        )

                    html_rotacion_global = (
                        f'<div class="badge-rotacion">📊 Ventas tiendas (15d): '
                        f'<b>{total_cadena} und</b> | Ritmo: <b>{ritmo_cadena}/día</b> | '
                        f'🎯 Efectividad: <b>{efectividad_global}%</b></div>'
                    )

                if not es_exacto:
                    st.warning(
                        f"⚠️ **Coincidencia parcial:** Se muestra **{referencia}** "
                        f"porque contiene tu búsqueda **'{cod}'**."
                    )

                # --- CORRIDA DE TALLAS (precargada en lote, ya filtrada > 0 en SQL) ---
                html_corrida_tallas = ""
                txt_color_header = ""

                if raiz_mod and cod_color and es_exacto:
                    nombre_color_desc = DICT_COLORES.get(cod_color, cod_color)
                    txt_color_header = f" | <b>Color:</b> {nombre_color_desc} ({cod_color})"

                    dict_cantidades_talla = {}
                    for f_herm in hermanas_por_prefijo.get(prefijo_busqueda, []):
                        mod_herm = f_herm.get("c_Modelo")
                        r_h, c_h, t_h = descomponer_modelo(
                            mod_herm, LISTA_COLORES_ORDENADOS
                        )
                        if r_h == raiz_mod and c_h == cod_color and t_h:
                            cant_h = a_entero_no_negativo(f_herm.get("n_cantidad", 0))
                            if cant_h > 0:
                                dict_cantidades_talla[t_h] = (
                                    dict_cantidades_talla.get(t_h, 0) + cant_h
                                )

                    if talla_actual not in dict_cantidades_talla:
                        dict_cantidades_talla[talla_actual] = sum(
                            a_entero_no_negativo(x) for x in grupo["n_cantidad"]
                        )

                    if len(dict_cantidades_talla) > 0:
                        tallas_ordenadas = sorted(
                            dict_cantidades_talla.keys(), key=criterio_orden_talla
                        )

                        bloques_tallas = []
                        for t_item in tallas_ordenadas:
                            es_activa = t_item == talla_actual
                            clase_activa = " caja-talla-activa" if es_activa else ""
                            estrella = " ★" if es_activa else ""
                            cant_total_talla = dict_cantidades_talla.get(t_item, 0)
                            clase_agotada = (
                                " talla-agotada" if cant_total_talla == 0 else ""
                            )

                            bloques_tallas.append(
                                f'<div class="caja-talla{clase_activa}{clase_agotada}">'
                                f'<div class="talla-label">T.{t_item}{estrella}</div>'
                                f'<div class="talla-cant">({cant_total_talla})</div>'
                                f"</div>"
                            )

                        html_corrida_tallas = (
                            f'<div style="margin-top: 10px; padding-top: 8px; '
                            f'border-top: 1px dashed var(--border-color);">'
                            f'<div class="subtexto">📐 CORRIDA DE TALLAS — '
                            f"{nombre_color_desc} ({cod_color})</div>"
                            f'<div class="contenedor-corrida">{"".join(bloques_tallas)}</div>'
                            f"</div>"
                        )

                # --- ASISTENTE DE REPOSICIÓN INTELIGENTE ---
                html_asistente = ""
                if es_exacto:
                    txt_sugerencia = sugerir_traslado(tiendas_data, dict_ventas_tienda)
                    if txt_sugerencia:
                        html_asistente = (
                            f'<div style="margin-top: 12px; padding: 10px; '
                            f"background-color: rgba(255, 152, 0, 0.1); "
                            f"border: 1px dashed #FFB74D; border-radius: 8px; "
                            f'color: #E65100; font-size: 0.95em;">{txt_sugerencia}</div>'
                        )

                # --- ETIQUETA NUEVA COLECCIÓN ---
                try:
                    val_nuevo = primero.get("es_nuevo", 0)
                    es_articulo_nuevo = int(val_nuevo) if pd.notna(val_nuevo) else 0
                except (ValueError, TypeError):
                    es_articulo_nuevo = 0

                etiqueta_nuevo = (
                    ' <span style="background-color: #FFF3E0; color: #E65100; '
                    "padding: 2px 8px; border-radius: 4px; font-size: 0.85em; "
                    'font-weight: bold; margin-left: 8px; border: 1px solid #FFE0B2;">'
                    "🌟 NUEVA COLECCIÓN</span>"
                    if es_articulo_nuevo == 1
                    else ""
                )

                # Cabecera de Producto
                st.markdown(
                    f'<div class="card-producto">'
                    f'<div class="subtexto">📦 PRODUCTO</div>'
                    f'<div style="padding-bottom: 4px; display: flex; align-items: center;">'
                    f'<b>Referencia:</b> <span style="margin-left: 5px;">{referencia}</span> '
                    f"{etiqueta_nuevo}</div>"
                    f'<div style="padding-bottom: 4px;"><b>Descripción:</b> {descripcion}</div>'
                    f'<div style="padding-bottom: 4px;"><b>Marca:</b> {marca}{txt_color_header}</div>'
                    f'<div style="font-size: 1.2em; font-weight: bold; margin-top: 6px;">'
                    f"Precio: ${precio:,.2f}</div>"
                    f"{html_rotacion_global}"
                    f"{html_corrida_tallas}"
                    f"{html_asistente}"
                    f"</div>",
                    unsafe_allow_html=True,
                )

                # Iteramos sobre las tiendas validadas (tienen stock o ventas)
                for t_key, info in tiendas_a_mostrar.items():
                    tienda_limpia = info["nombre"]
                    cant = info["cant"]
                    codigo_barras = info["codigo_barras"]

                    f_valida_raw = dict_sinc.get(t_key)
                    sinc_txt = "---"

                    if f_valida_raw:
                        try:
                            f_dt = pd.to_datetime(f_valida_raw).replace(tzinfo=None)
                            sinc_txt = (
                                f"{dias_semana[f_dt.weekday()]} "
                                f"{f_dt.strftime('%d/%m/%Y %I:%M %p')}"
                            )
                        except Exception:
                            sinc_txt = str(f_valida_raw)

                    emoji_stock = "✅" if cant > 3 else ("⚠️" if cant > 0 else "❌")

                    badge_lider = (
                        f' <span style="color:#F57F17; font-size:0.9em; font-weight:bold;">'
                        f"👑 LÍDER ({porcentaje_lider}%)</span>"
                        if t_key == tienda_lider
                        else ""
                    )

                    html_rotacion_tienda = ""
                    if es_exacto and "DISTRIBUIDORA" not in t_key:
                        v_tienda = dict_ventas_tienda.get(t_key, 0)
                        ritmo_t = round(v_tienda / 15.0, 1)

                        universo_local = v_tienda + cant
                        efectividad_local = (
                            round((v_tienda / universo_local) * 100, 1)
                            if universo_local > 0
                            else 0.0
                        )

                        if v_tienda > 0 and cant > 0:
                            dias_cob = int(cant / (v_tienda / 15.0))
                            fecha_quiebre = (
                                pd.Timestamp.now() + pd.Timedelta(days=dias_cob)
                            ).strftime("%d/%m/%Y")
                            txt_cobertura = (
                                f"⏱️ Cobertura: <b>~{dias_cob} días</b> ➡️ "
                                f"📅 Quiebre aprox: <b>{fecha_quiebre}</b>"
                            )
                        elif v_tienda > 0 and cant == 0:
                            txt_cobertura = (
                                "⏱️ Cobertura: <b style='color:#D32F2F;'>"
                                "Agotado (Requiere Reposición)</b>"
                            )
                        else:
                            txt_cobertura = "⏱️ Cobertura: <b>Estancado</b>"

                        html_rotacion_tienda = (
                            f'<div style="padding-bottom: 2px; font-size: 0.9em; opacity: 0.9;">'
                            f"📈 <b>Ventas 15d:</b> {v_tienda} und ({ritmo_t}/día) | "
                            f"⚡ Efectividad: <b>{efectividad_local}%</b>"
                            f"</div>"
                            f'<div style="padding-bottom: 6px; font-size: 0.9em; opacity: 0.9;">'
                            f"{txt_cobertura}"
                            f"</div>"
                        )

                    html_exis = (
                        f'<div class="card-existencia">'
                        f'<div class="subtexto">🏭 EXISTENCIA</div>'
                        f'<div style="padding-bottom: 6px;"><b>Código:</b> '
                        f"<span>{codigo_barras}</span></div>"
                        f'<div style="padding-bottom: 6px;"><b>Tienda:</b> '
                        f'<span class="tienda-highlight">{tienda_limpia}</span>{badge_lider}</div>'
                        f'<div style="padding-bottom: 6px; font-weight: bold;">'
                        f"Stock: {emoji_stock} {cant}</div>"
                        f"{html_rotacion_tienda}"
                        f'<div class="footer-sinc"><b>Actualización:</b> '
                        f"<span>{sinc_txt}</span></div>"
                        f"</div>"
                    )
                    st.markdown(html_exis, unsafe_allow_html=True)

                st.write("")

            if productos_mostrados == 0:
                st.warning("📍 Producto sin existencia ni ventas recientes.")

        else:
            st.error("📍 Producto no encontrado.")

    except Exception as e:
        detalle = str(e)
        if "57014" in detalle or "timeout" in detalle.lower():
            st.error(f"⏱️ La consulta tardó demasiado (timeout en Supabase): {detalle}")
        else:
            st.error(f"⚠️ Error consultando Supabase ({type(e).__name__}): {detalle}")

