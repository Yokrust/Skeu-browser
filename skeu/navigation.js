// Firefox owns the tab strip (including groups and drag-and-drop) in both orientations.
window.addEventListener("load", async function startNavigation() {
  const byId = id => document.getElementById(id);
  const root = document.documentElement;
  const navigation = byId("skeu-navigation");
  if (!navigation || !window.toolbar.visible || PrivateBrowsingUtils.isWindowPrivate(window)) return;
  await window.delayedStartupPromise;
  if (window.closed) return;

  const prefs = Services.prefs;
  const verticalPref = "sidebar.verticalTabs";
  // Only the launcher creating a new profile requests this one-time placement.
  const initialToolbar = "skeu.navigation.initializeToolbar";
  if (prefs.getBoolPref(initialToolbar, false)) {
    const overflow = CustomizableUI.AREA_FIXED_OVERFLOW_PANEL;
    for (const id of ["firefox-view-button", "alltabs-button"]) {
      if (CustomizableUI.getPlacementOfWidget(id)?.area === CustomizableUI.AREA_NAVBAR &&
          CustomizableUI.canWidgetMoveToArea(id, overflow)) {
        CustomizableUI.addWidgetToArea(id, overflow);
      }
    }
    for (const id of ["stop-reload-button", "home-button"]) {
      if (!CustomizableUI.getPlacementOfWidget(id)) {
        const address = CustomizableUI.getPlacementOfWidget("urlbar-container");
        CustomizableUI.addWidgetToArea(id, CustomizableUI.AREA_NAVBAR, address.position);
      }
    }
    prefs.clearUserPref(initialToolbar);
  }

  const sidebar = byId("sidebar-container");
  const fold = byId("skeu-fold");
  const favorites = byId("skeu-favorites");
  const recents = byId("skeu-recents");
  const recentToggle = byId("skeu-recent-toggle");
  const recentEmpty = byId("skeu-recent-empty");
  const tabs = gBrowser.tabContainer;
  const bookmarkEvents = ["bookmark-added", "bookmark-removed", "bookmark-moved", "bookmark-title-changed",
    "bookmark-url-changed"];
  const historyEvents = ["page-visited", "page-removed", "history-cleared", "page-title-changed"];
  let attached = false;
  let revision = 0;
  let refreshTimer;

  function fillLinks(container, rows) {
    const previous = new Map(Array.from(container.children, link => [link.dataset.key, link]));
    const focus = document.activeElement;
    const links = rows.map(row => {
      const url = row.getResultByName("url");
      const key = row.getResultByName("itemKey");
      let link = previous.get(key);
      if (!link) {
        link = document.createElementNS("http://www.w3.org/1999/xhtml", "a");
        link.className = "skeu-site";
        link.dataset.key = key;
        const icon = document.createElementNS(link.namespaceURI, "img");
        icon.alt = "";
        link.append(icon, document.createElementNS(link.namespaceURI, "span"));
      }
      if (link.href !== url) {
        link.href = url;
        link.firstElementChild.src = "page-icon:" + url;
      }
      const title = row.getResultByName("title") || new URL(url).hostname;
      link.title = title;
      link.setAttribute("aria-label", title);
      link.lastElementChild.textContent = title;
      return link;
    });
    // Preserve keyboard focus when unrelated history/bookmark updates arrive.
    if (links.length === container.children.length && links.every((link, i) => link === container.children[i])) return;
    const hadFocus = container.contains(focus);
    container.replaceChildren(...links);
    if (hadFocus) (links.includes(focus) ? focus : fold).focus();
  }

  async function refresh(request) {
    const db = await PlacesUtils.promiseDBConnection();
    const protocols = { http: "http://%", https: "https://%" };
    const [marks, visits] = await Promise.all([
      db.executeCached(`SELECT b.guid AS itemKey, p.url, b.title FROM moz_bookmarks b JOIN moz_places p ON p.id = b.fk
        WHERE b.parent = (SELECT id FROM moz_bookmarks WHERE guid = :folder)
        AND (p.url LIKE :https OR p.url LIKE :http) ORDER BY b.position LIMIT 9`,
        { ...protocols, folder: PlacesUtils.bookmarks.toolbarGuid }),
      recents.hidden ? [] : db.executeCached(`SELECT url AS itemKey, url, title FROM moz_places WHERE last_visit_date IS NOT NULL
        AND hidden = 0 AND (url LIKE :https OR url LIKE :http)
        ORDER BY last_visit_date DESC LIMIT 3`, protocols),
    ]);
    if (request !== revision) return;
    fillLinks(favorites, marks);
    if (!recents.hidden) {
      fillLinks(recents, visits);
      recentEmpty.hidden = visits.length > 0;
    }
  }

  function scheduleRefresh() {
    const request = ++revision;
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(() => refresh(request).catch(console.error), 80);
  }

  function openPlace(event) {
    const link = event.target.closest("a");
    if (!link || event.button > 1) return;
    event.preventDefault();
    const where = BrowserUtils.whereToOpenLink(event);
    openTrustedLinkIn(link.href, where, {
      triggeringPrincipal: Services.scriptSecurityManager.createNullPrincipal({}),
    });
  }
  navigation.addEventListener("click", openPlace);
  navigation.addEventListener("auxclick", openPlace);
  byId("skeu-new-tab").addEventListener("click", () => byId("cmd_newNavigatorTab").doCommand());
  byId("skeu-history").addEventListener("click", () => PlacesCommandHook.showPlacesOrganizer("History"));
  fold.addEventListener("click", () => SidebarController.handleToolbarButtonClick());

  // Reveal history only in the window that requested it. Invalidate any
  // in-flight query when hiding the list, including on a switch to Metro.
  function showRecents(show) {
    if (recents.hidden === !show) return;
    if (!show && recents.contains(document.activeElement)) {
      (fold.getAttribute("aria-expanded") === "true" ? recentToggle : fold).focus();
    }
    recentToggle.setAttribute("aria-expanded", String(show));
    recents.hidden = !show;
    recentEmpty.hidden = true;
    if (show) {
      PlacesUtils.observers.addListener(historyEvents, scheduleRefresh);
    } else {
      PlacesUtils.observers.removeListener(historyEvents, scheduleRefresh);
      recents.replaceChildren();
    }
    scheduleRefresh();
  }
  recentToggle.addEventListener("click", () => showRecents(recents.hidden));

  function sync() {
    const enabled = root.dataset.skeuTheme === "aero" && tabs.getAttribute("orient") === "vertical" &&
      !sidebar.hidden && !root.hasAttribute("customizing") && !root.hasAttribute("inDOMFullscreen");
    navigation.hidden = !enabled;
    root.toggleAttribute("skeu-vertical", enabled);
    const expanded = sidebar.hasAttribute("sidebar-launcher-expanded");
    fold.setAttribute("aria-expanded", String(expanded));
    fold.title = expanded ? "Plegar barra lateral" : "Desplegar barra lateral";
    fold.setAttribute("aria-label", fold.title);
    if (!enabled || !expanded) showRecents(false);
    if (attached === enabled) return;
    attached = enabled;
    if (enabled) {
      PlacesUtils.observers.addListener(bookmarkEvents, scheduleRefresh);
      scheduleRefresh();
    } else {
      PlacesUtils.observers.removeListener(bookmarkEvents, scheduleRefresh);
      ++revision;
      clearTimeout(refreshTimer);
    }
  }
  const observer = new MutationObserver(sync);
  observer.observe(root, { attributes: true, attributeFilter: ["data-skeu-theme", "customizing", "inDOMFullscreen"] });
  observer.observe(tabs, { attributes: true, attributeFilter: ["orient"] });
  observer.observe(sidebar, { attributes: true, attributeFilter: ["hidden", "sidebar-launcher-expanded"] });
  sync();

  // Mirror the actual native width, including a user's splitter adjustment.
  const resize = new ResizeObserver(entries => {
    const width = entries[0].borderBoxSize[0]?.inlineSize;
    if (width) root.style.setProperty("--skeu-launcher-measured", width + "px");
  });
  resize.observe(sidebar);

  document.addEventListener("ViewShowing", event => {
    const view = event.target;
    if (view.id !== "appMenu-mainView" || root.dataset.skeuTheme !== "aero") return;
    const body = view.querySelector(".panel-subview-body");
    function item(id, label, anchor, run) {
      const button = document.createXULElement("toolbarbutton");
      button.id = id;
      button.className = "subviewbutton skeu-menu-item";
      button.setAttribute("label", label);
      button.addEventListener("command", run);
      body.insertBefore(button, anchor);
      return button;
    }
    if (!byId("skeu-menu-notebook")) {
      const anchor = body.querySelector("#appMenu-new-private-window-button2");
      item("skeu-menu-notebook", "Cuaderno", anchor, () => {
        PanelUI.panel.addEventListener("popuphidden", () => byId("skeu-toggle").doCommand(), { once: true });
        PanelUI.hide();
      });
      item("skeu-menu-sidebar", "Barra lateral", anchor, async () => {
        if (!SidebarController.sidebarRevampEnabled || !SidebarController.sidebarVerticalTabsEnabled) {
          if (!SidebarController.sidebarRevampEnabled) {
            prefs.setBoolPref("sidebar.revamp", true);
            await customElements.whenDefined("sidebar-main");
          }
          if (!prefs.prefHasUserValue("sidebar.visibility") && !prefs.prefIsLocked("sidebar.visibility")) {
            prefs.setStringPref("sidebar.visibility", "always-show");
          }
          if (!SidebarController.sidebarVerticalTabsEnabled) SidebarController.toggleVerticalTabs();
        } else {
          SidebarController.handleToolbarButtonClick();
        }
      });
      const more = item("skeu-menu-more", "Todas las opciones de Firefox", null, () => {
        const open = view.toggleAttribute("skeu-all-commands");
        more.setAttribute("aria-expanded", String(open));
        more.setAttribute("label", open ? "Menos opciones" : "Todas las opciones de Firefox");
      });
      more.setAttribute("closemenu", "none");
    }
    view.removeAttribute("skeu-all-commands");
    byId("skeu-menu-more").setAttribute("aria-expanded", "false");
    byId("skeu-menu-more").setAttribute("label", "Todas las opciones de Firefox");
    const sideItem = byId("skeu-menu-sidebar");
    sideItem.disabled = (!SidebarController.sidebarRevampEnabled && prefs.prefIsLocked("sidebar.revamp")) ||
      (!SidebarController.sidebarVerticalTabsEnabled && prefs.prefIsLocked(verticalPref));
    for (const [button, checked] of [[byId("skeu-menu-notebook"), !byId("skeu-panel").hidden],
      [sideItem, !navigation.hidden && fold.getAttribute("aria-expanded") === "true"]]) {
      button.setAttribute("role", "menuitemcheckbox");
      button.setAttribute("aria-checked", String(checked));
    }
  });
  window.addEventListener("unload", () => {
    ++revision;
    clearTimeout(refreshTimer);
    if (attached) PlacesUtils.observers.removeListener(bookmarkEvents, scheduleRefresh);
    if (!recents.hidden) PlacesUtils.observers.removeListener(historyEvents, scheduleRefresh);
    observer.disconnect();
    resize.disconnect();
  }, { once: true });
}, { once: true });
