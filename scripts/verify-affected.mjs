#!/usr/bin/env node
// Focused verification for changed files in this repository.
//
// Every changed path maps to a small, named check, or the run fails with
// "unmapped path". It never falls back to the whole pytest suite.
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const usage = `Usage: npm run verify:affected -- [options]

Options:
  --files <path...>   Verify these paths instead of reading git changes.
  --base <ref>        Git base ref for changed-file discovery (default: main).
  --plan              Print the selected commands without running them.
  --tail <n>          Lines of a failing log to print (default: 80).
  --help              Show this help.
`;

function fail(message, code = 2) {
  console.error(`verify:affected: ${message}`);
  process.exit(code);
}

function parseArgs(argv) {
  const opts = {
    files: [],
    explicitFiles: false,
    base: "main",
    plan: false,
    tail: 80,
  };
  // npm/pnpm shims can forward the literal "--" separator; ignore it.
  const args = argv.filter((arg) => arg !== "--");
  for (let index = 0; index < args.length; index += 1) {
    const arg = args[index];
    if (arg === "--help" || arg === "-h") {
      opts.help = true;
    } else if (arg === "--plan" || arg === "--dry-run") {
      opts.plan = true;
    } else if (arg === "--files") {
      opts.explicitFiles = true;
      let cursor = index + 1;
      while (cursor < args.length && !args[cursor].startsWith("--")) {
        opts.files.push(args[cursor]);
        cursor += 1;
      }
      index = cursor - 1;
    } else if (arg === "--base" || arg === "--tail") {
      const value = args[index + 1];
      if (!value || value.startsWith("--")) fail(`${arg} requires a value`);
      if (arg === "--base") opts.base = value;
      else opts.tail = Number.parseInt(value, 10);
      index += 1;
    } else {
      fail(`unknown argument ${arg}\n\n${usage}`);
    }
  }
  if (!Number.isFinite(opts.tail) || opts.tail < 1) fail("--tail must be a positive integer");
  return opts;
}

function normalizedPath(value) {
  let candidate = String(value || "").trim();
  if (!candidate) return "";
  if (path.isAbsolute(candidate)) {
    const relative = path.relative(root, candidate);
    if (relative.startsWith("..") || path.isAbsolute(relative)) return candidate.replaceAll("\\", "/");
    candidate = relative;
  }
  candidate = path.normalize(candidate).replaceAll("\\", "/");
  while (candidate.startsWith("./")) candidate = candidate.slice(2);
  return candidate;
}

function gitChangedPaths(base) {
  try {
    spawnSync("git", ["rev-parse", "--verify", base], { cwd: root, stdio: "ignore" });
  } catch {
    fail(`cannot resolve --base ${base}; pass --base <ref> or use --files`);
  }
  const result = new Set();
  const queries = [
    ["diff", "--name-only", "--diff-filter=ACMRTUXB", `${base}...HEAD`],
    ["diff", "--name-only", "--diff-filter=ACMRTUXB"],
    ["ls-files", "--others", "--exclude-standard"],
  ];
  for (const args of queries) {
    const proc = spawnSync("git", args, { cwd: root, encoding: "utf8" });
    if (proc.error) fail(`git ${args.join(" ")}: ${proc.error.message}`);
    for (const line of (proc.stdout || "").split("\n")) {
      const file = normalizedPath(line);
      if (file) result.add(file);
    }
  }
  return [...result].sort();
}

const typecheck = () => ({
  kind: "typecheck",
  argv: ["npm", "--prefix", "frontend", "exec", "--", "tsc", "-b"],
  why: "TypeScript source changed",
});

const frontendBuild = () => ({
  kind: "frontend-build",
  argv: ["npm", "--prefix", "frontend", "run", "build"],
  why: "frontend source or entry changed; the backend serves frontend/dist",
});

const selectionTest = () => ({
  kind: "selection-test",
  argv: ["node", "--test", "tests/test_frontend_selection.mjs"],
  why: "selection partition contract changed",
});

function buildPlan(changedFiles) {
  const steps = [];
  const seen = new Set();
  const warnings = [];
  const unknown = [];
  let needTypecheck = false;
  let needBuild = false;

  const add = (step) => {
    const key = `${step.kind}\0${step.argv.join("\0")}`;
    if (seen.has(key)) return;
    seen.add(key);
    steps.push(step);
  };

  for (const file of changedFiles) {
    if (!file || file.startsWith("../")) {
      unknown.push(file || "(empty)");
      continue;
    }
    if (
      ["package.json", "package-lock.json", "pnpm-lock.yaml"].includes(file)
    ) {
      warnings.push(`${file}: dependency manifest changed; rerun npm install if needed`);
      needTypecheck = true;
      needBuild = true;
      continue;
    }
    if (/^(README|CHANGELOG|AGENTS|LICENSE).*\.md$/i.test(file) || file.startsWith("docs/")) {
      continue;
    }
    if (file === "scripts/verify-affected.mjs") {
      add({
        kind: "syntax",
        argv: ["node", "--check", file],
        why: "verifier script changed",
      });
      continue;
    }
    if (file.startsWith("frontend/src/") || file === "frontend/index.html") {
      needTypecheck = true;
      needBuild = true;
      continue;
    }
    if (file.startsWith("frontend/tsconfig") || file === "frontend/vite.config.ts" || file === "frontend/package.json") {
      needTypecheck = true;
      needBuild = true;
      continue;
    }
    if (file === "tests/test_frontend_selection.mjs" || file === "frontend/src/utils/selection.ts") {
      add(selectionTest());
      if (file === "frontend/src/utils/selection.ts") {
        needTypecheck = true;
        needBuild = true;
      }
      continue;
    }
    if (file.startsWith("tests/") || file.startsWith("ldp/") || file.startsWith("backend/")) {
      add({
        kind: "pytest-collect",
        argv: [".venv/bin/python", "-m", "pytest", "--rootdir=tests", "--collect-only", "-q", "tests"],
        why: `python side changed: ${file}`,
      });
      continue;
    }
    unknown.push(file);
  }

  if (needTypecheck) add(typecheck());
  if (needBuild) add(frontendBuild());
  if (unknown.length) return { ok: false, steps, warnings, unknown, reason: "unmapped paths" };
  return { ok: true, steps, warnings, unknown: [], reason: "focused verification" };
}

const opts = parseArgs(process.argv.slice(2));
if (opts.help) {
  console.log(usage);
  process.exit(0);
}

const changedFiles = opts.explicitFiles ? opts.files.map(normalizedPath).filter(Boolean) : gitChangedPaths(opts.base);
const plan = buildPlan(changedFiles);

if (opts.plan) {
  console.log(`verify:affected ${plan.reason} (base ${opts.base})`);
  console.log(`changed: ${changedFiles.length}`);
  for (const file of changedFiles) console.log(`  ${file}`);
  for (const warning of plan.warnings) console.log(`warning: ${warning}`);
  for (const file of plan.unknown) console.log(`unknown: ${file}`);
  console.log("commands:");
  plan.steps.forEach((step, index) => {
    console.log(`  [${index + 1}/${plan.steps.length}] ${step.kind}: ${step.argv.join(" ")}`);
    console.log(`       why: ${step.why}`);
  });
  if (!plan.ok) fail(`unmapped changed path(s):\n  ${plan.unknown.join("\n  ")}`);
  process.exit(0);
}

console.log(`verify:affected: ${plan.steps.length} focused step(s)`);
for (const warning of plan.warnings) console.log(`warning: ${warning}`);

let completed = 0;
for (const [index, step] of plan.steps.entries()) {
  const display = step.argv.join(" ");
  const started = Date.now();
  const result = spawnSync(step.argv[0], step.argv.slice(1), {
    cwd: root,
    encoding: "utf8",
    env: { ...process.env, FORCE_COLOR: "0", NO_COLOR: "1", CI: "true" },
  });
  const seconds = ((Date.now() - started) / 1000).toFixed(1);
  const code = result.error ? 127 : (result.status ?? 1);
  if (code !== 0) {
    console.error(`FAIL [${index + 1}/${plan.steps.length}] ${step.kind}: ${display} (${seconds}s)`);
    console.error(`why: ${step.why}`);
    const lines = `${result.stdout || ""}${result.stderr || ""}`.trimEnd().split("\n");
    const tail = lines.slice(-opts.tail).join("\n");
    if (tail) console.error(`--- tail (${Math.min(lines.length, opts.tail)} lines) ---\n${tail}`);
    console.error("verify:affected: FAILED; the full suite was not started.");
    process.exit(code === 0 ? 1 : code);
  }
  completed += 1;
  console.log(`PASS [${index + 1}/${plan.steps.length}] ${step.kind}: ${display} (${seconds}s)`);
}

if (!plan.ok) fail(`unmapped changed path(s):\n  ${plan.unknown.join("\n  ")}`);
console.log(`verify:affected: OK (${completed}/${plan.steps.length} steps)`);
