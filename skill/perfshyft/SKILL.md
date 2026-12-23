---
name: perfshyft
description: Chooses the programming language before any code is written. Use when the user plans, designs or starts an app, website, system, tool, bot, model or new component, or says things like "let's build", "start coding", "create an app" or "what should I use". Not for bug fixes, text edits or questions unrelated to building.
---

# PerfShyft

PerfShyft picks the language for each new component, records it, and keeps the code to it. It runs locally and never calls a model or the network. Its scores are engineering judgement, not measurements.

Run it before suggesting a language and before the first source file of a new project or component. That includes scaffolding commands (`cargo new`, `npm create`, `go mod init`, `swift package init`), which the write gate cannot see.

## 1. Fill in the evaluation

Read the whole conversation first. Get the schema from MCP `perfshyft_schema` (it may be listed as `mcp__perfshyft_schema`) or `perfshyft schema`.

- Infer what you can and list every inference in `assumptions`.
- `build_machine`: copy it from `perfshyft_doctor` or `perfshyft doctor`. Add `remote_builders` only if the user has them.
- Ask one short question only when the target is unknown and would change the result.
- `required_libraries`: include a native library that does the heavy work (numpy, opencv, llama.cpp).
- `required_language`: only a language the user explicitly requires. `experimental`: only if they explicitly want an experimental build.
- Existing project: list its languages in `existing_languages`, evaluate only the new components, never propose a rewrite.
- No code needed (for example a purely visual design): `"components": []` returns NOT_NEEDED.

## 2. Decide

MCP `perfshyft_decide` with `{"evaluation": {...}}`, or `perfshyft decide evaluation.json`.

Show only this table, in your reply:

| Component | Language | Why | Rattle status |
|---|---|---|---|

State a USER_REQUIRED conflict or an UNKNOWN once, in "Why". Show full scores only if asked (`full: true` or `--full`). While planning, present it as a proposal.

## 3. Save and follow

When coding starts, save the decision and follow it without asking the user to pick a language. Write the evaluation to a temporary file, then:

```sh
perfshyft decide --full /tmp/perfshyft-evaluation.json | perfshyft save - --project <project root>
```

This writes `perfshyft.decision.json`. If a different decision already exists, `save` exits 2 with the difference: show it to the user and run again with `--approve` only after they agree. Outside a project folder, keep the decision in the reply and save nothing.

- Write each component only in its language, under its `path` in the decision.
- Rattle READY_LATER: write that part in Rust as a small, isolated crate with few dependencies and clear function contracts, so it can be ported later. The port is not automatic; do not say it is.
- If a write is blocked, use an allowed language. Never edit `perfshyft.decision.json` by hand.
- Decide again only if the target, the main operation or a required library changes.

## Chat apps without the CLI or MCP

Start the answer with **"Judgement, not checked by the PerfShyft engine."** Then:

- Browser interface: TypeScript. Model training: Python, on a cloud GPU. Compute engine: Rust, or Python when a mature native library already does the work.
- High concurrency service: Go or Rust. Small always running helper or CLI: Rust or Go. Native Mac app: Swift within that Mac's Xcode limit.
- Cross platform mobile app: TypeScript with React Native, or Dart with Flutter. Database app: TypeScript or Go. Automation: Python.
- Keep a language the user requires and state any serious conflict once. Keep an existing project's languages; never start a rewrite.
- Rattle (also written Rettle): x86-64 Linux only, a research preview its authors say not to use in production. For compute, systems or correctness critical parts report READY_LATER and use an isolated Rust crate; otherwise NOT_SUITABLE.
- Show the same table.
