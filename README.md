# PerfShyft

PerfShyft chooses the right coding language before an AI writes the first line.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/map-dark.png">
  <img src="docs/images/map-light.png" alt="The six parts of PerfShyft and how they connect: connections to coding tools, language guard, decision maker, language rules, learning from results and chat app files">
</picture>

The picture shows the six parts of PerfShyft. Explore the [interactive map](docs/perfshyft-map.html): download the file and open it in a browser.

## What it does

1. Your AI tool describes the app: what it does, where it runs and what matters most.
2. PerfShyft removes languages that cannot do the job, then scores the rest.
3. The choice is saved in your project before any code is written.
4. In OMP, a new file in another language is blocked with the reason.

## A real example

In a live test, an AI coding agent was asked: "Let's build a small always running Mac helper that watches a folder and reports file changes."

This is the short decision PerfShyft gives for that helper:

| Part | Language | Runner up | Why | Rattle |
|---|---|---|---|---|
| `folderwatch` | Rust | Go | Rust scores highest for this CLI or helper: clap and small static binaries; strong on memory and correctness. | Not suitable: not a compute, systems or correctness critical component |

<details>
<summary>Full decision as JSON</summary>

```json
{
  "status": "OK",
  "components": [
    {
      "component": "folderwatch",
      "language": "Rust",
      "runtime": "Rust stable",
      "framework": "notify for file_watching",
      "runner_up": "Go",
      "clear_or_close": "clear",
      "reason": "Rust scores highest for this CLI or helper: clap and small static binaries; strong on memory and correctness.",
      "basis": "rules only",
      "rattle": {
        "status": "NOT_SUITABLE",
        "reason": "not a compute, systems or correctness critical component"
      },
      "assumptions": [
        "Runs on this Intel Mac with macOS 12; no Apple silicon build was asked for",
        "Runs in the background as a per-user launchd agent with no window or menu bar",
        "Reports each change as one text line in a log file; no desktop notifications",
        "Watches one folder and its subfolders, chosen at install time",
        "Low idle memory and not missing changes matter more than raw speed"
      ],
      "changes_if": "Go if correctness priority were 0 instead of 4."
    }
  ]
}
```

</details>

The agent then built the helper in Rust. Measured on the finished program:

| Measure | Result |
|---|---|
| Size | 0.55 MB |
| Time from launch until it was watching | 12 ms (middle of 7 runs) |
| Memory while idle | 2.2 MB |

This is one test on one Mac (Intel, macOS 12.7.6). It is not a benchmark.

## The two main flows

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/flow-decision-dark.svg">
  <img src="docs/images/flow-decision-light.svg" alt="Let's build an app, describe the app, remove what cannot work, score the rest, Rust chosen and saved, coding starts">
</picture>

A request to build an app gets a language decision before any code.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/flow-blocked-dark.svg">
  <img src="docs/images/flow-blocked-light.svg" alt="Agent writes report.py, the guard checks the saved choice, blocked because this project uses Rust, agent writes it in Rust">
</picture>

In OMP, a file in the wrong language is blocked and the agent is told which one to use.

## Quick start

You need Python 3.12 or newer (check with `python3 --version`). There is nothing else to install.

```sh
git clone https://github.com/Bamaboy101/perfshyft.git
cd perfshyft
./bin/perfshyft doctor
./bin/perfshyft schema
```

`doctor` tests the language tools on your computer. `schema` shows the form your AI fills in. Save the filled form as `evaluation.json`, then run:

```sh
./bin/perfshyft decide evaluation.json
```

### From OMP

```sh
python3 integrations/omp/install.py
```

This adds a skill, a server entry, a write guard and a command link to OMP, and backs up any file it changes. Start a new OMP session and say what you want to build. The skill asks PerfShyft before any code is written.

### From any MCP client

Add this to the client settings, with the full path of your copy:

```json
{
  "mcpServers": {
    "perfshyft": {"command": "/path/to/perfshyft/bin/perfshyft", "args": ["mcp"]}
  }
}
```

The client can ask for the form, a choice and a file check. It cannot block writes by itself.

### From the command line

```sh
mkdir ../my-app
./bin/perfshyft save evaluation.json --project ../my-app
./bin/perfshyft gate --project ../my-app --file app.py
./bin/perfshyft audit --project ../my-app
```

`save` writes the choice into the project. `gate` says whether one file is allowed. `audit` lists files in a language that is not allowed. All commands are in the [reference](docs/REFERENCE.md).

### From chat apps

Upload `dist/perfshyft-chat.skill`, or paste the text of `dist/perfshyft-chat.txt`. These apps follow a written copy of the method. The engine does not check them.

## Languages

Python, TypeScript, JavaScript, Go, Rust, C, C++, Zig, Swift, Kotlin, Java, C#, Dart, Elixir, Julia, PHP, Ruby, R, Mojo and Rattle.

[Rattle](https://github.com/anthropics/rattle) is a research preview from Anthropic. Its authors say it is not maintained, not security audited and not for production use. It builds only `x86_64` Linux programs. PerfShyft picks it only when you ask for an experimental build and every check passes. Otherwise it just reports whether Rattle would suit the part.

## How it decides

1. Hard limits first. A language is removed if it cannot run where you need it, cannot be built, lacks a library you need, or misses your size, memory or start time limit.
2. Then scores. The rest get points for what matters to you, for their libraries and for how easy they are to maintain.
3. A fact without a source is unknown, and an unknown language never beats a confirmed one.
4. It also checks that you can develop the choice on your own computer.

Scores are engineering judgement, not benchmarks. The full rules are in [how it decides](docs/HOW_IT_WORKS.md).

## Privacy

* It runs on your computer.
* No account and no key.
* No network use while it runs.
* Past results stay on your computer, without names or code.

## Honest limits

* The guard cannot stop every file. Files made through the terminal get past it. `audit` finds them afterwards.
* The guard works only in OMP. Other tools can ask, but nothing forces them.
* Chat apps cannot be forced to call it.
* If the check fails or takes more than 2 seconds, the file is allowed with a warning.
* Facts have dates. After 90 days PerfShyft warns that they may be stale.
* The example numbers come from one test on one Mac.

## Turning it off and uninstalling

```sh
./bin/perfshyft off
./bin/perfshyft status
./bin/perfshyft on
./bin/perfshyft uninstall
```

`off` stops all blocking at once and `on` turns it back on. `uninstall` removes only the four PerfShyft entries in OMP. Your projects and their decision files stay.

## Development and tests

```sh
python3 -m unittest discover -s tests -t .
python3 -m perfshyft.chat
./bin/perfshyft validate-data
```

The first command runs the tests. The second rebuilds the chat files after data changes. The third checks the data.

More: [adding a language](docs/ADDING_A_LANGUAGE.md) and [updating the map](docs/UPDATING_THE_MAP.md).

## Licence

MIT, see [LICENSE](LICENSE). Copyright 2026 bamaboy101.

Map made with [Floorplan](https://github.com/haydenschmitty/floorplan).
