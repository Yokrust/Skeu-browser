// Browser chrome only. The native about:newtab document and its session history stay in place.
window.addEventListener("load", async function startHome() {
  if (!window.toolbar.visible || PrivateBrowsingUtils.isWindowPrivate(window)) return;
  await window.delayedStartupPromise;
  if (window.closed || !window.SkeuHomeWidgets) return;

  const { AboutNewTab } = ChromeUtils.importESModule("resource:///modules/AboutNewTab.sys.mjs");
  let store;
  const enabledPref = "browser.newtabpage.enabled";
  const types = { clock: "Reloj", todo: "Pendientes", sticky: "Nota adhesiva" };
  const pages = new Map();
  let current;
  let stopped = false;

  function element(tag, cls, text) {
    const node = document.createElementNS("http://www.w3.org/1999/xhtml", tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  function button(label, click, cls) {
    const node = element("button", cls, label);
    node.type = "button";
    node.addEventListener("click", click);
    return node;
  }

  function eligible(browser) {
    return browser?.currentURI?.spec === "about:newtab" && !AboutNewTab.newTabURLOverridden &&
      Services.prefs.getBoolPref(enabledPref, true);
  }

  function createPage(browser) {
    const root = element("main");
    root.id = "skeu-home";
    root.setAttribute("aria-label", "Nueva pestaña");
    const brand = element("div", "home-brand");
    brand.append(element("span", "home-orb"), element("span", "", "Skeu"));
    const form = element("form", "home-search");
    form.setAttribute("role", "search");
    const query = element("input");
    query.type = "search";
    query.placeholder = "Buscar o escribir una dirección";
    query.setAttribute("aria-label", query.placeholder);
    const submit = element("button", "", "Buscar");
    submit.type = "submit";
    form.append(query, submit);

    const list = element("div", "home-widgets");
    const customization = element("div", "home-customization");
    const customize = button("Personalizar", () => edit(settings.hidden), "home-customize");
    const settings = element("section", "home-settings");
    settings.id = "skeu-home-settings";
    settings.setAttribute("aria-label", "Personalizar portada");
    customize.setAttribute("aria-controls", settings.id);
    settings.hidden = true;
    const add = element("div", "home-add");
    const rows = element("div", "home-settings-list");
    rows.addEventListener("focusin", ({ target }) => {
      // Let Gecko finish its native focus scroll, then correct only the list before paint.
      window.requestAnimationFrame(() => {
        if (target !== document.activeElement || !target.isConnected) return;
        const listRect = rows.getBoundingClientRect();
        const control = target.getBoundingClientRect();
        const above = control.top - listRect.top - 5;
        const below = control.bottom - listRect.bottom + 5;
        if (above < 0 || below > 0) rows.scrollBy({ top: above < 0 ? above : below, behavior: "instant" });
      });
    });
    const done = button("Listo", () => edit(false));
    settings.append(add, rows, done);
    const status = element("div", "home-status");
    status.setAttribute("role", "status");
    customization.append(customize, settings);
    root.append(brand, form, list, customization, status);

    const cards = new Map();
    let widgets = [];
    let unsubscribe;
    let generation = 0;
    let dragged;
    let destroyed = false;
    let previousVisibility;
    let request = 0;
    let dismissal;

    function closeOutside(event) {
      const path = event.composedPath();
      if (!path.includes(settings) && !path.includes(customize)) edit(false, false);
    }
    function edit(open, returnFocus = true) {
      if (open) {
        root.dataset.editing = "true";
        dismissal = new AbortController();
        const options = { capture: true, signal: dismissal.signal };
        window.addEventListener("pointerdown", closeOutside, options);
        window.addEventListener("focusin", closeOutside, options);
      } else {
        dismissal?.abort();
        dismissal = null;
        delete root.dataset.editing;
        dragged = null;
        for (const entry of cards.values()) entry.saveTitle();
      }
      settings.hidden = !open;
      customize.setAttribute("aria-expanded", String(open));
      if (open) {
        rows.scrollTop = 0;
        add.firstElementChild.focus({ preventScroll: true });
      } else if (returnFocus) customize.focus({ preventScroll: true });
    }
    customize.setAttribute("aria-expanded", "false");
    root.addEventListener("keydown", event => {
      if (event.key !== "Escape" || settings.hidden || event.isComposing || event.defaultPrevented) return;
      event.preventDefault();
      event.stopPropagation();
      edit(false);
    });

    // Resolve keywords, URL fixup and engine-specific GET/POST with the same services as ESR.
    form.addEventListener("submit", async event => {
      event.preventDefault();
      const value = query.value.trim();
      if (!value) return query.focus();
      status.textContent = "";
      const token = ++request;
      try {
        const { SearchService } = ChromeUtils.importESModule("moz-src:///toolkit/components/search/SearchService.sys.mjs");
        await SearchService.init();
        const fixup = Services.uriFixup.getFixupURIInfo(value,
          Ci.nsIURIFixup.FIXUP_FLAG_ALLOW_KEYWORD_LOOKUP | Ci.nsIURIFixup.FIXUP_FLAG_FIX_SCHEME_TYPOS);
        const uri = fixup.preferredURI;
        if (!uri || !["http", "https"].includes(uri.scheme)) {
          status.textContent = "Introduce una búsqueda o una dirección HTTP o HTTPS.";
          return;
        }
        if (token !== request || !root.isConnected || browser !== gBrowser.selectedBrowser || !eligible(browser)) return;
        // As for a drop onto a native tab, the user's gesture took place in chrome.
        // Preserve the visited new tab as a reachable Back destination.
        const entry = browser.browsingContext.activeSessionHistoryEntry;
        if (event.isTrusted && entry?.URI.spec === "about:newtab") entry.hasUserInteraction = true;
        openWebLinkIn(uri.spec, "current", { postData: fixup.postData });
      } catch {
        status.textContent = "No se pudo abrir esta dirección o búsqueda.";
      }
    });

    function apply(action) {
      return store.apply(action).catch(error => {
        status.textContent = "No se pudo guardar el cambio.";
        throw error;
      });
    }
    // Widget editors receive the promise. Button actions report failures in the status region.
    function command(action) {
      apply(action).catch(console.error);
    }
    for (const [type, label] of Object.entries(types)) {
      const create = button("Añadir " + label, () => command({ op: "add", type }));
      create.dataset.type = type;
      add.append(create);
    }

    function move(id, index) {
      if (index >= 0 && index < widgets.length && widgets[index].id !== id) command({ op: "move", id, index });
    }

    function makeCard(widget) {
      const { id, type } = widget;
      const card = element("section", "home-widget");
      const row = element("div", "home-settings-item");
      row.setAttribute("role", "group");
      for (const node of [card, row]) {
        node.dataset.id = id;
        node.dataset.type = type;
      }
      const body = element("div", "home-widget-body");
      card.append(body);
      const handle = element("span", "home-drag", "↕");
      handle.draggable = true;
      handle.title = "Arrastrar para mover";
      handle.setAttribute("aria-hidden", "true");
      handle.addEventListener("dragstart", event => {
        dragged = id;
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("application/x-skeu-widget", id);
      });
      handle.addEventListener("dragend", () => { dragged = null; });
      row.addEventListener("dragover", event => {
        if (!dragged || settings.hidden) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
      });
      row.addEventListener("drop", event => {
        if (!dragged || settings.hidden || event.dataTransfer.getData("application/x-skeu-widget") !== dragged) return;
        event.preventDefault();
        move(dragged, widgets.findIndex(w => w.id === id));
        dragged = null;
      });

      const title = element("input");
      title.type = "text";
      title.placeholder = types[type];
      title.setAttribute("aria-label", "Título de " + types[type]);
      const entry = { card, row, body, title, inView: false, active: false, dirty: false, saving: 0 };
      function patch(settings) { command({ op: "patch", id, patch: { settings } }); }
      entry.saveTitle = () => {
        if (!entry.dirty) return;
        const value = title.value;
        entry.dirty = false;
        ++entry.saving;
        apply({ op: "patch", id, patch: { settings: { title: value } } }).catch(() => {
          if (title.value === value) entry.dirty = true;
        }).finally(() => --entry.saving);
      };
      title.addEventListener("input", () => { entry.dirty = true; });
      title.addEventListener("change", entry.saveTitle);
      row.append(handle, element("span", "home-settings-type", types[type]), title);
      if (type !== "todo") {
        const option = element("select");
        option.setAttribute("aria-label", type === "clock" ? "Formato del reloj" : "Color de la nota");
        const choices = type === "clock" ? [["24", "24 horas"], ["12", "12 horas"]] :
          [["cream", "Crema"], ["mint", "Menta"], ["sky", "Cielo"]];
        for (const [value, text] of choices) {
          const choice = element("option", "", text);
          choice.value = value;
          option.append(choice);
        }
        option.addEventListener("change", () => patch(type === "clock" ?
          { hour12: option.value === "12" } : { color: option.value }));
        row.append(option);
        entry.option = option;
      }
      function position() { return widgets.findIndex(w => w.id === id); }
      entry.up = button("Subir", () => move(id, position() - 1));
      entry.down = button("Bajar", () => move(id, position() + 1));
      entry.toggle = button("Ocultar", () => command({ op: "patch", id, patch: { hidden: !card.hidden } }));
      row.append(entry.up, entry.down, entry.toggle, button("Quitar", () => command({ op: "remove", id })));
      return entry;
    }

    function activity(entry) {
      const active = root.isConnected && !document.hidden && window.windowState !== window.STATE_MINIMIZED &&
        entry.inView && !entry.card.hidden && browser === gBrowser.selectedBrowser;
      if (entry.active !== active) {
        entry.active = active;
        entry.controller?.setActive(active);
      }
    }
    const observer = new IntersectionObserver(entries => {
      for (const observed of entries) {
        const entry = cards.get(observed.target.dataset.id);
        if (!entry || !root.isConnected) continue;
        entry.inView = observed.isIntersecting && observed.intersectionRatio > 0;
        activity(entry);
      }
    });
    function place(parent, node, index) {
      // Gecko can blur an editor inside a moved subtree. Keep that subtree in place.
      if (node.parentNode === parent && node.contains(document.activeElement)) {
        while (parent.children[index] !== node) parent.moveBefore(parent.children[index], null);
        return;
      }
      const next = parent.children[index] || null;
      if (node === next) return;
      if (node.parentNode === parent) parent.moveBefore(node, next);
      else parent.insertBefore(node, next);
    }
    function render(snapshot) {
      if (destroyed || !root.isConnected) return;
      widgets = snapshot.widgets;
      const ids = new Set(widgets.map(w => w.id));
      for (const [id, entry] of cards) {
        if (ids.has(id)) continue;
        const focused = entry.row.contains(document.activeElement) || entry.card.contains(document.activeElement);
        observer.unobserve(entry.card);
        entry.controller?.destroy();
        entry.card.remove();
        entry.row.remove();
        cards.delete(id);
        if (focused) (settings.hidden ? customize : done).focus();
      }
      widgets.forEach((widget, index) => {
        const { id, type, hidden, settings: fields } = widget;
        let entry = cards.get(id);
        if (!entry) {
          entry = makeCard(widget);
          cards.set(id, entry);
        }
        place(list, entry.card, index);
        place(rows, entry.row, index);
        if (hidden && entry.card.contains(document.activeElement)) customize.focus();
        entry.card.hidden = hidden;
        entry.card.setAttribute("aria-label", fields.title || types[type]);
        entry.row.setAttribute("aria-label", (fields.title || types[type]) + ", " + (index + 1) + " de " + widgets.length);
        if (!entry.dirty && !entry.saving && entry.title !== document.activeElement) entry.title.value = fields.title || "";
        if (entry.option) entry.option.value = type === "clock" ? (fields.hour12 ? "12" : "24") : fields.color || "cream";
        // Keep a moved control focusable even when it reaches an end of the list.
        entry.up.setAttribute("aria-disabled", String(index === 0));
        entry.down.setAttribute("aria-disabled", String(index === widgets.length - 1));
        entry.toggle.textContent = hidden ? "Mostrar" : "Ocultar";
        if (entry.controller) entry.controller.update(widget);
        else if (!hidden) {
          entry.controller = window.SkeuHomeWidgets.mount(entry.body, widget,
            patch => apply({ op: "patch", id, patch }));
          entry.controller.setActive(false);
        }
        observer.observe(entry.card);
        activity(entry);
      });
    }
    function attach() {
      previousVisibility = browser.style.visibility;
      browser.after(root);
      browser.style.visibility = "hidden";
      unsubscribe = store.subscribe(render);
      const token = ++generation;
      store.load().then(snapshot => {
        if (token === generation) render(snapshot);
      }).catch(error => {
        console.error(error);
        if (token === generation) status.textContent = "No se pudo cargar la portada.";
      });
    }
    function detach() {
      ++generation;
      ++request;
      observer.disconnect();
      dragged = null;
      if (!settings.hidden) edit(false, false);
      if (unsubscribe) {
        unsubscribe();
        unsubscribe = null;
        root.remove();
        browser.style.visibility = previousVisibility;
      }
      for (const entry of cards.values()) {
        entry.saveTitle();
        entry.inView = false;
        activity(entry);
      }
    }
    function destroy() {
      detach();
      destroyed = true;
      for (const entry of cards.values()) entry.controller?.destroy();
      cards.clear();
    }
    return { browser, attach, detach, destroy, visibility: () => cards.forEach(activity) };
  }

  function forget(browser) {
    const page = pages.get(browser);
    if (!page) return;
    if (page === current) current = null;
    pages.delete(browser);
    page.destroy();
  }
  function sync() {
    if (stopped) return;
    const browser = gBrowser.selectedBrowser;
    if (current && (current.browser !== browser || !eligible(browser))) {
      current.detach();
      current = null;
    }
    if (current || !eligible(browser) || !browser.parentNode?.classList.contains("browserStack")) return;
    try {
      store ??= ChromeUtils.importESModule("resource:///modules/SkeuHome.sys.mjs");
    } catch { return; } // A partial checkout still has Firefox's native new tab.
    current = pages.get(browser) || createPage(browser);
    pages.set(browser, current);
    current.attach();
  }
  function preferenceChanged() {
    for (const browser of pages.keys()) if (!eligible(browser)) forget(browser);
    sync();
  }
  const progress = {
    onLocationChange(browser, webProgress) {
      if (!webProgress.isTopLevel) return;
      if (!eligible(browser)) forget(browser);
      if (browser === gBrowser.selectedBrowser) sync();
    },
  };
  const tabClose = event => forget(event.target.linkedBrowser);
  const visibility = () => current?.visibility();
  gBrowser.addTabsProgressListener(progress);
  gBrowser.tabContainer.addEventListener("TabSelect", sync);
  gBrowser.tabContainer.addEventListener("TabClose", tabClose);
  Services.obs.addObserver(preferenceChanged, "newtab-url-changed");
  Services.prefs.addObserver(enabledPref, preferenceChanged);
  document.addEventListener("visibilitychange", visibility);
  window.addEventListener("sizemodechange", visibility);
  window.addEventListener("unload", () => {
    stopped = true;
    gBrowser.removeTabsProgressListener(progress);
    gBrowser.tabContainer.removeEventListener("TabSelect", sync);
    gBrowser.tabContainer.removeEventListener("TabClose", tabClose);
    Services.obs.removeObserver(preferenceChanged, "newtab-url-changed");
    Services.prefs.removeObserver(enabledPref, preferenceChanged);
    document.removeEventListener("visibilitychange", visibility);
    window.removeEventListener("sizemodechange", visibility);
    for (const browser of pages.keys()) forget(browser);
  }, { once: true });
  sync();
}, { once: true });
