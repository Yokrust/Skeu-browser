r"""Prueba el cuaderno empaquetado con perfiles sintéticos.

Para recuperar un perfil de prueba, cierra ESR antes de hacer una copia completa
del directorio del perfil v0.1. Restaura esa copia en un directorio nuevo. Desde
la raíz del repositorio, abre el perfil restaurado con la aplicación de prueba:

    app="$(python3 tools/mac.py --prepare)"
    "$app/Contents/MacOS/firefox" -app "$app/Contents/Resources/browser/application.ini" \
        -no-remote -profile "/ruta/al/perfil-de-prueba-restaurado"

La prueba ensaya esta recuperación tras un fallo y elimina los perfiles al salir.
"""
import argparse
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import tempfile

from smoke import running


DB = "skeu-notebook.sqlite"
URL = "https://example.invalid/articulo?edicion=2#notas"
OTHER_URL = "https://example.invalid/archivo"
SECOND = "Investigación / 2"
LEGACY = [(URL, "Línea uno\n" + "á" * 105, 123), (OTHER_URL, "Del archivo", 456)]


def in_browser(browser, script, *args):
    script = """
        const done = arguments[arguments.length - 1];
        const book = ChromeUtils.importESModule("resource:///modules/SkeuNotebook.sys.mjs");
        (async () => {
    """ + script + """
        })().then(value => done({value}), e => done({error: String(e), stack: e.stack}));
    """
    result = browser.command("WebDriver:ExecuteAsyncScript", {"script": script, "args": list(args)})["value"]
    assert "error" not in result, result
    return result.get("value")


def seed_backup(backup):
    backup.mkdir()
    (backup / "user.js").write_text(
        'user_pref("marionette.port", 0);\nuser_pref("browser.shell.checkDefaultBrowser", false);\n'
        'user_pref("browser.aboutwelcome.enabled", false);\nuser_pref("startup.homepage_welcome_url", "");\n'
        'user_pref("browser.startup.homepage_override.mstone", "ignore");\n')
    with closing(sqlite3.connect(backup / DB)) as db, db:
        db.execute("CREATE TABLE notes (url TEXT PRIMARY KEY, body TEXT NOT NULL, modified INTEGER NOT NULL)")
        db.executemany("INSERT INTO notes VALUES (?, ?, ?)", LEGACY)


def check_rollback(binary, app_ini, backup, failed):
    shutil.copytree(backup, failed)
    # A NULL primary key is legal in the old rowid table. The copy must
    # fail after the rename and CREATE, leaving all original rows recoverable.
    bad_row = (None, "Fila de prueba", 789)
    with closing(sqlite3.connect(failed / DB)) as db, db:
        db.execute("INSERT INTO notes VALUES (?, ?, ?)", bad_row)
    with running(binary, app_ini, failed) as browser:
        error = in_browser(browser, """
            try { await book.list(); } catch (error) { return String(error); }
            return "";
        """)
        assert "NOT NULL" in error, error
    with closing(sqlite3.connect(failed / DB)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (0,)
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("notes",)]
        assert db.execute("SELECT * FROM notes ORDER BY modified").fetchall() == LEGACY + [bad_row]


def rapid_edits(browser):
    result = in_browser(browser, """
        const [url, second] = arguments;
        const changed = book.observerTopic(book.changed, second);
        const saved = book.observerTopic(book.saved, second);
        const counts = {};
        const events = [book.changed, changed, book.saved, saved];
        function observe(subject, topic, data) {
          if (data !== url) return;
          counts[topic]++;
          if (topic === book.saved && counts[topic] === 1) {
            // Edit the other draft while its earlier batch is being acknowledged.
            book.edit(url, "Última secundaria", second);
          }
        }
        for (const topic of events) {
          counts[topic] = 0;
          Services.obs.addObserver(observe, topic);
        }
        try {
          for (let i = 1; i <= 20; i++) {
            book.edit(url, "Principal " + i);
            book.edit(url, "Secundaria " + i, second);
          }
          const drafts = await Promise.all([book.read(url), book.read(url, second)]);
          await Promise.all([book.flush(), book.flush()]);
          return [drafts, await book.read(url, second), events.map(topic => counts[topic])];
        } finally {
          for (const topic of events) Services.obs.removeObserver(observe, topic);
        }
    """, URL, SECOND)
    assert result == [["Principal 20", "Secundaria 20"], "Última secundaria", [20, 21, 1, 1]], result


def check_write_retry(browser):
    # The trigger installed with the browser closed rejects only this test value.
    result = in_browser(browser, """
        const [url, second] = arguments;
        const error = "skeu-notebook-write-error";
        const scoped = book.observerTopic(error, second);
        const failures = [];
        const observe = (subject, topic, data) => failures.push([topic, data]);
        Services.obs.addObserver(observe, error);
        Services.obs.addObserver(observe, scoped);
        try {
          book.edit(url, "Borrador");
          book.edit(url, "Fallo simulado", second);
          try { await book.flush(); } catch (e) {
            return [failures, scoped, await book.read(url), await book.read(url, second)];
          }
        } finally {
          Services.obs.removeObserver(observe, error);
          Services.obs.removeObserver(observe, scoped);
        }
    """, URL, SECOND)
    failures, scoped, *drafts = result
    assert failures == [["skeu-notebook-write-error", URL], [scoped, URL]], failures
    assert drafts == ["Borrador", "Fallo simulado"], drafts
    in_browser(browser, "book.edit(arguments[0], 'Reintento', arguments[1]); await book.flush()", URL, SECOND)
    assert in_browser(browser, "return await book.list(arguments[0])", SECOND) == [{"url": URL, "excerpt": "Reintento"}]
    assert in_browser(browser, "return await book.read(arguments[0])", URL) == "Borrador"


def test(binary, app_ini):
    with tempfile.TemporaryDirectory(prefix="skeu-notebook-") as tmp:
        root = Path(tmp)
        backup = root / "v01-backup"
        seed_backup(backup)
        check_rollback(binary, app_ini, backup, root / "failed-profile")

        profile = root / "recovered-profile"
        shutil.copytree(backup, profile)
        expected_index = [{"url": url, "excerpt": body[:100]} for url, body, _ in reversed(LEGACY)]
        with running(binary, app_ini, profile) as browser:
            assert in_browser(browser, "return await book.list()") == expected_index
            assert in_browser(browser, "return await book.read(arguments[0])", URL) == LEGACY[0][1]
            assert in_browser(browser, "return await book.list(arguments[0])", SECOND) == []
        with closing(sqlite3.connect(profile / DB)) as db, db:
            assert db.execute("PRAGMA user_version").fetchone() == (2,)
            rows = db.execute("SELECT notebookId, url, body, modified FROM notes ORDER BY modified").fetchall()
            assert rows == [("default", *row) for row in LEGACY], rows
            db.execute("""CREATE TRIGGER injected_failure BEFORE INSERT ON notes WHEN NEW.body='Fallo simulado'
                          BEGIN SELECT RAISE(ABORT, 'Fallo simulado'); END""")

        with running(binary, app_ini, profile) as browser:
            assert in_browser(browser, "return await book.list(book.DEFAULT_NOTEBOOK)") == expected_index
            assert in_browser(browser, "return await book.read(arguments[0], arguments[1])", URL, SECOND) == ""
            check_write_retry(browser)
            rapid_edits(browser)

        with running(binary, app_ini, profile) as browser:
            assert in_browser(browser, "return await book.read(arguments[0])", URL) == "Principal 20"
            other = [{"url": URL, "excerpt": "Última secundaria"}]
            assert in_browser(browser, "return await book.list(arguments[0])", SECOND) == other
            remaining = in_browser(browser, """
                book.edit(arguments[0], "");
                return await book.list();
            """, URL)
            assert remaining == [{"url": OTHER_URL, "excerpt": LEGACY[1][1]}]
            assert in_browser(browser, "return await book.list(arguments[0])", SECOND) == other
        with closing(sqlite3.connect(profile / DB)) as db:
            rows = db.execute("SELECT notebookId, url, body FROM notes ORDER BY url").fetchall()
            assert rows == [("default", OTHER_URL, LEGACY[1][1]), (SECOND, URL, "Última secundaria")], rows
    print("OK: migration, rollback, profile recovery, repeat open, scoped edits and events, restart and deletion")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--app-ini", type=Path)
    args = parser.parse_args()
    test(args.binary.resolve(), args.app_ini.resolve() if args.app_ini else None)
