"""Exercise the widget API in native ESR chrome with an isolated profile."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from smoke import ENTER, TAB, running


SOURCE = Path(__file__).resolve().parents[1] / "skeu" / "home-widgets.js"


def install(browser):
    if not browser.js("return !!window.SkeuHomeWidgets"):
        browser.js(SOURCE.read_text())
    browser.js("""
        const host = document.createElementNS('http://www.w3.org/1999/xhtml', 'div');
        host.style = 'position:fixed;inset:0;overflow:auto;background:white;z-index:9999;';
        document.documentElement.append(host);
        const t = window.widgetTest = {host};
        t.card = (id, type, settings, data) => {
          const body = document.createElementNS(host.namespaceURI, 'div');
          host.append(body);
          const state = {id, type, settings, data, hidden:false};
          const patches = [];
          const api = window.SkeuHomeWidgets.mount(body, state, patch => patches.push(patch));
          return {body, state, patches, api, find: selector => body.querySelector(selector)};
        };
        t.sticky = t.card('note1', 'sticky', {color:'cream'}, {text:''});
        t.other = t.card('note2', 'sticky', {color:'sky', title:'Otra nota'}, {text:''});
        t.todo = t.card('list1', 'todo', {}, {items:[]});
        t.list2 = t.card('list2', 'todo', {}, {items:[]});
    """)


def js(b, script, *args):
    return b.js("""const {host, card, sticky, other, todo, list2} = window.widgetTest;
                   const n=sticky.find('textarea'), second=other.find('textarea'),
                   draft=todo.find('form input'); """ + script, *args)


def sticky_notes(b):
    assert js(b, "return n.value==='' && second.value==='' && !sticky.patches.length")
    js(b, "n.focus()")
    b.keys("año")
    js(b, """
        n.setSelectionRange(1,2,'backward');
        sticky.api.update({...sticky.state, data:sticky.patches[0].data});
        // ESR blurs an editor if its own ancestor moves. Move the sibling instead.
        host.moveBefore(other.body, sticky.body);
    """)
    actual = js(b, 'return [n===document.activeElement, n.value, n.selectionStart, n.selectionEnd, n.selectionDirection]')
    assert actual == [True, 'año', 1, 2, 'backward'], actual
    js(b, """
        sticky.api.update({...sticky.state, data:sticky.patches.at(-1).data});
        other.api.update({...other.state, settings:{title:'<br>',color:'mint'}, data:{text:'Segunda'}});
    """)
    assert js(b, """return other.find('h2').textContent==='<br>' && !other.find('br') &&
                        n.dataset.color==='cream' && second.dataset.color==='mint' &&
                        second.value==='Segunda' && n.value==='año'""")

    # Use Gecko's text input processor to deliver a real composition transaction.
    js(b, """
        const tip = Cc['@mozilla.org/text-input-processor;1'].createInstance(Ci.nsITextInputProcessor);
        if (!tip.beginInputTransactionForTests(window)) throw Error('Could not start IME transaction');
        window.widgetTest.tip = tip;
        tip.startComposition();
        tip.setPendingCompositionString('に');
        tip.flushPendingComposition();
    """)
    assert js(b, "return n.value==='aにo' && sticky.patches.at(-1).data.text==='año'")
    js(b, """
        sticky.api.update({...sticky.state, data:{text:'Otro cambio'}});
        host.moveBefore(other.body, todo.body);
    """)
    assert js(b, "return n===document.activeElement && n.value==='aにo'")
    js(b, "window.widgetTest.tip.commitCompositionWith('日本')")
    assert js(b, "return n.value==='a日本o' && sticky.patches.at(-1).data.text===n.value")
    long_note = "Una línea con <b>texto</b>, tildes y ñ.\n" * 1400
    js(b, """
        n.value=arguments[0]; n.dispatchEvent(new Event('input', {bubbles:true}));
        sticky.api.update({...sticky.state, data:sticky.patches.at(-1).data});
    """, long_note)
    assert js(b, "return sticky.patches.at(-1).data.text===arguments[0] && !sticky.find('b')", long_note)
    assert js(b, "return second.value==='Segunda' && !other.patches.length")


def tasks(b):
    js(b, "draft.focus()")
    b.keys("Árbol" + ENTER)
    assert js(b, """return draft===document.activeElement && !draft.value &&
                        todo.find('li input[type=text]').value==='Árbol' && !list2.find('li')""")
    js(b, "todo.api.update({...todo.state, data:todo.patches.at(-1).data});")
    b.keys("Tren" + ENTER)
    js(b, "todo.find('li input[type=checkbox]').focus()")
    b.keys(" " + TAB)
    assert js(b, "return todo.patches.at(-1).data.items[0].done && document.activeElement.type==='text'")
    js(b, "document.activeElement.select()")
    b.keys("Río")
    js(b, """
        const item = document.activeElement;
        item.setSelectionRange(1,2);
        todo.api.update({...todo.state, data:todo.patches[1].data});
        host.moveBefore(list2.body,todo.body);
    """)
    assert js(b, """return document.activeElement===todo.find('li input[type=text]') &&
                        document.activeElement.value==='Río' && document.activeElement.selectionStart===1 &&
                        document.activeElement.selectionEnd===2""")
    js(b, """
        const data = todo.patches.at(-1).data;
        todo.api.update({...todo.state, data});
        // Put the focused item second, then first. Its native input stays in place.
        todo.api.update({...todo.state, data:{items:[...data.items].reverse()}});
        todo.api.update({...todo.state, data});
    """)
    assert js(b, """return document.activeElement===todo.find('li input[type=text]') &&
                        document.activeElement.selectionStart===1 && document.activeElement.selectionEnd===2""")
    b.keys(TAB + ENTER)
    assert js(b, """return todo.patches.at(-1).data.items.length===1 &&
                        todo.find('li input[type=text]')===document.activeElement &&
                        document.activeElement.value==='Tren'""")
    b.keys(TAB + ENTER)
    assert js(b, """return !todo.find('li') && document.activeElement===draft &&
                        !todo.patches.at(-1).data.items.length && !list2.patches.length""")
    js(b, "list2.find('form input').focus()")
    b.keys("Otra" + ENTER)
    assert js(b, "return list2.find('li input[type=text]').value==='Otra' && !todo.find('li')")


def clocks(b):
    # A child frame supplies a deterministic clock without changing browser chrome timers.
    js(b, """
        const frame=document.createElementNS(host.namespaceURI,'iframe');
        host.append(frame);
        window.widgetTest.frame=frame;
    """)
    b.wait("window.widgetTest.frame.contentDocument?.body")
    values = js(b, """
        const win=window.widgetTest.frame.contentWindow, doc=win.document;
        const RealDate=win.Date;
        let now=new RealDate(2026,11,30,23,59,59,875).getTime(), serial=0;
        const timers=new Map(), samples=[];
        win.Date=class extends RealDate { constructor() { super(now); } };
        win.setTimeout=(cb,ms)=>{timers.set(++serial,{cb,ms}); return serial;};
        win.clearTimeout=id=>timers.delete(id);
        const make=(id,hour12)=>{
          const el=doc.createElement('div'); doc.body.append(el);
          const widget={id,type:'clock',hidden:false,settings:{hour12},data:{}};
          const api=window.SkeuHomeWidgets.mount(el,widget,()=>{throw Error('clock wrote data')});
          return {el,widget,api};
        };
        const a=make('a',false), b=make('b',true);
        function matches(card,hour12) {
          const date=new RealDate(now);
          return card.el.querySelector('.home-clock-time').textContent===date.toLocaleTimeString(
            undefined,{hour:'2-digit',minute:'2-digit',hourCycle:hour12?'h12':'h23'}) &&
            card.el.querySelector('.home-clock-date').textContent===date.toLocaleDateString(undefined,{dateStyle:'long'});
        }
        samples.push(matches(a,false),matches(b,true),timers.size===2,
                     [...timers.values()].every(t=>t.ms===125));
        a.api.setActive(false); samples.push(timers.size===1);
        now+=125;
        const [id,tick]=[...timers][0]; timers.delete(id); tick.cb();
        samples.push(matches(b,true),[...timers.values()][0].ms===60000);
        now+=36004; a.api.setActive(true); a.api.setActive(true);
        samples.push(matches(a,false),timers.size===2,[...timers.values()].at(-1).ms===23996);
        a.api.update({...a.widget,hidden:true}); samples.push(timers.size===1);
        b.api.destroy(); samples.push(!timers.size);
        a.api.update({...a.widget,settings:{hour12:true}}); samples.push(matches(a,true),timers.size===1);
        a.api.destroy(); a.api.destroy(); a.api.setActive(true); a.api.update(a.widget);
        samples.push(!timers.size,!a.el.childNodes.length);
        return samples;
    """)
    assert all(values), values


def teardown(b):
    assert js(b, """
        const listForm = todo.find('form');
        const count = todo.patches.length + sticky.patches.length;
        todo.api.destroy(); sticky.api.destroy(); other.api.destroy(); list2.api.destroy();
        n.value='guardado tardío'; n.dispatchEvent(new Event('input',{bubbles:true}));
        draft.value='tardío'; listForm.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}));
        host.remove();
        return count===todo.patches.length+sticky.patches.length && !todo.body.childNodes.length &&
               !sticky.body.childNodes.length;
    """)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--app-ini", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="skeu-home-widgets-") as tmp:
        profile = Path(tmp)
        (profile / "user.js").write_text(
            'user_pref("marionette.port", 0);\nuser_pref("accessibility.tabfocus", 7);\n'
            'user_pref("browser.aboutwelcome.enabled", false);\n')
        with running(args.binary.resolve(), args.app_ini and args.app_ini.resolve(), profile) as b:
            install(b)
            sticky_notes(b)
            tasks(b)
            clocks(b)
            teardown(b)
    print("OK: isolated instances, keyboard CRUD, IME, reorder, selection, plain text, minute timers and teardown")


if __name__ == "__main__":
    main()
