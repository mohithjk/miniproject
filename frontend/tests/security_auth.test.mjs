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

globalThis.window = {};
globalThis.sessionStorage = {
  getItem: (key) => (key === "codecanopy.access_token" ? "jwt-test-token" : null),
  setItem: () => {},
  removeItem: () => {},
};

const { isSafeInternalRedirect } = await import("../lib/safety.ts");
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

test("isSafeInternalRedirect allows relative app paths and rejects unsafe redirects", () => {
  assert.equal(isSafeInternalRedirect("/invite/token-123"), true);
  assert.equal(isSafeInternalRedirect("/dashboard?joined=true"), true);

  assert.equal(isSafeInternalRedirect("https://evil.example/phish"), false);
  assert.equal(isSafeInternalRedirect("//evil.example/phish"), false);
  assert.equal(isSafeInternalRedirect("/\\evil.example"), false);
  assert.equal(isSafeInternalRedirect("javascript:alert(1)"), false);
  assert.equal(isSafeInternalRedirect("invite/no-leading-slash"), false);
});

test("githubLoginUrl and exchangeGithubCode preserve safe redirect and state", async () => {
  const safeUrl = api.githubLoginUrl("student", "/invite/tok-123");
  const parsedSafe = new URL(safeUrl);
  assert.equal(parsedSafe.pathname, "/auth/github/login");
  assert.equal(parsedSafe.searchParams.get("role"), "student");
  assert.equal(parsedSafe.searchParams.get("redirect"), "/invite/tok-123");

  const unsafeUrl = api.githubLoginUrl("student", "https://evil.example");
  const parsedUnsafe = new URL(unsafeUrl);
  assert.equal(parsedUnsafe.searchParams.get("redirect"), null);

  const calls = mockFetchOnce(200, {
    access_token: "jwt-123",
    token_type: "bearer",
    user: { id: 1, github_id: 10, username: "alice", avatar_url: null },
    redirect_to: "/invite/tok-123",
    role: "student",
  });
  const res = await api.exchangeGithubCode("gh-code", "signed-state");
  assert.equal(calls[0].url, "http://localhost:8000/auth/github/callback?code=gh-code&state=signed-state");
  assert.equal(res.redirect_to, "/invite/tok-123");
  assert.equal(res.role, "student");
});

test("removeMember and updateNodeOwner match backend API contracts", async () => {
  const delCalls = mockFetchOnce(200, { success: true, status: "removed", user_id: 5, project_id: 2 });
  const delRes = await api.removeMember(2, 5);
  assert.equal(delCalls[0].url, "http://localhost:8000/projects/2/members/5");
  assert.equal(delCalls[0].init.method, "DELETE");
  assert.equal(delRes.success, true);

  const ownerCalls = mockFetchOnce(200, { status: "ok", node_id: 9, owner_id: 5 });
  const ownerRes = await api.updateNodeOwner(9, 5);
  assert.equal(ownerCalls[0].url, "http://localhost:8000/nodes/9/owner");
  assert.equal(ownerCalls[0].init.method, "PATCH");
  assert.deepEqual(JSON.parse(ownerCalls[0].init.body), { owner_id: 5 });
  assert.equal(ownerRes.owner_id, 5);

  const unassignCalls = mockFetchOnce(200, { status: "ok", node_id: 9, owner_id: null });
  const unassignRes = await api.updateNodeOwner(9, null);
  assert.deepEqual(JSON.parse(unassignCalls[0].init.body), { owner_id: null });
  assert.equal(unassignRes.owner_id, null);

  mockFetchOnce(400, { detail: "Target user is not a member of this project" });
  await assert.rejects(
    () => api.updateNodeOwner(9, 999),
    (err) => err instanceof ApiError && err.status === 400 && err.message.includes("not a member"),
  );
});
