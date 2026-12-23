// PerfShyft gate for OMP: before write or edit tools change a source file, ask `perfshyft gate`.
// Installed to <agent dir>/hooks/pre/perfshyft-gate.ts by integrations/omp/install.py.
// If PerfShyft fails or takes more than 2 seconds, the write is allowed with a warning.
// `perfshyft off` stops all blocking; `perfshyft uninstall` removes this file.
import { spawn } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@oh-my-pi/pi-coding-agent";

const TIMEOUT_MS = 2000;
const WRITERS: Record<string, true> = { write: true, edit: true, apply_patch: true, ast_edit: true };
const URL_SCHEME = /^[a-z][a-z0-9+.-]+:\/\//i;
const CONTAINER_ENTRY = /\.(zip|jar|war|ear|apk|tar|tgz|gz|zst|tzst|asar|db|sqlite|sqlite3):/i;

type Verdict = { status: "allowed" | "blocked" | "failed"; reason: string };

function unwrap(raw: string): string {
	let path = raw.trim();
	const tagged = /^\[(.*)#[0-9A-Fa-f]{4}\]$/.exec(path);
	if (tagged) path = tagged[1];
	if (path.startsWith('"') && path.endsWith('"')) path = path.slice(1, -1);
	return path === "~" || path.startsWith("~/") ? join(homedir(), path.slice(1)) : path;
}

/** Local files a write-style tool call would change. */
function targets(toolName: string, input: Record<string, unknown>): string[] {
	const found: string[] = [];
	if (typeof input.path === "string") found.push(input.path);
	if (Array.isArray(input.paths)) found.push(...input.paths.filter((p): p is string => typeof p === "string"));
	const patch = typeof input.input === "string" ? input.input : "";
	for (const m of patch.matchAll(/^(?:@@:open |\*\*\* (?:Add File|Update File|Move to): |MV )(.+)$/gm)) found.push(m[1]);
	for (const m of patch.matchAll(/^\[([^\]\n]+)#[0-9A-Fa-f]{4}\]\s*$/gm)) found.push(m[1]);
	return [...new Set(found.map(unwrap))].filter(
		p => p && !URL_SCHEME.test(p) && !CONTAINER_ENTRY.test(p) && !(toolName === "ast_edit" && /[*?{]/.test(p)),
	);
}

function gate(cwd: string, file: string): Promise<Verdict> {
	const bin = process.env.PERFSHYFT_BIN || join(homedir(), ".local", "bin", "perfshyft");
	const { promise, resolve } = Promise.withResolvers<Verdict>();
	let out = "";
	let err = "";
	const child = spawn(bin, ["gate", "--project", cwd, "--file", file], { stdio: ["ignore", "pipe", "pipe"] });
	const timer = setTimeout(() => {
		child.kill("SIGKILL");
		resolve({ status: "failed", reason: `no answer within ${TIMEOUT_MS / 1000} s` });
	}, TIMEOUT_MS);
	child.stdout.on("data", data => (out += data));
	child.stderr.on("data", data => (err += data));
	child.on("error", error => {
		clearTimeout(timer);
		resolve({ status: "failed", reason: error.message });
	});
	child.on("close", code => {
		clearTimeout(timer);
		let verdict: { allowed?: boolean; reason?: string; error?: string; warning?: boolean } = {};
		try {
			verdict = JSON.parse(out);
		} catch {}
		if (code === 2 && verdict.allowed === false) {
			resolve({ status: "blocked", reason: verdict.reason ?? "blocked by PerfShyft" });
		} else if (code === 0 && verdict.allowed === true && !verdict.warning) {
			resolve({ status: "allowed", reason: "" });
		} else if (code === 0 && verdict.warning) {
			resolve({ status: "failed", reason: verdict.reason ?? "not checked" });
		} else {
			resolve({ status: "failed", reason: verdict.error ?? (err.trim().split("\n").pop() || `exit ${code}`) });
		}
	});
	return promise;
}

export default function perfshyftGate(pi: ExtensionAPI) {
	const warn = (ctx: ExtensionContext, reason: string) => {
		const message = `PerfShyft gate failed, so this write was allowed unchecked: ${reason}`;
		pi.logger?.warn(message);
		if (ctx.hasUI) ctx.ui.notify(message, "warning");
		return { additionalContext: message };
	};

	pi.on("tool_call", async (event, ctx) => {
		if (!Object.hasOwn(WRITERS, event.toolName)) return;
		// A thrown handler would block the tool, so every failure must be caught here.
		try {
			// Checked together, so one tool call never waits more than the timeout.
			const files = targets(event.toolName, event.input as Record<string, unknown>);
			const verdicts = await Promise.all(files.map(file => gate(ctx.cwd, file)));
			const blocked = verdicts.filter(v => v.status === "blocked");
			if (blocked.length) return { block: true, reason: blocked.map(v => v.reason).join("\n") };
			const failed = verdicts.find(v => v.status === "failed");
			if (failed) return warn(ctx, failed.reason);
		} catch (error) {
			return warn(ctx, error instanceof Error ? error.message : String(error));
		}
	});
}
