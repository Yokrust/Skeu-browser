"""Validate Aero's initial toolbar and expanded tab labels in the packaged ESR."""
from pathlib import Path
import sys
import tempfile

from smoke import ENTER, TAB, running

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import mac

ARROW_LEFT = "\ue012"
ARROW_DOWN = "\ue015"


def check_toolbar(browser):
    bounds = browser.js("""
        return ['back-button', 'forward-button', 'reload-button', 'home-button', 'urlbar',
                'unified-extensions-button', 'nav-bar-overflow-button', 'skeu-toggle', 'PanelUI-menu-button']
          .map(id => {
            const {left, right} = document.getElementById(id).getBoundingClientRect();
            return [id, left, right];
          });
    """)
    assert all(right > left for _, left, right in bounds), bounds
    for before, after in zip(bounds, bounds[1:]):
        assert before[2] <= after[1], (before, after)
    gaps = [bounds[i + 1][1] - bounds[i][2] for i in range(3)]
    assert all(abs(gap - 7) <= 1 for gap in gaps), gaps


def check_labels(browser):
    labels = browser.js("""
        return ['.tab-group-label', 'tab-group .tabbrowser-tab[selected] .tab-label',
                'tab-group .tabbrowser-tab:not([selected]) .tab-label', '.skeu-recent-heading strong']
          .map(selector => {
            const element = document.querySelector(selector);
            const style = window.getComputedStyle(element);
            return [style.fontSize, style.lineHeight, style.fontWeight, style.textOverflow,
                    element.scrollWidth > element.clientWidth];
          });
    """)
    assert labels[0] == ["14px", "20px", "700", "ellipsis", True], labels
    assert labels[1] == ["14px", "20px", "700", "ellipsis", True], labels
    assert labels[2][:3] == ["14px", "20px", "500"], labels
    assert labels[3][:3] == ["14px", "20px", "600"], labels


def test():
    app = mac.prepare() / "Contents"
    binary = app / "MacOS/firefox"
    ini = app / "Resources/browser/application.ini"
    with tempfile.TemporaryDirectory(prefix="skeu-browser-ui-") as directory:
        state = Path(directory)
        profile = mac.launch_profile(state)
        (profile / "user.js").write_text('user_pref("marionette.port", 0);\n'
                                         'user_pref("accessibility.tabfocus", 7);\n'
                                         'user_pref("browser.aboutwelcome.enabled", false);\n')
        with running(binary, ini, profile) as browser:
            browser.wait("document.documentElement.hasAttribute('skeu-vertical') && document.getElementById('home-button')")
            browser.js("""
                const first = window.gBrowser.selectedTab;
                const second = window.gBrowser.addTrustedTab('about:blank');
                const title = 'Observaciones del recorrido por el valle y los pasos de montaña';
                window.gBrowser.addTabGroup([first, second], {label: title});
                first.setAttribute('label', title);
            """)
            for width, height in [(1440, 900), (1280, 800)]:
                browser.command("WebDriver:SetWindowRect", {"width": width, "height": height})
                check_toolbar(browser)
                check_labels(browser)

            # The disclosure never reopens just because the user expands the rail.
            browser.js("""
                window.recentToggle = document.getElementById("skeu-recent-toggle");
                window.recentList = document.getElementById("skeu-recents");
                window.recentToggle.focus();
                const {PlacesUtils} = ChromeUtils.importESModule("resource://gre/modules/PlacesUtils.sys.mjs");
                return PlacesUtils.history.insert({url: "https://example.org/reading", title: "Lectura",
                    visits: [{date: new Date(), transition: PlacesUtils.history.TRANSITIONS.LINK}]});
            """)
            browser.wait("window.recentList.hidden && !window.recentList.childElementCount")
            browser.keys(ENTER)
            browser.wait("window.recentToggle.getAttribute('aria-expanded') === 'true' && !window.recentList.hidden")
            browser.wait("Array.from(window.recentList.children).some(a => a.href === 'https://example.org/reading')")
            browser.keys(ENTER)
            browser.wait("window.recentToggle.getAttribute('aria-expanded') === 'false' && window.recentList.hidden && !window.recentList.childElementCount")
            browser.js("window.recentToggle.click(); document.getElementById('skeu-fold').click()")
            browser.wait("!SidebarController.getUIState().launcherExpanded && window.recentList.hidden")
            browser.wait("!document.getElementById('sidebar-container').hasAttribute('sidebar-ongoing-animations')")
            browser.js("document.getElementById('skeu-fold').click()")
            browser.wait("SidebarController.getUIState().launcherExpanded && !document.getElementById('sidebar-container').hasAttribute('sidebar-ongoing-animations')")
            assert browser.js("return window.recentList.hidden && !window.recentList.childElementCount")

            browser.js("window.gURLBar.focus()")
            browser.keys(TAB)
            browser.keys("cuaderno")
            browser.focus_is("toggle")
            browser.keys(ARROW_LEFT)
            browser.wait("document.activeElement.id === 'nav-bar-overflow-button'")
            browser.keys(ENTER)
            browser.wait("document.getElementById('widget-overflow').state === 'open'")
            if browser.js("return document.activeElement.id !== 'firefox-view-button'"):
                browser.keys(ARROW_DOWN)
            browser.wait("document.activeElement.id === 'firefox-view-button'")
            browser.keys(ARROW_DOWN)
            browser.wait("document.activeElement.id === 'alltabs-button'")
            browser.keys(ENTER)
            browser.wait("document.querySelector('#widget-overflow #allTabsMenu-allTabsView[visible]')")
            browser.js("document.getElementById('widget-overflow').hidePopup()")
            browser.wait("document.getElementById('widget-overflow').state === 'closed'")
            browser.js("document.getElementById('nav-bar-overflow-button').click()")
            browser.wait("document.getElementById('widget-overflow').state === 'open'")
            browser.js("document.getElementById('firefox-view-button').click()")
            browser.wait("window.gBrowser.currentURI.spec.startsWith('about:firefoxview')")

            browser.js("""
                const cui = window.CustomizableUI;
                cui.addWidgetToArea('firefox-view-button', cui.AREA_NAVBAR, 0);
                cui.removeWidgetFromArea('home-button');
            """)
        with running(binary, ini, mac.launch_profile(state)) as browser:
            browser.wait("document.documentElement.hasAttribute('skeu-vertical')")
            assert browser.js("""
                const cui = window.CustomizableUI;
                return cui.getPlacementOfWidget('firefox-view-button').area === cui.AREA_NAVBAR &&
                       !cui.getPlacementOfWidget('home-button');
            """)


if __name__ == "__main__":
    test()
    print("OK: toolbar order and spacing, overflow commands, tab typography, ellipsis and profile choices")
