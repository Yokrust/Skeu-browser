// One writer per profile. An edit stays in memory until SQLite confirms it.
import { Sqlite } from "resource://gre/modules/Sqlite.sys.mjs";
import { setTimeout, clearTimeout } from "resource://gre/modules/Timer.sys.mjs";

let connection;
let queued = Promise.resolve();
let timer;
const drafts = new Map();
export const DEFAULT_NOTEBOOK = "default";
export const changed = "skeu-notebook-changed";
export const saved = "skeu-notebook-saved";

async function openDatabase() {
  const db = await Sqlite.openConnection({ path: "skeu-notebook.sqlite" });
  try {
    await db.executeTransaction(async () => {
      const version = await db.getSchemaVersion();
      if (version === 2) return;
      if (version !== 0) throw new Error(`Unsupported notebook schema: ${version}`);

      // v0.1 left user_version at zero. An empty profile has no notes table.
      const legacy = await db.tableExists("notes");
      if (legacy) await db.execute("ALTER TABLE notes RENAME TO notes_v01");
      await db.execute(`CREATE TABLE notes (
        notebookId TEXT NOT NULL, url TEXT NOT NULL, body TEXT NOT NULL,
        modified INTEGER NOT NULL, PRIMARY KEY (notebookId, url)
      ) WITHOUT ROWID`);
      if (legacy) {
        await db.execute(`INSERT INTO notes (notebookId, url, body, modified)
          SELECT :notebookId, url, body, modified FROM notes_v01`, { notebookId: DEFAULT_NOTEBOOK });
        await db.execute("DROP TABLE notes_v01");
      }
      await db.setSchemaVersion(2);
    });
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

function checkNotebookId(notebookId) {
  if (typeof notebookId !== "string" || !notebookId.length || !notebookId.isWellFormed()) {
    throw new TypeError("Expected a non-empty notebook ID");
  }
}

// v0.1 listeners receive only default-notebook events and still get a bare URL.
export function observerTopic(topic, notebookId = DEFAULT_NOTEBOOK) {
  checkNotebookId(notebookId);
  return notebookId === DEFAULT_NOTEBOOK ? topic : `${topic}:${encodeURIComponent(notebookId)}`;
}

export async function read(url, notebookId = DEFAULT_NOTEBOOK) {
  checkNotebookId(notebookId);
  const key = JSON.stringify([notebookId, url]);
  if (drafts.has(key)) return drafts.get(key).body;
  const rows = await (await database()).execute(
    "SELECT body FROM notes WHERE notebookId = :notebookId AND url = :url", { notebookId, url });
  return drafts.get(key)?.body ?? rows[0]?.getResultByName("body") ?? "";
}

export function edit(url, body, notebookId = DEFAULT_NOTEBOOK) {
  if (!url || pageKey(url) !== url) throw new Error("Unsupported page");
  const topic = observerTopic(changed, notebookId);
  drafts.set(JSON.stringify([notebookId, url]), { notebookId, url, body, modified: Date.now() });
  Services.obs.notifyObservers(null, topic, url);
  clearTimeout(timer);
  timer = setTimeout(() => flush().catch(console.error), 220);
}

async function writeDrafts() {
  if (!drafts.size) return;
  const batch = [...drafts];
  try {
    const db = await database();
    await db.executeTransaction(async () => {
      for (const [, note] of batch) {
        if (note.body) {
          await db.executeCached(`INSERT OR REPLACE INTO notes (notebookId, url, body, modified)
            VALUES (:notebookId, :url, :body, :modified)`, note);
        } else {
          const { notebookId, url } = note;
          await db.executeCached("DELETE FROM notes WHERE notebookId = :notebookId AND url = :url", { notebookId, url });
        }
      }
    });
    for (const [key, note] of batch) {
      if (drafts.get(key) === note) {
        drafts.delete(key);
        Services.obs.notifyObservers(null, observerTopic(saved, note.notebookId), note.url);
      }
    }
  } catch (error) {
    for (const [, note] of batch) {
      Services.obs.notifyObservers(null, observerTopic("skeu-notebook-write-error", note.notebookId), note.url);
    }
    throw error;
  }
}

export function flush() {
  clearTimeout(timer);
  queued = queued.catch(() => {}).then(writeDrafts);
  return queued;
}

export async function list(notebookId = DEFAULT_NOTEBOOK) {
  checkNotebookId(notebookId);
  await flush();
  const rows = await (await database()).execute(`SELECT url, substr(body, 1, 100) AS excerpt
    FROM notes WHERE notebookId = :notebookId ORDER BY modified DESC, url`, { notebookId });
  return rows.map(row => ({ url: row.getResultByName("url"), excerpt: row.getResultByName("excerpt") }));
}

Sqlite.shutdown.addBlocker("Skeu: guardar el cuaderno", async () => {
  try {
    await flush();
  } finally {
    if (connection) await (await connection).close();
  }
});
