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

process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
process.env.NEXT_PUBLIC_USE_MOCK = "false";

function setToken(token) {
  globalThis.window = {};
  globalThis.sessionStorage = {
    getItem: (key) => (key === "codecanopy.access_token" ? token : null),
    setItem: () => {},
    removeItem: () => {},
  };
}

setToken("jwt-test-token");

const { api, ApiError } = await import("../lib/api.ts");

function mockFetchOnce(status, body) {
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push({ url, init });
    return {
      ok: status >= 200 && status < 300,
      status,
      json: async () => body,
    };
  };
  return calls;
}

test("notifications API lists unread items, marks read, and surfaces errors", async () => {
  setToken("jwt-test-token");

  const listCalls = mockFetchOnce(200, [
    {
      id: 12,
      user_id: 3,
      project_id: 1,
      message: "Node [n2] unlocked",
      node_id: 4,
      is_read: false,
      created_at: "2026-12-06T06:00:00Z",
    },
  ]);
  const items = await api.getNotifications();
  assert.equal(listCalls[0].url, "http://localhost:8000/notifications");
  assert.equal(listCalls[0].init.headers.get("Authorization"), "Bearer jwt-test-token");
  assert.equal(items.length, 1);
  assert.equal(items[0].is_read, false);

  const readCalls = mockFetchOnce(200, { ...items[0], is_read: true });
  const updated = await api.markNotificationRead(12);
  assert.equal(readCalls[0].url, "http://localhost:8000/notifications/12/read");
  assert.equal(readCalls[0].init.method, "POST");
  assert.equal(updated.is_read, true);

  mockFetchOnce(403, { detail: "Cannot update notifications belonging to another user" });
  await assert.rejects(
    () => api.markNotificationRead(99),
    (err) => err instanceof ApiError && err.status === 403,
  );
});

test("shared viewer API creates, reads unauthenticated, revokes, and handles 404", async () => {
  setToken("jwt-test-token");
  const createCalls = mockFetchOnce(201, {
    id: 5,
    project_id: 1,
    token: "share-tok-abc",
    revoked: false,
    created_at: "2026-12-06T06:00:00Z",
    share_url: "/view/share-tok-abc",
  });
  const created = await api.createShareLink(1);
  assert.equal(createCalls[0].url, "http://localhost:8000/projects/1/share");
  assert.equal(createCalls[0].init.method, "POST");
  assert.equal(created.token, "share-tok-abc");

  // Unauthenticated public viewer call sends no Authorization header
  setToken(null);
  const viewCalls = mockFetchOnce(200, {
    project: { id: 1, repo_owner: "org", repo_name: "repo", plan_status: "approved", status: "active" },
    nodes: [],
    edges: [],
  });
  const viewed = await api.getViewerTree("share-tok-abc");
  assert.equal(viewCalls[0].url, "http://localhost:8000/view/share-tok-abc");
  assert.equal(viewCalls[0].init.headers.get("Authorization"), null);
  assert.equal(viewed.project.repo_name, "repo");

  setToken("jwt-test-token");
  const revokeCalls = mockFetchOnce(200, { status: "revoked", project_id: 1, token: "share-tok-abc" });
  const revoked = await api.revokeShareLink(1, "share-tok-abc");
  assert.equal(revokeCalls[0].url, "http://localhost:8000/projects/1/share?token=share-tok-abc");
  assert.equal(revokeCalls[0].init.method, "DELETE");
  assert.equal(revoked.status, "revoked");

  setToken(null);
  mockFetchOnce(404, { detail: "Viewer link is invalid or has been revoked" });
  await assert.rejects(
    () => api.getViewerTree("share-tok-abc"),
    (err) => err instanceof ApiError && err.status === 404 && err.message.includes("revoked"),
  );
});
