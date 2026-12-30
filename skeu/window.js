// This script runs in the browser window, never in the page being annotated.
window.addEventListener("load", function startNotebook() {
  const element = name => document.getElementById("skeu-" + name);
  const panel = element("panel");
  const toggle = element("toggle");
  if (!panel || !toggle || window.toolbar.visible === false) return;

  const privateWindow = PrivateBrowsingUtils.isWindowPrivate(window);
  const themePref = "skeu.appearance.material";
  const openPref = "skeu.notebook.open";
  let book;
  let key;
  let generation = 0;
  let view = "page";
  let pinned = null;

  function applyTheme() {
    const theme = Services.prefs.getStringPref(themePref, "aero") === "metro" ? "metro" : "aero";
    document.documentElement.dataset.skeuTheme = theme;
    element("theme").value = theme;
  }

  function status(message) {
    element("status").textContent = message;
  }

  async function render() {
    const request = ++generation;
    key = null;
    element("retry").hidden = true;
    if (panel.hidden) return;
    const catalog = view === "index";
    element("page").setAttribute("aria-pressed", String(!catalog && !pinned));
    element("index").setAttribute("aria-pressed", String(catalog || !!pinned));
    element("sheet").hidden = catalog;
    element("catalog").hidden = !catalog;
    const note = element("note");
    note.value = "";
    note.disabled = true;
    status("");
    if (privateWindow) {
      element("source").textContent = "Ventana privada";
      element("address").textContent = "Abre una ventana normal para usar tus notas locales.";
      element("index").disabled = true;
      return;
    }
    try {
      book ??= ChromeUtils.importESModule("resource:///modules/SkeuNotebook.sys.mjs");
      if (catalog) {
        element("list").replaceChildren();
        element("empty").hidden = true;
        const notes = await book.list();
        if (request !== generation) return;
        for (const item of notes) {
          const li = document.createElementNS("http://www.w3.org/1999/xhtml", "li");
          const button = document.createElementNS(li.namespaceURI, "button");
          const address = document.createElementNS(li.namespaceURI, "small");
          button.type = "button";
          button.textContent = item.excerpt;
          address.textContent = item.url;
          button.append(address);
          button.addEventListener("click", () => {
            pinned = item.url;
            view = "page";
            render();
          });
          li.append(button);
          element("list").append(li);
        }
        element("empty").hidden = notes.length > 0;
        return;
      }
      const url = pinned ?? book.pageKey(gBrowser.currentURI.spec);
      element("visit").hidden = !pinned;
      element("source").textContent = url ? new URL(url).hostname : "Esta pestaña";
      element("address").textContent = url ?? "Abre una página web para escribir una nota.";
      if (!url) return;
      const body = await book.read(url);
      if (request !== generation) return;
      key = url;
      note.value = body;
      note.disabled = false;
      status(body ? "Nota local" : "");
    } catch (error) {
      console.error(error);
      if (request === generation) status("No se pudo abrir el cuaderno. Vuelve a intentarlo.");
    }
  }

  function show(open, remember = true) {
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    if (remember && !privateWindow) Services.prefs.setBoolPref(openPref, open);
    render();
    if (!open) toggle.focus();
  }
  function followPage() {
    if (!panel.hidden && view === "page" && !pinned) render();
  }
  const progress = { onLocationChange(browser) {
    if (browser === gBrowser.selectedBrowser) followPage();
  }};
  const note = element("note");
  const onChanged = (_subject, _topic, url) => {
    if (url !== key) return;
    const oldKey = key;
    const request = generation;
    book.read(url).then(body => {
      if (request === generation && oldKey === key && note.value !== body) note.value = body;
    }).catch(console.error);
    status("Guardando…");
  };
  const onSaved = (_subject, _topic, url) => {
    if (key === url) {
      element("retry").hidden = true;
      status(note.value ? "Guardada en este dispositivo" : "Nota eliminada");
    }
    if (!privateWindow && !panel.hidden && view === "index") render();
  };
  const onError = (_subject, _topic, url) => {
    if (key === url) {
      status("No se pudo guardar la nota.");
      element("retry").hidden = false;
    }
  };

  note.addEventListener("input", () => { if (key) book.edit(key, note.value); });
  element("retry").addEventListener("click", () => book.flush().catch(console.error));
  element("visit").addEventListener("click", () => {
    if (!key) return;
    const url = key;
    pinned = null;
    openTrustedLinkIn(url, "tab", { triggeringPrincipal: Services.scriptSecurityManager.createNullPrincipal({}) });
    followPage();
  });
  for (const tab of ["index", "page"]) {
    element(tab).addEventListener("click", () => { view = tab; pinned = null; render(); });
  }
  toggle.addEventListener("command", () => show(panel.hidden));
  element("close").addEventListener("click", () => show(false));
  element("theme").addEventListener("change", () => Services.prefs.setStringPref(themePref, element("theme").value));
  Services.prefs.addObserver(themePref, applyTheme);
  applyTheme();
  gBrowser.tabContainer.addEventListener("TabSelect", followPage);
  gBrowser.addTabsProgressListener(progress);
  const observers = [
    ["skeu-notebook-changed", onChanged],
    ["skeu-notebook-saved", onSaved],
    ["skeu-notebook-write-error", onError],
  ];
  if (!privateWindow) for (const [topic, listener] of observers) Services.obs.addObserver(listener, topic);
  window.addEventListener("unload", () => {
    Services.prefs.removeObserver(themePref, applyTheme);
    if (!privateWindow) for (const [topic, listener] of observers) Services.obs.removeObserver(listener, topic);
    gBrowser.tabContainer.removeEventListener("TabSelect", followPage);
    gBrowser.removeTabsProgressListener(progress);
    book?.flush().catch(console.error);
  }, { once: true });
  show(!privateWindow && Services.prefs.getBoolPref(openPref, true), false);
}, { once: true });
