"""Phase 2 decision rules: Rattle advice, UNKNOWN, limits, builders, iOS, broken tools and past results."""

import datetime as dt
import unittest

from perfshyft.engine import decide, summarize
from perfshyft.schema import EvaluationError

from .cases import CASES, FOUR, LINUX, MACOS_CI, component, evaluation, priorities

TODAY = dt.date(2026, 12, 23)
BY_ID = {cid: ev for cid, ev, _expected, _why in CASES}
WATCHER = BY_ID["helper-mac-watcher"]
HERE = {"os": "macos", "os_version": "12.7.6", "arch": "x86_64", "broken": [], "unsupported": {}}


def run(ev, **kwargs):
    return decide(ev, today=TODAY, **kwargs)


def first(ev, **kwargs):
    return run(ev, **kwargs)["choices"][0]


class RequestedEvaluations(unittest.TestCase):
    def test_the_four_requested_evaluations(self):
        for cid, ev, expected in FOUR:
            result = run(ev)
            with self.subTest(cid):
                self.assertEqual(result["status"], "OK")
                self.assertEqual(len(result["choices"]), len(expected))
                for choice, allowed in zip(result["choices"], expected):
                    self.assertIn(choice["language_id"], allowed, choice["reason"])


class Rattle(unittest.TestCase):
    def test_ready_later_leaves_a_winner_that_is_not_rust(self):
        choice = first(BY_ID["correct-api-fastapi"])
        self.assertEqual(choice["rattle"]["status"], "READY_LATER")
        self.assertEqual((choice["language"], choice["clear_or_close"]), ("Python", "clear"))
        self.assertNotIn("advice", choice["rattle"])

    def test_advice_is_added_when_rust_wins(self):
        engine = first(next(ev for cid, ev, _ in FOUR if cid == "data-engine"))
        self.assertEqual((engine["language"], engine["rattle"]["status"]), ("Rust", "READY_LATER"))
        self.assertIn("will not be automatic", engine["rattle"]["advice"])

    def test_ready_later_never_overrides_the_scores(self):
        for cid, ev, _, _ in CASES:
            for choice in run(ev)["choices"]:
                if choice["rattle"]["status"] == "READY_LATER" and choice["clear_or_close"] == "clear":
                    with self.subTest(cid):
                        self.assertEqual(choice["language_id"], next(iter(choice["scores"])))


class Unknown(unittest.TestCase):
    def test_unknown_is_never_chosen_over_a_confirmed_language(self):
        for cid, ev, _, _ in CASES:
            for choice in run(ev)["choices"]:
                if choice["language_id"] not in (None, "rattle") and choice["clear_or_close"] != "USER_REQUIRED":
                    with self.subTest(cid):
                        self.assertEqual(choice["unknown"], [])

    def test_needs_check_names_the_fact_and_allows_no_source(self):
        ci = {**MACOS_CI}
        del ci["xcode_version"]
        result = run(evaluation(component("app", "mobile_app", "ios"), builders=[ci]))
        self.assertEqual(result["status"], "NEEDS_CHECK")
        facts = " ".join(result["choices"][0]["verify"][0]["facts"])
        self.assertIn("Xcode version is not stated", facts)
        self.assertEqual(result["allowed"], [])


class Limits(unittest.TestCase):
    def test_a_language_that_cannot_meet_a_limit_is_removed(self):
        choice = first(evaluation(component("tool", "cli_or_helper", "macos_x64",
                                            max_package_mb=5, max_startup_ms=20)))
        self.assertIn("cannot meet max_package_mb 5", choice["removed"]["python"])
        self.assertIn("cannot meet max_startup_ms 20", choice["removed"]["typescript"])
        self.assertIn(choice["language_id"], {"rust", "go", "c", "cpp", "swift"})
        self.assertIn("looser size, memory or startup limits would bring back", first(evaluation(component(
            "bot", "automation", "macos_x64", max_memory_mb=5,
            priorities=priorities(1, 1, 1, 1, 1, 5))))["changes_if"])

    def test_limits_must_be_positive_numbers(self):
        for value in (0, -1, True, "5"):
            with self.subTest(value=value), self.assertRaises(EvaluationError):
                run(evaluation(component("a", "automation", "macos_x64", max_memory_mb=value)))


class Builders(unittest.TestCase):
    def test_remote_builders_belong_to_the_project(self):
        ev = evaluation(component("a", "automation", "macos_x64"))
        ev["project"]["build_machine"]["remote_builders"] = [LINUX]
        with self.assertRaises(EvaluationError) as caught:
            run(ev)
        self.assertIn("unknown field 'remote_builders'", str(caught.exception))

    def test_ios_needs_a_builder_with_a_current_xcode(self):
        for builders in ([], [LINUX]):
            result = run(evaluation(component("app", "mobile_app", "ios"), builders=builders))
            with self.subTest(builders=len(builders)):
                self.assertEqual(result["status"], "NO_LANGUAGE")
                self.assertIn("needs a remote macOS builder", result["choices"][0]["build_note"])
        result = run(evaluation(component("app", "mobile_app", "ios"), builders=[MACOS_CI]))
        self.assertEqual((result["status"], result["choices"][0]["language"]), ("OK", "Swift"))

    def test_mojo_never_runs_on_an_intel_mac(self):
        choice = first(evaluation(component("kernel", "compute_engine", "macos_x64")))
        self.assertIn("Apple silicon", choice["removed"]["mojo"])
        linux = first(evaluation(component("kernel", "compute_engine", "linux_x64"), builders=[LINUX]))
        self.assertNotIn("unknown", linux["scores"]["mojo"])


class BrokenTools(unittest.TestCase):
    def test_a_failed_local_toolchain_is_unavailable(self):
        result = run(WATCHER, local={**HERE, "broken": ["rust"]})
        self.assertIn("failed its test on this machine", result["choices"][0]["removed"]["rust"])
        self.assertEqual(result["choices"][0]["language"], "Go")
        self.assertEqual(result["broken_toolchains"], ["rust"])

    def test_another_build_machine_is_not_affected(self):
        result = run(WATCHER, local={**HERE, "os_version": "13.0", "broken": ["rust"]})
        self.assertEqual(result["choices"][0]["language"], "Rust")

    def test_an_unsupported_toolchain_is_allowed_with_a_build_note(self):
        choice = first(WATCHER, local={**HERE, "unsupported": {"rust": "rust 1.99.0"},
                                       "installed": {"rust": True}})
        self.assertEqual(choice["language"], "Rust")
        self.assertEqual(choice["build_note"], "not confirmed on macOS 12.7.6: rust 1.99.0 (WORKS_UNSUPPORTED)")


BOOKING = next(ev for cid, ev, _ in FOUR if cid == "mobile-booking")
# This Mac for the booking app: Go newer than macOS 12 supports, no Flutter, JDK or Android SDK.
NO_SDKS = {**HERE, "unsupported": {"go": "go 1.27.5"},
           "installed": {"go": True, "jvm": False, "flutter": False, "android-sdk": False}}


class BuildNotes(unittest.TestCase):
    def notes(self, ev, **kwargs) -> list:
        return [c.get("build_note") for c in summarize(run(ev, **kwargs))["components"]]

    def test_missing_tools_unconfirmed_macos_and_remote_builder_are_named(self):
        app, api = self.notes(BOOKING, local=NO_SDKS)
        for part in ("not installed: Flutter, JDK, Android SDK", "not confirmed on macOS 12.7.6: Flutter (needs "
                     "macOS 15+), JDK (needs macOS 13+)", "build iOS and Android on the remote macOS builder"):
            self.assertIn(part, app)
        self.assertEqual(api, "not confirmed on macOS 12.7.6: go 1.27.5 (WORKS_UNSUPPORTED)")

    def test_a_missing_tool_names_the_last_version_for_this_macos(self):
        api = self.notes(BOOKING, local={**HERE, "installed": {"go": False}})[1]
        self.assertEqual(api, "not installed: Go 1.26")

    def test_no_note_when_nothing_is_needed(self):
        self.assertEqual(self.notes(WATCHER, local={**HERE, "installed": {"rust": True}}), [None])
        ready = {**MACOS_CI, "toolchains": ["flutter", "java", "android-sdk", "go"]}
        booking = {**BOOKING, "project": {**BOOKING["project"], "build_machine": ready}}
        self.assertEqual(self.notes(booking), [None, None])

    def test_an_app_that_cannot_build_here_names_only_the_remote_builder(self):
        ios = evaluation(component("app", "mobile_app", "ios"), builders=[MACOS_CI])
        self.assertEqual(self.notes(ios, local=NO_SDKS),
                         ["build iOS on the remote macOS builder (iOS needs Xcode 26+)"])

    def test_rattle_builds_on_the_remote_linux_builder(self):
        selected = [choice for _, ev, _, _ in CASES for choice in run(ev)["choices"]
                    if choice["rattle"]["status"] == "SELECTED"]
        self.assertTrue(selected)
        for choice in selected:
            self.assertEqual(choice["build_note"], "build linux_x64 on the remote Linux builder")


def record(project: int, language: str = "rust", bad: bool = True, kind: str = "cli_or_helper",
           target: str = "macos_x64") -> dict:
    return {
        "id": f"p{project}", "kind": kind, "target": target, "language": language,
        "limits": {"package": "no" if bad else "yes", "memory": "no_limit", "startup": "no_limit"},
        "measured": {"package_mb": 2.0, "memory_mb": "unknown", "startup_ms": "unknown"},
        "changed": bad, "reason": "performance" if bad else "none",
    }


class PastResults(unittest.TestCase):
    def test_four_results_change_nothing_and_five_can(self):
        base = run(WATCHER)
        self.assertEqual(run(WATCHER, results=[record(i) for i in range(4)]), base)
        five = run(WATCHER, results=[record(i) for i in range(5)])
        before = base["choices"][0]["scores"]["rust"]["score"]
        after = five["choices"][0]["scores"]["rust"]["score"]
        self.assertLess(after, before)
        self.assertGreaterEqual(after, before * 0.95 - 0.05)
        self.assertEqual(base["choices"][0]["basis"], "rules only")
        self.assertEqual(five["choices"][0]["basis"], "adjusted by 5 results")

    def test_repeats_of_one_project_count_once(self):
        self.assertEqual(run(WATCHER, results=[record(1)] * 9), run(WATCHER))

    def test_only_the_same_kind_and_target_count(self):
        others = [record(i, kind="automation") for i in range(5)] + [record(i, target="linux_x64") for i in range(5)]
        self.assertEqual(run(WATCHER, results=others), run(WATCHER))

    def test_unmeasured_results_are_never_a_pass(self):
        unmeasured = [{**record(i, "go", bad=False),
                       "limits": {"package": "unknown", "memory": "no_limit", "startup": "no_limit"},
                       "measured": {"package_mb": "unknown", "memory_mb": "unknown", "startup_ms": "unknown"}}
                      for i in range(9)]
        self.assertEqual(run(WATCHER, results=unmeasured), run(WATCHER))

    def test_results_never_pass_a_hard_limit(self):
        ev = evaluation(component("tool", "cli_or_helper", "macos_x64", max_startup_ms=10))
        choice = first(ev, results=[record(i, "python", bad=False) for i in range(20)])
        self.assertIn("cannot meet max_startup_ms 10", choice["removed"]["python"])
        self.assertNotIn("python", choice["scores"])

    def test_same_inputs_same_decision_in_any_order(self):
        results = [record(i, "go", bad=False) for i in range(6)] + [record(i) for i in range(6, 9)]
        self.assertEqual(run(WATCHER, results=results), run(WATCHER, results=results[::-1]))


if __name__ == "__main__":
    unittest.main()
