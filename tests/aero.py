"""Compare native ESR windows with Figma on macOS 14.2+ with Python 3.9+, Pillow 9.1+ and swiftc."""
import argparse
from contextlib import contextmanager
from functools import partial
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time

from PIL import Image, ImageDraw
from smoke import Browser

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().with_name("fixtures")
SIZES = [(1440, 900), (1280, 800)]
NOTE = "Viaje a Eslovenia\n\n– Rodear el lago en bici\n– Subir al mirador\n– Llevar la cámara"
ORIGIN = "http://127.0.0.1:18703"
ARTICLE = ORIGIN + "/viajes/lago-de-bled"
ROUTE = ORIGIN + "/rutas-en-bici"
IDLE_SAMPLES = 5
SETTLE_SECONDS = 5


def output(*args):
    return subprocess.check_output(args, text=True).strip()


@contextmanager
def travel_site(root, refs):
    site = root / "site"
    (site / "viajes").mkdir(parents=True)
    # Serve friendly, stable URLs so the address bar is comparable between runs.
    shutil.copyfile(FIXTURES / "bled.html", site / "viajes/lago-de-bled")
    shutil.copyfile(FIXTURES / "rutas.html", site / "rutas-en-bici")
    shutil.copyfile(refs / "lake.png", site / "lake.png")
    shutil.copytree(refs / "fonts", site / "fonts")

    class Handler(SimpleHTTPRequestHandler):
        def guess_type(self, path):
            return "text/html; charset=utf-8" if not Path(path).suffix else super().guess_type(path)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 18703), partial(Handler, directory=str(site))) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield
        finally:
            server.shutdown()
            worker.join()


def prepare(source, scratch):
    # Read the requested checkout, put its clean build in scratch and refuse a
    # cache miss. Network acquisition can never enter this measurement.
    script = """
from pathlib import Path
import sys, time
sys.path.insert(0, str(Path(sys.argv[1]) / "tools"))
import mac
def offline(target):
    raise RuntimeError("Seed SKEU_CACHE_DIR with python3 tools/mac.py --prepare before timing.")
mac.download = offline
mac.STATE = Path(sys.argv[2])
start = time.monotonic()
app = mac.prepare()
print(time.monotonic() - start)
print(app)
"""
    lines = output(sys.executable, "-B", "-c", script, source, scratch / ".skeu").splitlines()
    return Path(lines[-1]), float(lines[-2])


def configure(profile, theme):
    prefs = {
        "marionette.port": 0, "browser.shell.checkDefaultBrowser": False,
        "browser.aboutwelcome.enabled": False, "startup.homepage_welcome_url": "",
        "browser.startup.homepage_override.mstone": "ignore", "browser.startup.page": 0,
        "browser.tabs.warnOnClose": False, "browser.tabs.closeWindowWithLastTab": False,
        "datareporting.policy.dataSubmissionEnabled": False, "datareporting.healthreport.uploadEnabled": False,
        "browser.toolbars.bookmarks.visibility": "never", "layout.css.devPixelsPerPx": "1.8",
        "ui.systemUsesDarkTheme": 0,
        "sidebar.revamp": True, "sidebar.verticalTabs": True, "sidebar.visibility": "always-show",
        "sidebar.verticalTabs.dragToPinPromo.dismissed": True,
        "skeu.notebook.open": True, "skeu.appearance.material": theme,
    }
    (profile / "user.js").write_text("".join(
        f'user_pref({json.dumps(key)}, {json.dumps(value)});\n'
        for key, value in prefs.items()))


@contextmanager
def running(app, profile, size, theme, helper):
    port = profile / "MarionetteActivePort"
    port.unlink(missing_ok=True)
    configure(profile, theme)
    binary = app / "Contents/MacOS/firefox"
    ini = app / "Contents/Resources/browser/application.ini"
    args = [binary, "-app", ini, "-no-remote", "-profile", profile, "--marionette",
            "--remote-allow-system-access", "-width", str(size[0]), "-height", str(size[1]), "about:blank"]
    start = time.monotonic()
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL)
    try:
        while not port.exists() or not port.read_text().strip():
            if proc.poll() is not None or time.monotonic() - start > 60:
                raise RuntimeError(f"ESR did not publish a Marionette port (exit {proc.poll()})")
            time.sleep(.05)
        with socket.create_connection(("127.0.0.1", int(port.read_text())), timeout=40) as sock:
            b = Browser(sock)
            try:
                subprocess.run([helper, str(proc.pid), "--activate"], check=True)
                rect = b.command("WebDriver:SetWindowRect", {"x": 0, "y": 40, "width": size[0], "height": size[1]})
                if b.js("return [outerWidth, outerHeight]") != list(size):
                    raise ValueError(f"ESR could not fit {size} CSS px on this display: {rect}")
                b.wait(f"document.documentElement.dataset.skeuTheme === '{theme}' && "
                       "document.getElementById('skeu-toggle').getBoundingClientRect().width > 0")
                yield b, proc.pid, time.monotonic() - start
            finally:
                b.command("Marionette:Quit", {"flags": ["eAttemptQuit"]})
                b.stream.close()
                proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def sidebar(b, expanded):
    b.js("""
      if (SidebarController.getUIState().launcherExpanded !== arguments[0]) {
        const fold = document.getElementById('skeu-fold');
        if (fold?.getBoundingClientRect().width) fold.click();
        else SidebarController.handleToolbarButtonClick();
      }
    """, expanded)
    b.wait("SidebarController.getUIState().launcherExpanded === " + json.dumps(expanded))
    b.wait("!document.getElementById('sidebar-container').hasAttribute('sidebar-ongoing-animations')")


def prepare_scene(b):
    sidebar(b, True)
    b.command("Marionette:SetContext", {"value": "content"})
    b.command("WebDriver:Navigate", {"url": ARTICLE})
    b.wait("document.querySelector('.lake')?.complete && document.querySelector('.lake').naturalWidth > 0 && "
           "document.fonts.status === 'loaded' && document.fonts.check('600 50px Lora') && "
           "document.fonts.check('500 14px \"DM Sans\"')")
    b.command("Marionette:SetContext", {"value": "chrome"})
    b.js("window.openTrustedLinkIn(arguments[0], 'tab')", ROUTE)
    b.wait("gBrowser.currentURI.spec === " + json.dumps(ROUTE))
    b.js("""
      const tabs = [...gBrowser.tabs];
      gBrowser.addTabGroup(tabs, {label: "Viaje a Eslovenia", color: "green"});
      gBrowser.selectedTab = tabs[0];
      const {PlacesUtils} = ChromeUtils.importESModule("resource://gre/modules/PlacesUtils.sys.mjs");
      return (async bookmarks => {
        for (const {title, url} of bookmarks) {
          await PlacesUtils.bookmarks.insert({parentGuid: PlacesUtils.bookmarks.toolbarGuid, title, url});
        }
        window.aeroBookmarkCount = bookmarks.length;
      })(arguments[0]);
    """, [{"title": "Atlas Verde", "url": ARTICLE}, {"title": "Mapa de Eslovenia", "url": ROUTE}])
    b.wait("window.aeroBookmarkCount === 2 && gBrowser.tabs.length === 2 && "
           "gBrowser.selectedTab.group?.label === 'Viaje a Eslovenia'")
    b.wait("!document.getElementById('skeu-note').disabled && "
           "document.getElementById('skeu-address').textContent.includes('lago-de-bled')")
    b.js("const note = document.getElementById('skeu-note'); note.value = arguments[0]; "
         "note.dispatchEvent(new Event('input')); window.focus()", NOTE)
    b.wait("document.getElementById('skeu-status').textContent.includes('Guardada')")


def process_tree(pid):
    rows = {}
    for line in output("ps", "-axo", "pid=,ppid=,time=,rss=").splitlines():
        child, parent, cpu, rss = line.split()
        seconds = 0.
        for part in cpu.split(":"):
            seconds = seconds * 60 + float(part)
        rows[int(child)] = (int(parent), seconds, int(rss))
    found = {pid}
    while True:
        children = {child for child, (parent, _, _) in rows.items() if parent in found}
        if children <= found:
            break
        found.update(children)
    return {child: rows[child][1:] for child in found}


def idle(pid):
    time.sleep(SETTLE_SECONDS)
    samples = []
    previous = process_tree(pid)
    last = time.monotonic()
    for _ in range(IDLE_SAMPLES):
        time.sleep(1)
        current = process_tree(pid)
        now = time.monotonic()
        cpu = sum(current[p][0] - previous[p][0] for p in previous.keys() & current.keys())
        samples.append({"cpu_pct_one_core": round(100 * cpu / (now-last), 2),
                        "rss_mib": round(sum(rss for _, rss in current.values()) / 1024, 2),
                        "processes": len(current)})
        previous, last = current, now
    return samples


def geometry(b):
    return b.js("""
      const dx = window.mozInnerScreenX - window.screenX, dy = window.mozInnerScreenY - window.screenY;
      function rect(element) {
        if (!element) return null;
        const r = element.getBoundingClientRect();
        return [r.x + dx, r.y + dy, r.width, r.height].map(v => Math.round(v * 100) / 100);
      }
      return {dpr: window.devicePixelRatio, outer: [outerWidth,outerHeight], chromeOrigin: [dx,dy],
        sidebar: rect(document.getElementById('sidebar-container')), toolbar: rect(document.getElementById('nav-bar')),
        notebook: rect(document.getElementById('skeu-panel')), web: rect(gBrowser.selectedBrowser),
        controls: Object.fromEntries(['urlbar','identity-box','trust-icon-container','PanelUI-menu-button','skeu-toggle'].map(
          id => [id,rect(document.getElementById(id))])),
        tabs: gBrowser.tabs.length, groupedTabs: gBrowser.selectedTab.group?.tabs.length,
        bookmarks: window.aeroBookmarkCount, menu: document.getElementById('appMenu-popup')?.state,
        dark: matchMedia('(prefers-color-scheme: dark)').matches,
        reducedMotion: matchMedia('(prefers-reduced-motion: reduce)').matches,
        forcedColors: matchMedia('(forced-colors: active)').matches,
        theme: document.documentElement.dataset.skeuTheme};
    """)


def crop(img, rect):
    x, y, w, h = rect
    return img.crop((x, y, x+w, y+h))


def figma_geometry(width, height, state):
    side = 64 if state in ("rail", "reading") else 254
    panel = 0 if state == "reading" else 354
    return {"sidebar": [0, 0, side, height], "toolbar": [side, 0, width-side, 64],
            "web": [side, 64, width-side-panel, height-64],
            "notebook": [width-panel, 64, panel, height-64]}


def compare_regions(actual, reference, geom, expected, target, reference_name):
    rows = []
    deltas = {}
    # The macOS frame is captured by WindowServer. Compare it separately from ESR chrome.
    for name, ref in {"macOS": [0, 0, 90, 34], **expected}.items():
        real = ref if name == "macOS" else geom[name]
        if name in expected:
            deltas[name] = [round(a-b, 2) for a, b in zip(real, ref)] if real[2] or ref[2] else None
        if min(real[2:]) <= 0 or min(ref[2:]) <= 0:
            continue
        left, right = crop(reference, ref), crop(actual, real)
        ratio = min(1, 620/max(left.width, right.width), 350/max(left.height, right.height))
        images = [im.resize((max(1, round(im.width*ratio)), max(1, round(im.height*ratio))),
                            Image.Resampling.LANCZOS) for im in (left, right)]
        rows.append((name, ref, real, images))
    sheet = Image.new("RGB", (1280, sum(40 + max(i.height for i in row[3]) for row in rows)), "#e7ebec")
    draw = ImageDraw.Draw(sheet)
    top = 0
    for name, ref, real, images in rows:
        for x, label, rect, im in zip((10, 650), (reference_name, "ESR"), (ref, real), images):
            draw.text((x, top+4), f"{name}  |  {label}  {rect[2]} x {rect[3]} CSS px", fill="#173947")
            sheet.paste(im, (x, top+24))
        top += 40 + max(i.height for i in images)
    sheet.save(target, quality=88)
    return deltas


def validate_window_image(img, geom):
    expected = [v * geom["dpr"] for v in geom["outer"]]
    native = [v * geom["display_scale"] for v in geom["window_points"]]
    if any(abs(n - css) > 1 or abs(n - points) > 1
           for n, css, points in zip(img.size, expected, native)):
        raise ValueError(f"Window dimensions differ: PNG {img.size}, ESR {expected}, macOS {native}")
    if img.mode != "RGBA":
        raise ValueError("Window PNG has no verifiable alpha channel")
    # A Stage Manager animation can fit the nominal rectangle while leaving
    # transparent wedges. Inspect all four edges, excluding the rounded corners.
    w, h = img.size
    corner = round(24 * geom["dpr"])
    edges = [(corner, 1, w-corner, 2), (corner, h-2, w-corner, h-1),
             (1, corner, 2, h-corner), (w-2, corner, w-1, h-corner)]
    alpha = img.getchannel("A")
    if any(alpha.crop(edge).getextrema()[0] < 250 for edge in edges):
        raise ValueError("Transparent edge in transformed or incomplete window")


def capture(b, pid, window_tool, directory, refs, theme, state, size):
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        staged = Path(tmp) / "window.png"
        for attempt in range(1, 6):
            try:
                subprocess.run([window_tool, str(pid), "--activate"], check=True, timeout=7)
                if state == "menu":
                    b.js("if (document.getElementById('appMenu-popup').state === 'closed') PanelUI.show()")
                    b.wait("document.getElementById('appMenu-popup').state === 'open'")
                geom = geometry(b)
                visible = {name for name, rect in geom["controls"].items() if rect and min(rect[2:]) > 0}
                if not ({"urlbar", "PanelUI-menu-button", "skeu-toggle"} <= visible
                        and visible.intersection(("identity-box", "trust-icon-container"))):
                    raise ValueError(f"Missing visible native controls: {visible}")
                if tuple(geom["outer"]) != size:
                    raise ValueError(f"Expected {size} CSS px, got {geom['outer']}")
                pixels = [str(round(v * geom["dpr"])) for v in size]
                win = json.loads(subprocess.check_output(
                    [window_tool, str(pid), staged, *pixels], text=True, timeout=8, stderr=subprocess.PIPE))
                geom["window_points"] = [win["width"], win["height"]]
                geom["display_scale"] = win["scale"]
                with Image.open(staged) as img:
                    validate_window_image(img, geom)
                    geom["png"] = list(img.size)
                if not b.js("return Services.focus.activeWindow === window"):
                    raise ValueError("ESR lost focus during capture")
                if state == "menu" and b.js("return document.getElementById('appMenu-popup').state") != "open":
                    raise ValueError("Menu lost focus during capture")
                break
            except (OSError, ValueError, AssertionError, subprocess.SubprocessError) as error:
                reason = getattr(error, "stderr", None) or str(error)
                if attempt == 5:
                    raise RuntimeError(f"{state}: five unsuccessful window captures: {reason}") from error
                time.sleep(.25 * attempt)
        geom["capture_attempts"] = attempt
        stem = f"{theme}-{state}-{size[0]}"
        target = directory / (stem + ".png")
        staged.replace(target)
    with Image.open(target) as img:
        if theme == "aero" and state != "menu":
            with Image.open(refs / f"{state}-{size[0]}.png") as ref:
                if ref.size != size:
                    raise ValueError("Figma frame dimensions differ from the native window")
                geom["delta_css_xywh"] = compare_regions(
                    img.convert("RGB").resize(size, Image.Resampling.LANCZOS), ref.convert("RGB"), geom,
                    figma_geometry(*size, state), directory / (stem + "-regions.jpg"), "Figma")
    return geom


def article_style(b):
    b.command("Marionette:SetContext", {"value": "content"})
    try:
        return b.js("""
            const heading = document.querySelector('h1'), style = getComputedStyle(heading);
            return {font: style.fontFamily, size: style.fontSize, color: style.color,
                    width: heading.getBoundingClientRect().width,
                    photo: document.querySelector('.lake').naturalWidth};
        """)
    finally:
        b.command("Marionette:SetContext", {"value": "chrome"})


def check_candidate_sidebar(b):
    b.wait("document.getElementById('skeu-fold')?.getBoundingClientRect().width > 0 && "
           "document.querySelector('#tabbrowser-tabs[orient=vertical]')")
    # Bookmark titles differ from tab titles so a tab cannot satisfy this check.
    b.js("""
      window.aeroFindFavorite = label => [...document.querySelectorAll(
        '#sidebar-container :is(button,toolbarbutton,a,[role=button])'
      )].find(el => el.getBoundingClientRect().width > 0 && [el.title, el.getAttribute('aria-label'),
        el.getAttribute('tooltiptext'), el.getAttribute('label'), el.textContent.trim()]
          .some(text => text?.split('\\n')[0] === label));
    """)
    b.wait("window.aeroFindFavorite('Atlas Verde') && window.aeroFindFavorite('Mapa de Eslovenia')")
    b.js("window.aeroFindFavorite('Mapa de Eslovenia').click()")
    b.wait("gBrowser.currentURI.spec === " + json.dumps(ROUTE))


def views(b, pid, helper, directory, refs, theme, size, candidate, result, errors):
    def save(state):
        try:
            result[state] = capture(b, pid, helper, directory, refs, theme, state, size)
        except Exception as error:
            errors[state] = str(error)
            print(f"Capture failed ({theme}, {state}): {error}", file=sys.stderr, flush=True)
    save("margin")
    if theme == "aero":
        b.js("document.getElementById('skeu-index').click()")
        b.wait("document.querySelector('#skeu-list button')")
        save("index")
        b.js("document.getElementById('skeu-page').click()")
        b.wait("document.getElementById('skeu-note').value === " + json.dumps(NOTE))
        save("menu")
        b.js("PanelUI.hide()")
        b.wait("document.getElementById('appMenu-popup').state === 'closed'")
        sidebar(b, False)
        save("rail")
        b.js("document.getElementById('skeu-close').click()")
        b.wait("document.getElementById('skeu-panel').hidden")
        save("reading")
        sidebar(b, True)
        b.js("document.getElementById('skeu-toggle').click()")
        b.wait("document.getElementById('skeu-note').value === " + json.dumps(NOTE))
        original = article_style(b)
        for material in ("metro", "aero"):
            b.js("const s = document.getElementById('skeu-theme'); s.value = arguments[0]; "
                 "s.dispatchEvent(new Event('change'))", material)
            b.wait("document.documentElement.dataset.skeuTheme === " + json.dumps(material))
            b.wait("document.getElementById('skeu-note').value === " + json.dumps(NOTE))
            if article_style(b) != original:
                raise AssertionError("Changing the browser material modified the article's editorial styling")
        if candidate:
            check_candidate_sidebar(b)


def median_absolute_deviation(values):
    center = statistics.median(values)
    return statistics.median(abs(value - center) for value in values)


def summarize(runs, statistic=statistics.median):
    result = {}
    for key in sorted({run["case"] for run in runs}):
        group = [run for run in runs if run["case"] == key]
        # Give each launch equal weight, including idle measurements.
        result[key] = {"startup_s": round(statistic([r["startup_s"] for r in group]), 3)}
        for metric in ("cpu_pct_one_core", "rss_mib"):
            per_launch = [statistics.median(s[metric] for s in r["idle"]) for r in group]
            result[key][metric] = round(statistic(per_launch), 2)
    return result


def write_report(directory, report):
    temp = directory / "report.json.tmp"
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    temp.replace(directory / "report.json")


def validate_reference(report, previous):
    if (previous["host"], previous["method"], previous["esr"]) != (report["host"], report["method"], report["esr"]):
        raise ValueError("Host, method, assets or ESR differ from baseline")
    count = report["method"]["runs_per_case"]
    expected = {(f"{theme}-{w}", n) for w, _ in SIZES for theme in ("aero", "metro") for n in range(1, count+1)}
    runs = previous["runs"]
    if len(runs) != len(expected) or {(r["case"], r["run"]) for r in runs} != expected:
        raise ValueError("Incomplete or duplicate baseline launches")
    if any(len(r["idle"]) != IDLE_SAMPLES for r in runs) or summarize(runs) != previous["medians"]:
        raise ValueError("Invalid baseline samples or medians")


def verify_reference_images(path, previous):
    total = 0
    for w, h in SIZES:
        for theme in ("aero", "metro"):
            states = ("margin", "index", "menu", "rail", "reading") if theme == "aero" else ("margin",)
            for state in states:
                geom = previous["views"][f"{theme}-{w}"][state]
                with Image.open(path.parent / f"{theme}-{state}-{w}.png") as img:
                    if geom["outer"] != [w, h] or list(img.size) != geom["png"]:
                        raise ValueError(f"Inconsistent reference image for {theme}-{state}-{w}")
                    validate_window_image(img, geom)
                total += 1
    return total


DISPLAY_CONDITIONS = ("outer", "dpr", "dark", "reducedMotion", "forcedColors")


def compare_performance(report, previous):
    displays = {r["case"]: r["display"] for r in previous["runs"] if "display" in r}
    for run in report["runs"]:
        base = displays.get(run["case"]) or previous["views"][run["case"]]["margin"]
        if any(run["display"][field] != base[field] for field in DISPLAY_CONDITIONS):
            raise ValueError(f"Display conditions differ from baseline for {run['case']}")
    report["baseline_medians"] = previous["medians"]
    report["baseline_mad"] = summarize(previous["runs"], median_absolute_deviation)
    for stat, field in (("medians", "delta_from_baseline"), ("mad", "delta_mad_from_baseline")):
        absolute, relative = {}, {}
        for case, metrics in report[stat].items():
            absolute[case], relative[case] = {}, {}
            for metric, value in metrics.items():
                base = report["baseline_" + stat][case][metric]
                delta = value - base
                absolute[case][metric] = round(delta, 3)
                relative[case][metric] = round(100 * delta / base, 2) if base else None
        report[field], report[field + "_pct"] = absolute, relative
    report["cold_prepare_delta_s"] = report["cold_prepare_s"] - previous["cold_prepare_s"]


def compare_views(directory, report, path, previous):
    for case, states in report["views"].items():
        theme, width = case.split("-")
        for state, geom in states.items():
            base = previous["views"][case][state]
            conditions = (*DISPLAY_CONDITIONS, "png", "display_scale")
            if any(base[field] != geom[field] for field in conditions):
                raise ValueError(f"Display conditions differ from baseline for {case}")
            stem = f"{theme}-{state}-{width}"
            size = tuple(geom["outer"])
            with Image.open(path.parent / (stem + ".png")) as old, Image.open(directory / (stem + ".png")) as new:
                geom["delta_from_baseline_css_xywh"] = compare_regions(
                    new.convert("RGB").resize(size, Image.Resampling.LANCZOS),
                    old.convert("RGB").resize(size, Image.Resampling.LANCZOS), geom,
                    {k: base[k] for k in ("sidebar", "toolbar", "notebook", "web")},
                    directory / (stem + "-vs-baseline.jpg"), "v0.2")


def run_case(app, profile, size, theme, run, helper, dest, refs, mode, candidate, report):
    key = f"{theme}-{size[0]}"
    measure = mode != "images"
    take_images = mode != "measure" and run == 0
    visual_phase = not measure
    errors = {}
    try:
        with running(app, profile, size, theme, helper) as (b, pid, startup):
            prepare_scene(b)
            if measure:
                samples = idle(pid)
                geom = geometry(b)
                report["runs"].append({
                    "case": key, "run": run+1, "startup_s": round(startup, 3), "idle": samples,
                    "display": {field: geom[field] for field in DISPLAY_CONDITIONS}})
                report["medians"] = summarize(report["runs"])
                report["mad"] = summarize(report["runs"], median_absolute_deviation)
                write_report(dest, report)
                print(f"{key} run {run+1}: {startup:.3f} s", flush=True)
            if take_images:
                visual_phase = True
                result = report["views"].setdefault(key, {})
                views(b, pid, helper, dest, refs, theme, size, candidate, result, errors)
    except Exception as error:
        if not visual_phase:
            raise
        errors["scene"] = str(error)
        print(f"Visual scene failed ({key}): {error}", file=sys.stderr, flush=True)
    if errors:
        report["capture_errors"][key] = errors
    if take_images:
        write_report(dest, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT, help="Git checkout to package (default: this checkout)")
    parser.add_argument("--figma", type=Path, required=True, help="Unpacked YNO-187 frame PNGs, lake.png and fonts/")
    parser.add_argument("--output", type=Path, help="New or empty evidence directory outside Git")
    parser.add_argument("--runs", type=int, default=3, help="Independent warm launches per size and theme")
    parser.add_argument("--baseline", type=Path, help="Optional report.json from the same machine and scenario")
    parser.add_argument("--mode", choices=("all", "measure", "images", "verify"), default="all",
                        help="Measure and capture, measure only, capture only, or verify the saved baseline offline")
    args = parser.parse_args()
    refs, source = args.figma.resolve(), args.source.resolve()
    if args.runs < 1 or (args.mode == "verify" and not args.baseline):
        parser.error("Use at least one run and supply --baseline for verification")
    assets = ["lake.png", "fonts/Lora.ttf", "fonts/DMSans.ttf"] + [
        f"{state}-{w}.png" for w, _ in SIZES for state in ("margin", "index", "rail", "reading")]
    hashes = {name: hashlib.sha256((refs / name).read_bytes()).hexdigest() for name in assets}
    report = {
        "revision": output("git", "-C", source, "rev-parse", "HEAD"),
        "runtime_changes": output("git", "-C", source, "status", "--porcelain", "--", "skeu", "tools", "upstream.json"),
        "esr": json.loads((source / "upstream.json").read_text())["version"],
        "host": {"model": output("sysctl", "-n", "hw.model"), "cpu": output("sysctl", "-n", "machdep.cpu.brand_string"),
                 "ram_bytes": int(output("sysctl", "-n", "hw.memsize")), "macOS": platform.mac_ver()[0],
                 "os_build": output("sw_vers", "-buildVersion"), "python": platform.python_version()},
        "method": {"startup": "Popen to foreground activation, requested CSS dimensions, visible Skeu toggle and expected material via Marionette; prepared app, cloned initialized profile",
                   "cold": "one clean bundle from a preverified DMG, including re-verification and repackaging",
                   "idle": "5 s settling, then 5 one-second intervals. CPU time delta for surviving process-tree members (100% = one core), summed RSS MiB including shared pages",
                   "runs_per_case": args.runs, "url": ARTICLE, "reference_sha256": hashes,
                   "fixture_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                      for p in sorted(FIXTURES.iterdir()) if p.is_file()}},
        "mode": args.mode, "runs": [], "views": {}, "capture_errors": {},
    }
    if args.baseline:
        previous = json.loads(args.baseline.read_text())
        validate_reference(report, previous)
        report["baseline_revision"] = previous["revision"]
    if args.mode == "verify":
        count = verify_reference_images(args.baseline, previous)
        print(json.dumps({"verified_revision": previous["revision"], "launches": len(previous["runs"]),
                          "images": count, "medians": previous["medians"],
                          "mad": summarize(previous["runs"], median_absolute_deviation)}, indent=2))
        return
    if not args.output:
        parser.error("--output is required for a new run")
    dest = args.output.resolve()
    if any(dest.is_relative_to(repo) for repo in (ROOT, source)) or (dest.exists() and any(dest.iterdir())):
        parser.error("Choose a new or empty output directory outside the repository")
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="skeu-aero-") as tmp:
        scratch = Path(tmp)
        helper = scratch / "capture-window"
        subprocess.run(["swiftc", FIXTURES / "capture-window.swift", "-o", helper], check=True)
        app, cold = prepare(source, scratch)
        if args.mode != "images":
            report["cold_prepare_s"] = cold
            print(f"Cold preparation {cold:.3f} s", flush=True)
        template = scratch / "initialized"
        template.mkdir()
        with running(app, template, SIZES[0], "aero", helper):
            pass
        with travel_site(scratch, refs):
            for run in range(1 if args.mode == "images" else args.runs):
                for size in SIZES:
                    for theme in (("aero", "metro") if run % 2 == 0 else ("metro", "aero")):
                        with tempfile.TemporaryDirectory(dir=scratch) as folder:
                            profile = Path(folder) / "profile"
                            shutil.copytree(template, profile, symlinks=True)
                            run_case(app, profile, size, theme, run, helper, dest, refs, args.mode,
                                     bool(args.baseline), report)
    if args.baseline:
        if args.mode != "images":
            compare_performance(report, previous)
            write_report(dest, report)
        if args.mode != "measure":
            try:
                compare_views(dest, report, args.baseline, previous)
            except (OSError, ValueError, KeyError) as error:
                report["capture_errors"]["comparison"] = str(error)
    write_report(dest, report)
    print(dest / "report.json")
    if report["capture_errors"]:
        raise SystemExit("Incomplete visual evidence; retry --mode images in a fresh output directory.")


if __name__ == "__main__":
    main()
