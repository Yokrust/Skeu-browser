// This script runs in the browser window, never in the page being annotated.
window.addEventListener("load", function startNotebook() {
  const element = name => document.getElementById("skeu-" + name);
  const panel = element("panel");
  const toggle = element("toggle");
  if (!panel || !toggle || window.toolbar.visible === false) return;

  const privateWindow = PrivateBrowsingUtils.isWindowPrivate(window);
  const themePref = "skeu.appearance.material";
  const openPref = "skeu.notebook.open";
  const bledPref = "skeu.notebook.showBled";
  const note = element("note");
  const list = element("list");
  const material = element("theme");
  const trigger = element("material-trigger");
  const materials = element("materials");
  const bled = element("bled-toggle");
  let book;
  let key;
  let generation = 0;
  let selectedURI;
  let view = "page";
  let pinned = null;

  function applyTheme() {
    const restoreFocus = [material, trigger].includes(document.activeElement) || materials.contains(document.activeElement);
    const theme = Services.prefs.getStringPref(themePref, "aero") === "metro" ? "metro" : "aero";
    materials.hidePopover();
    document.documentElement.dataset.skeuTheme = theme;
    material.value = theme;
    trigger.textContent = material.selectedOptions[0].textContent;
    if (restoreFocus) (trigger.getClientRects().length ? trigger : material).focus();
  }

  // The select owns the available values and the v0.2 change event in both materials.
  for (const option of material.options) {
    const choice = document.createElementNS(material.namespaceURI, "button");
    choice.type = "button";
    choice.dataset.material = option.value;
    choice.textContent = option.textContent;
    choice.addEventListener("click", () => {
      materials.hidePopover();
      material.value = option.value;
      material.dispatchEvent(new Event("change", { bubbles: true }));
    });
    materials.insertBefore(choice, bled.parentElement);
  }
  materials.addEventListener("beforetoggle", event => {
    if (event.newState !== "open") return;
    const bounds = trigger.getBoundingClientRect();
    materials.style.right = Math.max(4, window.innerWidth - bounds.right) + "px";
    materials.style.bottom = window.innerHeight - bounds.top + 4 + "px";
    for (const choice of materials.querySelectorAll("button")) {
      const selected = choice.dataset.material === material.value;
      choice.setAttribute("aria-pressed", String(selected));
      choice.autofocus = selected;
    }
  });

  function status(message, saved = false) {
    const label = element("status");
    label.textContent = message;
    label.toggleAttribute("data-saved", saved);
  }

  function showView(name, url = null) {
    view = name;
    pinned = url;
    element("page").setAttribute("aria-pressed", String(view === "page"));
    element("index").setAttribute("aria-pressed", String(view === "index"));
    const catalog = view === "index" && !pinned;
    element("sheet").hidden = catalog;
    element("catalog").hidden = !catalog;
    element("visit").hidden = !pinned;
    render();
    // An index entry disappears when opened. Start reading at the note's heading.
    element(pinned ? "source" : view).focus();
  }

  async function renderIndex(request, refresh) {
    // While the index is open, keep its tab stops until the next list is ready.
    if (!refresh && !list.contains(document.activeElement)) {
      list.replaceChildren();
      element("empty").hidden = true;
    }
    const notes = await book.list();
    if (request !== generation) return;
    const entries = document.createDocumentFragment();
    const focused = list.contains(document.activeElement) ? document.activeElement : null;
    let nextFocus = element("index");
    for (const item of notes) {
      const li = document.createElementNS("http://www.w3.org/1999/xhtml", "li");
      const button = document.createElementNS(li.namespaceURI, "button");
      const title = document.createElementNS(li.namespaceURI, "strong");
      const preview = document.createElementNS(li.namespaceURI, "span");
      const address = document.createElementNS(li.namespaceURI, "small");
      const lines = item.excerpt.trim().split(/\n+/);
      title.textContent = lines.length > 1 ? lines.shift() : URL.parse(item.url)?.hostname;
      preview.textContent = lines.join(" ");
      button.type = "button";
      address.textContent = item.url;
      button.append(title, address, preview);
      button.dataset.url = item.url;
      button.addEventListener("click", () => showView("index", item.url));
      if (focused?.dataset.url === item.url) nextFocus = button;
      li.append(button);
      entries.append(li);
    }
    list.replaceChildren(entries);
    element("empty").hidden = notes.length > 0;
    if (notes.length) status(notes.length === 1 ? "1 nota guardada" : `${notes.length} notas guardadas`, true);
    if (focused) nextFocus.focus();
  }

  async function render({ refreshIndex = false } = {}) {
    const request = ++generation;
    key = null;
    element("retry").hidden = true;
    if (panel.hidden) return;
    note.value = "";
    note.disabled = true;
    status("");
    if (privateWindow) {
      element("source").textContent = "Ventana privada";
      element("address").textContent = "Abre una ventana normal para usar tus notas locales.";
      return;
    }
    try {
      book ??= ChromeUtils.importESModule("resource:///modules/SkeuNotebook.sys.mjs");
      if (view === "index" && !pinned) {
        await renderIndex(request, refreshIndex);
        return;
      }
      const url = pinned ?? book.pageKey(selectedURI);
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

  function setOpen(open) {
    if (!open) materials.hidePopover();
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    render();
  }

  function showPanel(open) {
    setOpen(open);
    if (!privateWindow) Services.prefs.setBoolPref(openPref, open);
    if (open) {
      element(view).focus();
    } else {
      // Firefox removes the toolbar button's temporary tabindex when it loses focus.
      if (!toggle.hasAttribute("tabindex")) {
        toggle.setAttribute("tabindex", "-1");
        toggle.addEventListener("blur", () => toggle.removeAttribute("tabindex"), { once: true });
      }
      toggle.focus();
    }
  }

  const onChanged = (_subject, _topic, url) => {
    if (url !== key) return;
    const request = generation;
    book.read(url).then(body => {
      if (request === generation && note.value !== body) note.value = body;
    }).catch(console.error);
    status("Guardando…");
  };
  const onSaved = (_subject, _topic, url) => {
    if (key === url) {
      element("retry").hidden = true;
      status(note.value ? "Guardada en este dispositivo" : "Nota eliminada", !!note.value);
    }
    if (!panel.hidden && view === "index" && !pinned) render({ refreshIndex: true });
  };
  const onError = (_subject, _topic, url) => {
    if (key === url) {
      status("No se pudo guardar la nota.");
      element("retry").hidden = false;
    }
  };

  note.addEventListener("input", () => { if (key) book.edit(key, note.value); });
  // ESR scrolls the anonymous editor independently of the textarea background.
  note.addEventListener("scroll", () => {
    note.style.setProperty("--rule-offset", `${-note.scrollTop}px`);
  }, { passive: true });
  element("retry").addEventListener("click", () => book.flush().catch(console.error));
  element("visit").addEventListener("click", () => {
    if (!key) return;
    const url = key;
    showView("page");
    openTrustedLinkIn(url, "tab", { triggeringPrincipal: Services.scriptSecurityManager.createNullPrincipal({}) });
  });
  for (const name of ["page", "index"]) {
    element(name).addEventListener("click", () => showView(name));
  }
  function plainKey(event, key) {
    return event.key === key && !event.defaultPrevented && !event.isComposing &&
      !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey;
  }
  toggle.addEventListener("command", () => showPanel(panel.hidden));
  toggle.addEventListener("keydown", event => {
    // On macOS this XUL button sends a command for Space but not Return.
    if (!plainKey(event, "Enter")) return;
    event.preventDefault();
    showPanel(panel.hidden);
  });
  element("close").addEventListener("click", () => showPanel(false));
  panel.addEventListener("keydown", event => {
    if (!plainKey(event, "Escape") || materials.matches(":popover-open")) return;
    event.preventDefault();
    event.stopPropagation();
    showPanel(false);
  });
  element("theme").addEventListener("change", () => Services.prefs.setStringPref(themePref, element("theme").value));
  Services.prefs.addObserver(themePref, applyTheme);
  applyTheme();
  function applyBled() {
    bled.checked = Services.prefs.getBoolPref(bledPref, false);
    panel.toggleAttribute("data-bled", bled.checked);
  }
  if (!privateWindow) {
    bled.addEventListener("change", () => Services.prefs.setBoolPref(bledPref, bled.checked));
    Services.prefs.addObserver(bledPref, applyBled);
    applyBled();
  }
  element("index").disabled = privateWindow;
  const stopTracking = !privateWindow && trackSelectedPage(gBrowser, uri => {
    if (uri === selectedURI) return;
    selectedURI = uri;
    if (!panel.hidden && view === "page") render();
  });
  const observers = [
    ["skeu-notebook-changed", onChanged],
    ["skeu-notebook-saved", onSaved],
    ["skeu-notebook-write-error", onError],
  ];
  if (!privateWindow) for (const [topic, listener] of observers) Services.obs.addObserver(listener, topic);
  window.addEventListener("unload", () => {
    ++generation;
    Services.prefs.removeObserver(themePref, applyTheme);
    if (!privateWindow) Services.prefs.removeObserver(bledPref, applyBled);
    if (!privateWindow) for (const [topic, listener] of observers) Services.obs.removeObserver(listener, topic);
    if (stopTracking) stopTracking();
    book?.flush().catch(console.error);
  }, { once: true });
  // Restoring a window's preference must leave its initial focus with Firefox.
  setOpen(!privateWindow && Services.prefs.getBoolPref(openPref, true));

  function trackSelectedPage(tabs, onLocation) {
    const selected = () => onLocation(tabs.currentURI.spec);
    const progress = {
      onLocationChange(browser, webProgress) {
        if (browser === tabs.selectedBrowser && webProgress.isTopLevel) selected();
      },
    };
    tabs.tabContainer.addEventListener("TabSelect", selected);
    tabs.addTabsProgressListener(progress);
    selected();
    return () => {
      tabs.tabContainer.removeEventListener("TabSelect", selected);
      tabs.removeTabsProgressListener(progress);
    };
  }
}, { once: true });
