"""Exercise the packaged home in browser chrome with synthetic, loopback-only content."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import sys
import tempfile
from threading import Thread

from smoke import ENTER, ESCAPE, SHIFT, TAB, running

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import mac


META = "\ue03d"
HOME = "document.querySelector('#skeu-home')"
STORE = "ChromeUtils.importESModule('resource:///modules/SkeuHome.sys.mjs')"


def new_tab(b):
    b.keys("t", modifier=META)
    b.wait(f"window.gBrowser.currentURI.spec === 'about:newtab' && {HOME}")
    b.wait("document.querySelector('.home-add button')")


def click(b, selector):
    b.js("document.querySelector(arguments[0]).click()", selector)


def row_button(b, action, row=0):
    b.js("""
        const row = document.querySelectorAll('.home-settings-item')[arguments[1]];
        Array.from(row.querySelectorAll('button')).find(node => node.textContent === arguments[0]).click();
    """, action, row)


def submit(b, text):
    b.js("const input=document.querySelector('.home-search input');input.focus();input.value=arguments[0]", text)
    b.keys(ENTER)


def check_lifecycle(b):
    # Observe the real clock controller without replacing the widget or its timer.
    b.js("""
        const mount=window.SkeuHomeWidgets.mount;
        window.SkeuHomeWidgets.mount=(container,widget,onPatch)=>{
          const controller=mount(container,widget,onPatch);
          if(widget.type==='clock') {
            const clock={active:false,destroyed:false};
            window.testClocks.push(clock);
            const {setActive,destroy}=controller;
            controller.setActive=value=>{clock.active=value;setActive(value)};
            controller.destroy=()=>{clock.destroyed=true;destroy()};
          }
          return controller;
        };
        window.testClocks=[];
    """)
    new_tab(b)
    b.wait("document.querySelector('.home-clock-time')")
    b.js("window.clockTab=window.gBrowser.selectedTab;document.querySelector('.home-clock-time').scrollIntoView()")
    b.wait("window.testClocks[0].active")
    new_tab(b)
    b.wait("window.testClocks.length===2 && !window.testClocks[0].active")
    b.keys("w", modifier=META)
    b.wait("window.gBrowser.selectedTab===window.clockTab && window.testClocks[1].destroyed")
    b.js("document.querySelector('.home-clock-time').scrollIntoView()")
    b.wait("window.testClocks[0].active")
    click(b, ".home-customize")
    row_button(b, "Ocultar")
    b.wait("document.querySelector('.home-widget').hidden && !window.testClocks[0].active")
    row_button(b, "Mostrar")
    b.wait("!document.querySelector('.home-widget').hidden")
    click(b, ".home-settings > button")


def check_dismissal(b):
    position = """return [document.getElementById('skeu-home').scrollTop,
                  document.querySelector('.home-search').getBoundingClientRect().top]"""
    closed = "document.querySelector('.home-settings').hidden"
    for width, height in ((1440, 900), (1280, 800)):
        b.command("WebDriver:SetWindowRect", {"width": width, "height": height})
        b.js("document.getElementById('skeu-home').scrollTop=0")
        initial = b.js(position)
        for key in (ESCAPE, ENTER):
            click(b, ".home-customize")
            b.wait("document.activeElement.matches('.home-add button')")
            assert b.js(position) == initial
            assert b.js("return document.querySelector('.home-settings-list').scrollTop") == 0
            b.js("const list=document.querySelector('.home-settings-list');list.scrollTop=list.scrollHeight")
            if key == ENTER:
                b.js("document.querySelector('.home-settings > button').focus()")
                assert b.js(position) == initial
            b.keys(key)
            b.wait(f"{closed} && document.activeElement.matches('.home-customize')")
            assert b.js(position) == initial

        click(b, ".home-customize")
        b.keys(TAB, modifier=SHIFT)
        b.keys(TAB, modifier=SHIFT)
        b.wait(f"{closed} && document.activeElement.matches('.home-sticky-text')")

        # A physical click outside dismisses the sheet and still toggles the notebook.
        click(b, ".home-customize")
        hidden = b.js("return document.getElementById('skeu-panel').hidden")
        x, y = b.js("""const r=document.getElementById('skeu-toggle').getBoundingClientRect();
                       return [Math.round(r.x+r.width/2),Math.round(r.y+r.height/2)]""")
        actions = [{"type": "pointerMove", "x": x, "y": y},
                   {"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}]
        b.command("WebDriver:PerformActions", {"actions": [{"type": "pointer", "id": "mouse",
                  "parameters": {"pointerType": "mouse"}, "actions": actions}]})
        b.wait(f"{closed} && document.getElementById('skeu-panel').hidden !== {str(hidden).lower()}")


def check_long_settings(b):
    b.js(f"""const store={STORE};
        return (async () => {{
          for (let i=0; i<9; ++i) await store.apply({{op:'add',type:'sticky'}});
        }})()""")
    b.wait("document.querySelectorAll('.home-widget').length===12")
    b.js("document.querySelector('.home-customize').scrollIntoView({block:'end'})")
    click(b, ".home-customize")
    home_scroll = b.js("return document.querySelector('#skeu-home').scrollTop")
    seen = set()
    for _ in range(110):
        b.keys(TAB)
        state = b.js("""return new Promise(resolve => window.requestAnimationFrame(() => {
            const target=document.activeElement, row=target.closest('.home-settings-item');
            if (!row) return resolve({done:target.matches('.home-settings > button')});
            const list=row.parentNode.getBoundingClientRect(), r=target.getBoundingClientRect();
            resolve({id:row.dataset.id, visible:r.top>=list.top-1 && r.bottom<=list.bottom+1,
                     scroll:document.querySelector('#skeu-home').scrollTop});
        }))""")
        if state.get("done"):
            break
        if "id" in state:
            assert state["visible"] and state["scroll"] == home_scroll, state
            seen.add(state["id"])
    assert state.get("done") and len(seen) == 12
    b.keys(ENTER)
    b.wait("document.querySelector('.home-settings').hidden && document.activeElement.matches('.home-customize')")
    b.js(f"""const store={STORE};
        return (async () => {{
          for (const widget of (await store.load()).widgets.slice(3)) await store.apply({{op:'remove',id:widget.id}});
        }})()""")


def check_editor(b):
    b.wait("document.querySelectorAll('.home-widget').length === 3")
    b.js("window.homeIds=()=>Array.from(document.querySelectorAll('.home-widget'), c=>c.dataset.id)")
    assert b.js("return Array.from(document.querySelectorAll('.home-widget'),c=>c.dataset.type)") == ["clock", "todo", "sticky"]
    click(b, ".home-customize")
    b.js("""const format=document.querySelector('.home-settings-item[data-type=clock] select');
            format.value='12'; format.dispatchEvent(new Event('change'))""")
    assert b.js(f"return {STORE}.load().then(s => s.widgets[0].settings.hour12)")
    click(b, ".home-add [data-type=sticky]")
    b.wait("window.homeIds().length === 4")
    click(b, ".home-settings > button")
    b.js("""
        const cards=document.querySelectorAll('.home-widget');
        window.homeCard=cards[3];window.homeNote=cards[3].querySelector('textarea');
        window.homeNote.focus();
    """)
    b.keys("Nota local")
    b.js("window.homeNote.setSelectionRange(2,6)")
    # Another client of the store can reorder the note while this window is editing.
    b.js(f"return {STORE}.apply({{op:'move',id:window.homeCard.dataset.id,index:2}})")
    b.wait("document.querySelectorAll('.home-widget')[2] === window.homeCard")
    assert b.js("return document.activeElement===window.homeNote && window.homeNote.selectionStart===2 && window.homeNote.selectionEnd===6")
    b.js("""const draft=document.querySelector('.home-todo-add input');
            draft.focus(); draft.value='Pendiente en edición';""")
    click(b, ".home-customize")
    b.js("""
        const row=document.querySelectorAll('.home-settings-item')[2], input=row.querySelector('input');
        input.focus();input.value='Mi nota';input.dispatchEvent(new Event('input'));
        input.dispatchEvent(new Event('change'));
        row.querySelector('select').focus();
    """)
    b.keys("m")
    assert not b.js("return document.querySelector('.home-settings').hidden")
    b.wait("window.homeCard.querySelector('.home-widget-title').textContent==='Mi nota'")
    b.wait("window.homeCard.querySelector('[data-color=mint]') || window.homeCard.dataset.color==='mint'")
    row_button(b, "Ocultar", 2)
    b.wait("window.homeCard.hidden")
    row_button(b, "Mostrar", 2)
    b.wait("!window.homeCard.hidden")
    assert b.js("return window.homeNote.value") == "Nota local"
    assert b.js("return document.querySelector('.home-todo-add input').value") == "Pendiente en edición"
    assert b.js("return document.querySelectorAll('.home-sticky-text')[1].value") == ""
    row_button(b, "Subir", 2)
    b.wait("document.querySelectorAll('.home-widget')[1]===window.homeCard")
    row_button(b, "Subir", 1)
    b.wait("document.querySelector('.home-widget')===window.homeCard")
    # ESR's drag helper delivers the drop from its mouse-initiated drag session.
    effect = b.js("""
        Services.scriptloader.loadSubScript('chrome://remote/content/external/EventUtils.js',window);
        document.querySelector('.home-settings-list').scrollTop=0;
        const rows=document.querySelectorAll('.home-settings-item');
        return window.synthesizeDrop(rows[0].querySelector('.home-drag'),rows[1],null,'move',window);
    """)
    assert effect == "move"
    b.wait("document.querySelectorAll('.home-widget')[1]===window.homeCard")
    # The keyboard action retains focus even when the note reaches the top.
    b.js("""Array.from(document.querySelectorAll('.home-settings-item')[1].querySelectorAll('button'))
            .find(el => el.textContent === 'Subir').focus()""")
    b.keys(ENTER)
    b.wait("document.querySelector('.home-widget')===window.homeCard && document.activeElement.textContent==='Subir'")
    b.js("document.querySelector('.home-settings-item input').focus()")
    b.keys(ESCAPE)
    b.wait("document.querySelector('.home-settings').hidden && document.activeElement.matches('.home-customize')")


def check_search(b, origin):
    # Install an actual default engine directed at the isolated test server.
    b.js("""
        return (async () => {
          const {SearchService}=ChromeUtils.importESModule('moz-src:///toolkit/components/search/SearchService.sys.mjs');
          const e=await SearchService.addUserEngine({name:'Búsqueda local',url:arguments[0]+'/index.html?q={searchTerms}'});
          await SearchService.setDefault(e,SearchService.CHANGE_REASON.USER);
        })()
    """, origin)
    submit(b, "valle norte")
    b.wait(f"window.gBrowser.currentURI.spec.startsWith('{origin}/index.html?q=valle') && !{HOME}")
    b.wait("window.testClocks[0].destroyed && window.gBrowser.canGoBack")
    b.js("window.gBrowser.goBack()")
    b.wait(HOME)
    b.js("window.gBrowser.goForward()")
    b.wait(f"!{HOME} && window.gBrowser.currentURI.spec.startsWith('{origin}')")
    b.js("window.gBrowser.goBack()")
    b.wait(HOME)
    submit(b, "javascript:void(0)")
    b.wait("document.querySelector('.home-status').textContent.length>0")
    assert b.js("return window.gBrowser.currentURI.spec") == "about:newtab"
    submit(b, origin + "/index.html")
    b.wait(f"window.gBrowser.currentURI.spec === '{origin}/index.html' && !{HOME}")
    handle = b.js("""return ChromeUtils.importESModule('chrome://remote/content/shared/NavigableManager.sys.mjs')
                         .NavigableManager.getIdForBrowser(window.gBrowser.selectedBrowser)""")
    b.command("Marionette:SetContext", {"value": "content"})
    b.command("WebDriver:SwitchToWindow", {"handle": handle})
    b.wait("document.readyState === 'complete'")
    assert b.js("return document.title==='Atlas local' && !document.getElementById('skeu-home')")
    b.js("document.querySelector('button').click()")
    b.command("Marionette:SetContext", {"value": "chrome"})
    b.wait("window.PopupNotifications.panel.state==='open' && window.PopupNotifications.getNotification('geolocation',window.gBrowser.selectedBrowser)")
    b.js("window.PopupNotifications.panel.hidePopup()")
    b.js("window.gBrowser.goBack()")
    b.wait(HOME)


def check_windows(b, origin):
    first = b.command("WebDriver:GetWindowHandle", {})["value"]
    for private in (True, False):
        before = set(b.command("WebDriver:GetWindowHandles", {}))
        b.js("window.homeOther=window.OpenBrowserWindow({private:arguments[0]})", private)
        b.wait("window.homeOther.gBrowserInit?.delayedStartupFinished")
        other, = set(b.command("WebDriver:GetWindowHandles", {})) - before
        b.command("WebDriver:SwitchToWindow", {"handle": other})
        if private:
            count = b.js("return window.gBrowser.tabs.length")
            b.keys("t", modifier=META)
            b.wait(f"window.gBrowser.tabs.length > {count} && PrivateBrowsingUtils.isWindowPrivate(window)")
            assert not b.js(f"return !!{HOME}")
        else:
            new_tab(b)
            b.wait("document.querySelector('.home-sticky-text')?.value === 'Nota local'")
            click(b, ".home-customize")
            row_button(b, "Ocultar")
            b.wait("document.querySelector('.home-widget').hidden")
            b.command("WebDriver:SwitchToWindow", {"handle": first})
            b.wait("document.querySelector('.home-widget').hidden")
        b.command("WebDriver:SwitchToWindow", {"handle": first})
        b.js("window.homeOther.close()")
        b.wait("window.homeOther.closed")
    b.js("Services.prefs.setBoolPref('browser.newtabpage.enabled',false)")
    b.wait(f"!{HOME} && window.gBrowser.selectedBrowser.style.visibility!=='hidden'")
    b.js("Services.prefs.clearUserPref('browser.newtabpage.enabled')")
    b.wait(HOME)
    b.js("ChromeUtils.importESModule('resource:///modules/AboutNewTab.sys.mjs').AboutNewTab.newTabURL=arguments[0]", origin + "/index.html")
    b.wait(f"!{HOME}")
    b.keys("t", modifier=META)
    b.wait(f"window.gBrowser.currentURI.spec === '{origin}/index.html' && !{HOME}")
    b.js("ChromeUtils.importESModule('resource:///modules/AboutNewTab.sys.mjs').AboutNewTab.resetNewTabURL()")


def test(app):
    os.environ.setdefault("MOZ_HEADLESS_WIDTH", "1600")
    os.environ.setdefault("MOZ_HEADLESS_HEIGHT", "1100")
    binary = app / "Contents/MacOS/firefox"
    ini = app / "Contents/Resources/browser/application.ini"
    with tempfile.TemporaryDirectory(prefix="skeu-home-ui-") as directory:
        state = Path(directory)
        profile = mac.launch_profile(state)
        (profile / "user.js").write_text('user_pref("marionette.port",0);\n'
                                         'user_pref("accessibility.tabfocus",7);\n'
                                         'user_pref("browser.aboutwelcome.enabled",false);\n')
        site = state / "site"
        site.mkdir()
        (site / "index.html").write_text("""<!doctype html><title>Atlas local</title>
            <button onclick="navigator.geolocation.getCurrentPosition(()=>{},()=>{})">Ubicación</button>""")
        with ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=site)) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                with running(binary, ini, profile) as b:
                    b.wait("window.gBrowserInit.delayedStartupFinished")
                    assert not b.js(f"return !!{HOME}")
                    check_lifecycle(b)
                    b.keys("l", modifier=META)
                    b.wait("window.gURLBar.focused")
                    for _ in range(45):
                        b.keys(TAB)
                        if b.js("return document.activeElement.matches('.home-search input')"):
                            break
                    else:
                        raise AssertionError("La búsqueda de la portada no recibió el foco con Tab")
                    check_dismissal(b)
                    check_long_settings(b)
                    check_editor(b)
                    b.js("Services.prefs.setStringPref('skeu.appearance.material','metro')")
                    b.wait("document.documentElement.dataset.skeuTheme==='metro' && window.homeCard.isConnected")
                    b.js("Services.prefs.clearUserPref('skeu.appearance.material')")
                    b.wait("document.documentElement.dataset.skeuTheme==='aero'")
                    panel = b.js("return document.getElementById('skeu-panel').hidden")
                    click(b, "#skeu-toggle")
                    b.wait(f"document.getElementById('skeu-panel').hidden === {str(not panel).lower()}")
                    assert b.js(f"return !!{HOME}")
                    origin = f"http://127.0.0.1:{server.server_port}"
                    check_search(b, origin)
                    check_windows(b, origin)
                    b.js("Services.io.offline = true")
                    new_tab(b)
                    b.wait("document.querySelector('.home-widget')?.hidden")
                    click(b, ".home-customize")
                    row_button(b, "Mostrar")
                    b.wait("document.querySelector('.home-sticky-text')?.value === 'Nota local'")
                    for count in (4, 3, 2, 1):
                        b.wait(f"document.querySelectorAll('.home-widget').length === {count}")
                        row_button(b, "Quitar")
                    b.wait("!document.querySelector('.home-widget')")
                    click(b, ".home-settings > button")
                    b.wait("document.activeElement.matches('.home-customize')")
                    b.js(f"return {STORE}.flush()")
                with running(binary, ini, profile) as b:
                    b.wait("window.gBrowserInit.delayedStartupFinished")
                    b.js("Services.io.offline = true")
                    new_tab(b)
                    snapshot = b.js(f"return {STORE}.load()")
                    assert snapshot["widgets"] == []
                    assert not b.js("return !!document.querySelector('.home-widget')")
            finally:
                server.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, help="Paquete macOS preparado con los cuatro frentes.")
    args = parser.parse_args()
    test((args.app or mac.prepare()).resolve())
    print("OK: new tab, local search, settings, history, shortcuts, privacy, windows and persistence")
