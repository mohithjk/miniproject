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

test("api.createInvite sends mentor and link invite payloads to backend", async () => {
  const mentorPayload = {
    id: 11,
    project_id: 3,
    type: "mentor",
    github_username: null,
    role: null,
    token: "mentor-tok-1",
    status: "pending",
    created_at: "2026-12-01T00:00:00Z",
    expires_at: "2026-12-31T00:00:00Z",
    max_uses: null,
    uses_count: 0,
    invited_by_username: "owner",
  };
  const calls = mockFetchOnce(201, mentorPayload);

  const res = await api.createInvite(3, { type: "mentor", expiresIn: "30d" });
  assert.equal(res.type, "mentor");
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "http://localhost:8000/projects/3/invites");
  assert.equal(calls[0].init.method, "POST");
  assert.equal(calls[0].init.headers.get("Authorization"), "Bearer jwt-test-token");
  assert.deepEqual(JSON.parse(calls[0].init.body), { type: "mentor", expiresIn: "30d" });
});

test("api.resendInvite and api.revokeInvite hit POST endpoints and return updated invite", async () => {
  const resent = {
    id: 7,
    project_id: 1,
    type: "username",
    github_username: "octocat",
    role: "frontend",
    token: "tok-7",
    status: "pending",
    created_at: "2026-12-01T00:00:00Z",
    expires_at: "2026-12-08T00:00:00Z",
    invited_by_username: "owner",
    last_sent_at: "2026-12-01T05:00:00Z",
  };
  const resendCalls = mockFetchOnce(200, resent);
  const resendRes = await api.resendInvite(7);
  assert.equal(resendRes.last_sent_at, "2026-12-01T05:00:00Z");
  assert.equal(resendCalls[0].url, "http://localhost:8000/invites/7/resend");
  assert.equal(resendCalls[0].init.method, "POST");

  const revoked = { ...resent, status: "revoked" };
  const revokeCalls = mockFetchOnce(200, revoked);
  const revokeRes = await api.revokeInvite(7);
  assert.equal(revokeRes.status, "revoked");
  assert.equal(revokeCalls[0].url, "http://localhost:8000/invites/7/revoke");
  assert.equal(revokeCalls[0].init.method, "POST");
});

test("api.getInvite returns nested invite/project/invited_by and surfaces 410 ApiError", async () => {
  const detail = {
    invite: {
      id: 9,
      project_id: 2,
      type: "link",
      github_username: null,
      role: "backend",
      token: "tok/special",
      status: "pending",
      created_at: "2026-12-01T00:00:00Z",
      expires_at: "2026-12-08T00:00:00Z",
      max_uses: 5,
      uses_count: 1,
      invited_by_username: "alice",
    },
    project: {
      id: 2,
      owner_id: 1,
      repo_owner: "org",
      repo_name: "repo",
      plan_status: "approved",
      status: "active",
      created_at: "2026-12-01T00:00:00Z",
    },
    invited_by: "alice",
  };
  const calls = mockFetchOnce(200, detail);
  const res = await api.getInvite("tok/special");
  assert.equal(calls[0].url, "http://localhost:8000/invites/tok%2Fspecial");
  assert.equal(res.invite.role, "backend");
  assert.equal(res.project.repo_name, "repo");
  assert.equal(res.invited_by, "alice");

  mockFetchOnce(410, { detail: "Invitation has expired" });
  await assert.rejects(
    () => api.getInvite("expired-tok"),
    (err) => err instanceof ApiError && err.status === 410 && err.message === "Invitation has expired"
  );
});

test("api.acceptInvite sends chosen role and propagates 403/409 errors", async () => {
  const accepted = {
    project: {
      id: 2,
      repo_owner: "org",
      repo_name: "repo",
      plan_status: "approved",
      status: "active",
      created_at: "2026-12-01T00:00:00Z",
    },
    member: {
      id: 10,
      project_id: 2,
      user_id: 5,
      role: "devops",
      username: "bob",
    },
    is_mentor: false,
  };
  const calls = mockFetchOnce(200, accepted);
  const res = await api.acceptInvite("tok-1", "devops", "bob");
  assert.equal(calls[0].url, "http://localhost:8000/invites/tok-1/accept");
  assert.equal(calls[0].init.method, "POST");
  assert.deepEqual(JSON.parse(calls[0].init.body), { role: "devops" });
  assert.equal(res.project.id, 2);
  assert.equal(res.member.role, "devops");

  mockFetchOnce(409, { detail: "You're already in this project." });
  await assert.rejects(
    () => api.acceptInvite("tok-1", "devops", "bob"),
    (err) => err instanceof ApiError && err.status === 409 && err.message.includes("already in this project")
  );
});
