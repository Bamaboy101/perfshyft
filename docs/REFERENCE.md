# PerfShyft reference

Commands, connections and tests. How a choice is made is in [HOW_IT_WORKS.md](HOW_IT_WORKS.md).

## Command line

Run `./bin/perfshyft` from a checkout, or `perfshyft` once the OMP installer has linked it.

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

## MCP

`perfshyft mcp` serves `perfshyft_schema`, `perfshyft_decide`, `perfshyft_check` and `perfshyft_doctor`. All are read only and stateless; they read no project files and log nothing. A generic client configuration (use the absolute path of your checkout):

```json
{
  "mcpServers": {
    "perfshyft": {"command": "/path/to/perfshyft/bin/perfshyft", "args": ["mcp"]}
  }
}
```

See [integrations/silvermint/CONTRACT.md](../integrations/silvermint/CONTRACT.md) for a client contract.

## Chat apps

For chat apps without a shell or MCP: upload `dist/perfshyft-chat.skill` (a zip with `perfshyft/SKILL.md`), or paste `dist/perfshyft-chat.txt`. Both carry the evaluation, the limits, the language data and the Rattle rules, and label results as not checked by the engine. Regenerate after data changes with `python3 -m perfshyft.chat`.

## OMP

```sh
python3 integrations/omp/install.py
```

Installs the skill (`~/.omp/agent/skills/perfshyft/`), one MCP entry in `~/.omp/agent/mcp.json`, one hook (`~/.omp/agent/hooks/pre/perfshyft-gate.ts`) and the launcher link `~/.local/bin/perfshyft`, then tests the installed tools. Changed OMP files are backed up to `private/omp-backups/` first. `perfshyft off` stops blocking without touching OMP; `perfshyft uninstall` removes only these four entries.

The hook asks `perfshyft gate` before OMP's `write`, `edit`, `apply_patch` and `ast_edit` tools change a file:

- New empty project (no decision yet): the first source file is blocked until a decision exists. Existing projects are left alone.
- Project with a decision: source files in a language not allowed for their path are blocked with the reason. Documentation, configuration, data, SQL, Bash, HTML, CSS and files a chosen framework requires (such as `ios/` and `android/` in React Native or Flutter) are allowed.
- If PerfShyft fails or takes more than 2 seconds, the write is allowed with a warning.

Files created by shell commands (redirects, `cargo new`, `npm create`) or eval code are not intercepted; `perfshyft audit` finds them, and the skill runs it before work is called finished.

## Tests

```sh
python3 -m unittest discover -s tests -t .
```

Tests keep their files under `private/`. Hook tests need Node 24+ or Bun and are skipped otherwise.

## Project map

See [UPDATING_THE_MAP.md](UPDATING_THE_MAP.md) to refresh the map and its images.
