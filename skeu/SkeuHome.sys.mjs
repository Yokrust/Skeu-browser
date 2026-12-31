// Shared by normal browser windows in the parent process. Importing this module
// performs no profile I/O. The window controller calls load only in normal mode.
const types = ["clock", "todo", "sticky"];
const listeners = new Set();
let state;
let pending = Promise.resolve();
let stopping = false;

function check(condition, message) {
  if (!condition) throw new TypeError(message);
}

function record(object) {
  check(Object.prototype.toString.call(object) === "[object Object]", "Expected a plain object");
}

function fields(object, allowed, required = []) {
  record(object);
  check(Object.keys(object).every(key => allowed.includes(key)), "Unknown field");
  check(required.every(key => Object.hasOwn(object, key)), "Missing required field");
}

function id(value) {
  check(typeof value === "string" && value.trim().length, "Expected a nonempty ID");
}

function validateWidget(widget) {
  const keys = ["id", "type", "hidden", "settings", "data"];
  fields(widget, keys, keys);
  id(widget.id);
  const { type, hidden, settings, data } = widget;
  check(types.includes(type) && typeof hidden === "boolean", "Invalid widget");
  const settingsKeys = ["title"];
  if (type === "clock") settingsKeys.push("hour12");
  if (type === "sticky") settingsKeys.push("color");
  fields(settings, settingsKeys);
  if ("title" in settings) check(typeof settings.title === "string", "Invalid title");
  if ("hour12" in settings) check(typeof settings.hour12 === "boolean", "Invalid clock format");
  if ("color" in settings) check(["cream", "mint", "sky"].includes(settings.color), "Invalid sticky color");
  if (type === "sticky") {
    fields(data, ["text"], ["text"]);
    check(typeof data.text === "string", "Invalid sticky text");
  } else if (type === "todo") {
    fields(data, ["items"], ["items"]);
    check(Array.isArray(data.items), "Expected todo items");
    const seen = new Set();
    for (const item of data.items) {
      fields(item, ["id", "text", "done"], ["id", "text", "done"]);
      id(item.id);
      check(!seen.has(item.id) && typeof item.text === "string" && typeof item.done === "boolean",
        "Invalid or duplicate todo item");
      seen.add(item.id);
    }
  } else {
    fields(data, []);
  }
}

function validateState(value) {
  fields(value, ["version", "widgets"], ["version", "widgets"]);
  check(value.version === 1 && Array.isArray(value.widgets), "Invalid home layout");
  const seen = new Set();
  for (const widget of value.widgets) {
    validateWidget(widget);
    check(!seen.has(widget.id), "Duplicate widget ID");
    seen.add(widget.id);
  }
}

function newWidget(type) {
  check(types.includes(type), "Unknown widget type");
  const settings = { title: "" };
  let data = {};
  if (type === "clock") settings.hour12 = false;
  if (type === "sticky") {
    settings.color = "cream";
    data = { text: "" };
  }
  if (type === "todo") data = { items: [] };
  return { id: Services.uuid.generateUUID().toString(), type, hidden: false, settings, data };
}

function change(widgets, action) {
  if (action?.op === "add") {
    fields(action, ["op", "type"]);
    widgets.push(newWidget(action.type));
    return;
  }
  id(action?.id);
  const from = widgets.findIndex(widget => widget.id === action.id);
  check(from >= 0, "Unknown widget ID");
  const widget = widgets[from];
  switch (action.op) {
    case "move":
      fields(action, ["op", "id", "index"]);
      check(Number.isInteger(action.index) && action.index >= 0 && action.index < widgets.length,
        "Invalid final index");
      widgets.splice(from, 1);
      widgets.splice(action.index, 0, widget);
      break;
    case "patch": {
      fields(action, ["op", "id", "patch"]);
      const patch = action.patch;
      fields(patch, ["hidden", "settings", "data"]);
      if ("hidden" in patch) widget.hidden = patch.hidden;
      for (const key of ["settings", "data"]) {
        if (!(key in patch)) continue;
        // Validate the container before merging; spreading null silently succeeds.
        record(patch[key]);
        widget[key] = { ...widget[key], ...patch[key] };
      }
      validateWidget(widget);
      break;
    }
    case "remove":
      fields(action, ["op", "id"]);
      widgets.splice(from, 1);
      break;
    default:
      throw new TypeError("Unknown home action");
  }
}

function path() {
  return PathUtils.join(PathUtils.profileDir, "skeu-home.json");
}

function write(file, snapshot) {
  return IOUtils.writeJSON(file, snapshot, { tmpPath: file + ".tmp", flush: true });
}

// Only malformed data is recoverable here. Access errors and newer versions
// must reach the caller without replacing either copy.
async function read(file) {
  let bytes;
  try {
    bytes = await IOUtils.read(file);
  } catch (error) {
    if (error.name === "NotFoundError") return null;
    throw error;
  }
  try {
    const value = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    if (Number.isInteger(value?.version) && value.version > 1) {
      throw new Error("Unsupported home layout version: " + value.version);
    }
    validateState(value);
    return value;
  } catch (error) {
    if (!(error instanceof SyntaxError || error instanceof TypeError)) throw error;
    // Preserve the rejected bytes before attempting restoration.
    await IOUtils.move(file, file + ".corrupt-" + Services.uuid.generateUUID(), { noOverwrite: true });
    return null;
  }
}

async function initialize() {
  if (state) return;
  const file = path();
  let recovered = await read(file);
  if (!recovered) {
    recovered = await read(file + ".bak") ?? { version: 1, widgets: types.map(newWidget) };
    await write(file, recovered);
  }
  state = recovered;
}

function enqueue(operation) {
  if (stopping) throw new Error("Home store is shutting down");
  pending = pending.catch(() => {}).then(operation);
  return pending;
}

export async function load() {
  return enqueue(async () => {
    await initialize();
    return structuredClone(state);
  });
}

export async function apply(action) {
  // Capture the caller's values before yielding to a different window.
  const input = structuredClone(action);
  return enqueue(async () => {
    await initialize();
    const next = structuredClone(state);
    change(next.widgets, input);
    const file = path();
    await write(file + ".bak", state);
    await write(file, next);
    state = next;
    for (const listener of [...listeners]) {
      try {
        listener(structuredClone(state));
      } catch (error) {
        console.error(error);
      }
    }
    return structuredClone(state);
  });
}

export function subscribe(listener) {
  check(typeof listener === "function", "Expected a home listener");
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export async function flush() {
  await pending;
}

IOUtils.profileBeforeChange.addBlocker("Skeu: guardar la portada", () => {
  stopping = true;
  // Operations report their own errors; shutdown only needs to drain the writer.
  return pending.catch(() => {});
});
