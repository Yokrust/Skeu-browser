"""Exercise the packaged home store against real IOUtils in a temporary ESR profile."""
import argparse
import json
from pathlib import Path
import tempfile

from smoke import running


def run(browser, code, *args):
    return browser.js('const home = ChromeUtils.importESModule("resource:///modules/SkeuHome.sys.mjs");'
                      'return (async () => {' + code + '})();', *args)


def load(browser):
    return run(browser, "return await home.load()")


def exercise_windows(browser):
    browser.js("window.other = window.OpenBrowserWindow()")
    browser.wait("window.other?.gBrowserInit?.delayedStartupFinished")
    assert run(browser, """
        const other = window.other.ChromeUtils.importESModule("resource:///modules/SkeuHome.sys.mjs");
        const events = [];
        const off = other.subscribe(snapshot => {
          events.push(snapshot.widgets.length);
          snapshot.widgets.length = 0;
        });
        const [first, next] = await Promise.all([
          home.apply({op:"add", type:"sticky"}), other.apply({op:"add", type:"todo"})
        ]);
        off();
        const [stick1, stick2] = next.widgets.filter(w => w.type === "sticky");
        const [todo1, todo2] = next.widgets.filter(w => w.type === "todo");
        await other.apply({op:"patch", id:stick1.id, patch:{data:{text:"Inicial"}, settings:{title:"Recuerdo"}}});
        await home.apply({op:"patch", id:stick1.id, patch:{hidden:true, settings:{color:"mint"}}});
        await home.apply({op:"patch", id:todo1.id, patch:{data:{items:[{id:"uno", text:"Leer", done:false}]}}});
        await other.apply({op:"move", id:todo2.id, index:0});
        const current = (await home.load()).widgets;
        const saved = current.find(w => w.id === stick1.id);
        return first.widgets.length === 4 && events.join() === "4,5" &&
          current[0].id === todo2.id && current[0].data.items.length === 0 &&
          current.find(w => w.id === stick2.id).data.text === "" &&
          saved.data.text === "Inicial" && saved.settings.title === "Recuerdo" &&
          saved.settings.color === "mint" && saved.hidden;
    """)
    browser.js("window.other.close()")


def check_invalid_actions(browser):
    assert run(browser, """
        const before = await home.load(), [todo, clock] = before.widgets;
        const item = {id:"a", text:"x", done:true};
        for (const action of [
          {op:"add", type:"weather"}, {op:"patch", id:clock.id, patch:{id:"changed"}},
          {op:"patch", id:todo.id, patch:{settings:{color:"mint"}}},
          {op:"patch", id:todo.id, patch:{data:{items:[item,item]}}},
          {op:"patch", id:todo.id, patch:{data:{items:[{...item,done:1}]}}},
          {op:"patch", id:clock.id, patch:{settings:{hour12:"yes"}}},
          {op:"patch", id:clock.id, patch:{hidden:1}}, {op:"patch", id:clock.id, patch:{data:null}},
          {op:"move", id:clock.id, index:-1}, {op:"remove", id:"unknown"}
        ]) {
          try { await home.apply(action); return false; } catch {}
        }
        return JSON.stringify(before) === JSON.stringify(await home.load());
    """)


def test(binary, ini):
    with tempfile.TemporaryDirectory(prefix="skeu-home-store-") as tmp:
        profile = Path(tmp)
        file = profile / "skeu-home.json"
        backup = profile / "skeu-home.json.bak"
        (profile / "user.js").write_text('user_pref("marionette.port", 0);\n'
                                         'user_pref("browser.aboutwelcome.enabled", false);\n')
        def launch():
            return running(binary, ini, profile)

        with launch() as browser:
            browser.js("window.privateTest = window.OpenBrowserWindow({private:true})")
            browser.wait("window.privateTest?.gBrowserInit?.delayedStartupFinished")
            browser.js("window.privateTest.close()")
            assert not file.exists()  # Neither browser startup nor private window initializes the store.
            browser.js("""
                const notebook = ChromeUtils.importESModule("resource:///modules/SkeuNotebook.sys.mjs");
                notebook.edit("https://example.invalid/", "Nota independiente");
                return notebook.flush();
            """)
            initial = load(browser)
            assert [w["type"] for w in initial["widgets"]] == ["clock", "todo", "sticky"]
            assert len({w["id"] for w in initial["widgets"]}) == 3
            exercise_windows(browser)
            check_invalid_actions(browser)
            good = load(browser)
            pending = Path(str(file) + ".tmp")
            pending.mkdir()
            (pending / "block").touch()
            try:
                assert run(browser, """
                    let count = 0;
                    const off = home.subscribe(() => count++);
                    try { await home.apply({op:"remove", id:arguments[0]}); }
                    catch { return count === 0; }
                    finally { off(); }
                    return false;
                """, good["widgets"][0]["id"])
                assert load(browser) == good == json.loads(file.read_text())
            finally:
                (pending / "block").unlink()
                pending.rmdir()
            # Quit immediately after queueing, without flush or awaiting the final edit.
            run(browser, """
                for (const widget of arguments[0]) home.apply({op:"patch", id:widget.id, patch:{hidden:true}});
            """, good["widgets"])

        with launch() as browser:
            hidden = load(browser)
            assert len(hidden["widgets"]) == 5 and all(w["hidden"] for w in hidden["widgets"])
            run(browser, """
                for (const w of (await home.load()).widgets) await home.apply({op:"remove", id:w.id});
                await home.flush();
            """)
        with launch() as browser:
            assert load(browser) == {"version": 1, "widgets": []}
        prior = json.loads(backup.read_text())
        file.write_text('{"version":1,"widgets":[null]}')
        with launch() as browser:
            assert load(browser) == prior == json.loads(file.read_text())
            assert any(p.read_text() == '{"version":1,"widgets":[null]}'
                       for p in profile.glob("skeu-home.json.corrupt-*"))
        file.write_text('{"version":2,"widgets":[]}')
        with launch() as browser:
            assert run(browser, "try {await home.load()} catch(e) {return String(e)}").startswith("Error: Unsupported")
            assert json.loads(file.read_text())["version"] == 2
        file.write_bytes(b"{invalid")
        backup.unlink()
        with launch() as browser:
            assert [w["type"] for w in load(browser)["widgets"]] == ["clock", "todo", "sticky"]
            assert any(p.read_bytes() == b"{invalid" for p in profile.glob("skeu-home.json.corrupt-*"))
            assert browser.js("""
                const notebook = ChromeUtils.importESModule("resource:///modules/SkeuNotebook.sys.mjs");
                return notebook.read("https://example.invalid/");
            """) == "Nota independiente"
    print("OK: ordered edits across windows, isolation, validation, failed write, rapid shutdown, "
          "empty layout, recovery and future version")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--app-ini", type=Path)
    args = parser.parse_args()
    test(args.binary.resolve(), args.app_ini.resolve() if args.app_ini else None)
