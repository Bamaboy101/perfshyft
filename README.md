# PerfShyft

A language decision layer for coding LLMs. When you plan or start an app, system, tool, model or design, PerfShyft evaluates it before code is written, chooses the language for each component, records the decision and makes the coding agent follow it. It aims for the smallest, fastest and best performing result that is practical for the target.

It never calls an LLM, never uses the network at run time, and needs no account or key. It is not a code optimiser, benchmark or translator. Python 3.10 or newer, standard library only.

## How it works

1. The connected LLM turns the conversation into a typed evaluation (`perfshyft schema`).
2. Hard gates remove languages that cannot run on the target, cannot be built on the build machine or a stated remote builder, or lack a required library or feature. Compatibility the data does not cover is `UNKNOWN`, never assumed.
3. The rest are scored with the component's priorities, ecosystem fit and maintainability. Scores are engineering judgement, not measurements.
4. If the top two are within 5 percent, the language already in the project wins, then the one adding no new toolchain.
5. The accepted result goes to `perfshyft.decision.json`, and a gate keeps new source files to it.

Every decision reports Rattle ([anthropics/rattle](https://github.com/anthropics/rattle), also written Rettle): `SELECTED` (explicit experimental build, `linux_x64`, working toolchain, all gates pass), `READY_LATER` (use a small isolated Rust crate now) or `NOT_SUITABLE` with the reason.

## Command line

```sh
perfshyft schema                                  # evaluation schema
perfshyft decide evaluation.json                  # short decision, writes nothing (also reads stdin)
perfshyft decide --full evaluation.json           # plus scores and removed languages
perfshyft save decision.json --project DIR        # save a --full decision (- reads stdin)
perfshyft show --project DIR
perfshyft gate --project DIR --file PATH          # allow or block one source file
perfshyft doctor                                  # machine, tools, limits
perfshyft mcp                                     # MCP server on stdio
perfshyft call perfshyft_decide '{"evaluation": {...}}'
```

Output is compact JSON; `--text` prints tables. Exit 0: success or allowed. 2: blocked. 1: error.

`save` never replaces a different decision: it exits 2 with the difference, and `--approve` replaces it once the user agrees. It writes nothing in your home folder, `/tmp`, Desktop, Documents or Downloads. Source files already in a project that the decision does not cover stay editable.

## MCP

`perfshyft mcp` serves `perfshyft_schema`, `perfshyft_decide`, `perfshyft_check` and `perfshyft_doctor`. All are read only and stateless; they read no project files and log nothing. See [integrations/silvermint/CONTRACT.md](integrations/silvermint/CONTRACT.md) for a client contract.

## OMP

```sh
python3 integrations/omp/install.py
```

Installs the skill (`~/.omp/agent/skills/perfshyft/`), one MCP entry in `~/.omp/agent/mcp.json`, one hook (`~/.omp/agent/hooks/pre/perfshyft-gate.ts`) and the launcher link `~/.local/bin/perfshyft`. Changed OMP files are backed up to `private/omp-backups/` first. To remove: delete those three files and the `perfshyft` entry from `mcp.json`.

The hook asks `perfshyft gate` before OMP's `write`, `edit` and `ast_edit` tools change a file:

- New empty project (no decision yet): the first source file is blocked until a decision exists. Existing projects are left alone.
- Project with a decision: source files in a language not allowed for their path are blocked with the reason. Documentation, configuration, data and SQL, Bash, HTML, CSS are always allowed.
- If PerfShyft fails, the write is allowed with a warning.

**Not covered:** files created by shell commands (redirects, `cargo new`, `npm create`) or written directly from eval code are not intercepted. The skill asks the agent to decide before scaffolding.

## Data

- `perfshyft/data/languages.json`: scores, weights and compatibility, each score with a one line reason. Change `data_version` when either data file changes.
- `perfshyft/data/limits.json`: version and platform limits, each with a source and check date. Entries older than 90 days produce a stale warning.

## Tests

```sh
python3 -m unittest discover -s tests -t .
```

Hook tests need Node 24+ or Bun and are skipped otherwise.

## License

MIT, copyright 2026 bamaboy101.
