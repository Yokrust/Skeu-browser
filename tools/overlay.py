"""Apply Skeu's window hooks to the matching source or packaged ESR frontend."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "skeu"
PIN = json.loads((ROOT / "upstream.json").read_text())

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
    return before(text, "</head>", HEAD)


def notebook_panel(text):
    return before(text, '<splitter id="ai-window-splitter"', (ASSETS / "panel.inc.xhtml").read_text() + "  ")


def toolbar(text):
    return before(text, '<toolbaritem id="PanelUI-button"', BUTTON)
