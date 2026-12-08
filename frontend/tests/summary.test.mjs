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

const { api } = await import("../lib/api.ts");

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

test("summary API client calls all five FastAPI summary endpoints with expected contracts", async () => {
  const sampleSummary = {
    id: 1,
    project_id: 42,
    version: 1,
    project_name: "CanopyFlow",
    purpose: "Coordinate team work",
    problem_solved: "Tracks dependencies",
    features: ["Tree view"],
    tech_stack: { languages: ["Python"], frameworks: ["FastAPI"], tools: ["Docker"] },
    work_by_role: { frontend: [], backend: [], ai_ml: [], security: [], devops: [] },
    uncertain_items: [],
    confidence: "high",
    confidence_reason: "Detailed README",
    created_at: "2026-12-01T00:00:00Z",
  };

  const getCalls = mockFetchOnce(200, sampleSummary);
  const fetched = await api.getReadmeSummary(42);
  assert.equal(getCalls[0].url, "http://localhost:8000/projects/42/summary");
  assert.equal(getCalls[0].init.method ?? "GET", "GET");
  assert.equal(fetched.project_name, "CanopyFlow");

  const patchCalls = mockFetchOnce(200, { ...sampleSummary, purpose: "Edited", edited_by_user: true });
  const patched = await api.updateSummary(42, { purpose: "Edited", edited_sections: { purpose: true } });
  assert.equal(patchCalls[0].url, "http://localhost:8000/projects/42/summary");
  assert.equal(patchCalls[0].init.method, "PATCH");
  assert.deepEqual(JSON.parse(patchCalls[0].init.body), {
    purpose: "Edited",
    edited_sections: { purpose: true },
  });
  assert.equal(patched.purpose, "Edited");

  const regenCalls = mockFetchOnce(200, { ...sampleSummary, version: 2 });
  const regenerated = await api.regenerateSummary(42, "Focus on API");
  assert.equal(regenCalls[0].url, "http://localhost:8000/projects/42/summary/regenerate");
  assert.equal(regenCalls[0].init.method, "POST");
  assert.deepEqual(JSON.parse(regenCalls[0].init.body), { notes: "Focus on API" });
  assert.equal(regenerated.version, 2);

  const versCalls = mockFetchOnce(200, [
    { version: 2, created_at: "2026-12-01T01:00:00Z", summary: { ...sampleSummary, version: 2 }, notes: "Focus on API" },
    { version: 1, created_at: "2026-12-01T00:00:00Z", summary: sampleSummary },
  ]);
  const versions = await api.getSummaryVersions(42);
  assert.equal(versCalls[0].url, "http://localhost:8000/projects/42/summary/versions");
  assert.equal(versions.length, 2);
  assert.equal(versions[0].version, 2);

  const confirmCalls = mockFetchOnce(200, {
    project_id: 42,
    summary_status: "confirmed",
    confirmed_by: "alice",
    confirmed_at: "2026-12-01T02:00:00Z",
  });
  const confirmed = await api.confirmSummary(42);
  assert.equal(confirmCalls[0].url, "http://localhost:8000/projects/42/summary/confirm");
  assert.equal(confirmCalls[0].init.method, "POST");
  assert.equal(confirmed.summary_status, "confirmed");
  assert.equal(confirmed.confirmed_by, "alice");
});

test("empty-README pasted description passes directly to regenerateSummary and clears empty state", async () => {
  const pasted = "FastAPI backend with React frontend.\n- Auth\n- Tree view";
  const regenCalls = mockFetchOnce(200, {
    id: 2,
    project_id: 42,
    version: 2,
    project_name: "CanopyFlow",
    purpose: "FastAPI backend with React frontend.",
    problem_solved: "Coordinates team work",
    features: ["Auth", "Tree view"],
    tech_stack: { languages: ["Python"], frameworks: ["FastAPI", "React"], tools: [] },
    work_by_role: { frontend: [], backend: [], ai_ml: [], security: [], devops: [] },
    uncertain_items: [],
    confidence: "high",
    confidence_reason: "Refined with pasted description",
    is_empty: false,
    created_at: "2026-12-01T01:00:00Z",
  });

  const updated = await api.regenerateSummary(42, pasted);
  assert.equal(regenCalls[0].url, "http://localhost:8000/projects/42/summary/regenerate");
  assert.equal(regenCalls[0].init.method, "POST");
  assert.deepEqual(JSON.parse(regenCalls[0].init.body), { notes: pasted });
  assert.equal(updated.is_empty, false);
  assert.equal(updated.version, 2);
});

test("approved plan links to summary page without triggering regeneration", () => {
  const planSource = fs.readFileSync(
    path.join(frontendRoot, "app", "projects", "[id]", "plan", "page.tsx"),
    "utf8"
  );
  const summarySource = fs.readFileSync(
    path.join(frontendRoot, "app", "projects", "[id]", "summary", "page.tsx"),
    "utf8"
  );

  assert.match(planSource, /href=\{`\/projects\/\$\{projectId\}\/summary`\}/);
  assert.match(planSource, /View Project Summary/);
  assert.match(summarySource, /api\.getReadmeSummary\(projectId\)/);
  assert.match(summarySource, /redirect=\$\{encodeURIComponent\(`\/projects\/\$\{projectId\}\/summary`\)\}/);
  // Summary page renders Databases chip row and clear missing-section messages, and allows empty-notes GitHub re-read
  assert.match(summarySource, /summary\.tech_stack\.databases/);
  assert.match(summarySource, /No features were explicitly listed in the README\./);
  assert.match(summarySource, /No technologies were explicitly listed in the README\./);
  assert.match(summarySource, /No team roles or responsibilities were explicitly specified in the README\./);
  assert.match(summarySource, /disabled=\{reReading\}/);
});
