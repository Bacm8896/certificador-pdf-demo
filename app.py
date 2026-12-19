"""Certificación de documentos PDF en lote (100 % local, sin conexión)."""
import datetime as dt
import hashlib

import pandas as pd
import streamlit as st

from certificador.nucleo import (
    ESQUINA_AUTO, ESQUINAS, INSTITUCION, NOMBRE_ZIP, Opciones, PosicionManual, analizar_pdf, crear_zip,
    marcar_no_certificado, nombres_salida, procesar_lote, renderizar_png, renombrar_no_certificados,
)
from certificador import __autor__, __version__
from certificador.firma import (
    DIAS_AVISO_VENCIMIENTO, NOMBRE_ZIP_FIRMADO, ErrorFirma, cargar_certificado, firmar_resultados,
)
from certificador.paquete import Entrada, ErrorZip, armar_paquete, leer_zip, sha256
from certificador.sellos import (
    ANIO_IMPRESO_EN_SELLO, RUTAS_POR_DEFECTO, TIPO_COMPULSA, TIPO_FIEL, TIPOS, cargar_plantillas,
    validar_sellos,
)

AYUDA_TIPOS = (
    f"**{TIPO_FIEL}:** documentos **generados por la institución**.\n\n"
    f"**{TIPO_COMPULSA}:** documentos **no generados por la institución** "
    "(recibidos de ciudadanos, empresas u otras entidades)."
)
A4_MM = (210.0, 297.0)
HOJA_NUEVA = -1
OPCIONES_ESQUINA = {"Automática (sin colisiones)": ESQUINA_AUTO,
                    **{v.capitalize(): k for k, v in ESQUINAS.items()}}

st.set_page_config(page_title="Certificación de documentos", layout="wide")
st.markdown(
    """<style>
    h1, h2, h3 { color: #0A2140; }
    [data-testid="stSidebar"] { border-right: 3px solid #0A2140; }
    </style>""",
    unsafe_allow_html=True,
)


@st.cache_resource(show_spinner="Cargando sellos…")
def obtener_plantillas():
    errores = validar_sellos()
    if errores:
        return None, errores
    plantillas = cargar_plantillas()
    for p in plantillas.values():
        print(p.describir(), flush=True)  # coordenadas detectadas, en la consola
    return plantillas, []


plantillas, errores = obtener_plantillas()
st.title("Certificación de documentos")
st.caption(f"{INSTITUCION} · Fiel Copia del Original / Compulsa · "
           "procesamiento local en memoria")

if errores:
    st.error("No se pueden cargar los sellos:\n\n" + "\n\n".join(f"- {e}" for e in errores)
             + "\n\nRutas configurables con las variables de entorno "
               "`CERT_SELLO_FIEL` y `CERT_SELLO_COMPULSA`.")
    st.stop()

# ------------------------------------------------------------------ parámetros
with st.sidebar:
    st.header("Parámetros")
    fecha = st.date_input("Fecha de certificación", value=dt.date.today(), format="DD/MM/YYYY")
    if fecha.year != ANIO_IMPRESO_EN_SELLO:
        if all(p.admite_anio(fecha.year) for p in plantillas.values()):
            st.info(f"El sello saldrá con el año **{fecha.year}**, según la fecha elegida.")
        else:
            st.warning(f"El sello tiene impreso el año {ANIO_IMPRESO_EN_SELLO}; "
                       f"la fecha elegida es de {fecha.year}.")
    tipo_lote = st.radio("Tipo de certificación del lote", TIPOS, help=AYUDA_TIPOS)
    st.caption(AYUDA_TIPOS)

    st.subheader("Ubicación del sello")
    esquina = OPCIONES_ESQUINA[st.selectbox(
        "Esquina", list(OPCIONES_ESQUINA),
        help="Automática: busca en la última página el espacio libre más bajo, a la derecha "
             "o a la izquierda, sin texto, imágenes, dibujos ni firmas (sube sobre el pie de "
             "página si hace falta). Si no hay espacio, agrega una hoja A4 en blanco.")]
    hoja_en_blanco = st.checkbox("Colocar el sello en una hoja en blanco al final")
    ancho_mm = st.slider("Ancho del sello (mm)", 35, 90, 55)
    margen_x = st.slider("Margen horizontal (mm)", 5, 40, 12)
    margen_y = st.slider("Margen vertical (mm)", 5, 40, 12)

    st.subheader("Firma electrónica")
    cert = st.session_state.get("certificado")
    if cert is None:
        with st.form("form_firma", clear_on_submit=True, border=False):
            archivo_p12 = st.file_uploader("Archivo de firma (.p12 / .pfx)", type=["p12", "pfx"])
            clave_p12 = st.text_input("Clave de la firma", type="password")
            if st.form_submit_button("Cargar firma"):
                try:
                    st.session_state["certificado"] = cargar_certificado(
                        archivo_p12.getvalue() if archivo_p12 else b"", clave_p12)
                    st.rerun()
                except ErrorFirma as e:
                    st.error(str(e))
        st.caption("Opcional. La firma y su clave se usan solo en memoria mientras la app está "
                   "abierta: no se guardan en el equipo. Hay que cargarla en cada sesión.")
    else:
        st.success(f"Firma cargada: **{cert.titular}**  \nVence: {cert.vence:%d/%m/%Y}")
        if not cert.vigente:
            st.error("El certificado está vencido: no se puede firmar con él.")
        elif cert.dias_restantes <= DIAS_AVISO_VENCIMIENTO:
            st.warning(f"La firma vence en {cert.dias_restantes} día(s), el {cert.vence:%d/%m/%Y}. "
                       "Conviene renovarla con su proveedor antes de esa fecha.")
        if st.button("Quitar firma", icon=":material/key_off:"):
            del st.session_state["certificado"]
            st.session_state.pop("zip_firmado", None)
            st.rerun()

    with st.expander("Diagnóstico de sellos"):
        for tipo in TIPOS:
            st.text(f"Ruta: {RUTAS_POR_DEFECTO[tipo]}")
        st.code("\n".join(p.describir() for p in plantillas.values()), language=None)

    st.divider()
    st.caption(f"Certificador PDF v{__version__}  \nDesarrollado por **{__autor__}**")

opciones = Opciones(esquina=esquina, hoja_en_blanco=hoja_en_blanco, ancho_mm=float(ancho_mm),
                    margen_x_mm=float(margen_x), margen_y_mm=float(margen_y))

# ------------------------------------------------------------------ carga
def nuevo_lote() -> None:
    """Descarta el lote actual (archivos, resultados y ajustes) para cargar otro."""
    prefijos = ("x_", "y_", "tipo_", "pag_", "ancho_", "quitar_", "auto_", "archivo_", "tipos_",
                "motivo_", "nocert_", "recert_", "foja_", "aprobar_", "desaprobar_", "motivorech_")
    for clave in list(st.session_state):
        if clave.startswith(prefijos) or clave in ("resultado", "analisis", "reinicios", "usar_sugeridos",
                                                    "zip_firmado", "revision", "zip_leido"):
            del st.session_state[clave]
    st.session_state["lote"] = st.session_state.get("lote", 0) + 1
    st.session_state["generacion"] = st.session_state.get("generacion", 0) + 1


subidos = st.file_uploader(
    "Documentos PDF o un ZIP con carpetas", type=["pdf", "zip"], accept_multiple_files=True,
    key=f"subidos_{st.session_state.get('lote', 0)}",
    help="Puede subir varios PDF, o un solo ZIP con carpetas y subcarpetas: se entrega un ZIP igual, "
         "con los PDF certificados en las mismas carpetas y los demás archivos (Word, Excel, etc.) "
         "copiados sin cambios. Todo se procesa solo en memoria; no se guarda en disco.")
if not subidos:
    st.info("Cargue uno o más archivos PDF, o un ZIP con carpetas, para comenzar.")
    st.stop()

zips = [f for f in subidos if f.name.lower().endswith(".zip")]
if zips and len(subidos) > 1:
    st.error("Cargue un solo ZIP, o uno o varios PDF, pero no ambos a la vez.")
    st.stop()
modo_zip = bool(zips)
if modo_zip:
    datos_zip = zips[0].getvalue()
    huella_entrada = hashlib.sha256(datos_zip).hexdigest()
    leido = st.session_state.get("zip_leido")
    if leido is None or leido[0] != huella_entrada:
        try:
            with st.spinner("Leyendo el ZIP…"):
                leido = (huella_entrada, leer_zip(datos_zip))
        except ErrorZip as e:
            st.error(str(e))
            st.stop()
        st.session_state["zip_leido"] = leido
    entradas = leido[1]
    nombre_base = zips[0].name[:-4] or "Documentos"
    NOMBRE_SALIDA = f"{nombre_base}_CERTIFICADO.zip"
    NOMBRE_SALIDA_FIRMADO = f"{nombre_base}_CERTIFICADO_FIRMADO.zip"
else:
    entradas = [Entrada(f.name, f.getvalue()) for f in subidos]
    NOMBRE_SALIDA, NOMBRE_SALIDA_FIRMADO = NOMBRE_ZIP, NOMBRE_ZIP_FIRMADO
PREFIJO = "" if modo_zip else "CERT_"   # en un ZIP los PDF conservan su nombre

archivos = [(e.ruta, e.datos) for e in entradas if e.es_pdf]
otros = [e for e in entradas if not e.es_carpeta and not e.es_pdf and not e.zip_abierto]
internos = [e for e in entradas if e.zip_abierto]
if modo_zip:
    carpetas = {e.ruta.rsplit("/", 1)[0] for e in entradas if "/" in e.ruta.rstrip("/")}
    st.caption(f"ZIP **{zips[0].name}**: {len(archivos)} PDF para certificar y {len(otros)} archivo(s) "
               f"que se copian sin cambios, en {len(carpetas)} carpeta(s). El ZIP de salida tendrá "
               "la misma estructura y los mismos nombres.")
    if internos:
        st.info((f"Se abrieron {len(internos)} ZIP que venían dentro del lote" if len(internos) > 1
                 else "Se abrió un ZIP que venía dentro del lote")
                + ": sus PDF entran a la revisión como los demás y vuelven a su ZIP, en el mismo "
                "lugar, ya certificados.  \n" + "  \n".join(f"• {e.ruta}" for e in internos),
                icon=":material/folder_zip:")
    for e in entradas:
        if e.es_zip and not e.zip_abierto and e.nota and "sin PDF" not in e.nota:
            st.warning(f"{e.ruta}: {e.nota}.")
    if otros:
        with st.expander(f"Archivos que se copian sin cambios ({len(otros)})"):
            st.dataframe(pd.DataFrame({"Archivo": [e.ruta for e in otros],
                                       "Tipo": [e.extension for e in otros],
                                       "Nota": [e.nota for e in otros]}), hide_index=True)
if not archivos:
    st.warning("El ZIP no contiene archivos PDF para certificar.")
    st.stop()
huellas = tuple(hashlib.sha256(d).hexdigest() for _, d in archivos)

cache_analisis = st.session_state.setdefault("analisis", {})
analisis = []
for (nombre, datos), huella in zip(archivos, huellas):
    if huella not in cache_analisis:
        cache_analisis[huella] = analizar_pdf(nombre, datos)
    analisis.append(cache_analisis[huella])

# ------------------------------------------------------------------ tipo por archivo
st.subheader("Tipo de certificación por archivo")
col_a, col_b = st.columns([3, 1])
col_a.caption(f"Por defecto se aplica el tipo del lote (**{tipo_lote}**). Puede cambiarlo por archivo. "
              "La sugerencia es orientativa y no vinculante: usted confirma el tipo.")
usar_sugeridos = st.session_state.get("usar_sugeridos", False)
col_b.button("Restablecer tipo del lote" if usar_sugeridos else "Usar tipos sugeridos",
             on_click=lambda: st.session_state.update(usar_sugeridos=not usar_sugeridos))

tabla_tipos = pd.DataFrame({
    "Archivo": [a.nombre for a in analisis],
    "Páginas": pd.array([a.paginas if a.valido else None for a in analisis], dtype="Int64"),
    "Firma previa": ["Sí" if a.firma_previa else "No" for a in analisis],
    "Sugerencia": [f"{a.tipo_sugerido} — {a.motivo_sugerencia}" if a.valido else "—" for a in analisis],
    "Validación": ["OK" if a.valido else f"Rechazado: {a.error}" for a in analisis],
    "Tipo": [a.tipo_sugerido if (usar_sugeridos and a.valido) else tipo_lote for a in analisis],
})
editada = st.data_editor(
    tabla_tipos,
    key=f"tipos_{tipo_lote}_{usar_sugeridos}_{hash(huellas)}",
    hide_index=True,
    disabled=["Archivo", "Páginas", "Firma previa", "Sugerencia", "Validación"],
    column_config={"Tipo": st.column_config.SelectboxColumn("Tipo", options=list(TIPOS), required=True)},
)
tipos = list(editada["Tipo"])

# El tipo no forma parte de la huella: cambiarlo en la tabla después de certificar
# vuelve a certificar solo ese archivo (ver más abajo) en lugar de descartar el lote.
huella_proceso = (huellas, fecha, tuple(vars(opciones).values()), modo_zip)
tipos_previos = st.session_state.get("tipos_tabla")
st.session_state["tipos_tabla"] = tipos
if st.button("Certificar documentos", type="primary"):
    with st.spinner("Certificando…"):
        resultados = procesar_lote(archivos, tipos, fecha, plantillas, opciones, prefijo=PREFIJO,
                                   carpetas=modo_zip)
        st.session_state["resultado"] = (huella_proceso, resultados, crear_zip(resultados))
        st.session_state["generacion"] = st.session_state.get("generacion", 0) + 1
        st.session_state["reinicios"] = {}
        st.session_state["revision"] = {}   # cada documento vuelve a quedar pendiente de revisión

guardado = st.session_state.get("resultado")
if not guardado:
    st.stop()
if guardado[0] != huella_proceso:
    st.warning("Los archivos o parámetros cambiaron. Pulse «Certificar documentos» nuevamente.")
    st.stop()
_, resultados, zip_bytes = guardado
generacion = st.session_state.get("generacion", 0)
reinicios = st.session_state.setdefault("reinicios", {})
# Decisión del revisor por documento (índice → {"decision", "revisor", "hora", "sha"}).
# Una aprobación vale solo para el PDF exacto que se vio: si el documento se vuelve a
# certificar (otro tipo, otra posición, otras fojas), queda pendiente otra vez.
revision = st.session_state.setdefault("revision", {})


_huellas_pdf: dict[int, str] = {}   # solo durante esta ejecución (los PDF siguen vivos)


def ahora_texto() -> str:
    return dt.datetime.now().strftime("%d/%m/%Y %H:%M:%S")


def campo_revisor() -> None:
    st.text_input("Revisado por", key="revisor", placeholder="Nombre de quien revisa",
                  help="Queda registrado en el informe junto a cada decisión.")


def revisor_actual() -> str:
    return " ".join(st.session_state.get("revisor", "").split())


def aprobado(j: int) -> bool:
    d, pdf = revision.get(j), resultados[j].pdf
    if d is None or d["decision"] != "aprobado" or pdf is None:
        return False
    if id(pdf) not in _huellas_pdf:
        _huellas_pdf[id(pdf)] = sha256(pdf)
    return d["sha"] == _huellas_pdf[id(pdf)]


_IGUAL = object()


def recertificar(i: int, tipo: str, manual: PosicionManual | None, quitar_ultima: bool,
                 ancho_mm: float, fojas_manual=_IGUAL) -> None:
    """Vuelve a certificar solo el archivo i (en memoria) y regenera el ZIP. Si no se indica
    fojas_manual, se conserva la corrección manual de fojas que tuviera el archivo."""
    nombre, datos = archivos[i]
    if fojas_manual is _IGUAL:
        fojas_manual = resultados[i].fojas_manual
    ajuste = {"manual": manual, "quitar_ultima_en_blanco": quitar_ultima, "ancho_mm": float(ancho_mm),
              "fojas_manual": fojas_manual}
    nuevo = procesar_lote([(nombre, datos)], [tipo], fecha, plantillas, opciones, [ajuste])[0]
    nuevo.nombre_salida = resultados[i].nombre_salida
    resultados[i] = nuevo
    revision.pop(i, None)  # el documento cambió: hay que revisarlo de nuevo
    st.session_state["resultado"] = (huella_proceso, resultados, crear_zip(resultados))


def guardar_lote() -> None:
    """Regenera el ZIP y cambia la generación (la revisión vuelve a armar sus controles)."""
    st.session_state["resultado"] = (huella_proceso, resultados, crear_zip(resultados))
    st.session_state["generacion"] = st.session_state.get("generacion", 0) + 1


def no_certificar(i: int, motivo: str) -> None:
    """El documento i no se certifica: sin sello ni firma, sin avisos, y va al ZIP tal cual con
    el nombre 'NO_CERTIFICADO_<nombre>'."""
    resultados[i] = marcar_no_certificado(resultados[i], archivos[i][1], motivo)
    renombrar_no_certificados(resultados, modo_zip)
    revision[i] = {"decision": "excluido", "revisor": revisor_actual(), "hora": ahora_texto(), "sha": ""}
    guardar_lote()


def volver_a_certificar(i: int) -> None:
    """Deshace «No certificar»: el documento se certifica de nuevo con los parámetros del lote."""
    recertificar(i, resultados[i].tipo, None, False, float(opciones.ancho_mm), fojas_manual=None)
    if not resultados[i].ok:
        resultados[i].nombre_salida = None      # sigue rechazado: no va al ZIP
    certificados = [r for r in resultados if r.ok]
    for r, nombre in zip(certificados, nombres_salida([r.nombre for r in certificados], PREFIJO, modo_zip)):
        r.nombre_salida = nombre
    renombrar_no_certificados(resultados, modo_zip)
    revision.pop(i, None)
    guardar_lote()


def aprobar(i: int, siguiente: int | None) -> None:
    """Registra que el revisor vio el documento i tal como quedó y lo aprueba; pasa al
    siguiente pendiente."""
    revision[i] = {"decision": "aprobado", "revisor": revisor_actual(), "hora": ahora_texto(),
                   "sha": sha256(resultados[i].pdf)}
    if siguiente is not None:
        st.session_state[f"archivo_{st.session_state.get('generacion', 0)}"] = siguiente


def quitar_aprobacion(i: int) -> None:
    revision.pop(i, None)


def ir_a(j: int) -> None:
    """Muestra el documento j en la revisión, sin aprobar ni cambiar nada."""
    st.session_state[f"archivo_{st.session_state.get('generacion', 0)}"] = j


def estado_revision(j: int) -> str:
    r = resultados[j]
    if r.ok:
        return "✅ Revisado" if aprobado(j) else "⏳ Pendiente"
    return "🚫 No certificar" if r.no_certificado else "❌ Rechazado"


def elegir_en_lista(clave: str, indices: list[int]) -> None:
    """Al tocar una fila de la lista, abre ese documento en la revisión."""
    filas = st.session_state[clave].selection.rows
    if filas and resultados[indices[filas[0]]].ok:
        ir_a(indices[filas[0]])


def ajuste_manual_actual(r) -> PosicionManual | None:
    """Posición manual vigente del archivo (None si está en automático)."""
    if not (r.ubicacion.endswith("(manual)") or "(manual) –" in r.ubicacion):
        return None
    c = r.colocacion
    return PosicionManual(None if c.hoja_agregada else c.pagina, c.x_mm, c.y_mm)


# Tipos editados en la tabla después de certificar: se recertifica solo esa fila.
if tipos_previos is not None and len(tipos_previos) == len(tipos):
    editados = [j for j, (antes, ahora) in enumerate(zip(tipos_previos, tipos))
                if antes != ahora and resultados[j].ok and resultados[j].tipo != ahora]
    for j in editados:
        rj = resultados[j]
        recertificar(j, tipos[j], ajuste_manual_actual(rj), rj.ultima_quitada, rj.ancho_sello_mm)
        reinicios[j] = reinicios.get(j, 0) + 1
    if editados:
        st.rerun()

# ------------------------------------------------------------------ revisión por archivo
indices_ok = [i for i, r in enumerate(resultados) if r.ok]
pendientes = [j for j in indices_ok if not aprobado(j)]
cert_cargado = st.session_state.get("certificado")
if "revisor" not in st.session_state and cert_cargado is not None:
    st.session_state["revisor"] = cert_cargado.titular
revisor = revisor_actual()
if indices_ok:
    st.subheader("Revisión por archivo")
    st.caption("Revise cada documento antes de entregarlo: el tipo de sello (Fiel Copia o Compulsa), "
               "la ubicación, las fojas y que el documento esté correcto. Si algo no corresponde, "
               "ajústelo aquí (se vuelve a certificar al instante) o márquelo para no certificarlo.")
    st.info("La firma y la descarga se habilitan cuando **todos** los documentos estén aprobados o "
            "marcados como «No certificar». Si ajusta un documento ya aprobado, vuelve a quedar "
            "pendiente. Ojo: pulsar «Certificar documentos» otra vez o cambiar los parámetros de la "
            "barra lateral recalcula todo y descarta los ajustes y las aprobaciones.")
    campo_revisor()
    revisor = revisor_actual()
    revisados = len(indices_ok) - len(pendientes)
    st.progress(revisados / len(indices_ok),
                text=f"Revisados: {revisados} de {len(indices_ok)}"
                     + (f" · faltan {len(pendientes)}" if pendientes else " · todos aprobados"))
    todos = list(range(len(resultados)))
    clave_lista = f"lista_{generacion}"
    with st.expander(f"Lista de archivos ({revisados} de {len(indices_ok)} revisados)", expanded=True):
        st.dataframe(
            pd.DataFrame({"Estado": [estado_revision(j) for j in todos],
                          "Archivo": [resultados[j].nombre_salida or resultados[j].nombre for j in todos]}),
            hide_index=True, width="stretch", height=min(38 + 35 * len(todos), 320),
            key=clave_lista, on_select=lambda: elegir_en_lista(clave_lista, todos),
            selection_mode="single-row")
        st.caption("✅ revisado · ⏳ pendiente · 🚫 no se certifica · ❌ rechazado. "
                   "Toque una fila para abrir ese documento.")
    i = st.selectbox("Archivo", indices_ok,
                     format_func=lambda j: ("✅ " if aprobado(j) else "⏳ ") + resultados[j].nombre_salida,
                     key=f"archivo_{generacion}",
                     help="✅ revisado · ⏳ pendiente de revisión")
    pos = indices_ok.index(i)
    atras, contador, adelante = st.columns([1, 2, 1])
    atras.button("Anterior", key=f"anterior_{generacion}", icon=":material/arrow_back:",
                 disabled=pos == 0, on_click=ir_a, args=(indices_ok[max(pos - 1, 0)],),
                 width="stretch")
    contador.markdown(f"<div style='text-align:center'>Documento {pos + 1} de {len(indices_ok)}</div>",
                      unsafe_allow_html=True)
    adelante.button("Siguiente", key=f"siguiente_{generacion}", icon=":material/arrow_forward:",
                    disabled=pos == len(indices_ok) - 1,
                    on_click=ir_a, args=(indices_ok[min(pos + 1, len(indices_ok) - 1)],),
                    width="stretch",
                    help="Pasa al siguiente documento sin aprobar el actual.")
    r = resultados[i]
    c = r.colocacion
    n = r.paginas
    k = f"{generacion}_{i}_{reinicios.get(i, 0)}"
    es_manual = r.ubicacion.endswith("(manual)") or "(manual) –" in r.ubicacion

    controles, vista = st.columns([1, 2])
    with controles:
        tipo_sel = st.radio("Tipo de certificación", TIPOS, index=TIPOS.index(r.tipo),
                            key=f"tipo_{k}", help=AYUDA_TIPOS)
        quitar = st.checkbox(
            "Quitar la última foja (está en blanco)", value=r.ultima_quitada, key=f"quitar_{k}",
            disabled=not r.ultima_en_blanco,
            help="Disponible solo si la última foja del original no tiene texto ni contenido "
                 "(p. ej., un reverso escaneado en blanco). El número de fojas se recalcula y "
                 "el sello se ubica automáticamente en la nueva última foja.")
        if quitar != r.ultima_quitada:
            reinicios[i] = reinicios.get(i, 0) + 1
            with st.spinner("Actualizando…"):
                recertificar(i, tipo_sel, None, quitar, r.ancho_sello_mm, fojas_manual=None)
            st.rerun()
        if r.ultima_quitada:
            st.caption(f"Se quitó la foja {n + 1} en blanco.")
        fojas_sel = st.number_input(
            "Número de fojas del sello", min_value=1, max_value=999, value=int(r.fojas_num),
            step=1, key=f"fojas_{k}",
            help=f"Se calcula solo ({n}: una por página). Corríjalo si hay carillas en blanco "
                 "que no cuentan como foja.")
        if int(fojas_sel) != r.fojas_num:
            reinicios[i] = reinicios.get(i, 0) + 1
            with st.spinner("Actualizando…"):
                recertificar(i, tipo_sel, ajuste_manual_actual(r), r.ultima_quitada, r.ancho_sello_mm,
                             fojas_manual=None if int(fojas_sel) == n else int(fojas_sel))
            st.rerun()
        st.caption(f"Sello: {r.fojas}" + (" (corregido a mano)." if r.fojas_manual else "."))
        actual = HOJA_NUEVA if c.hoja_agregada else c.pagina
        paginas_op = [p for p in (n - 2, n - 1) if p >= 0] + [HOJA_NUEVA]
        if actual not in paginas_op:
            paginas_op.insert(0, actual)
        pag_sel = st.selectbox(
            "Página del sello", paginas_op, index=paginas_op.index(actual), key=f"pag_{k}",
            format_func=lambda p: "Hoja en blanco al final" if p == HOJA_NUEVA else f"Foja {p + 1} de {n}")
        ancho_sel = st.slider(
            "Ancho del sello en este archivo (mm)", 35, 90, int(round(r.ancho_sello_mm)),
            key=f"ancho_{k}",
            help="Achíquelo si el sello no alcanza en una foja. En ubicación automática se "
                 "vuelve a buscar el espacio libre; si lo movió a mano, conserva la posición.")
        if ancho_sel != int(round(r.ancho_sello_mm)):
            reinicios[i] = reinicios.get(i, 0) + 1
            manual = (PosicionManual(None if actual == HOJA_NUEVA else actual, c.x_mm, c.y_mm)
                      if es_manual else None)
            with st.spinner("Actualizando…"):
                recertificar(i, tipo_sel, manual, r.ultima_quitada, ancho_sel)
            st.rerun()
        if ancho_sel < 45:
            st.caption("Con menos de 45 mm el texto del sello queda pequeño; verifique que sea legible.")
        ancho_p, alto_p = A4_MM if pag_sel == HOJA_NUEVA else r.tamanos_mm[pag_sel]
        max_x = max(1, int(ancho_p - c.ancho_mm))
        max_y = max(1, int(alto_p - c.alto_mm))
        x_ini, y_ini = min(round(c.x_mm), max_x), min(round(c.y_mm), max_y)
        for clave, maximo, inicial in ((f"x_{k}", max_x, x_ini), (f"y_{k}", max_y, y_ini)):
            if clave not in st.session_state:
                st.session_state[clave] = inicial
            elif st.session_state[clave] > maximo:
                st.session_state[clave] = maximo
        x = st.slider("Posición desde la izquierda (mm)", 0, max_x, key=f"x_{k}")
        y = st.slider("Posición desde arriba (mm)", 0, max_y, key=f"y_{k}")
        if st.button("Volver a la ubicación automática", key=f"auto_{k}"):
            reinicios[i] = reinicios.get(i, 0) + 1
            recertificar(i, tipo_sel, None, r.ultima_quitada, r.ancho_sello_mm)
            st.rerun()
        st.caption(f"Ubicación actual: {r.ubicacion}")
        for aviso in r.avisos:
            st.warning(aviso)
        st.divider()
        motivo = st.text_input("Motivo para no certificar", key=f"motivo_{k}",
                               placeholder="p. ej., documento incompleto",
                               help="Obligatorio: queda registrado en el informe.")
        if st.button("No certificar este documento", key=f"nocert_{k}", icon=":material/block:",
                     help="Quita el sello, la firma y sus alertas. El documento va al ZIP sin tocar, "
                          "con el nombre «NO_CERTIFICADO_…». Se puede deshacer en el resumen."):
            if not motivo.strip():
                st.error("Escriba el motivo para no certificar este documento.")
            elif not revisor:
                st.error("Escriba arriba el nombre de quien revisa.")
            else:
                no_certificar(i, motivo)
                st.rerun()

    movido = pag_sel != actual or (x, y) != (x_ini, y_ini)
    if movido or tipo_sel != r.tipo:
        pagina_manual = None if pag_sel == HOJA_NUEVA else pag_sel
        manual = PosicionManual(pagina_manual, x, y) if (movido or es_manual) else None
        with st.spinner("Actualizando…"):
            recertificar(i, tipo_sel, manual, r.ultima_quitada, r.ancho_sello_mm)
        st.rerun()

    with vista:
        decision = revision.get(i) if aprobado(i) else None
        if decision:
            fila, boton = st.columns([3, 1])
            fila.success(f"Aprobado por **{decision['revisor']}** el {decision['hora']}.")
            boton.button("Quitar aprobación", key=f"desaprobar_{k}", on_click=quitar_aprobacion,
                         args=(i,), icon=":material/undo:")
        else:
            siguiente = next((j for j in pendientes if j > i), next((j for j in pendientes if j != i), None))
            st.button("Aprobar este documento" + (" y pasar al siguiente" if siguiente is not None else ""),
                      key=f"aprobar_{k}", type="primary", icon=":material/task_alt:",
                      disabled=not revisor, on_click=aprobar, args=(i, siguiente),
                      help="Confirma que revisó el documento, el tipo de sello, la ubicación y las "
                           "fojas tal como se ven aquí.")
            if not revisor:
                st.caption("Escriba arriba el nombre de quien revisa para poder aprobar.")
        total = n + (1 if c.hoja_agregada else 0)
        mostrar = [p for p in (total - 2, total - 1) if p >= 0]
        for col, p in zip(st.columns(len(mostrar)), mostrar):
            titulo = "Hoja agregada" if p >= n else f"Foja {p + 1} de {n}"
            col.image(renderizar_png(r.pdf, p, dpi=72),
                      caption=titulo + (" · con sello" if p == c.pagina else ""))
        with st.expander(f"Ver el documento completo ({total} página(s))"):
            foja = st.number_input("Página", min_value=1, max_value=total, value=1, step=1,
                                   key=f"foja_{k}")
            st.image(renderizar_png(r.pdf, int(foja) - 1, dpi=100),
                     caption=f"Página {int(foja)} de {total}")

else:
    # Sin documentos por revisar (todos excluidos o rechazados) el nombre sigue haciendo falta
    # para descargar; si el campo no se dibuja, Streamlit borra lo escrito.
    campo_revisor()

# ------------------------------------------------------------------ resumen
_, resultados, zip_bytes = st.session_state["resultado"]
st.subheader("Resumen")
ok = [r for r in resultados if r.ok]
marcados = [r for r in resultados if r.no_certificado]
c1, c2, c3, c4 = st.columns(4)
c1.metric("Archivos", len(resultados))
c2.metric("Certificados", len(ok))
c3.metric("No certificados", len(marcados))
c4.metric("Rechazados", len(resultados) - len(ok) - len(marcados))
st.dataframe(pd.DataFrame({
    "Archivo": [r.nombre for r in resultados],
    "Páginas": pd.array([r.paginas or None for r in resultados], dtype="Int64"),
    "Fojas": [r.fojas or "—" for r in resultados],
    "Tipo": [r.tipo for r in resultados],
    "Ubicación usada": [r.ubicacion or "—" for r in resultados],
    "Firma previa": [("Sí, sigue válida" if r.firmas_conservadas else "Sí, se invalida")
                     if (r.firma_previa and r.ok) else ("Sí" if r.firma_previa else "No")
                     for r in resultados],
    "Estado": [r.estado for r in resultados],
    "Revisión": ["Aprobado" if aprobado(j) else ("Pendiente" if r.ok else ("Excluido" if r.no_certificado
                                                                             else "—"))
                 for j, r in enumerate(resultados)],
    "Archivo de salida": [r.nombre_salida or "—" for r in resultados],
}), hide_index=True)
for r in resultados:
    for aviso in r.avisos:
        st.warning(f"{r.nombre}: {aviso}")

# Rechazados (se pueden marcar como no certificados) y no certificados (se puede deshacer).
for j, r in enumerate(resultados):
    if r.no_certificado:
        fila, boton = st.columns([4, 1])
        fila.info(f"**{r.nombre}** → {r.nombre_salida}" + (f"  \nMotivo: {r.motivo}" if r.motivo else ""),
                  icon=":material/block:")
        if boton.button("Volver a certificar", key=f"recert_{generacion}_{j}", icon=":material/undo:"):
            with st.spinner("Certificando…"):
                volver_a_certificar(j)
            st.rerun()
    elif not r.ok:
        fila, boton = st.columns([4, 1])
        fila.error(f"**{r.nombre}**: {r.estado}")
        if boton.button("Marcar como no certificado", key=f"nocert_{generacion}_{j}", icon=":material/block:",
                        help="El documento va al ZIP sin tocar, con el nombre «NO_CERTIFICADO_…». "
                             "Si no lo marca, queda fuera del ZIP y figura como rechazado en el informe."):
            no_certificar(j, r.estado)
            st.rerun()

pendientes = [j for j in indices_ok if not aprobado(j)]
revisor = revisor_actual()
listo = not pendientes and bool(revisor)
revisiones = [revision.get(j) if (aprobado(j) or resultados[j].no_certificado) else None
              for j in range(len(resultados))]


def paquete(lista, firmante: str = "") -> bytes:
    """ZIP de entrega: misma estructura que la entrada, otros archivos copiados e informe Excel."""
    return armar_paquete(entradas, lista, revisiones=revisiones, fecha_certificacion=fecha,
                         firmante=firmante)


if ok or marcados:
    cert = st.session_state.get("certificado")
    if pendientes:
        st.warning(f"Faltan **{len(pendientes)}** documento(s) por revisar. Apruebe cada uno, o márquelo "
                   "con «No certificar», para habilitar la firma y la descarga.")
    elif not revisor:
        st.warning("Escriba el nombre de quien revisa para habilitar la firma y la descarga.")
    # La firma vale para el lote exacto que se revisó: si cambia un PDF o una decisión, se descarta.
    huella_zip = hashlib.sha256(zip_bytes + repr(sorted((j, d["decision"], d["sha"])
                                                     for j, d in revision.items())).encode()).hexdigest()
    firmado = st.session_state.get("zip_firmado")
    if firmado is not None and firmado[0] != huella_zip:
        firmado = None  # se ajustó algún archivo después de firmar: hay que volver a firmar
    if cert is not None and cert.vigente and ok:
        st.subheader("Firma electrónica")
        if firmado is None:
            st.caption(f"Se firmarán los documentos aprobados con el certificado de **{cert.titular}**. "
                       "La firma se ubica en el espacio de firma de cada sello y se verifica después "
                       "de firmar. Si luego ajusta algún documento, habrá que volver a firmar.")
            if st.button(f"Firmar los {len(ok)} documentos", type="primary",
                         icon=":material/signature:", disabled=not listo):
                with st.spinner("Firmando y verificando…"):
                    try:
                        lista_firmada = firmar_resultados(resultados, cert, plantillas)
                        zip_firmado = paquete(lista_firmada, cert.titular)
                    except ErrorFirma as e:
                        st.error(str(e))
                        st.stop()
                errores_firma = [(r.nombre, r.firma_estado.removeprefix("Error: "))
                                 for a, r in zip(resultados, lista_firmada) if a.ok and not r.ok]
                n_firmados = sum(1 for r in lista_firmada if r.ok and r.firma_estado)
                st.session_state["zip_firmado"] = (huella_zip, zip_firmado, errores_firma, n_firmados)
                st.rerun()
        else:
            _, zip_firmado, errores_firma, n_firmados = firmado
            for nombre, mensaje in errores_firma:
                st.error(f"{nombre}: {mensaje} (no se incluyó en el ZIP firmado)")
            st.success(f"{n_firmados} documento(s) firmados electrónicamente y verificados. "
                       "El ZIP incluye el informe de certificación en Excel.")
            st.download_button("Descargar " + NOMBRE_SALIDA_FIRMADO, data=zip_firmado,
                               file_name=NOMBRE_SALIDA_FIRMADO, mime="application/zip", type="primary",
                               icon=":material/download:", disabled=not listo)
    descarga, nuevo = st.columns([2, 1])
    descarga.download_button("Descargar " + NOMBRE_SALIDA + (" (sin firmar)" if cert and ok else ""),
                             data=lambda: paquete(resultados), file_name=NOMBRE_SALIDA,
                             mime="application/zip", disabled=not listo,
                             type="secondary" if cert and ok else "primary",
                             help="Incluye el informe de certificación en Excel.")
    nuevo.button("Nuevo lote", on_click=nuevo_lote, icon=":material/restart_alt:",
                 help="Borra de la pantalla y de la memoria los documentos y resultados de este "
                      "lote para cargar otros. Descargue antes el ZIP.")
else:
    st.button("Nuevo lote", on_click=nuevo_lote, icon=":material/restart_alt:")
