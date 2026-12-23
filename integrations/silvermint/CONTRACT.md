# PerfShyft contract for Silvermint

## Launch

`perfshyft mcp` over stdio (newline delimited JSON-RPC 2.0). Without the launcher on `PATH`, run the file `bin/perfshyft` of a PerfShyft checkout with the argument `mcp`. Python 3.12+, no network, no key, no state between calls.

Handshake: `initialize` (protocol 2025-11-25, 2025-06-18, 2025-03-26 or 2024-11-05), `notifications/initialized`, then `tools/call`. Closing stdin ends the server.

## Tools

All read only: nothing is run or written. Exact schemas: [`tools.json`](tools.json) (the `tools/list` result) and [`evaluation.schema.json`](evaluation.schema.json) (`perfshyft_schema` with `full: true`).

| Tool | Arguments | Returns |
|---|---|---|
| `perfshyft_schema` | optional `full` | compact field template (under 3 KB); `full: true`: JSON Schema |
| `perfshyft_decide` | `evaluation`, optional `full` | short decision; `full: true` adds scores, removed languages, paths and allowed extensions |
| `perfshyft_check` | `decision` (full), `path` (project relative) | `{"allowed": bool, "reason": str}`; allows everything while PerfShyft is off |
| `perfshyft_doctor` | optional `full` | build machine and the last tool test results (`perfshyft doctor` runs the tests) |

The text of `content[0]` is compact JSON. Decisions report `basis` (`rules only` or `adjusted by N results`) and Rattle for every component; `READY_LATER` never changes the chosen language.

## Sample

Request [`sample_request.json`](sample_request.json), result [`sample_response.json`](sample_response.json) (real server output).

## Call points

1. **After planning.** Build the evaluation from the plan (`perfshyft_schema`), call `perfshyft_decide`, and show the short table (component, language, why, Rattle status) as a proposal, with each component's `build_note` under it when present (daily development needs another machine or a quick test first, a missing or unconfirmed tool, a remote builder, or an iPhone for testing).
2. **Before the first source file** of a new project or component. Persist the decision by piping the same evaluation to the CLI, `printf '%s' "$EVALUATION" | perfshyft save - --project <dir>` (it recalculates and writes the full result; a short decision is rejected), then check each new source path with `perfshyft_check` using the saved file. `save` exits 2 with a difference when a different decision exists; pass `--approve` only after the user agrees.

Before calling work finished, `perfshyft audit --project <dir>` lists source files in a language the decision does not allow. Once it works, `perfshyft outcome --project <dir>` records the result.

Decide again only if the target, the main operation or a required library changes.

## Status values

| `status` | Meaning |
|---|---|
| `OK` | every component has a confirmed language |
| `NOT_NEEDED` | no code component |
| `NEEDS_CHECK` | nothing confirmed passes for a component, such as an iOS app without a cloud build service: verify the facts in its `verify` list; write no code yet |
| `NO_LANGUAGE` | every language failed a gate: show the reasons; ask for a remote builder or a changed requirement |

## Errors

| Case | Signal | Handle |
|---|---|---|
| Bad evaluation or arguments | tool result `isError: true`, `{"error": ..., "problems": [...]}` | fix the named fields and call again |
| Short decision passed to `check` | `isError: true`, error asks for the full decision | pass the `full: true` result or the saved file |
| Unknown tool or bad params | JSON-RPC error `-32602` | client bug |
| Unsupported method | JSON-RPC error `-32601` | ignore the feature |
| Server missing, exits or exceeds 60 s | transport failure | report it and continue unchecked; never block unrelated work |

## Verify

```sh
python3 integrations/silvermint/test_client.py /path/to/perfshyft/bin/perfshyft mcp
```
