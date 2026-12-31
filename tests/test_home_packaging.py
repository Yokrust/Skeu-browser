"""Check the pinned overlay integration points without downloading the Mozilla tree."""
import importlib.util
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import overlay


def script(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mac = script("prepare-mac")
source = script("prepare-source")
HEAD = "<head>\n</head>"
BOX = '<html:sidebar-main flex="1">\n<splitter id="ai-window-splitter"'
BAR = '<toolbaritem id="PanelUI-button"'
FOLDER = "chrome/browser/content/browser/"


class HomePackagingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.assets = self.root / "assets"
        shutil.copytree(overlay.ASSETS, self.assets)
        for name in overlay.HOME_RESOURCES:
            (self.assets / name).unlink(missing_ok=True)
        for module in (mac, source, overlay):
            substitute = patch.object(module, "ASSETS", self.assets)
            substitute.start()
            self.addCleanup(substitute.stop)

    def add_home(self):
        for name in overlay.HOME_RESOURCES:
            (self.assets / name).write_bytes(name.encode())

    def check_head(self, head, files):
        for name in ("home.css", "home-widgets.js", "home.js"):
            self.assertEqual(head.count("content/skeu/" + name), int(name in files))
        if "home-widgets.js" in files and "home.js" in files:
            self.assertLess(head.index("/home-widgets.js"), head.index("/home.js"))

    def test_repackage_omni_without_duplicate_or_dangling_entries(self):
        bundle = self.root / "app"
        resources = bundle / "Contents/Resources"
        output = resources / "browser"
        output.mkdir(parents=True)
        (resources / "application.ini").write_text("[App]\nVersion=" + overlay.PIN["version"].removesuffix("esr"))
        omni = output / "omni.ja"
        with zipfile.ZipFile(omni, "w") as archive:
            archive.writestr(FOLDER + "browser.xhtml", HEAD + BOX + BAR)
        for phase in ("core", "complete", "repeat", "partial"):
            if phase == "complete":
                self.add_home()
            if phase == "partial":
                (self.assets / "home.js").unlink()
            mac.prepare(bundle, output)
            with zipfile.ZipFile(omni) as archive:
                entries = archive.namelist()
                self.assertEqual(len(entries), len(set(entries)))
                for name in overlay.MODULES:
                    self.assertEqual(archive.read("modules/" + name), (self.assets / name).read_bytes())
                files = [name for name in overlay.HOME_RESOURCES if (self.assets / name).exists()]
                for name in overlay.HOME_RESOURCES:
                    self.assertEqual(FOLDER + "skeu/" + name in entries, name in files)
                self.check_head(archive.read(FOLDER + "browser.xhtml").decode(), files)
            if phase == "complete":
                complete = omni.read_bytes()
            if phase == "repeat":
                self.assertEqual(omni.read_bytes(), complete)

    def test_prepare_source_partial_and_complete_twice(self):
        tree = self.root / "mozilla"
        base = tree / "browser/base"
        modules = tree / "browser/modules"
        for name, data in {
            "browser/base/content/browser.xhtml": HEAD,
            "browser/base/content/browser-box.inc.xhtml": BOX,
            "browser/base/content/navigator-toolbox.inc.xhtml": BAR,
            "browser/base/jar.mn": "        content/browser/aboutDialog-appUpdater.js",
            "browser/modules/moz.build": "# Modules\n",
            "browser/branding/unofficial/configure.sh": "MOZ_APP_DISPLAYNAME=Nightly\n",
            "browser/branding/unofficial/locales/en-US/brand.ftl": "",
        }.items():
            path = tree / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data)
        for phase in ("core", "complete", "repeat", "partial"):
            if phase == "complete":
                self.add_home()
            if phase == "partial":
                (self.assets / "home-widgets.js").unlink()
            with patch.object(source.subprocess, "check_output", return_value=overlay.PIN["commit"]):
                source.prepare(tree)
            files = [name for name in overlay.HOME_RESOURCES if (self.assets / name).exists()]
            self.check_head((base / "content/browser.xhtml").read_text(), files)
            manifest = (base / "jar.mn").read_text()
            for name in overlay.HOME_RESOURCES:
                self.assertEqual(manifest.count(f"(content/skeu/{name})"), int(name in files))
            for name in files:
                self.assertEqual((base / "content/skeu" / name).read_bytes(), name.encode())
            for name in overlay.MODULES:
                self.assertEqual((modules / "moz.build").read_text().count(f'"{name}"'), 1)
                self.assertEqual((modules / name).read_bytes(), (self.assets / name).read_bytes())


if __name__ == "__main__":
    unittest.main()
