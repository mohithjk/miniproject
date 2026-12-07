import assert from "node:assert/strict";
import fs from "node:fs";
import { registerHooks } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import ts from "typescript";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.startsWith("@/")) {
      const rel = specifier.slice(2);
      const candidates = [
        path.join(frontendRoot, `${rel}.ts`),
        path.join(frontendRoot, `${rel}.tsx`),
        path.join(frontendRoot, rel, "index.ts"),
      ];
      for (const candidate of candidates) {
        if (fs.existsSync(candidate)) {
          return nextResolve(pathToFileURL(candidate).href, context);
        }
      }
    }
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url.startsWith("file://") && (url.endsWith(".ts") || url.endsWith(".tsx"))) {
      const source = fs.readFileSync(fileURLToPath(url), "utf8");
      const { outputText } = ts.transpileModule(source, {
        compilerOptions: {
          module: ts.ModuleKind.ESNext,
          target: ts.ScriptTarget.ES2022,
          jsx: ts.JsxEmit.ReactJSX,
        },
        fileName: fileURLToPath(url),
      });
      return { format: "module", source: outputText, shortCircuit: true };
    }
    return nextLoad(url, context);
  },
});

const prevMockAtLoad = process.env.NEXT_PUBLIC_USE_MOCK;
process.env.NEXT_PUBLIC_USE_MOCK = "false";
const { saveSession, getAccessToken, getSessionUser, clearSession } = await import("../lib/session.ts");
const { getCurrentUser } = await import("../lib/auth.ts");
process.env.NEXT_PUBLIC_USE_MOCK = prevMockAtLoad;

function createMemoryStorage() {
  const store = new Map();
  return {
    getItem: (key) => (store.has(key) ? store.get(key) : null),
    setItem: (key, value) => store.set(key, String(value)),
    removeItem: (key) => store.delete(key),
    clear: () => store.clear(),
    key: (index) => Array.from(store.keys())[index] ?? null,
    get length() {
      return store.size;
    },
  };
}

function clearBrowserGlobals() {
  delete globalThis.window;
  delete globalThis.sessionStorage;
  delete globalThis.localStorage;
}

test("session helpers safely no-op and return null on the server (SSR)", () => {
  const prevMock = process.env.NEXT_PUBLIC_USE_MOCK;
  clearBrowserGlobals();
  try {
    process.env.NEXT_PUBLIC_USE_MOCK = "false";
    assert.equal(getAccessToken(), null);
    assert.equal(getSessionUser(), null);
    assert.doesNotThrow(() => saveSession("tok-1", { id: 1, github_id: 10, username: "octo", avatar_url: null }));
    assert.doesNotThrow(() => clearSession());

    // Even if mock flag is enabled during SSR, no localStorage/sessionStorage error occurs
    process.env.NEXT_PUBLIC_USE_MOCK = "true";
    assert.equal(getSessionUser(), null);
  } finally {
    process.env.NEXT_PUBLIC_USE_MOCK = prevMock;
  }
});

test("session helpers persist, read, validate, and clear browser storage", () => {
  const prevMock = process.env.NEXT_PUBLIC_USE_MOCK;
  const session = createMemoryStorage();
  const local = createMemoryStorage();
  globalThis.window = { sessionStorage: session, localStorage: local };
  globalThis.sessionStorage = session;
  globalThis.localStorage = local;

  try {
    process.env.NEXT_PUBLIC_USE_MOCK = "false";
    const user = { id: 7, github_id: 777, username: "alice", avatar_url: "https://example.com/a.png" };

    saveSession("jwt-abc", user);
    assert.equal(getAccessToken(), "jwt-abc");
    assert.deepEqual(getSessionUser(), user);

    // Corrupted user JSON clears session and returns null
    session.setItem("codecanopy.user", "{invalid-json");
    assert.equal(getSessionUser(), null);
    assert.equal(getAccessToken(), null);

    // clearSession removes mock user and tokens from both storages
    local.setItem("codecanopy.mock-user", JSON.stringify({ githubUsername: "demo-student" }));
    saveSession("jwt-def", user);
    clearSession();
    assert.equal(getAccessToken(), null);
    assert.equal(getSessionUser(), null);
    assert.equal(local.getItem("codecanopy.access_token"), null);
    assert.equal(local.getItem("codecanopy.user"), null);
    assert.equal(local.getItem("codecanopy.mock-user"), null);

    // Direct navigation / new tab with empty sessionStorage keeps authenticated user from localStorage
    saveSession("jwt-cross-tab", user);
    const freshTabSession = createMemoryStorage();
    globalThis.window = { sessionStorage: freshTabSession, localStorage: local };
    globalThis.sessionStorage = freshTabSession;
    assert.equal(getAccessToken(), "jwt-cross-tab");
    assert.deepEqual(getSessionUser(), user);
    assert.deepEqual(getCurrentUser(), {
      name: "alice",
      avatar: "https://example.com/a.png",
      githubUsername: "alice",
      role: "student",
    });

    // Without a bearer token, a leftover user record must not authenticate the session
    session.clear();
    freshTabSession.clear();
    local.clear();
    local.setItem("codecanopy.user", JSON.stringify(user));
    assert.equal(getSessionUser(), null);
    assert.equal(getCurrentUser(), null);
  } finally {
    process.env.NEXT_PUBLIC_USE_MOCK = prevMock;
    clearBrowserGlobals();
  }
});
