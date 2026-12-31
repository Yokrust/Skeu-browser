"""Prepare and launch a local macOS development build with its own profile."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from overlay import ASSETS, PIN, ROOT

STATE = ROOT / ".skeu"
DMG_NAME = "Firefox " + PIN["version"] + ".dmg"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def download(target):
    from urllib.parse import quote
    url = "https://archive.mozilla.org/pub/firefox/releases/{}/mac/{}/{}".format(
        PIN["version"], PIN["mac_locale"], quote(DMG_NAME))
    subprocess.run(["curl", "-fL", "--retry", "3", "-o", target, url], check=True)


def verify_image(path, source):
    if sha256(path) != PIN["mac_dmg_sha256"]:
        raise ValueError(f"El SHA-256 de {source} no coincide con upstream.json.")


@contextmanager
def verified_image():
    cache = os.environ.get("SKEU_CACHE_DIR") or Path.home() / "Library/Caches/org.ynon.skeu"
    directory = Path(cache).expanduser() / PIN["mac_dmg_sha256"]
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    image = directory / DMG_NAME
    legacy = STATE / DMG_NAME
    # hdiutil can reuse an existing mount. Hold the lock through detach so
    # concurrent worktrees each get their own requested mountpoint.
    with (directory / ".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if image.exists():
            verify_image(image, image)
        else:
            staged = directory / "download.part"
            try:
                if legacy.is_file():
                    shutil.copyfile(legacy, staged)
                    verify_image(staged, legacy)
                else:
                    download(staged)
                    verify_image(staged, "la descarga de Mozilla")
                os.replace(staged, image)
            finally:
                staged.unlink(missing_ok=True)
        yield image


def prepare():
    STATE.mkdir(exist_ok=True)
    inputs = [ROOT / "upstream.json", ROOT / "tools/overlay.py", ROOT / "tools/prepare-mac.py",
              Path(__file__), *sorted(ASSETS.glob("*"))]
    key = hashlib.sha256("".join(sha256(path) for path in inputs).encode()).hexdigest()[:16]
    build = STATE / "build" / key
    bundle = build / "Skeu Browser.app"
    if bundle.is_dir():
        return bundle
    build.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=build.parent) as tmp:
        work = Path(tmp)
        mount = work / "mount"
        mount.mkdir()
        stage = work / "stage"
        stage.mkdir()
        app = stage / bundle.name
        with verified_image() as image:
            subprocess.run(["hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, image], check=True)
            try:
                subprocess.run(["ditto", mount / "Firefox.app", app], check=True)
            finally:
                subprocess.run(["hdiutil", "detach", mount], check=True)
        resources = app / "Contents/Resources"
        subprocess.run([os.sys.executable, ROOT / "tools/prepare-mac.py", app, resources / "browser"], check=True)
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


def launch_profile(state):
    profile = state / "profile"
    with (state / ".profile-init.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if profile.is_dir():
            return profile
        with tempfile.TemporaryDirectory(dir=state) as staging:
            prefs = Path(staging) / "prefs.js"
            prefs.write_text('user_pref("sidebar.revamp", true);\n'
                             'user_pref("sidebar.verticalTabs", true);\n'
                             'user_pref("sidebar.visibility", "always-show");\n'
                             'user_pref("skeu.navigation.initializeToolbar", true);\n')
            try:
                profile.mkdir(mode=0o700)
            except FileExistsError:
                if not profile.is_dir():
                    raise
            else:
                try:
                    prefs.rename(profile / "prefs.js")
                except OSError:
                    profile.rmdir()
                    raise
    return profile


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "La caché compartida de imágenes está en ~/Library/Caches/org.ynon.skeu. "
        "Puedes elegir otra carpeta con SKEU_CACHE_DIR. Los builds y el perfil residen en .skeu."))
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
        profile = launch_profile(STATE)
        os.execv(binary, [str(binary), "-app", str(ini), "-no-remote", "-profile", str(profile)])


if __name__ == "__main__":
    main()
