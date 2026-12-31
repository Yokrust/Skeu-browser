// Local content of a single home card. The caller owns its settings and storage.
(() => {
  const titles = { clock: "Reloj", todo: "Pendientes", sticky: "Nota adhesiva" };

  function append(parent, tag, className) {
    const node = parent.ownerDocument.createElementNS("http://www.w3.org/1999/xhtml", tag);
    if (className) node.className = className;
    parent.append(node);
    return node;
  }

  function clock(container) {
    const win = container.ownerDocument.defaultView;
    const time = append(container, "time", "home-clock-time");
    const date = append(container, "time", "home-clock-date");
    let timer, hour12, hidden;
    let active = true;

    function refresh() {
      win.clearTimeout(timer);
      if (!active || hidden) return;
      const now = new win.Date();
      const options = { hour: "2-digit", minute: "2-digit", hourCycle: hour12 ? "h12" : "h23" };
      time.textContent = now.toLocaleTimeString(undefined, options);
      date.textContent = now.toLocaleDateString(undefined, { dateStyle: "long" });
      time.dateTime = date.dateTime = now.toISOString();
      timer = win.setTimeout(refresh, 60000 - (now.getTime() % 60000));
    }

    return {
      update(widget) {
        if (hour12 === widget.settings.hour12 && hidden === widget.hidden) return;
        hour12 = widget.settings.hour12;
        hidden = widget.hidden;
        refresh();
      },
      setActive(value) {
        if (active === value) return;
        active = value;
        refresh();
      },
      destroy() {
        active = false;
        win.clearTimeout(timer);
      },
    };
  }

  // Store notifications can arrive between keystrokes, including an echo of an
  // earlier edit. Keep optimistic content until its snapshot is acknowledged.
  function editable(initial, key, equal, render, onPatch) {
    let current = initial;
    let saved = initial;
    const pending = [];
    render(initial);
    return {
      get value() { return current; },
      receive(value) {
        const ack = pending.findIndex(edit => equal(edit.value, value));
        // A settings-only snapshot can still contain the value from before
        // a rapid edit-and-undo. It does not acknowledge those two edits.
        if (ack === 0 || (ack > 0 && !equal(saved, value))) pending.splice(0, ack + 1);
        saved = value;
        if (!pending.length && !equal(current, value)) {
          current = value;
          render(current);
        }
      },
      change(value) {
        if (equal(current, value)) return;
        current = value;
        const edit = { value };
        pending.push(edit);
        render(value);
        function rollback() {
          const index = pending.indexOf(edit);
          if (index < 0) return;
          pending.splice(index, 1);
          current = pending.length ? pending[pending.length - 1].value : saved;
          render(current);
        }
        try {
          onPatch({ data: { [key]: value } })?.catch?.(rollback);
        } catch (error) {
          rollback();
          throw error;
        }
      },
      destroy() { pending.length = 0; },
    };
  }

  function syncText(input, value, composing) {
    if (input === composing || input.value === value) return;
    if (input !== input.ownerDocument.activeElement) {
      input.value = value;
      return;
    }
    const { selectionStart, selectionEnd, selectionDirection, scrollTop, scrollLeft } = input;
    input.value = value;
    input.setSelectionRange(selectionStart, selectionEnd, selectionDirection);
    input.scrollTop = scrollTop;
    input.scrollLeft = scrollLeft;
  }

  // Listen on the persistent parent so a row can be removed without keeping
  // its input or its composition session alive.
  function textEvents(parent, signal, commit) {
    let composing = null;
    parent.addEventListener("compositionstart", e => { composing = e.target; }, { signal });
    parent.addEventListener("compositionend", e => {
      composing = null;
      commit(e.target);
    }, { signal });
    parent.addEventListener("input", e => {
      if (!e.isComposing && composing !== e.target) commit(e.target);
    }, { signal });
    return () => composing;
  }

  function sticky(container, widget, onPatch, signal) {
    const note = append(container, "textarea", "home-sticky-text");
    note.placeholder = "Escribe una nota…";
    note.dir = "auto";
    const composing = textEvents(note, signal, () => text.change(note.value));
    const text = editable(widget.data.text, "text", Object.is,
      value => syncText(note, value, composing()), onPatch);
    return {
      update(widget) {
        note.dataset.color = widget.settings.color ?? "cream";
        note.setAttribute("aria-label", widget.settings.title || titles.sticky);
        text.receive(widget.data.text);
      },
      destroy: text.destroy,
    };
  }

  function sameItems(a, b) {
    return a.length === b.length && a.every((item, index) => {
      const other = b[index];
      return item.id === other.id && item.done === other.done && item.text === other.text;
    });
  }

  function todo(container, widget, onPatch, signal) {
    const list = append(container, "ul", "home-todo-list");
    const form = append(container, "form", "home-todo-add");
    const draft = append(form, "input");
    draft.type = "text";
    draft.dir = "auto";
    draft.placeholder = "Nuevo pendiente";
    draft.setAttribute("aria-label", "Nuevo pendiente");
    const add = append(form, "button");
    add.type = "submit";
    add.textContent = "Añadir";
    const rows = new Map();

    function makeRow(id) {
      const row = append(list, "li");
      row.dataset.id = id;
      const check = append(row, "input");
      check.type = "checkbox";
      const field = append(row, "input");
      field.type = "text";
      field.dir = "auto";
      const remove = append(row, "button");
      remove.type = "button";
      remove.textContent = "×";
      return { row, check, field, remove };
    }

    function render(items) {
      const ids = new Set(items.map(item => item.id));
      for (const [id, { row }] of rows) {
        if (!ids.has(id)) {
          row.remove();
          rows.delete(id);
        }
      }
      const focused = list.ownerDocument.activeElement?.closest("li");
      items.forEach(({ id, text, done }, index) => {
        if (!rows.has(id)) rows.set(id, makeRow(id));
        const { row, check, field, remove } = rows.get(id);
        // Moving a focused row itself can interrupt Gecko's IME transaction.
        while (row === focused && list.children[index] !== row) {
          list.moveBefore(list.children[index], null);
        }
        if (row !== list.children[index]) list.moveBefore(row, list.children[index]);
        check.checked = done;
        check.setAttribute("aria-label", "Completado: " + text);
        field.setAttribute("aria-label", "Texto del pendiente " + (index + 1));
        remove.setAttribute("aria-label", "Borrar pendiente: " + text);
        syncText(field, text, composing());
      });
    }

    function edit(target, patch) {
      const id = target.closest("li").dataset.id;
      items.change(items.value.map(item => item.id === id ? { ...item, ...patch } : item));
    }

    const composing = textEvents(list, signal, input => {
      if (input.type === "text") edit(input, { text: input.value });
    });
    const items = editable(widget.data.items, "items", sameItems, render, onPatch);
    list.addEventListener("change", e => {
      if (e.target.type === "checkbox") edit(e.target, { done: e.target.checked });
    }, { signal });
    list.addEventListener("click", e => {
      if (e.target.type !== "button") return;
      const id = e.target.closest("li").dataset.id;
      const index = items.value.findIndex(item => item.id === id);
      items.change(items.value.filter(item => item.id !== id));
      const next = items.value[index] || items.value[index - 1];
      (next ? rows.get(next.id).field : draft).focus();
    }, { signal });
    form.addEventListener("submit", e => {
      e.preventDefault();
      if (!draft.value.trim()) return;
      const id = container.ownerDocument.defaultView.crypto.randomUUID();
      items.change([...items.value, { id, text: draft.value, done: false }]);
      draft.value = "";
      draft.focus();
    }, { signal });
    return { update(widget) { items.receive(widget.data.items); }, destroy: items.destroy };
  }

  function mount(container, widget, onPatch) {
    const title = append(container, "h2", "home-widget-title");
    const events = new AbortController();
    const { id, type } = widget;
    const create = { clock, sticky, todo }[type];
    const body = create(container, widget, onPatch, events.signal);
    function update(next) {
      if (events.signal.aborted || next.id !== id || next.type !== type) return;
      const label = next.settings.title || titles[type];
      if (title.textContent !== label) title.textContent = label;
      body.update(next);
    }
    update(widget);
    return {
      update,
      setActive(value) {
        if (!events.signal.aborted) body.setActive?.(value);
      },
      destroy() {
        if (events.signal.aborted) return;
        events.abort();
        body.destroy();
        container.replaceChildren();
      },
    };
  }

  window.SkeuHomeWidgets = { mount };
})();
