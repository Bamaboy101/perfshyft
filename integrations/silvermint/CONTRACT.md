# PerfShyft contract for Silvermint

## Launch

`perfshyft mcp` over stdio (newline delimited JSON-RPC 2.0). Without the launcher on `PATH`, run the file `bin/perfshyft` of a PerfShyft checkout with the argument `mcp`. Python 3.10+, no network, no key, no state between calls.

Handshake: `initialize` (protocol 2025-11-25, 2025-06-18, 2025-03-26 or 2024-11-05), `notifications/initialized`, then `tools/call`. Closing stdin ends the server.

## Tools

All read only. Exact schemas: [`tools.json`](tools.json) (the `tools/list` result) and [`evaluation.schema.json`](evaluation.schema.json) (the `perfshyft_schema` result).

| Tool | Arguments | Returns |
|---|---|---|
| `perfshyft_schema` | none | evaluation JSON Schema |
| `perfshyft_decide` | `evaluation`, optional `full` | short decision; with `full: true` also scores, removed languages, paths and allowed extensions |
| `perfshyft_check` | `decision` (full), `path` (project relative) | `{"allowed": bool, "reason": str}` |
| `perfshyft_doctor` | none | build machine, installed tools, version limits |

The text of `content[0]` is compact JSON.

## Sample

Request [`sample_request.json`](sample_request.json), result [`sample_response.json`](sample_response.json) (real server output).

## Call points

1. **After planning.** Build the evaluation from the plan (`perfshyft_schema`), call `perfshyft_decide`, and show the short table (component, language, why, Rattle status) as a proposal. `status: "NOT_NEEDED"` means no code component.
2. **Before the first source file** of a new project or component. Call `perfshyft_decide` with `full: true`, persist it with the CLI (`perfshyft save - --project <dir>`, stdin is that result), then check each new source path with `perfshyft_check`. MCP tools never write. `save` exits 2 with a difference when a different decision exists; pass `--approve` only after the user agrees.

Decide again only if the target, the main operation or a required library changes.

## Errors

| Case | Signal | Handle |
|---|---|---|
| Bad evaluation or arguments | tool result `isError: true`, `{"error": ..., "problems": [...]}` | fix the named fields and call again |
| Compact decision passed to `check` | `isError: true`, error asks for the full decision | pass the `full: true` result or the saved file |
| Unknown tool or bad params | JSON-RPC error `-32602` | client bug |
| Unsupported method | JSON-RPC error `-32601` | ignore the feature |
| Server missing, exits or exceeds 60 s | transport failure | report it and continue unchecked; never block unrelated work |

`status: "NO_LANGUAGE"` means every language failed a gate for some component: show the reasons and ask for a remote builder or a changed requirement. `UNKNOWN` in a reason must be verified before coding.

## Verify

```sh
python3 integrations/silvermint/test_client.py /path/to/perfshyft/bin/perfshyft mcp
```
