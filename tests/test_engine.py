import datetime as dt
import json
import re
import unittest

from perfshyft.engine import canonical_language, decide, load_data, summarize
from perfshyft.schema import KINDS, EvaluationError

from .cases import CASES, DESIGN_ONLY, LINUX, MAC, RATTLE_LINUX, component, evaluation, priorities

TODAY = dt.date(2026, 12, 23)
BY_ID = {cid: ev for cid, ev, _expected, _why in CASES}


def run(ev):
    return decide(ev, today=TODAY)


def first(ev):
    return run(ev)["choices"][0]


class ExpectedDirection(unittest.TestCase):
    def test_cases_cover_every_kind(self):
        self.assertGreaterEqual(len(CASES), 25)
        self.assertEqual({c["kind"] for _, ev, _, _ in CASES for c in ev["components"]}, set(KINDS))

    def test_expected_choices(self):
        for cid, ev, expected, why in CASES:
            with self.subTest(cid, why=why):
                choice = first(ev)
                scores = {k: v["score"] for k, v in list(choice["scores"].items())[:5]}
                self.assertIn(choice["language_id"], expected, f"{why}: scores {scores}")

    def test_every_kind_scores_every_language(self):
        data, _ = load_data()
        main = [lang for lang in data["languages"] if lang != "rattle"]
        for kind in KINDS:
            with self.subTest(kind):
                self.assertEqual(sorted(data["kinds"][kind]["fit"]), sorted(main))

    def test_same_input_same_output(self):
        for cid, ev, _, _ in CASES:
            with self.subTest(cid):
                copy = json.loads(json.dumps(ev))
                self.assertEqual(run(ev), run(copy))
                later = decide(ev, today=TODAY + dt.timedelta(days=30))
                self.assertEqual(later["choices"], run(ev)["choices"])


class Gates(unittest.TestCase):
    def test_missing_library_removes_language_and_says_why(self):
        choice = first(BY_ID["compute-numpy"])
        self.assertNotIn("go", choice["scores"])
        self.assertIn("lacks required library numpy", choice["removed"]["go"])

    def test_impossible_target_removes_language_and_says_why(self):
        choice = first(evaluation(component("app", "mobile_app", "ios")))
        self.assertIn("cannot run on ios", choice["removed"]["julia"])
        self.assertIn("cannot run on ios", choice["removed"]["java"])

    def test_no_supported_build_removes_language(self):
        choice = first(evaluation(component("tool", "cli_or_helper", "macos_x64")))
        self.assertIn(".NET 10 supports macOS 15", choice["removed"]["csharp"])

    def test_unbuildable_without_remote_builder(self):
        choice = first(evaluation(component("svc", "api_service", "linux_x64")))
        self.assertIn("needs a Linux builder", choice["removed"]["swift"])
        with_linux = first(evaluation(component("svc", "api_service", "linux_x64"), builders=[LINUX]))
        self.assertIn("swift", with_linux["scores"])

    def test_unknown_library_stays_unknown(self):
        result = run(evaluation(component("tool", "cli_or_helper", "macos_x64", required_libraries=["frobnicator-sdk"])))
        choice = result["choices"][0]
        for lang, parts in choice["scores"].items():
            with self.subTest(lang):
                self.assertIn("library frobnicator-sdk", parts["unknown"])
        self.assertEqual((result["status"], choice["language"]), ("NEEDS_CHECK", None))
        self.assertIn("library frobnicator-sdk", choice["reason"])

    def test_known_support_beats_unknown(self):
        ev = evaluation(component("llm", "model_inference", "macos_x64", required_libraries=["llama.cpp"],
                                  priorities=priorities(5, 5, 5, 5, 5, 0)))
        choice = first(ev)
        self.assertIn("unknown", choice["scores"]["rust"])
        self.assertIn(choice["language_id"], {"cpp", "c", "python"})

    def test_node_24_is_never_proposed_for_macos_12(self):
        forced = [
            evaluation(component("a", kind, "macos_x64", required_language=lang))
            for kind in ("api_service", "cli_or_helper", "desktop_app", "automation", "browser_ui")
            for lang in ("typescript", "javascript")
        ]
        forced.append(evaluation(component("w", "browser_ui", "browser", required_language="ts")))
        for ev in [ev for _, ev, _, _ in CASES] + forced:
            for choice in run(ev)["choices"]:
                self.assertNotIn("Node.js 24", json.dumps(choice))
        for ev in forced[:-1]:
            self.assertIn("Node.js 22", first(ev)["runtime"])

    def test_go_and_swift_respect_macos_12(self):
        self.assertIn("Go 1.26", first(evaluation(component("a", "cli_or_helper", "macos_x64",
                                                           required_language="go")))["runtime"])
        self.assertIn("Xcode 14.2", first(BY_ID["desktop-mac-menubar"])["runtime"])

    def test_intel_mac_pytorch_limit(self):
        ev = evaluation(component("m", "model_training", "macos_x64", required_libraries=["torch"]))
        self.assertEqual(first(ev)["runtime"], "CPython 3.12 with PyTorch 2.2.2 and NumPy <2")
        native = evaluation(component("m", "model_inference", "macos_x64", required_libraries=["torch"],
                                      required_language="c++"))
        self.assertIn("PyTorch 2.2.2 is the last official Intel Mac build", " ".join(run(native)["warnings"]))


class Rattle(unittest.TestCase):
    def test_three_statuses(self):
        self.assertEqual(first(BY_ID["rattle-experimental"])["rattle"]["status"], "SELECTED")
        ready = first(BY_ID["compute-mac-correct"])
        self.assertEqual(ready["rattle"]["status"], "READY_LATER")
        self.assertEqual(ready["language_id"], "rust")
        self.assertIn("will not be automatic", ready["rattle"]["advice"])
        unsuitable = first(BY_ID["browser-dashboard"])["rattle"]
        self.assertEqual(unsuitable["status"], "NOT_SUITABLE")
        self.assertTrue(unsuitable["reason"])

    def test_every_component_reports_rattle(self):
        for cid, ev, _, _ in CASES:
            for choice in run(ev)["choices"]:
                with self.subTest(cid):
                    self.assertIn(choice["rattle"]["status"], {"SELECTED", "READY_LATER", "NOT_SUITABLE"})

    def test_never_selected_on_macos(self):
        for target in ("macos_x64", "macos_arm64"):
            ev = evaluation(
                component("k", "compute_engine", target, experimental=True, required_platform_features=[]),
                machine={**MAC, "toolchains": ["rattle"]}, builders=[RATTLE_LINUX],
            )
            with self.subTest(target):
                self.assertNotEqual(first(ev)["rattle"]["status"], "SELECTED")

    def test_selected_needs_every_condition(self):
        base = dict(experimental=True, priorities=priorities(4, 3, 2, 2, 5, 1))
        cases = {
            "no toolchain": evaluation(component("k", "compute_engine", "linux_x64", **base), builders=[LINUX]),
            "not experimental": evaluation(component("k", "compute_engine", "linux_x64"), builders=[RATTLE_LINUX]),
            "library": evaluation(component("k", "compute_engine", "linux_x64", required_libraries=["sqlite"], **base),
                                  builders=[RATTLE_LINUX]),
            "networking unknown": evaluation(component("k", "api_service", "linux_x64", **base),
                                             builders=[RATTLE_LINUX]),
        }
        for label, ev in cases.items():
            with self.subTest(label):
                self.assertNotEqual(first(ev)["rattle"]["status"], "SELECTED")

    def test_rettle_is_an_alias(self):
        self.assertEqual(canonical_language("Rettle"), "rattle")
        ev = evaluation(component("k", "compute_engine", "linux_x64", required_language="Rettle"),
                        builders=[{**LINUX, "toolchains": ["Rettle"]}])
        choice = first(ev)
        self.assertEqual(choice["language"], "Rattle")
        self.assertEqual(choice["clear_or_close"], "USER_REQUIRED")
        ev = evaluation(component("k", "compute_engine", "linux_x64", experimental=True),
                        builders=[{**LINUX, "toolchains": ["Rettle"]}])
        self.assertEqual(first(ev)["rattle"]["status"], "SELECTED")


class Choosing(unittest.TestCase):
    def test_user_required_is_respected_and_conflict_stated_once(self):
        choice = first(evaluation(component("e", "compute_engine", "linux_x64", required_language="golang",
                                            required_libraries=["numpy"]), builders=[LINUX]))
        self.assertEqual(choice["language"], "Go")
        self.assertEqual(choice["clear_or_close"], "USER_REQUIRED")
        self.assertIn("USER_REQUIRED", choice["reason"])
        self.assertEqual(choice["reason"].count("lacks required library numpy"), 1)
        self.assertEqual(choice["reason"].count("Conflict"), 1)

    def test_close_call_prefers_existing_language(self):
        ev = json.loads(json.dumps(BY_ID["helper-linux-agent"]))
        ev["project"]["existing_languages"] = ["golang"]
        choice = first(ev)
        self.assertEqual((choice["language"], choice["clear_or_close"]), ("Go", "close"))
        self.assertIn("already used in this project", choice["reason"])

    def test_close_call_adds_no_new_toolchain(self):
        ev = evaluation(
            component("web", "browser_ui", "browser"),
            component("api", "api_service", "linux_x64", priorities=priorities(2, 1, 1, 0, 3, 5)),
        )
        api = run(ev)["choices"][1]
        self.assertEqual(list(api["scores"])[:2], ["go", "typescript"])
        self.assertEqual((api["language"], api["clear_or_close"]), ("TypeScript", "close"))
        alone = first(evaluation(ev["components"][1]))
        self.assertEqual(alone["language"], "Go")

    def test_change_thresholds_are_true(self):
        ev = evaluation(component("api", "api_service", "linux_x64", data_scale="large",
                                  priorities=priorities(2, 2, 1, 1, 3, 5)), builders=[LINUX])
        choice = first(ev)
        stated = choice["changes_if"]
        self.assertNotRegex(stated, r"instead of [6-9]")
        match = re.match(r"(\S+) if (.+) priority were (\d) instead of (\d)", stated)
        self.assertIsNotNone(match, stated)
        language, criterion, value, current = match.groups()
        key = criterion.replace(" ", "_")
        self.assertEqual(ev["components"][0]["priorities"][key], int(current))
        flipped = json.loads(json.dumps(ev))
        flipped["components"][0]["priorities"][key] = int(value)
        self.assertEqual(first(flipped)["language"], language)

    def test_not_needed(self):
        result = run(DESIGN_ONLY)
        self.assertEqual(result["status"], "NOT_NEEDED")
        self.assertEqual(summarize(result)["components"], [])

    def test_stale_limits_warn_after_90_days(self):
        ev = BY_ID["helper-mac-watcher"]
        _, limits = load_data()
        checked = dt.date.fromisoformat(limits["limits"][0]["checked"])
        self.assertEqual(decide(ev, today=checked + dt.timedelta(days=90))["warnings"], [])
        self.assertIn("Stale", decide(ev, today=checked + dt.timedelta(days=91))["warnings"][0])


class Output(unittest.TestCase):
    def test_default_omits_scores_full_includes_them_same_choice(self):
        for cid, ev, _, _ in CASES:
            full = run(ev)
            short = summarize(full)
            with self.subTest(cid):
                text = json.dumps(short)
                self.assertNotIn('"scores"', text)
                self.assertNotIn('"removed"', text)
                for brief, choice in zip(short["components"], full["choices"]):
                    self.assertGreater(len(choice["scores"]), 0)
                    self.assertIn("removed", choice)
                    for key in ("component", "language", "runner_up", "clear_or_close", "rattle"):
                        self.assertEqual(brief[key], choice[key])


class Validation(unittest.TestCase):
    def assert_rejected(self, ev, fragment):
        with self.assertRaises(EvaluationError) as caught:
            decide(ev)
        self.assertIn(fragment, str(caught.exception))

    def test_unknown_and_missing_fields(self):
        ev = evaluation(component("a", "automation", "macos_x64", colour="blue"))
        self.assert_rejected(ev, "unknown field 'colour'")
        ev = evaluation(component("a", "automation", "macos_x64"))
        del ev["components"][0]["offline"]
        self.assert_rejected(ev, "missing field 'offline'")
        ev = evaluation()
        del ev["project"]["build_machine"]["arch"]
        self.assert_rejected(ev, "evaluation.project.build_machine: missing field 'arch'")

    def test_bad_values(self):
        self.assert_rejected(evaluation(component("a", "automation", "amiga")), "amiga")
        self.assert_rejected(evaluation(component("a", "automation", "macos_x64", priorities=priorities(speed=6))),
                             "outside 0..5")
        self.assert_rejected(evaluation(component("a", "automation", "macos_x64", priorities=priorities(speed=True))),
                             "expected integer")
        self.assert_rejected(evaluation(component("a", "automation", "macos_x64"),
                                        component("A", "automation", "macos_x64")), "duplicate")
        self.assert_rejected(evaluation(component("a", "automation", "macos_x64", path="../x")), "inside the project")


if __name__ == "__main__":
    unittest.main()
