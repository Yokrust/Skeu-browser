"""Prepare and launch a local macOS development build with its own profile."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from overlay import ASSETS, PIN, ROOT

STATE = ROOT / ".skeu"
DMG_NAME = "Firefox " + PIN["version"] + ".dmg"
CACHE = STATE / DMG_NAME


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def download():
    if CACHE.exists() and sha256(CACHE) == PIN["mac_dmg_sha256"]:
        return
    from urllib.parse import quote
    url = "https://archive.mozilla.org/pub/firefox/releases/{}/mac/{}/{}".format(
        PIN["version"], PIN["mac_locale"], quote(DMG_NAME))
    with tempfile.TemporaryDirectory(dir=STATE) as tmp:
        target = Path(tmp) / "download.dmg"
        subprocess.run(["curl", "-fL", "--retry", "3", "-o", target, url], check=True)
        if sha256(target) != PIN["mac_dmg_sha256"]:
            raise ValueError("La imagen descargada no coincide con la suma fijada.")
        os.replace(target, CACHE)


def prepare():
    STATE.mkdir(exist_ok=True)
    inputs = [ROOT / "upstream.json", ROOT / "tools/overlay.py", ROOT / "tools/prepare-mac.py",
              Path(__file__), *sorted(ASSETS.glob("*"))]
    key = hashlib.sha256("".join(sha256(path) for path in inputs).encode()).hexdigest()[:16]
    build = STATE / "build" / key
    bundle = build / "Skeu Browser.app"
    if bundle.is_dir():
        return bundle
    download()
    build.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=build.parent) as tmp:
        work = Path(tmp)
        mount = work / "mount"
        mount.mkdir()
        stage = work / "stage"
        stage.mkdir()
        app = stage / bundle.name
        subprocess.run(["hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, CACHE], check=True)
        try:
            original = mount / "Firefox.app"
            subprocess.run(["ditto", original, app], check=True)
            resources = app / "Contents/Resources"
            subprocess.run([os.sys.executable, ROOT / "tools/prepare-mac.py", original, resources / "browser"], check=True)
        finally:
            subprocess.run(["hdiutil", "detach", mount], check=True)
        policies = resources / "distribution/policies.json"
        policies.parent.mkdir(exist_ok=True)
        policies.write_text(json.dumps({"policies": {"DisableAppUpdate": True, "DontCheckDefaultBrowser": True}}))
        # Publish only a fully prepared build. Concurrent launches can use the winner.
        try:
            stage.rename(build)
        except OSError:
            if not bundle.is_dir():
                raise
    return bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true", help="Prepara la aplicación y muestra su ubicación.")
    parser.add_argument("--test", action="store_true", help="Ejecuta las pruebas con un perfil temporal.")
    args = parser.parse_args()
    bundle = prepare()
    binary = bundle / "Contents/MacOS/firefox"
    ini = bundle / "Contents/Resources/browser/application.ini"
    if args.prepare:
        print(bundle)
    elif args.test:
        subprocess.run([os.sys.executable, ROOT / "tests/smoke.py", binary, "--app-ini", ini], check=True)
    else:
        profile = STATE / "profile"
        profile.mkdir(exist_ok=True, mode=0o700)
        os.execv(binary, [str(binary), "-app", str(ini), "-no-remote", "-profile", str(profile)])


if __name__ == "__main__":
    main()
