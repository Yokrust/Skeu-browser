"""Apply Skeu's window hooks to the matching source or packaged ESR frontend."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "skeu"
PIN = json.loads((ROOT / "upstream.json").read_text())

WINDOW_RESOURCES = (
    "materials.css", "window.js", "navigation.js", "pradera.png", "globo.svg", "hoja.svg",
    "plegar.svg", "libreta.png", "atras.svg", "adelante.svg", "recargar.svg", "inicio.svg",
    "menu.svg", "carpeta.svg", "desplegado.svg", "plegado.svg", "nueva-pestana.svg",
    "nueva-ventana.svg", "marca-visible.svg", "historial.svg", "descargas.svg", "buscar.svg",
    "imprimir.svg", "ajustes.svg", "carpeta-cerrada.svg", "mas-recientes.svg", "agregar-pestana.svg",
) + tuple(name for name in ("Caveat.woff2", "Caveat-OFL.txt", "bled.png") if (ASSETS / name).is_file())

HOME_RESOURCES = ("home.css", "home-landscape.webp", "home-finish.svg", "home-notebook.png",
                  "home-widgets.js", "home.js")
MODULES = ("SkeuNotebook.sys.mjs", "SkeuHome.sys.mjs")


def window_resources():
    return WINDOW_RESOURCES + tuple(name for name in HOME_RESOURCES if (ASSETS / name).is_file())


HEAD = """  <link rel="stylesheet" href="chrome://browser/content/skeu/materials.css" />
  <script src="chrome://browser/content/skeu/window.js"></script>
"""
BUTTON = """<toolbarbutton id="skeu-toggle" class="toolbarbutton-1" label="Cuaderno"
                   tooltiptext="Abrir o cerrar el cuaderno" aria-controls="skeu-panel"
                   aria-expanded="false" />
    """


def before(text, anchor, addition):
    if text.count(anchor) != 1:
        raise ValueError(f"Expected exactly one ESR integration point: {anchor}")
    if addition + anchor in text:
        return text
    return text.replace(anchor, addition + anchor)


def window_head(text):
    # A source checkout can be prepared again after adding or removing a partial overlay.
    home = []
    for name in ("home.css", "home-widgets.js", "home.js"):
        url = "chrome://browser/content/skeu/" + name
        tag = (f'  <link rel="stylesheet" href="{url}" />\n' if name.endswith(".css")
               else f'  <script src="{url}"></script>\n')
        text = text.replace(tag, "")
        if (ASSETS / name).is_file():
            home.append(tag)
    text = before(text, "</head>", HEAD)
    text = before(text, HEAD, '  <script src="chrome://browser/content/skeu/navigation.js"></script>\n')
    return before(text, "</head>", "".join(home))


def notebook_panel(text):
    text = before(text, '<html:sidebar-main flex="1">', (ASSETS / "navigation.inc.xhtml").read_text())
    return before(text, '<splitter id="ai-window-splitter"', (ASSETS / "panel.inc.xhtml").read_text() + "  ")


def toolbar(text):
    return before(text, '<toolbaritem id="PanelUI-button"', BUTTON)
