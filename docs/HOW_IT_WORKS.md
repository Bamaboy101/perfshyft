# How PerfShyft decides

The details behind the [README](../README.md). Commands, MCP, chat apps and OMP setup are in [REFERENCE.md](REFERENCE.md).

## Steps

1. The connected LLM turns the conversation into a typed evaluation (`perfshyft schema`).
2. Hard gates remove languages that cannot run on the target, cannot be built on the build machine or a stated remote builder, lack a required library or feature, or cannot meet `max_package_mb`, `max_memory_mb` or `max_startup_ms`. Compatibility the data does not cover is `UNKNOWN`, never assumed. An iOS app without a builder that can upload to the App Store is not rejected: it is `NEEDS_CHECK`, because a cloud build service is needed.
3. The rest are scored with the component's priorities, ecosystem fit and maintainability. Scores are engineering judgement, not measurements.
4. A language with `UNKNOWN` compatibility is never chosen while a confirmed one passes. If nothing confirmed passes, the result is `NEEDS_CHECK` with the fact to verify.
5. Daily development is checked apart from final building. When the best scoring language cannot be developed day to day on the build machine and another that passes can, the best one that can is chosen; the higher scorer is shown as runner up with the reason. If none can, the best score is kept: `build_note` says daily development needs another machine when it is unsupported, and names a quick test to run first when it is only unconfirmed. A remote builder covers final building and signing only.
6. If the top two are within 5 percent, the language already in the project wins, then the one adding no new toolchain.
7. The accepted result goes to `perfshyft.decision.json`, a gate keeps new source files to it, and `audit` finds any that got around it.

A component also gets a `build_note` when, and only when, it needs something more: daily development on another machine or a quick test first, a required tool that is not installed or not confirmed on this macOS, a remote builder, or a real iPhone for testing. Flutter, the .NET SDK and the Android SDK are detected by presence; other tools come from the last `doctor` run.

## Kinds, languages and Rattle

Kinds: browser_ui, website, mobile_app, desktop_app, browser_extension, game, api_service, database_app, realtime_service, llm_agent, data_pipeline, compute_engine, model_training, model_inference, cli_or_helper, automation, embedded. Languages: Python, TypeScript, JavaScript, Go, Rust, C, C++, Zig, Swift, Kotlin, Java, C#, Dart, Elixir, Julia, PHP, Ruby, R, Mojo and Rattle.

Every decision reports Rattle ([anthropics/rattle](https://github.com/anthropics/rattle), also written Rettle): `SELECTED` (explicit experimental build, `linux_x64`, working toolchain, all gates pass), `READY_LATER` (it suits the part; information only, never changes the choice; when Rust won, keep that part a small isolated crate) or `NOT_SUITABLE` with the reason.

## Daily development

Each language and framework is `YES`, `UNSUPPORTED` or `UNKNOWN` on the build machine, from official sources recorded as `daily-*` entries in `limits.json`, with local test results where one was run. `perfshyft doctor --full` lists them. Anything a vendor does not state is `UNKNOWN`, which never beats a `YES`.

On an Intel Mac with macOS 12.7.6 (checked 2026-12-24): React Native with Expo works (tested with Node.js 22.24 and 24.21: install, iOS and Android dev bundles, production export; Node.js 24 is not officially supported there). Flutter and Dart do not start: they need macOS 14, and only macOS 15 and later are supported. iOS development with Xcode 26, .NET 10, Electron, Qt 6, Unity, Zig, Mojo and Swift 6 outside Apple targets (including current Vapor) are unsupported. Elixir, PHP, Ruby, GTK 4 and llama.cpp are unknown, so the decision names a quick test to run first. JAX, TensorFlow, ONNX Runtime and PyTorch work only with their last Intel Mac releases. Node.js 22 counts as supported on macOS 12 (owner decision; Node.js also drops systems their vendor no longer updates). An Expo app is tested on an iPhone with Expo Go from the App Store, without a paid Apple Developer subscription; a development build needs one.

A framework that ships native code or its own runtime has its own record; a library written only in its language uses the language's record.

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

## Data

- `perfshyft/data/languages.json`: scores, weights and compatibility, each score with a one line reason, sources and maturity. Change `data_version` when either data file changes.
- `perfshyft/data/limits.json`: version and platform limits, and the daily development records, each with a source and check date. Entries older than 90 days produce a stale warning.
- [ADDING_A_LANGUAGE.md](ADDING_A_LANGUAGE.md): what a new or updated language needs.
