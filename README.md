# Certificador de documentos PDF (Fiel Copia del Original / Compulsa)

App Streamlit 100 % local para estampar **en lote** sellos de certificación («Fiel Copia del
Original» y «Compulsa») en documentos PDF, con revisión humana obligatoria, informe en Excel y
firma electrónica PAdES opcional. Los PDF se procesan solo en memoria; la app escucha únicamente
en `127.0.0.1:8765`.

> Versión de demostración: el nombre de la institución, los sellos y los datos de prueba son
> genéricos y ficticios. La institución se configura con `CERT_INSTITUCION` y `CERT_SIGLA`
> (por defecto «Institución Ejemplo» / «IEJ»).

Desarrollado por Byron Andrés Carvajal Mosquera · versión 1.1.0

## Qué resuelve
En una oficina pública se certifican a diario expedientes completos: cada hoja lleva un sello con
la fecha, el número de fojas en letras y el espacio para la firma del fedatario. Hacerlo a mano en
un editor de PDF es lento y propenso a errores. Esta app:

- Coloca el sello sin tapar contenido (busca la esquina libre analizando la tinta de la página) o
  agrega una hoja si no hay espacio; respeta rotaciones, tamaños A4/carta/oficio y *cropbox*.
- Escribe fecha y fojas en letras sobre el sello en memoria (no modifica los PNG).
- Sugiere el tipo de sello leyendo el encabezado, el certificado de firmas previas y el nombre
  del archivo.
- Conserva válidas las firmas electrónicas previas (actualización incremental).
- Procesa ZIP con carpetas y ZIP anidados, y devuelve la misma estructura.
- Exige revisión humana documento por documento y deja trazabilidad en un informe Excel con SHA-256.
- Firma en lote con un `.p12`/`.pfx` (pyHanko) y verifica cada firma.

**Tecnologías:** Python 3.11+, Streamlit, PyMuPDF, Pillow, pyHanko, pytest; instalador Windows sin
dependencias (C# + Python embebido).

## Prueba rápida
    python -m venv .venv
    .venv/bin/pip install -r requirements-dev.txt        # Windows: .venv\Scripts\pip
    .venv/bin/python herramientas/crear_sellos_ejemplo.py  # sellos genéricos en sellos/
    .venv/bin/python -m streamlit run app.py

## Instalador para otras computadoras (Windows 10/11 de 64 bits)
Un solo `.exe` con Python, las librerías, los sellos y la [guía de uso](instalador/Guia_de_uso.html).
El equipo destino no necesita Internet, Python ni permisos de administrador.

    .venv\Scripts\python.exe instalador\construir.py

Genera `instalador/salida/Instalar_Certificador_PDF_<versión>.exe` (unos 150 MB) y una copia de la
guía. No descarga nada: empaqueta las librerías ya instaladas en `.venv`.
- Instala en `%LOCALAPPDATA%\Programs\Certificador PDF`, solo para el usuario actual, con accesos
  en el escritorio y el menú Inicio. Se desinstala desde la Configuración de Windows.
- Para actualizar, suba `__version__`, genere el instalador y ejecútelo sobre la versión anterior.
- Opción `/S`: instala o desinstala sin ventanas.
- **El `.exe` contiene los sellos: no lo publique ni lo suba al repositorio** (`.gitignore` lo excluye).
- No lleva firma de editor, por lo que SmartScreen puede mostrar un aviso la primera vez.

## Instalación manual sin conexión
1. En un equipo con Internet (mismo SO y versión de Python que el destino):
   `preparar_offline.bat` (o `./preparar_offline.sh`) → crea `wheelhouse/`.
2. Copiar la carpeta completa al equipo destino y ejecutar `iniciar.bat` (o `./iniciar.sh`).
   La primera vez crea `.venv` con `pip install --no-index --find-links wheelhouse -r requirements.txt`.

## Lotes en ZIP con carpetas
Además de varios PDF sueltos, se puede subir **un solo ZIP** con carpetas y subcarpetas. La app
entrega `<nombre del ZIP>_CERTIFICADO.zip` (y `_CERTIFICADO_FIRMADO.zip` si se firma) con la
**misma estructura, el mismo orden y los mismos nombres**:
- Los PDF aprobados van certificados (y firmados) con su nombre original, en su carpeta.
- Los PDF marcados «No certificar» van sin tocar como `NO_CERTIFICADO_<nombre>` en su carpeta.
- Los PDF que no se pueden procesar (dañados, cifrados) quedan fuera y figuran en el informe.
- Los demás archivos (Word, Excel, imágenes…) se copian tal cual; también las carpetas vacías.
- Nombres con tildes y ñ: se leen ZIP con UTF-8 y los antiguos de Windows (cp850). Se rechazan
  rutas absolutas o con `..`, ZIP con contraseña y lotes de más de 2 GB descomprimidos.
- Todo se procesa en memoria; `server.maxUploadSize` es 1000 MB.

Si el ZIP trae otros ZIP adentro (hasta 3 niveles), se abren: sus PDF entran a la revisión
como los demás y cada ZIP interno vuelve armado en su mismo lugar, con sus PDF certificados.
Un ZIP interno sin PDF, dañado o con contraseña se copia tal cual y el informe dice por qué.

## Revisión humana obligatoria
Cada PDF certificado debe **aprobarse** (o marcarse «No certificar», con motivo obligatorio)
antes de firmar o descargar. La aprobación queda a nombre de «Revisado por» con fecha y hora, y
vale para el documento exacto que se vio: si después se cambia el tipo, la posición o las fojas,
vuelve a quedar pendiente. «Ver el documento completo» permite recorrer todas las páginas.
La «Lista de archivos» muestra el estado de cada uno (✅ revisado, ⏳ pendiente, 🚫 no se
certifica, ❌ rechazado); tocar una fila abre ese documento. «Anterior» y «Siguiente» recorren
los documentos sin aprobarlos.

## Informe de certificación
Cada ZIP de salida incluye `Informe_Certificacion.xlsx` (hojas «Resumen» y «Detalle»):
carpeta, archivo, tipo de archivo, páginas, sello, fojas, firma previa, decisión, resultado,
motivo, revisor, fecha y hora de revisión, firma electrónica y SHA-256 del original y del
entregado. Se genera sin dependencias adicionales.

## Sellos
Los PNG de los sellos **no se incluyen en el repositorio**. Para probar, genere unos genéricos con
`python herramientas/crear_sellos_ejemplo.py`; para usar los propios, colóquelos en `sellos/`:
`sellos/Sello_Fiel_Copia.png` y `sellos/Sello_Compulsa.png`.
Otras rutas: variables de entorno `CERT_SELLO_FIEL` y `CERT_SELLO_COMPULSA`.
Las cajas de fecha y fojas se detectan automáticamente: `python -m certificador.sellos` las imprime.
El sello trae impreso el año 2026. Si la fecha de certificación es de otro año, la app borra ese año
en memoria (el PNG no se modifica) y escribe el que corresponde, con el mismo tamaño y color. Si no
reconoce el año en la imagen, avisa. Si cambia los PNG por otros con otro año impreso, actualice
`ANIO_IMPRESO_EN_SELLO` en `certificador/sellos.py`.
La franja en blanco sobre «SERVIDOR / FEDATARIO AUTORIZADO» se amplía en memoria (el PNG no se
modifica) para que entre la firma electrónica: 18 mm de alto con un sello de 55 mm de ancho.
Se ajusta con la variable `CERT_ESPACIO_FIRMA` (alto de la franja / ancho del sello; por defecto 18/55).

## Verificación
    pip install -r requirements-dev.txt
    python -m pyflakes app.py certificador tests verificar.py
    python -m pytest -q
    python verificar.py <carpeta>      # qpdf --check + PNG de la última página
    ./verificar_linux.sh               # strace / unshare -n / ss (solo Linux)

## Firmas electrónicas previas
Los PDF firmados (FirmaEC u otra entidad de certificación) se certifican sin bloqueo y **la firma previa sigue
válida**: el sello se agrega como actualización incremental (el original queda intacto byte a byte
y la firma sigue cubriendo exactamente lo que firmó). Los validadores indicarán que hubo cambios
posteriores a la firma (el sello), que es lo esperado. Si el PDF está dañado y no admite guardado
incremental, la app avisa que la firma previa quedará como no válida.

## Firma electrónica en lote (opcional)

En la barra lateral, «Firma electrónica»: cargue su archivo `.p12`/`.pfx` y su clave. Tras
certificar y revisar, «Firmar los N documentos» genera `Documentos_Certificados_Firmados.zip`
con cada PDF firmado (PAdES) en el espacio de firma del sello.

- El `.p12` y la clave solo se usan en memoria durante la sesión; no se guardan en el equipo.
- La firma se agrega como actualización incremental: no altera el sello ni invalida firmas previas.
- Si después de firmar ajusta algún documento, el ZIP firmado se descarta y hay que volver a firmar.
- Sin conexión: no se consulta OCSP/CRL ni sello de tiempo (la hora es la del equipo).
- Cada firma se verifica con pyHanko al terminar (íntegra, válida y que cubre todo el documento);
  un documento que falla queda fuera del ZIP con el motivo, sin detener el lote. Las firmas
  previas (FirmaEC) no se bloquean ni se marcan como error.
- La barra lateral avisa cuando faltan 30 días o menos para que venza el certificado.
- `.gitignore` excluye `*.p12` y `*.pfx`: nunca suba su firma al repositorio.
