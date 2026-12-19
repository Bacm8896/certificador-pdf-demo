"""Genera instalador/salida/Instalar_Certificador_PDF_<versión>.exe (Windows x64).

Uso, desde la raíz del proyecto y con los sellos en sellos/:
    .venv\\Scripts\\python.exe instalador\\construir.py
No descarga nada: empaqueta el Python y las librerías de .venv (solo las que usa la app).
El .exe resultante CONTIENE LOS SELLOS: no publicarlo.
"""
import compileall
import importlib.metadata as md
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from packaging.requirements import Requirement
from PIL import Image, ImageDraw

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parent
sys.path.insert(0, str(RAIZ))
from certificador import __autor__, __version__  # noqa: E402
from certificador.sellos import validar_sellos  # noqa: E402

SELLOS = ("Sello_Fiel_Copia.png", "Sello_Compulsa.png")
NET = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"


def dependencias() -> dict[str, md.Distribution]:
    """Paquetes de requirements.txt y todo lo que requieren (sin los de desarrollo)."""
    pendientes = [Requirement(x) for x in (RAIZ / "requirements.txt").read_text("utf-8").split()]
    hechos, vistos = {}, set()
    while pendientes:
        r = pendientes.pop()
        nombre = re.sub(r"[-_.]+", "-", r.name).lower()
        extras = r.extras or {""}
        if (nombre, frozenset(extras)) in vistos:
            continue
        vistos.add((nombre, frozenset(extras)))
        d = md.distribution(r.name)
        if r.specifier and not r.specifier.contains(d.version, prereleases=True):
            sys.exit(f"{r.name} {d.version} no cumple {r.specifier}")
        hechos[nombre] = d
        for t in d.requires or []:
            q = Requirement(t)
            if q.marker is None or any(q.marker.evaluate({"extra": e}) for e in extras | {""}):
                pendientes.append(q)
    return hechos


def copiar_python(destino: Path) -> None:
    base = Path(sys.base_prefix)
    destino.mkdir(parents=True)
    for n in ("python.exe", "python3.dll", "python311.dll", "LICENSE.txt"):
        shutil.copy2(base / n, destino)
    # PyMuPDF usa msvcp140.dll y no la trae; se incluyen las tres de la misma versión.
    for n in ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        shutil.copy2(Path(os.environ["WINDIR"]) / "System32" / n, destino)
    sin = shutil.ignore_patterns("*_d.*", "*.pdb", "__pycache__", "_tkinter.pyd", "tcl*.dll",
                                 "tk*.dll", "_test*.pyd", "_ctypes_test.pyd")
    shutil.copytree(base / "DLLs", destino / "DLLs", ignore=sin)
    fuera = {"site-packages", "test", "tkinter", "idlelib", "turtledemo", "ensurepip",
             "lib2to3", "__pycache__"}
    shutil.copytree(base / "Lib", destino / "Lib",
                    ignore=lambda d, n: fuera & set(n) if Path(d) == base / "Lib"
                    else {x for x in n if x in ("__pycache__", "test", "tests")})
    # Aísla este Python del que pueda haber en el equipo (registro, PYTHONPATH, paquetes de usuario).
    (destino / "python311._pth").write_text("Lib\nDLLs\nLib\\site-packages\n..\nimport site\n", "ascii")


def copiar_paquetes(destino: Path) -> None:
    origen = Path(md.distribution("streamlit").locate_file("")).resolve()
    for nombre, d in sorted(dependencias().items()):
        print(f"  {nombre} {d.version}")
        for f in d.files or []:
            ruta = Path(d.locate_file(f)).resolve()
            # Los .exe de Scripts quedan fuera: apuntan al Python de este equipo.
            if "__pycache__" in f.parts or not ruta.is_relative_to(origen) or not ruta.is_file():
                continue
            sale = destino / ruta.relative_to(origen)
            sale.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ruta, sale)


def icono(ruta: Path) -> None:
    im = Image.new("RGBA", (256, 256))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((8, 8, 248, 248), 48, fill="#0A2140")
    d.rounded_rectangle((66, 44, 190, 212), 10, fill="white")
    d.line((94, 130, 120, 158, 166, 98), fill="#0A2140", width=20, joint="curve")
    im.save(ruta, sizes=[(n, n) for n in (16, 32, 48, 256)])


def compilar(salida: Path, info: Path, ico: Path, recurso: Path | None = None) -> None:
    orden = [str(NET / "csc.exe"), "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
             "/codepage:65001", f"/out:{salida}", f"/win32icon:{ico}",
             "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll", "/r:Microsoft.CSharp.dll",
             "/r:System.Core.dll", "/r:System.IO.Compression.dll",
             "/r:System.IO.Compression.FileSystem.dll"]
    if recurso:
        orden.append(f"/resource:{recurso},app.zip")
    subprocess.run([*orden, str(AQUI / "Instalador.cs"), str(info)], check=True)


def main() -> None:
    if errores := validar_sellos():
        sys.exit("\n".join(errores))
    salida = AQUI / "salida"
    salida.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as t:
        tmp, app = Path(t), Path(t) / "app"
        print("Copiando Python y librerías:")
        copiar_python(app / "python")
        copiar_paquetes(app / "python/Lib/site-packages")
        for n in ("app.py", "README.md", "instalador/lanzador.py", "instalador/Guia_de_uso.html"):
            shutil.copy2(RAIZ / n, app)
        shutil.copytree(RAIZ / "certificador", app / "certificador", ignore=shutil.ignore_patterns("__pycache__"))
        (app / ".streamlit").mkdir()
        shutil.copy2(RAIZ / ".streamlit/config.toml", app / ".streamlit")
        (app / "sellos").mkdir()
        for n in SELLOS:
            shutil.copy2(RAIZ / "sellos" / n, app / "sellos")
        icono(app / "icono.ico")
        # Precompilar con hash: válido aunque cambien las fechas, y sin rutas de este equipo.
        compileall.compile_dir(app, quiet=2, workers=4, stripdir=str(app),
                               invalidation_mode=compileall.py_compile.PycInvalidationMode.UNCHECKED_HASH)
        info = tmp / "info.cs"
        info.write_text("using System.Reflection;\n"
                        f'[assembly: AssemblyTitle("Certificador PDF")]\n'
                        f'[assembly: AssemblyProduct("Certificador PDF")]\n'
                        f'[assembly: AssemblyCompany("{__autor__}")]\n'
                        f'[assembly: AssemblyVersion("{__version__}.0")]\n', "utf-8")
        compilar(app / "Desinstalar.exe", info, app / "icono.ico")

        archivos = sorted(f for f in app.rglob("*") if f.is_file())
        largo = max(len(str(f.relative_to(app))) for f in archivos)
        print(f"{len(archivos)} archivos, ruta más larga: {largo}")
        if largo > 180:  # límite de 260 de Windows menos %LOCALAPPDATA%\Programs\Certificador PDF
            sys.exit("Rutas demasiado largas para instalar en otros equipos")
        with zipfile.ZipFile(tmp / "app.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for f in archivos:
                z.write(f, f.relative_to(app).as_posix())
        exe = salida / f"Instalar_Certificador_PDF_{__version__}.exe"
        compilar(exe, info, app / "icono.ico", tmp / "app.zip")
    shutil.copy2(AQUI / "Guia_de_uso.html", salida)
    print(f"{exe}  ({exe.stat().st_size / 2**20:.0f} MB)")


if __name__ == "__main__":
    main()
