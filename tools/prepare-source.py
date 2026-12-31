"""Apply the native frontend to a dedicated checkout of the pinned Mozilla tag."""
import argparse
import shutil
import subprocess
from pathlib import Path

from overlay import (ASSETS, HOME_RESOURCES, MODULES, PIN, ROOT, before,
                     notebook_panel, toolbar, window_head, window_resources)


def register_window_resources(manifest):
    anchor = "        content/browser/aboutDialog-appUpdater.js"
    for name in HOME_RESOURCES:
        manifest = manifest.replace(f"        content/browser/skeu/{name} (content/skeu/{name})\n", "")
    for name in window_resources():
        entry = f"        content/browser/skeu/{name} (content/skeu/{name})\n"
        if entry not in manifest:
            manifest = before(manifest, anchor, entry)
    return manifest


def prepare(source):
    revision = subprocess.check_output(["git", "-C", source, "rev-parse", "HEAD"], text=True).strip()
    if revision != PIN["commit"]:
        raise ValueError("El checkout debe estar en " + PIN["tag"])
    base = source / "browser/base"
    content = base / "content"
    modules = source / "browser/modules"
    hooks = {content / "browser.xhtml": window_head, content / "browser-box.inc.xhtml": notebook_panel,
             content / "navigator-toolbox.inc.xhtml": toolbar,
             base / "jar.mn": register_window_resources}
    changes = {path: fn(path.read_text()) for path, fn in hooks.items()}
    for path, text in changes.items():
        path.write_text(text)
    (content / "skeu").mkdir(exist_ok=True)
    for name in window_resources():
        shutil.copyfile(ASSETS / name, content / "skeu" / name)
    build = modules / "moz.build"
    for name in MODULES:
        shutil.copyfile(ASSETS / name, modules / name)
        entry = f'EXTRA_JS_MODULES += ["{name}"]'
        if entry not in build.read_text():
            with build.open("a") as stream:
                stream.write("\n" + entry + "\n")
    brand = source / "browser/branding/unofficial"
    config = brand / "configure.sh"
    config.write_text(config.read_text().replace("MOZ_APP_DISPLAYNAME=Nightly", "MOZ_APP_DISPLAYNAME='Skeu Browser'")
                      .replace("MOZ_MACBUNDLE_ID=nightlyunofficial", "MOZ_MACBUNDLE_ID=skeubrowser"))
    (brand / "locales/en-US/brand.ftl").write_text((ROOT / "skeu/brand.ftl").read_text())
    shutil.copyfile(ROOT / "mozconfig", source / ".mozconfig")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    prepare(parser.parse_args().checkout.resolve())
