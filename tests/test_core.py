"""Core cache regressions. Set SKEU_TEST_DMG to also prepare real macOS bundles."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import mac


def image_path():
    with mac.verified_image() as image:
        return image


class LaunchProfileTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.state = Path(scratch.name)
        self.profile = self.state / "profile"

    def test_new_profile_gets_editable_initial_preferences(self):
        self.assertEqual(mac.launch_profile(self.state), self.profile)
        prefs = (self.profile / "prefs.js").read_text()
        for pref in ('"sidebar.revamp", true', '"sidebar.verticalTabs", true',
                     '"sidebar.visibility", "always-show"', '"skeu.navigation.initializeToolbar", true'):
            self.assertIn(f"user_pref({pref});", prefs)
        self.assertFalse((self.profile / "user.js").exists())

    def test_second_launch_keeps_user_choices(self):
        mac.launch_profile(self.state)
        prefs = self.profile / "prefs.js"
        prefs.write_text('user_pref("sidebar.verticalTabs", false);\n')
        original = prefs.read_bytes()
        mac.launch_profile(self.state)
        self.assertEqual(prefs.read_bytes(), original)

    def test_existing_empty_directory_stays_empty(self):
        self.profile.mkdir()
        mac.launch_profile(self.state)
        self.assertEqual(list(self.profile.iterdir()), [])

    def test_existing_notebook_and_preferences_are_preserved(self):
        self.profile.mkdir()
        prefs = self.profile / "prefs.js"
        prefs.write_text('user_pref("skeu.appearance.material", "metro");\n')
        notes = self.profile / "skeu-notebook.sqlite"
        with closing(sqlite3.connect(notes)) as db:
            db.execute("CREATE TABLE notes(url TEXT PRIMARY KEY, body TEXT NOT NULL, modified INTEGER NOT NULL)")
            db.execute("INSERT INTO notes VALUES ('https://example.test/', 'Nota anterior', 1)")
            db.commit()
        original = {p.name: p.read_bytes() for p in self.profile.iterdir()}
        mac.launch_profile(self.state)
        self.assertEqual({p.name: p.read_bytes() for p in self.profile.iterdir()}, original)


class ImageCacheTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.state = root / "checkout/.skeu"
        self.state.mkdir(parents=True)
        self.data = b"synthetic ESR image"
        digest = hashlib.sha256(self.data).hexdigest()
        self.image = root / "shared" / digest / mac.DMG_NAME
        for setting in (patch.object(mac, "STATE", self.state),
                        patch.dict(os.environ, SKEU_CACHE_DIR=str(root / "shared")),
                        patch.dict(mac.PIN, mac_dmg_sha256=digest)):
            setting.start()
            self.addCleanup(setting.stop)

    def test_existing_image_is_shared_between_worktrees(self):
        legacy = self.state / mac.DMG_NAME
        legacy.write_bytes(self.data)
        with patch.object(mac, "download", side_effect=AssertionError("unexpected download")):
            self.assertEqual(image_path(), self.image)
            other = self.state.parents[1] / "other/.skeu"
            with patch.object(mac, "STATE", other):
                self.assertEqual(image_path(), self.image)
            self.assertFalse(other.exists())
        self.assertEqual(legacy.read_bytes(), self.data)
        self.assertEqual(self.image.read_bytes(), self.data)

    def test_corrupt_legacy_download_and_cached_image_are_rejected(self):
        legacy = self.state / mac.DMG_NAME
        legacy.write_bytes(b"bad legacy")
        with patch.object(mac, "download", side_effect=AssertionError("unexpected download")):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                image_path()
        self.assertFalse(self.image.exists())
        self.assertEqual(legacy.read_bytes(), b"bad legacy")
        legacy.unlink()

        with patch.object(mac, "download", lambda path: path.write_bytes(b"bad download")):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                image_path()
        self.assertFalse(self.image.exists())
        self.assertFalse((self.image.parent / "download.part").exists())

        with patch.object(mac, "download", lambda path: path.write_bytes(self.data)):
            image_path()
        self.image.write_bytes(b"altered after publication")
        with patch.object(mac, "download", side_effect=AssertionError("unexpected download")):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                image_path()

    def test_concurrent_preparations_publish_one_complete_download(self):
        writing, finish = Event(), Event()

        def download(path):
            with path.open("wb") as out:
                out.write(self.data[:4])
                out.flush()
                writing.set()
                self.assertTrue(finish.wait(10))
                out.write(self.data[4:])

        with patch.object(mac, "download", side_effect=download) as fetch, ThreadPoolExecutor(2) as pool:
            first = pool.submit(image_path)
            try:
                self.assertTrue(writing.wait(10))
                second = pool.submit(image_path)
                self.assertFalse(self.image.exists())
            finally:
                finish.set()
            self.assertEqual(first.result(), self.image)
            self.assertEqual(second.result(), self.image)
            fetch.assert_called_once()
        self.assertEqual(self.image.read_bytes(), self.data)


@unittest.skipUnless(sys.platform == "darwin" and os.environ.get("SKEU_TEST_DMG"),
                     "requires macOS and a pinned SKEU_TEST_DMG")
class PackagedPreparationTests(unittest.TestCase):
    def test_legacy_profile_and_clean_preparation(self):
        seed = Path(os.environ["SKEU_TEST_DMG"])
        self.assertEqual(mac.sha256(seed), mac.PIN["mac_dmg_sha256"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "existing/.skeu"
            profile = state / "profile"
            profile.mkdir(parents=True)
            prefs = profile / "prefs.js"
            preference = 'user_pref("skeu.appearance.material", "metro");\n'
            prefs.write_text(preference)
            notes = profile / "skeu-notebook.sqlite"
            with closing(sqlite3.connect(notes)) as db:
                db.execute("CREATE TABLE notes(url TEXT PRIMARY KEY, body TEXT NOT NULL, modified INTEGER NOT NULL)")
                db.execute("INSERT INTO notes VALUES ('https://example.test/', 'Nota anterior', 1)")
                db.commit()
            original_notes = notes.read_bytes()
            shutil.copyfile(seed, state / mac.DMG_NAME)
            shared = root / "shared"
            with patch.dict(os.environ, SKEU_CACHE_DIR=str(shared)), patch.object(
                mac, "download", side_effect=AssertionError("unexpected download")
            ):
                with patch.object(mac, "STATE", state):
                    app = mac.prepare()
                    binary = app / "Contents/MacOS/firefox"
                    binary_stat = binary.stat()
                    self.assertEqual(mac.prepare(), app)
                    self.assertEqual(binary.stat(), binary_stat)
                other = root / "clean/.skeu"
                other.parent.mkdir()
                with patch.object(mac, "STATE", other):
                    clean_app = mac.prepare()
                image = shared / mac.PIN["mac_dmg_sha256"] / mac.DMG_NAME
                with image.open("ab") as stream:
                    stream.write(b"altered")
                with patch.object(mac, "STATE", root / "fresh-state"), self.assertRaisesRegex(ValueError, "SHA-256"):
                    mac.prepare()
            archive = "Contents/Resources/browser/omni.ja"
            self.assertEqual(mac.sha256(app / archive), mac.sha256(clean_app / archive))
            self.assertTrue((clean_app / "Contents/MacOS/firefox").is_file())
            self.assertFalse((other / mac.DMG_NAME).exists())
            self.assertFalse((other / "profile").exists())
            self.assertEqual(list(shared.rglob("*.dmg")), [image])
            self.assertEqual(prefs.read_text(), preference)
            self.assertEqual(notes.read_bytes(), original_notes)


if __name__ == "__main__":
    unittest.main()
