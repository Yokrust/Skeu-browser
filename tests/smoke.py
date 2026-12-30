"""Exercise the native ESR chrome using Mozilla's loopback Marionette protocol."""
import argparse
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time


class Browser:
    def __init__(self, sock):
        self.stream = sock.makefile("rwb", buffering=0)
        self.sequence = 0
        self.receive()
        self.command("WebDriver:NewSession", {"capabilities": {"alwaysMatch": {}}})
        self.command("Marionette:SetContext", {"value": "chrome"})

    def receive(self):
        chunks = bytearray()
        while (char := self.stream.read(1)) != b":":
            if not char:
                raise ConnectionError("Marionette closed")
            chunks.extend(char)
        length = int(chunks)
        data = bytearray()
        while len(data) < length:
            chunk = self.stream.read(length - len(data))
            if not chunk:
                raise ConnectionError("Incomplete packet")
            data.extend(chunk)
        return json.loads(data)

    def command(self, name, params):
        self.sequence += 1
        packet = json.dumps([0, self.sequence, name, params]).encode()
        self.stream.write(str(len(packet)).encode() + b":" + packet)
        _, seq, error, result = self.receive()
        if seq != self.sequence or error:
            raise RuntimeError(f"{name}: {error}")
        return result

    def js(self, script, *args):
        return self.command("WebDriver:ExecuteScript", {"script": script, "args": list(args)})["value"]

    def wait(self, condition):
        for _ in range(120):
            if self.js("return !!(" + condition + ")"):
                return
            time.sleep(0.1)
        messages = self.js("return Services.console.getMessageArray().filter(m=>m.message?.includes('skeu')).slice(-6).map(m=>m.message)")
        raise AssertionError(f"{condition}; {messages}")


@contextmanager
def running(binary, app_ini, profile):
    port_file = profile / "MarionetteActivePort"
    port_file.unlink(missing_ok=True)
    args = [binary]
    if app_ini:
        args.extend(["-app", app_ini])
    proc = subprocess.Popen([*args, "-headless", "-no-remote", "-profile", profile,
                             "--marionette", "--remote-allow-system-access", "about:blank"])
    try:
        for _ in range(600):
            if proc.poll() is not None:
                raise RuntimeError(f"Firefox exited: {proc.returncode}")
            if port_file.exists() and port_file.read_text().strip():
                break
            time.sleep(.1)
        with socket.create_connection(("127.0.0.1", int(port_file.read_text())), timeout=40) as sock:
            browser = Browser(sock)
            try:
                yield browser
            finally:
                browser.command("Marionette:Quit", {"flags": ["eAttemptQuit"]})
                browser.stream.close()
                proc.wait(timeout=35)
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=15)


def test(binary, app_ini):
    with tempfile.TemporaryDirectory(prefix="skeu-smoke-") as tmp:
        root = Path(tmp)
        profile = root / "profile"
        profile.mkdir()
        (profile / "user.js").write_text(
            'user_pref("marionette.port", 0);\nuser_pref("browser.shell.checkDefaultBrowser", false);\n'
            'user_pref("browser.aboutwelcome.enabled", false);\nuser_pref("startup.homepage_welcome_url", "");\n'
            'user_pref("browser.startup.homepage_override.mstone", "ignore");\n')
        site = root / "site"
        site.mkdir()
        (site / "a.html").write_text("<title>Article A</title>")
        (site / "b.html").write_text("<title>Article B</title>")
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(site)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        origin = f"http://127.0.0.1:{server.server_port}"
        note = "document.getElementById('skeu-note')"
        try:
            with running(binary, app_ini, profile) as b:
                b.wait("document.documentElement.dataset.skeuTheme === 'aero'")
                b.wait("document.getElementById('skeu-panel').getBoundingClientRect().width > 150 && document.getElementById('skeu-toggle').getBoundingClientRect().width > 0")
                b.js("document.getElementById('skeu-close').click()")
                b.wait("document.getElementById('skeu-panel').hidden")
                b.js("document.getElementById('skeu-toggle').click()")
                b.wait("!document.getElementById('skeu-panel').hidden")
                b.js("window.openTrustedLinkIn(arguments[0], 'tab')", origin + "/a.html")
                b.wait(f"!{note}.disabled && document.getElementById('skeu-address').textContent.endsWith('/a.html')")
                b.js(f"{note}.value='Nota de prueba'; {note}.dispatchEvent(new Event('input'))")
                b.js("window.openTrustedLinkIn(arguments[0], 'tab')", origin + "/b.html")
                b.wait(f"!{note}.disabled && {note}.value === '' && document.getElementById('skeu-address').textContent.endsWith('/b.html')")
                b.js("window.gBrowser.selectedTab = window.gBrowser.tabs[window.gBrowser.tabs.length-2]")
                b.wait(f"{note}.value === 'Nota de prueba'")
                b.js("const s=document.getElementById('skeu-theme'); s.value='metro'; s.dispatchEvent(new Event('change'))")
                b.wait("document.documentElement.dataset.skeuTheme === 'metro'")
        finally:
            server.shutdown()
            server.server_close()
        with running(binary, app_ini, profile) as b:
            b.wait("document.documentElement.dataset.skeuTheme === 'metro'")
            b.js("document.getElementById('skeu-index').click()")
            b.wait("document.querySelector('#skeu-list button')")
            b.js("document.querySelector('#skeu-list button').click()")
            b.wait(f"{note}.value === 'Nota de prueba'")
            assert b.js("return document.getElementById('skeu-address').textContent") == origin + "/a.html"
            b.js("window.skeuTestPrivate = window.OpenBrowserWindow({private:true})")
            b.wait("window.skeuTestPrivate?.document.documentElement.dataset.skeuTheme === 'metro'")
            b.js("window.skeuTestPrivate.document.getElementById('skeu-toggle').click()")
            b.wait("window.skeuTestPrivate.document.getElementById('skeu-source').textContent === 'Ventana privada'")
            assert b.js("return window.skeuTestPrivate.document.getElementById('skeu-note').disabled")
            assert b.js("return window.skeuTestPrivate.document.getElementById('skeu-index').disabled")
            b.js("window.skeuTestPrivate.close()")
            b.js(f"{note}.value=''; {note}.dispatchEvent(new Event('input')); document.getElementById('skeu-index').click()")
            b.wait("!document.getElementById('skeu-empty').hidden && !document.querySelector('#skeu-list button')")
    print("OK: native tabs, notes, materials, restart, offline index and deletion")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--app-ini", type=Path)
    args = parser.parse_args()
    test(args.binary.resolve(), args.app_ini.resolve() if args.app_ini else None)
