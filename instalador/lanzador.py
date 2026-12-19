"""Arranque de la app instalada: servidor local + navegador. Cerrar la ventana la detiene."""
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

PUERTO = int(os.environ.get("STREAMLIT_SERVER_PORT", "8765"))
URL = f"http://127.0.0.1:{PUERTO}"
# Sin proxy: en redes institucionales el proxy del sistema no debe interceptar 127.0.0.1.
_abrir = urllib.request.build_opener(urllib.request.ProxyHandler({})).open


def responde() -> bool:
    try:
        with _abrir(f"{URL}/_stcore/health", timeout=1) as r:
            return r.status == 200
    except OSError:
        return False


def abrir_navegador() -> None:
    if not os.environ.get("CERT_SIN_NAVEGADOR"):
        webbrowser.open(URL)


def esperar_y_abrir() -> None:
    for _ in range(180):
        if responde():
            print(f"Listo: {URL}", flush=True)
            abrir_navegador()
            return
        time.sleep(1)


def main() -> int:
    os.chdir(Path(__file__).resolve().parent)  # aquí están app.py y .streamlit/config.toml
    if responde():
        # Ya está abierta: no se reinicia, para no perder un lote sin descargar.
        abrir_navegador()
        return 0
    print("Certificador PDF\n\nAbriendo la aplicación; la primera vez puede tardar un minuto.\n"
          "NO cierre esta ventana mientras trabaja: al cerrarla se detiene la aplicación\n"
          "y se pierde el lote que no haya descargado.\n", flush=True)
    threading.Thread(target=esperar_y_abrir, daemon=True).start()
    from streamlit.web import cli
    sys.argv = ["streamlit", "run", "app.py"]
    return cli.main() or 0


if __name__ == "__main__":
    try:
        codigo = main()
    except SystemExit as e:
        codigo = e.code
    except Exception as e:  # que el usuario alcance a leer el error
        print(f"[ERROR] {type(e).__name__}: {e}")
        codigo = 1
    if codigo and sys.stdin and sys.stdin.isatty():
        input("\nNo se pudo abrir la aplicación. Pulse Enter para cerrar.")
    sys.exit(codigo)
