# Adding or updating a language

A language enters PerfShyft only with evidence. PerfShyft never uses the network; you research offline sources yourself and record them.

## What is required

1. **Official sources.** Project or vendor documentation for platform support and versions (not blog posts or aggregators), each with the date you checked it.
2. **Platform support.** Every target it runs on, every target it cannot run on with the reason, and build hosts that cannot cross compile to a target. A target you cannot source stays out of both lists: PerfShyft reports it as `UNKNOWN` and never prefers it over a confirmed language.
3. **Maturity.** `stable`, `young` (pre 1.0 or a new 1.x) or `preview`, with a reason.
4. **Scores with reasons.** 0 to 5 for speed, memory, startup, package_size, correctness, development_speed, maintainability and concurrency, each with one line. They are engineering judgement; say nothing that sounds measured.
5. **Ecosystem fit** for every component kind: a score with a reason, or `{"no": reason}` when it is not practical.
6. **Tests.** Expected cases written before you tune scores: where the language should win (or, if it never should yet, where it passes every gate) and where it must be removed.

## Where it goes (`perfshyft/data/languages.json`)

```json
"mylang": {
  "name": "MyLang", "toolchain": "mylang", "extensions": [".my"],
  "maturity": ["young", "one line reason"],
  "sources": [{"url": "https://official.example/platforms", "checked": "2026-12-23"}],
  "footprint": {"native": [package_mb, idle_memory_mb, start_ms]},
  "scores": {"speed": [4, "reason"], "...": [3, "reason"]},
  "targets": {"yes": ["linux_x64"], "no": {"ios": "reason"}},
  "cross": {"linux_x64": {"macos": "no: needs a Linux builder"}},
  "runtime": {"linux": "MyLang 1.0"}
}
```

Also:

- add its `fit` entry (and any `scores` or `framework` overrides) to every kind;
- add it to the `libraries` and `features` it really supports; leave the rest out;
- `footprint` floors are optional; without them, components with size, memory or startup limits treat it as `UNKNOWN`;
- version or OS limits go to `perfshyft/data/limits.json` (`min_macos`, `macos_max`, `min_version`, `needs_xcode`), each with `source` and `checked`;
- a daily development record for its toolchain in the same file (`"daily": "<toolchain>"`, `label`, `systems`, `daily_macos` or `"no"`, plus `tested` for a real local test); leave `daily_macos` out when no official source states it, so it stays `UNKNOWN`, and then give a `quick_test` to run first. A framework that needs more than its language gets its own record and a `framework_daily` entry in `languages.json`;
- a tool test in `perfshyft/machine.py` (`TOOLS`) so `doctor` can verify an installed copy;
- change `data_version` in `languages.json`.

## Check

```sh
perfshyft validate-data
python3 -m unittest discover -s tests -t .
python3 -m perfshyft.chat   # regenerate the chat files from the data
```
