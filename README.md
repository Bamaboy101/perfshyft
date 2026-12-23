# PerfShyft

A language decision layer for coding LLMs. When you plan or start an app, system, tool, model or design, PerfShyft evaluates it before code is written, chooses the language for each component, records the decision and makes the coding agent follow it. It aims for the smallest, fastest and best performing result that is practical for the target.

It never calls an LLM, never uses the network, and needs no account or key. It is not a code optimiser, benchmark or translator. Python 3.12 or newer, standard library only.

## How it works

1. The connected LLM turns the conversation into a typed evaluation (`perfshyft schema`).
2. Hard gates remove languages that cannot run on the target, cannot be built on the build machine or a stated remote builder, lack a required library or feature, or cannot meet `max_package_mb`, `max_memory_mb` or `max_startup_ms`. Compatibility the data does not cover is `UNKNOWN`, never assumed. An iOS app without a builder that can upload to the App Store is not rejected: it is `NEEDS_CHECK`, because a cloud build service is needed.
3. The rest are scored with the component's priorities, ecosystem fit and maintainability. Scores are engineering judgement, not measurements.
4. A language with `UNKNOWN` compatibility is never chosen while a confirmed one passes. If nothing confirmed passes, the result is `NEEDS_CHECK` with the fact to verify.
5. Daily development is checked apart from final building. When the best scoring language cannot be developed day to day on the build machine and another that passes can, the best one that can is chosen; the higher scorer is shown as runner up with the reason. If none can, the best score is kept: `build_note` says daily development needs another machine when it is unsupported, and names a quick test to run first when it is only unconfirmed. A remote builder covers final building and signing only.
6. If the top two are within 5 percent, the language already in the project wins, then the one adding no new toolchain.
7. The accepted result goes to `perfshyft.decision.json`, a gate keeps new source files to it, and `audit` finds any that got around it.

A component also gets a `build_note` when, and only when, it needs something more: daily development on another machine or a quick test first, a required tool that is not installed or not confirmed on this macOS, a remote builder, or a real iPhone for testing. Flutter, the .NET SDK and the Android SDK are detected by presence; other tools come from the last `doctor` run.

## Daily development

Each language and framework is `YES`, `UNSUPPORTED` or `UNKNOWN` on the build machine, from official sources recorded as `daily-*` entries in `limits.json`, with local test results where one was run. `perfshyft doctor --full` lists them. Anything a vendor does not state is `UNKNOWN`, which never beats a `YES`.

On an Intel Mac with macOS 12.7.6 (checked 2026-12-24): React Native with Expo works (tested with Node.js 22.24 and 24.21: install, iOS and Android dev bundles, production export; Node.js 24 is not officially supported there). Flutter and Dart do not start: they need macOS 14, and only macOS 15 and later are supported. iOS development with Xcode 26, .NET 10, Electron, Qt 6, Unity, Zig, Mojo and Swift 6 outside Apple targets (including current Vapor) are unsupported. Elixir, PHP, Ruby, GTK 4 and llama.cpp are unknown, so the decision names a quick test to run first. JAX, TensorFlow, ONNX Runtime and PyTorch work only with their last Intel Mac releases. Node.js 22 counts as supported on macOS 12 (owner decision; Node.js also drops systems their vendor no longer updates). An Expo app is tested on an iPhone with Expo Go from the App Store, without a paid Apple Developer subscription; a development build needs one.

A framework that ships native code or its own runtime has its own record; a library written only in its language uses the language's record.

Kinds: browser_ui, website, mobile_app, desktop_app, browser_extension, game, api_service, database_app, realtime_service, llm_agent, data_pipeline, compute_engine, model_training, model_inference, cli_or_helper, automation, embedded. Languages: Python, TypeScript, JavaScript, Go, Rust, C, C++, Zig, Swift, Kotlin, Java, C#, Dart, Elixir, Julia, PHP, Ruby, R, Mojo and Rattle.

Every decision reports Rattle ([anthropics/rattle](https://github.com/anthropics/rattle), also written Rettle): `SELECTED` (explicit experimental build, `linux_x64`, working toolchain, all gates pass), `READY_LATER` (it suits the part; information only, never changes the choice; when Rust won, keep that part a small isolated crate) or `NOT_SUITABLE` with the reason.

## Command line

```sh
perfshyft schema [--full]                    # fields to fill in; --full: JSON Schema
perfshyft decide [--full] evaluation.json    # short result, writes nothing (also reads stdin)
printf '%s' "$EVALUATION" | perfshyft save - --project DIR   # recalculate and save
perfshyft show --project DIR
perfshyft gate --project DIR --file PATH     # allow or block one source file
perfshyft audit --project DIR                # source files in a language not allowed
perfshyft outcome --project DIR --package-mb 1 --memory-mb 3 --startup-ms 10
perfshyft outcomes show | reset
perfshyft off | on | status                  # off stops all blocking at once
perfshyft uninstall                          # remove only PerfShyft's OMP entries and launcher
perfshyft doctor [--full] [--retest]         # machine and tested tools
perfshyft validate-data
perfshyft mcp                                # MCP server on stdio
perfshyft call perfshyft_decide '{"evaluation": {...}}'
```

Output is compact JSON; `--text` prints tables. Exit 0: success or allowed. 2: blocked or not allowed. 1: error.

`save` always recalculates from the evaluation (a short `decide` result is rejected) and never replaces a different decision: it exits 2 with the difference, and `--approve` replaces it once the user agrees. It writes nothing in your home folder, `/tmp`, Desktop, Documents or Downloads. Source files already in a project that the decision does not cover stay editable.

## Installed tools

`doctor` reports, for each language tool, the installed version, whether upstream officially supports it on this macOS, and whether a small program compiles or runs with it here:

| Status | Meaning |
|---|---|
| `SUPPORTED` | officially supported and passes |
| `WORKS_UNSUPPORTED` | passes, but newer than the official line or support not confirmed (warning; decisions name it in `build_note`) |
| `FAILED` | installed but fails: treated as unavailable |
| `NOT_INSTALLED` | not found |

Officially supported copies are preferred. A command merely existing never counts. Test work, caches and temporary files stay in PerfShyft's `data/` folder.

## Past results

`outcome` records how a working project turned out: component kind, target, language, whether the limits were met, measured values, whether the language was later changed and a reason code, under a random id in that project's decision file. No names, paths, summaries or code; unmeasured values are `unknown`, never a pass. After 5 different projects of the same kind and target, scores move by at most 5 percent, never past a hard limit; decisions say `rules only` or `adjusted by N results`. This is learning from past results, not training a model.

## MCP

`perfshyft mcp` serves `perfshyft_schema`, `perfshyft_decide`, `perfshyft_check` and `perfshyft_doctor`. All are read only and stateless; they read no project files and log nothing. A generic client configuration (use the absolute path of your checkout):

```json
{
  "mcpServers": {
    "perfshyft": {"command": "/path/to/perfshyft/bin/perfshyft", "args": ["mcp"]}
  }
}
```

See [integrations/silvermint/CONTRACT.md](integrations/silvermint/CONTRACT.md) for a client contract.

## Chat apps

For chat apps without a shell or MCP: upload `dist/perfshyft-chat.skill` (a zip with `perfshyft/SKILL.md`), or paste `dist/perfshyft-chat.txt`. Both carry the evaluation, the limits, the language data and the Rattle rules, and label results as not checked by the engine. Regenerate after data changes with `python3 -m perfshyft.chat`.

## OMP

```sh
python3 integrations/omp/install.py
```

Installs the skill (`~/.omp/agent/skills/perfshyft/`), one MCP entry in `~/.omp/agent/mcp.json`, one hook (`~/.omp/agent/hooks/pre/perfshyft-gate.ts`) and the launcher link `~/.local/bin/perfshyft`, then tests the installed tools. Changed OMP files are backed up to `private/omp-backups/` first. `perfshyft off` stops blocking without touching OMP; `perfshyft uninstall` removes only these four entries.

The hook asks `perfshyft gate` before OMP's `write`, `edit` and `ast_edit` tools change a file:

- New empty project (no decision yet): the first source file is blocked until a decision exists. Existing projects are left alone.
- Project with a decision: source files in a language not allowed for their path are blocked with the reason. Documentation, configuration, data, SQL, Bash, HTML, CSS and files a chosen framework requires (such as `ios/` and `android/` in React Native or Flutter) are allowed.
- If PerfShyft fails or takes more than 2 seconds, the write is allowed with a warning.

Files created by shell commands (redirects, `cargo new`, `npm create`) or eval code are not intercepted; `perfshyft audit` finds them, and the skill runs it before work is called finished.

## Data

- `perfshyft/data/languages.json`: scores, weights and compatibility, each score with a one line reason, sources and maturity. Change `data_version` when either data file changes.
- `perfshyft/data/limits.json`: version and platform limits, and the daily development records, each with a source and check date. Entries older than 90 days produce a stale warning.
- [docs/ADDING_A_LANGUAGE.md](docs/ADDING_A_LANGUAGE.md): what a new or updated language needs.

## Tests

```sh
python3 -m unittest discover -s tests -t .
```

Tests keep their files under `private/`. Hook tests need Node 24+ or Bun and are skipped otherwise.

## License

MIT, copyright 2026 bamaboy101.
