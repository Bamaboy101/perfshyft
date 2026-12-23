---
name: perfshyft
description: Chooses the programming language before any code is written. Use when the user plans, designs or starts an app, website, system, tool, bot, model or new component, or says things like "let's build", "start coding", "create an app" or "what should I use". Not for bug fixes, text edits or questions unrelated to building.
---

# PerfShyft

PerfShyft picks the language for each new component, records it, and keeps the code to it. It runs locally and never calls a model or the network. Its scores are engineering judgement, not measurements.

Run it before suggesting a language and before the first source file of a new project or component. That includes scaffolding commands (`cargo new`, `npm create`, `go mod init`, `swift package init`), which the write gate cannot see.

## 1. Fill in the evaluation

Read the whole conversation first. Get the fields from MCP `perfshyft_schema` (may be listed as `mcp__perfshyft_schema`) or `perfshyft schema`.

- Infer what you can and list every inference in `assumptions`.
- `build_machine`: copy `build_machine` from `perfshyft doctor` (it lists only toolchains that passed a real test). If MCP `perfshyft_doctor` says tools are untested, run `perfshyft doctor` in a terminal.
- `remote_builders`: only builders the user has, including a cloud build service stated with its macOS and Xcode versions. A remote builder covers final building and signing only, never daily development. An iOS app for the App Store needs a macOS builder with Xcode 26 or later.
- Set `max_package_mb`, `max_memory_mb`, `max_startup_ms` only when the user states a limit.
- Ask one short question only when the target is unknown and would change the result.
- `required_libraries`: include a native library that does the heavy work (numpy, opencv, llama.cpp).
- `required_language`: only a language the user explicitly requires. `experimental`: only if they explicitly want an experimental build.
- Existing project: list its languages in `existing_languages`, evaluate only the new components, never propose a rewrite.
- No code needed (for example a purely visual design): `"components": []` returns NOT_NEEDED.

**Never write the evaluation to a temporary file.** Pass it as an MCP argument or pipe it, writing any apostrophe inside a JSON string as `\u0027`:

```sh
printf '%s' '<evaluation JSON>' | perfshyft decide
```

## 2. Decide

MCP `perfshyft_decide` with `{"evaluation": {...}}`, or the pipe above.

Show only this table, in your reply:

| Component | Language | Why | Rattle status |
|---|---|---|---|

State a USER_REQUIRED conflict once, in "Why". Under the table, give each component's `build_note` if it has one (daily development on another machine or a quick test to run first, a missing or unconfirmed tool, or a remote builder). Show full scores only if asked (`full: true` or `--full`). While planning, present it as a proposal.

Daily development on the build machine is checked apart from final building: when the top scorer cannot be developed there, the choice is the best one that can, and the higher scorer is the runner up with the reason. Keep that reason in "Why".

- `NEEDS_CHECK`: no language is confirmed. Tell the user the fact to verify; write no code until it is settled. For an iOS app without a macOS builder, ask whether they will use a cloud build service, then decide again with it in `remote_builders`.
- `NO_LANGUAGE`: say why and what would fix it (a remote builder, a looser limit, another library).

## 3. Save and follow

When coding starts, save by piping the same evaluation, then follow the saved decision without asking the user to pick a language:

```sh
printf '%s' '<evaluation JSON>' | perfshyft save - --project <project root>
```

This recalculates and writes `perfshyft.decision.json`. If a different decision exists, `save` exits 2 with the difference: show it to the user and run again with `--approve` only after they agree. Outside a project folder, keep the decision in the reply and save nothing.

- Write each component only in its language, under its `path` in the decision.
- Rattle READY_LATER never changes the language. If Rust was chosen, follow its advice: a small, isolated crate with few dependencies and clear function contracts, so it can be ported later (the port is not automatic; do not say it is). Otherwise it is information only.
- If a write is blocked, use an allowed language. Never edit `perfshyft.decision.json` by hand.
- Decide again only if the target, the main operation or a required library changes.

## 4. Audit

After the first working version, and again before you call the work finished:

```sh
perfshyft audit --project <project root>
```

It lists source files in a language the decision does not allow, including files created from the terminal or eval code. Rewrite them in the allowed language; never leave the list unexplained.

## 5. Record the result

Once the project works, record it, giving only values you measured (leave the rest out):

```sh
perfshyft outcome --project <project root> --package-mb 1.2 --memory-mb 3 --startup-ms 12
```

If the language had to be changed later, add `--changed-from <first language> --reason <code>`. This is learning from past results, not training a model, and stores no names, paths or code.

## Chat apps without the CLI or MCP

Use the generated chat version of this skill (`dist/perfshyft-chat.skill` or `dist/perfshyft-chat.txt` in the PerfShyft folder). Without it, start the answer with **"Judgement, not checked by the PerfShyft engine."** Then: browser interface TypeScript; model training Python on a cloud GPU; compute engine Rust, or Python when a mature native library does the work; high concurrency service Go or Rust; small always running helper or CLI Rust or Go; native Mac app Swift within that Mac's Xcode; cross platform mobile TypeScript, using React Native with Expo (Dart with Flutter only if the build machine can run Flutter); database app TypeScript or Go; automation Python. Daily development must work on the build machine (if the vendor does not say it does, say it is not confirmed and name a quick test); a cloud build service covers only final building and signing, and an iOS app without a Mac with Xcode 26+ needs one. Keep a required or existing language. Rattle (also written Rettle) is x86-64 Linux only and a research preview not for production: report READY_LATER for critical compute parts without changing the language. Show the same table.
