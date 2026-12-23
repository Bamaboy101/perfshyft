// Runs the OMP hook against a fake extension API and prints what it returned.
// Usage: node hook_harness.mjs <hook.ts> <cwd> <toolName> <input JSON>
import { pathToFileURL } from "node:url";

const [hookPath, cwd, toolName, input] = process.argv.slice(2);
const handlers = [];
const warnings = [];
const pi = {
	on: (event, handler) => handlers.push([event, handler]),
	logger: { warn: message => warnings.push(String(message)) },
};
const hook = await import(pathToFileURL(hookPath).href);
hook.default(pi);
const ctx = { cwd, hasUI: true, ui: { notify: message => warnings.push(String(message)) } };
let result = null;
for (const [event, handler] of handlers) {
	if (event === "tool_call") result = (await handler({ type: "tool_call", toolName, input: JSON.parse(input) }, ctx)) ?? null;
}
process.stdout.write(JSON.stringify({ result, warnings }));
