// One writer per profile. An edit stays in memory until SQLite confirms it.
import { Sqlite } from "resource://gre/modules/Sqlite.sys.mjs";
import { setTimeout, clearTimeout } from "resource://gre/modules/Timer.sys.mjs";

let connection;
let queued = Promise.resolve();
let timer;
const drafts = new Map();
export const changed = "skeu-notebook-changed";
export const saved = "skeu-notebook-saved";

async function openDatabase() {
  const db = await Sqlite.openConnection({ path: "skeu-notebook.sqlite" });
  try {
    await db.execute(`CREATE TABLE IF NOT EXISTS notes (
      url TEXT PRIMARY KEY, body TEXT NOT NULL, modified INTEGER NOT NULL
    )`);
    return db;
  } catch (error) {
    await db.close();
    throw error;
  }
}

function database() {
  return connection ??= openDatabase().catch(error => {
    connection = undefined;
    throw error;
  });
}

export function pageKey(spec) {
  try {
    const url = new URL(spec);
    if (["http:", "https:"].includes(url.protocol) && !url.username && !url.password) {
      return url.href;
    }
  } catch {}
  return null;
}

export async function read(url) {
  if (drafts.has(url)) return drafts.get(url).body;
  const rows = await (await database()).execute("SELECT body FROM notes WHERE url = :url", { url });
  return drafts.get(url)?.body ?? rows[0]?.getResultByName("body") ?? "";
}

export function edit(url, body) {
  if (pageKey(url) !== url) throw new Error("Unsupported page");
  drafts.set(url, { url, body, modified: Date.now() });
  Services.obs.notifyObservers(null, changed, url);
  clearTimeout(timer);
  timer = setTimeout(() => flush().catch(console.error), 220);
}

async function writeDrafts() {
  if (!drafts.size) return;
  const batch = [...drafts.values()];
  try {
    const db = await database();
    await db.executeTransaction(async () => {
      for (const note of batch) {
        if (note.body) {
          await db.executeCached("INSERT OR REPLACE INTO notes VALUES (:url, :body, :modified)", note);
        } else {
          await db.executeCached("DELETE FROM notes WHERE url = :url", { url: note.url });
        }
      }
    });
    for (const note of batch) {
      if (drafts.get(note.url) === note) {
        drafts.delete(note.url);
        Services.obs.notifyObservers(null, saved, note.url);
      }
    }
  } catch (error) {
    for (const note of batch) Services.obs.notifyObservers(null, "skeu-notebook-write-error", note.url);
    throw error;
  }
}

export function flush() {
  clearTimeout(timer);
  queued = queued.catch(() => {}).then(writeDrafts);
  return queued;
}

export async function list() {
  await flush();
  const rows = await (await database()).execute("SELECT url, substr(body, 1, 100) AS excerpt FROM notes ORDER BY modified DESC, url");
  return rows.map(row => ({ url: row.getResultByName("url"), excerpt: row.getResultByName("excerpt") }));
}

Sqlite.shutdown.addBlocker("Skeu: guardar el cuaderno", async () => {
  try {
    await flush();
  } finally {
    if (connection) await (await connection).close();
  }
});
