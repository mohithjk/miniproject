import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const rootDir = path.resolve(__dirname, "..");
const backendDir = path.join(rootDir, "backend");
const frontendDir = path.join(rootDir, "frontend");
const isWindows = process.platform === "win32";

const COLORS = {
  reset: "\x1b[0m",
  cyan: "\x1b[36m",
  magenta: "\x1b[35m",
  yellow: "\x1b[33m",
  red: "\x1b[31m",
};

function resolveBackendPython() {
  const candidates = isWindows
    ? [path.join(backendDir, ".venv", "Scripts", "python.exe"), "python"]
    : [path.join(backendDir, ".venv", "bin", "python"), "python3", "python"];

  for (const candidate of candidates) {
    if (!candidate.includes(path.sep) || fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return isWindows ? "python" : "python3";
}

function resolveBackendCommand() {
  const venvUvicorn = isWindows
    ? path.join(backendDir, ".venv", "Scripts", "uvicorn.exe")
    : path.join(backendDir, ".venv", "bin", "uvicorn");

  const uvicornArgs = [
    "app.main:app",
    "--host",
    "0.0.0.0",
    "--port",
    "8000",
    "--reload",
  ];

  if (fs.existsSync(venvUvicorn)) {
    return { command: venvUvicorn, args: uvicornArgs };
  }

  return {
    command: resolveBackendPython(),
    args: ["-m", "uvicorn", ...uvicornArgs],
  };
}

function resolveFrontendCommand() {
  const localNext = isWindows
    ? path.join(frontendDir, "node_modules", ".bin", "next.cmd")
    : path.join(frontendDir, "node_modules", ".bin", "next");

  if (fs.existsSync(localNext)) {
    return { command: localNext, args: ["dev"] };
  }

  return {
    command: isWindows ? "npm.cmd" : "npm",
    args: ["run", "dev:frontend"],
  };
}

function resolveWorkerCommand() {
  return {
    command: resolveBackendPython(),
    args: ["-m", "app.worker"],
  };
}

function pipePrefixed(stream, prefix, target) {
  let buffer = "";
  stream.setEncoding("utf8");
  stream.on("data", (chunk) => {
    buffer += chunk;
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop() ?? "";
    for (const line of lines) {
      target.write(`${prefix} ${line}\n`);
    }
  });
  stream.on("end", () => {
    if (buffer.length > 0) {
      target.write(`${prefix} ${buffer}\n`);
      buffer = "";
    }
  });
}

function parseSelection(argv) {
  const onlyArg = argv.find((arg) => arg.startsWith("--only="));
  if (onlyArg) {
    const target = onlyArg.slice("--only=".length);
    if (!["backend", "frontend", "worker"].includes(target)) {
      console.error(`Unknown --only target: "${target}". Use backend, frontend, or worker.`);
      process.exit(1);
    }
    return [target];
  }

  const services = ["backend", "frontend"];
  if (argv.includes("--with-worker")) {
    services.push("worker");
  }
  return services;
}

const selectedServices = parseSelection(process.argv.slice(2));
const backendPythonPath = [backendDir, rootDir, process.env.PYTHONPATH]
  .filter(Boolean)
  .join(path.delimiter);

const SERVICE_CONFIG = {
  backend: {
    label: `${COLORS.cyan}[backend]${COLORS.reset}`,
    cwd: backendDir,
    env: { ...process.env, PYTHONUNBUFFERED: "1", PYTHONPATH: backendPythonPath },
    ...resolveBackendCommand(),
  },
  frontend: {
    label: `${COLORS.magenta}[frontend]${COLORS.reset}`,
    cwd: frontendDir,
    env: { ...process.env },
    ...resolveFrontendCommand(),
  },
  worker: {
    label: `${COLORS.yellow}[worker]${COLORS.reset}`,
    cwd: backendDir,
    env: { ...process.env, PYTHONUNBUFFERED: "1", PYTHONPATH: backendPythonPath },
    ...resolveWorkerCommand(),
  },
};

const children = new Map();
let shuttingDown = false;
let exitCode = 0;

function killChild(child, signal) {
  if (!child || child.killed || child.exitCode !== null || child.signalCode !== null) {
    return;
  }
  try {
    child.kill(signal);
  } catch (err) {
    if (err && err.code !== "ESRCH") {
      console.error(`${COLORS.red}[dev]${COLORS.reset} Failed to signal pid ${child.pid}: ${err.message}`);
    }
  }
}

function shutdown(reason, code = 0) {
  if (shuttingDown) {
    return;
  }
  shuttingDown = true;
  exitCode = code;

  if (reason) {
    process.stdout.write(`\n[dev] ${reason}. Stopping services...\n`);
  }

  for (const child of children.values()) {
    killChild(child, "SIGTERM");
  }

  const forceTimer = setTimeout(() => {
    for (const child of children.values()) {
      killChild(child, "SIGKILL");
    }
    process.exit(exitCode);
  }, 5000);
  forceTimer.unref();
}

process.on("SIGINT", () => shutdown("Received SIGINT", 0));
process.on("SIGTERM", () => shutdown("Received SIGTERM", 0));

for (const name of selectedServices) {
  const cfg = SERVICE_CONFIG[name];
  process.stdout.write(`${cfg.label} Starting: ${cfg.command} ${cfg.args.join(" ")}\n`);

  const child = spawn(cfg.command, cfg.args, {
    cwd: cfg.cwd,
    env: cfg.env,
    stdio: ["ignore", "pipe", "pipe"],
  });

  children.set(name, child);
  pipePrefixed(child.stdout, cfg.label, process.stdout);
  pipePrefixed(child.stderr, cfg.label, process.stderr);

  child.on("error", (err) => {
    process.stderr.write(`${cfg.label} Failed to start: ${err.message}\n`);
    shutdown(`${name} failed to start`, 1);
  });

  child.on("exit", (code, signal) => {
    children.delete(name);
    if (!shuttingDown) {
      const detail = signal ? `signal ${signal}` : `code ${code}`;
      process.stderr.write(`${cfg.label} Exited unexpectedly (${detail})\n`);
      shutdown(`${name} exited`, code ?? 1);
    }
    if (children.size === 0) {
      process.exit(exitCode);
    }
  });
}
