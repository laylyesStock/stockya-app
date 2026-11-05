import streamlit as st
from supabase import create_client
import pandas as pd
import os
import re

# 1. Configuración de página
st.set_page_config(page_title="StockYa", page_icon="PiraB.PNG", layout="centered")

# --- LISTA OFICIAL DE TALLAS TEXTILES ---
ORDEN_TALLAS_LETRAS = ["XS", "S", "M", "L", "XL", "XXL", "XXXL"]

# --- CARGA DEL CATÁLOGO DE COLORES EN MEMORIA (UNA SOLA VEZ) ---
@st.cache_data
def cargar_catalogo_colores(nombre_archivo="colores.txt"):
    diccionario_colores = {}
    
    # 1. Asegurar la ruta absoluta exacta donde vive este script
    directorio_actual = os.path.dirname(os.path.abspath(__file__))
    ruta_txt = os.path.join(directorio_actual, nombre_archivo)
    
    # Si por alguna razón no lo encuentra allí, prueba en la ruta directa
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
    if not modelo_raw:
        return None, None, None

    modelo = str(modelo_raw).strip().upper()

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
            texto_sin_talla = modelo[:-len(t_letra)]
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
            raiz_modelo = texto_sin_talla[:-len(col)]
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

def sugerir_traslado(df_grupo, dict_ventas):
    tiendas_necesitadas = []
    tiendas_candidatas = []
    
    # 1. Analizar stock reportado
    for _, fila in df_grupo.iterrows():
        t_nom = str(fila.get('name_tienda', '')).strip()
        if not t_nom or "DISTRIBUIDORA" in t_nom.upper():
            continue
            
        stock = int(fila.get('n_cantidad', 0))
        ventas = dict_ventas.get(t_nom, 0)
        
        if stock <= 0:
            tiendas_necesitadas.append(t_nom)
        elif stock > 2: # Proteger exhibición (mínimo 2 unidades)
            estancamiento = stock / (ventas + 1)
            tiendas_candidatas.append({'tienda': t_nom, 'stock': stock, 'estancamiento': estancamiento})
    
    # 2. Rescatar tiendas con 0 stock pero ventas recientes
    for t_nom, ventas in dict_ventas.items():
        if "DISTRIBUIDORA" in t_nom.upper():
            continue
        if t_nom not in df_grupo['name_tienda'].str.strip().values and ventas > 0:
            if t_nom not in tiendas_necesitadas:
                tiendas_necesitadas.append(t_nom)
                
    if not tiendas_necesitadas or not tiendas_candidatas:
        return ""
        
    # 3. Elegir mejor origen (Mayor estancamiento)
    tiendas_candidatas.sort(key=lambda x: x['estancamiento'], reverse=True)
    mejor_origen = tiendas_candidatas[0]
    
    destino = tiendas_necesitadas[0]
    origen = mejor_origen['tienda']
    cant_sugerida = min(int(mejor_origen['stock'] / 2), 3) # Máximo 3 por envío
    
    if cant_sugerida < 1:
        return ""
        
    return f"💡 <b>Sugerencia de Reposición:</b> Trasladar <b>{cant_sugerida} und</b> desde <b>{origen}</b> hacia <b>{destino}</b>."


# 2. LIMPIEZA TOTAL DE INTERFAZ Y ADAPTACIÓN A MODO OSCURO / CLARO
st.markdown("""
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
""", unsafe_allow_html=True)

# 3. Configuración de Supabase
URL = st.secrets["SUPABASE_URL"]
KEY = st.secrets["SUPABASE_KEY"]
supabase = create_client(URL, KEY)

st.title("StockYa ⚡")

if os.path.exists("PiraB.PNG"):
    st.image("PiraB.PNG", width=180)
elif os.path.exists("PiraB.png"):
    st.image("PiraB.png", width=180)

st.markdown("---")

col1, col2 = st.columns([4, 1])
with col1:
    cod = st.text_input(
        "Buscar...",
        label_visibility="collapsed",
        placeholder="Código o Referencia",
        help="ℹ️ Solo se muestra mercancía con existencia física activa (> 0) o ventas recientes."
    ).strip().upper()
with col2:
    buscar = st.button("🔍")

if cod:
    try:
        # A. Bitácora de sincronización
        res_ctrl = supabase.table("tblcontrolexistencias").select("tienda, ultimaactualizacion").execute()
        dict_sinc = {}
        if res_ctrl.data:
            dict_sinc = {str(t['tienda']).strip(): t['ultimaactualizacion'] for t in res_ctrl.data}

        # B. Obtener IDs de sesión más recientes
        res_sesiones = supabase.table("tblExistencias").select("name_tienda, sesion_id").execute()
        dict_max_sesion = {}
        if res_sesiones.data:
            df_sesiones = pd.DataFrame(res_sesiones.data)
            if not df_sesiones.empty and 'sesion_id' in df_sesiones.columns:
                df_sesiones['sesion_id'] = pd.to_numeric(df_sesiones['sesion_id'], errors='coerce').fillna(0).astype(int)
                dict_max_sesion = df_sesiones.groupby('name_tienda')['sesion_id'].max().to_dict()

        # C. Buscamos el producto
        if cod.isdigit():
            res_stock = supabase.table("tblExistencias").select("*").or_(f"c_codarticulo.eq.{cod},c_Modelo.eq.{cod}").execute()
        else:
            res_stock = supabase.table("tblExistencias").select("*").or_(f"c_codarticulo.eq.{cod},c_Modelo.ilike.%{cod}%").execute()

        if res_stock.data:
            df_raw = pd.DataFrame(res_stock.data)

            def es_dato_nuevo(fila):
                try:
                    t = str(fila['name_tienda']).strip()
                    s_id = int(fila.get('sesion_id', 0)) if pd.notna(fila.get('sesion_id')) else 0
                    return s_id >= dict_max_sesion.get(t, 0)
                except:
                    return True

            df_filtrado = df_raw[df_raw.apply(es_dato_nuevo, axis=1)]
            df_final = df_filtrado 

            productos_mostrados = 0

            for cod_art, grupo in df_final.groupby('c_codarticulo'):
                primero = grupo.iloc[0]

                referencia = str(primero.get('c_Modelo', 'N/A')).strip()
                descripcion = str(primero.get('c_descripcion', 'N/A')).strip()
                marca = str(primero.get('c_Marca', 'N/A')).strip().upper()

                try:
                    val_precio = primero.get('n_Precio1')
                    precio = float(val_precio) if val_precio and not pd.isna(val_precio) else 0.0
                except:
                    precio = 0.0

                ref_limpia = referencia.upper()
                es_exacto = cod.isdigit() or (cod.strip() == ref_limpia.strip())

                # --- ROTACIÓN Y KPIS GLOBALES ---
                dict_ventas_tienda = {}
                total_cadena = 0
                ritmo_cadena = 0.0
                tienda_lider = None
                porcentaje_lider = 0.0
                html_rotacion_global = ""

                if es_exacto:
                    try:
                        res_ventas = supabase.table("tblventas30d").select("name_tienda, cant_vendida_30d").eq("c_codarticulo", str(cod_art).strip()).execute()
                        if res_ventas.data:
                            for v in res_ventas.data:
                                t_nom = str(v.get('name_tienda', '')).strip()
                                if "DISTRIBUIDORA" in t_nom.upper():
                                    continue
                                c_v = int(v.get('cant_vendida_30d', 0))
                                dict_ventas_tienda[t_nom] = c_v
                                total_cadena += c_v
                            ritmo_cadena = round(total_cadena / 15.0, 1)
                    except Exception:
                        pass

                    # KPI 1: Efectividad Global de la Cadena
                    stock_tiendas = sum([int(f.get('n_cantidad', 0)) for _, f in grupo.iterrows() if "DISTRIBUIDORA" not in str(f.get('name_tienda', '')).upper()])
                    universo_global = total_cadena + stock_tiendas
                    efectividad_global = round((total_cadena / universo_global) * 100, 1) if universo_global > 0 else 0.0
                    
                    # KPI 2: Identificar Tienda Líder
                    if dict_ventas_tienda and total_cadena > 0:
                        tienda_lider = max(dict_ventas_tienda, key=dict_ventas_tienda.get)
                        porcentaje_lider = round((dict_ventas_tienda[tienda_lider] / total_cadena) * 100, 1)

                    html_rotacion_global = f'<div class="badge-rotacion">📊 Ventas tiendas (15d): <b>{total_cadena} und</b> | Ritmo: <b>{ritmo_cadena}/día</b> | 🎯 Efectividad: <b>{efectividad_global}%</b></div>'

                # --- CONSOLIDACIÓN DE TIENDAS (Stock > 0 O Ventas > 0) ---
                tiendas_data = {}
                for _, fila in grupo.iterrows():
                    t_nom = str(fila['name_tienda']).strip()
                    tiendas_data[t_nom] = {
                        'cant': int(fila.get('n_cantidad', 0)),
                        'codigo_barras': str(fila.get('c_codarticulo', 'N/A')).strip()
                    }
                
                # Agregar tiendas que hicieron ventas pero tienen 0 stock (o no vinieron en la consulta)
                for t_nom, c_v in dict_ventas_tienda.items():
                    if t_nom not in tiendas_data and c_v > 0:
                        tiendas_data[t_nom] = {
                            'cant': 0,
                            'codigo_barras': str(cod_art).strip()
                        }
                
                # Filtrar lista final
                tiendas_a_mostrar = {k: v for k, v in tiendas_data.items() if v['cant'] > 0 or dict_ventas_tienda.get(k, 0) > 0}

                # Si el código no tiene stock ni ventas en ninguna tienda, pasamos al siguiente
                if not tiendas_a_mostrar:
                    continue 

                productos_mostrados += 1

                if not es_exacto:
                    st.warning(f"⚠️ **Coincidencia parcial:** Se muestra **{referencia}** porque contiene tu búsqueda **'{cod}'**.")

                # --- CORRIDA DE TALLAS ---
                html_corrida_tallas = ""
                txt_color_header = ""

                raiz_mod, cod_color, talla_actual = descomponer_modelo(referencia, LISTA_COLORES_ORDENADOS)
                
                if raiz_mod and cod_color and es_exacto:
                    nombre_color_desc = DICT_COLORES.get(cod_color, cod_color)
                    txt_color_header = f' | <b>Color:</b> {nombre_color_desc} ({cod_color})'
                    prefijo_busqueda = f"{raiz_mod}{cod_color}"

                    try:
                        res_hermanas = supabase.table("tblExistencias").select("c_Modelo, n_cantidad, name_tienda, sesion_id").ilike("c_Modelo", f"{prefijo_busqueda}%").execute()
                        
                        dict_cantidades_talla = {}

                        if res_hermanas.data:
                            df_herm = pd.DataFrame(res_hermanas.data)
                            df_herm = df_herm[df_herm.apply(es_dato_nuevo, axis=1)]
                            df_herm = df_herm[df_herm['n_cantidad'] > 0]

                            for _, f_herm in df_herm.iterrows():
                                mod_herm = f_herm.get('c_Modelo')
                                r_h, c_h, t_h = descomponer_modelo(mod_herm, LISTA_COLORES_ORDENADOS)
                                if r_h == raiz_mod and c_h == cod_color and t_h:
                                    cant_h = int(f_herm.get('n_cantidad', 0))
                                    dict_cantidades_talla[t_h] = dict_cantidades_talla.get(t_h, 0) + cant_h

                        if talla_actual not in dict_cantidades_talla:
                            dict_cantidades_talla[talla_actual] = int(grupo['n_cantidad'].sum())

                        if len(dict_cantidades_talla) > 0:
                            tallas_ordenadas = sorted(dict_cantidades_talla.keys(), key=criterio_orden_talla)

                            bloques_tallas = []
                            for t_item in tallas_ordenadas:
                                es_activa = (t_item == talla_actual)
                                clase_activa = " caja-talla-activa" if es_activa else ""
                                estrella = " ★" if es_activa else ""
                                cant_total_talla = dict_cantidades_talla.get(t_item, 0)
                                clase_agotada = " talla-agotada" if cant_total_talla == 0 else ""

                                bloques_tallas.append(
                                    f'<div class="caja-talla{clase_activa}{clase_agotada}">'
                                    f'<div class="talla-label">T.{t_item}{estrella}</div>'
                                    f'<div class="talla-cant">({cant_total_talla})</div>'
                                    f'</div>'
                                )

                            html_corrida_tallas = (
                                f'<div style="margin-top: 10px; padding-top: 8px; border-top: 1px dashed var(--border-color);">'
                                f'<div class="subtexto">📐 CORRIDA DE TALLAS — {nombre_color_desc} ({cod_color})</div>'
                                f'<div class="contenedor-corrida">{"".join(bloques_tallas)}</div>'
                                f'</div>'
                            )
                    except Exception:
                        pass
                
                # --- ASISTENTE DE REPOSICIÓN INTELIGENTE ---
                html_asistente = ""
                if es_exacto:
                    txt_sugerencia = sugerir_traslado(grupo, dict_ventas_tienda)
                    if txt_sugerencia:
                        html_asistente = f'<div style="margin-top: 12px; padding: 10px; background-color: rgba(255, 152, 0, 0.1); border: 1px dashed #FFB74D; border-radius: 8px; color: #E65100; font-size: 0.95em;">{txt_sugerencia}</div>'

                
                # --- NUEVO: Extraer indicador y armar etiqueta ---
                try:
                    val_nuevo = primero.get('es_nuevo', 0)
                    es_articulo_nuevo = int(val_nuevo) if pd.notna(val_nuevo) else 0
                except:
                    es_articulo_nuevo = 0
                
                etiqueta_nuevo = ' <span style="background-color: #FFF3E0; color: #E65100; padding: 2px 8px; border-radius: 4px; font-size: 0.85em; font-weight: bold; margin-left: 8px; border: 1px solid #FFE0B2;">🌟 NUEVA COLECCIÓN</span>' if es_articulo_nuevo == 1 else ""

                # Cabecera de Producto
                st.markdown(
                    f'<div class="card-producto">'
                    f'<div class="subtexto">📦 PRODUCTO</div>'
                    f'<div style="padding-bottom: 4px; display: flex; align-items: center;"><b>Referencia:</b> <span style="margin-left: 5px;">{referencia}</span> {etiqueta_nuevo}</div>'
                    f'<div style="padding-bottom: 4px;"><b>Descripción:</b> {descripcion}</div>'
                    f'<div style="padding-bottom: 4px;"><b>Marca:</b> {marca}{txt_color_header}</div>'
                    f'<div style="font-size: 1.2em; font-weight: bold; margin-top: 6px;">Precio: ${precio:,.2f}</div>'
                    f'{html_rotacion_global}'
                    f'{html_corrida_tallas}'
                    f'{html_asistente}'
                    f'</div>',
                    unsafe_allow_html=True
                )

                dias_semana = ["LUN", "MAR", "MIE", "JUE", "VIE", "SAB", "DOM"]

                # Iteramos sobre las tiendas validadas (tienen stock o ventas)
                for tienda_limpia, info in tiendas_a_mostrar.items():
                    cant = info['cant']
                    codigo_barras = info['codigo_barras']

                    f_valida_raw = dict_sinc.get(tienda_limpia)
                    sinc_txt = "---"

                    if f_valida_raw:
                        try:
                            f_dt = pd.to_datetime(f_valida_raw).replace(tzinfo=None)
                            sinc_txt = f"{dias_semana[f_dt.weekday()]} {f_dt.strftime('%d/%m/%Y %I:%M %p')}"
                        except:
                            sinc_txt = f_valida_raw

                    # Cambio visual: ❌ si el stock está en cero
                    emoji_stock = "✅" if cant > 3 else ("⚠️" if cant > 0 else "❌")
                    
                    # Etiqueta de Liderazgo si la tienda actual es la que más vende
                    badge_lider = f' <span style="color:#F57F17; font-size:0.9em; font-weight:bold;">👑 LÍDER ({porcentaje_lider}%)</span>' if tienda_limpia == tienda_lider else ""

                    html_rotacion_tienda = ""
                    if es_exacto and "DISTRIBUIDORA" not in tienda_limpia.upper():
                        v_tienda = dict_ventas_tienda.get(tienda_limpia, 0)
                        ritmo_t = round(v_tienda / 15.0, 1)
                        
                        # KPI 3: Efectividad de vitrina (Local)
                        universo_local = v_tienda + cant
                        efectividad_local = round((v_tienda / universo_local) * 100, 1) if universo_local > 0 else 0.0

                        # KPI 4: Fecha Estimada de Quiebre
                        if v_tienda > 0 and cant > 0:
                            dias_cob = int(cant / (v_tienda / 15.0))
                            fecha_quiebre = (pd.Timestamp.now() + pd.Timedelta(days=dias_cob)).strftime('%d/%m/%Y')
                            txt_cobertura = f"⏱️ Cobertura: <b>~{dias_cob} días</b> ➡️ 📅 Quiebre aprox: <b>{fecha_quiebre}</b>"
                        elif v_tienda > 0 and cant == 0:
                            txt_cobertura = "⏱️ Cobertura: <b style='color:#D32F2F;'>Agotado (Requiere Reposición)</b>"
                        else:
                            txt_cobertura = "⏱️ Cobertura: <b>Estancado</b>"

                        html_rotacion_tienda = (
                            f'<div style="padding-bottom: 2px; font-size: 0.9em; opacity: 0.9;">'
                            f'📈 <b>Ventas 15d:</b> {v_tienda} und ({ritmo_t}/día) | ⚡ Efectividad: <b>{efectividad_local}%</b>'
                            f'</div>'
                            f'<div style="padding-bottom: 6px; font-size: 0.9em; opacity: 0.9;">'
                            f'{txt_cobertura}'
                            f'</div>'
                        )

                    html_exis = (
                        f'<div class="card-existencia">'
                        f'<div class="subtexto">🏭 EXISTENCIA</div>'
                        f'<div style="padding-bottom: 6px;"><b>Código:</b> <span>{codigo_barras}</span></div>'
                        f'<div style="padding-bottom: 6px;"><b>Tienda:</b> <span class="tienda-highlight">{tienda_limpia}</span>{badge_lider}</div>'
                        f'<div style="padding-bottom: 6px; font-weight: bold;">Stock: {emoji_stock} {cant}</div>'
                        f'{html_rotacion_tienda}'
                        f'<div class="footer-sinc"><b>Actualización:</b> <span>{sinc_txt}</span></div>'
                        f'</div>'
                    )
                    st.markdown(html_exis, unsafe_allow_html=True)

                st.write("")

            if productos_mostrados == 0:
                st.warning("📍 Producto sin existencia ni ventas recientes.")

        else:
            if buscar:
                st.error("📍 Producto no encontrado.")

    except Exception as e:
        st.error(f"⚠️ Sincronizando datos con los servidores locales... Por favor, intente la búsqueda de nuevo en unos instantes.")
