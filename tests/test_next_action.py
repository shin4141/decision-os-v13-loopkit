import io
import json
from pathlib import Path
import tempfile
import unittest

from decision_os.cli import main
from decision_os.next_action import plan

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "next_action.json"


def result(step, version=1, state="done"):
    return dict(scope="studio", task="notice", step=step, state=state,
                version=version, evidence="checked locally")


class NextActionTest(unittest.TestCase):
    def setUp(self):
        self.packet = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.log = self.packet["history"]

    def test_waits_do_not_block_other_work(self):
        original = json.dumps(self.packet)
        p = plan(self.packet)
        self.assertEqual(p["next"]["step"]["id"], "check")
        self.assertEqual(p["next"]["prior"], [self.log[1]])
        self.assertEqual(p["deferred"][0]["recheck"], self.log[0]["recheck"])
        self.assertEqual(p["lessons"][0]["source"], self.packet["lessons"][0]["source"])
        self.assertFalse(p["execution_authorized"])
        self.assertEqual(json.dumps(self.packet), original)

    def test_repeat_and_input_order(self):
        self.packet["history"] = []
        self.packet["tasks"][0]["priority"] = 2
        expected = plan(self.packet)
        self.packet["tasks"].reverse()
        self.assertEqual(expected, plan(self.packet))
        self.assertEqual(expected["next"]["task"], "notice")

    def test_external_step_is_never_suggested(self):
        self.log.append(result("check"))
        p = plan(self.packet)
        self.assertIsNone(p["next"])
        self.assertEqual(p["lessons"], [])
        self.assertEqual(p["counts"]["external"], 1)
        self.assertNotIn("Send the notice", json.dumps(p))

    def test_completed_task_stays_done(self):
        self.log.extend([result("check"), result("send")])
        p = plan(self.packet)
        self.assertIsNone(p["next"])
        self.assertEqual(p["counts"]["finished"], 1)

    def test_reopen_invalidates_later_steps(self):
        self.log.extend([result("check"), result("draft", 2, "reopen")])
        self.assertEqual(plan(self.packet)["next"]["step"]["id"], "draft")
        self.log.append(result("draft", 3))
        self.assertEqual(plan(self.packet)["next"]["step"]["id"], "check")
        self.log.append(result("check", 2))
        self.assertIsNone(plan(self.packet)["next"])

    def test_new_evidence_reactivates_high_priority_step(self):
        entry = dict(self.log[0], version=2, state="reopen", evidence="New schedule arrived.")
        del entry["recheck"]
        self.log.append(entry)
        self.assertEqual(plan(self.packet)["next"]["task"], "schedule")

    def test_cross_scope_data_and_unrelated_lessons_are_not_emitted(self):
        self.log.append(dict(result("check"), scope="another", evidence="private-note"))
        base = self.packet["lessons"][0]
        self.packet["lessons"].extend([
            dict(base, scope="another", source="private-note"),
            dict(base, id="unmatched", when=["other"], apply="private-note"),
        ])
        p = plan(self.packet)
        self.assertNotIn("private-note", json.dumps(p))
        self.assertEqual(p["next"]["step"]["id"], "check")
        self.assertEqual(len(p["lessons"]), 1)

    def test_retirement_supersedes_older_lesson(self):
        lessons = self.packet["lessons"]
        lessons.append(dict(lessons[0], version=2, retired=True))
        self.assertEqual(plan(self.packet)["lessons"], [])

    def test_bad_history_is_rejected(self):
        for entry in (result("draft"), result("draft", 3), result("send"),
                      result("bad"), result("check", True), result("check", 1, "waiting"),
                      dict(result("check"), evidence=""), dict(result("check"), execute=True)):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                plan(dict(self.packet, history=self.log + [entry]))

    def test_no_guess_when_a_prerequisite_is_waiting(self):
        self.log.append(dict(result("draft", 2, "waiting"), recheck="New draft needed."))
        self.log.append(result("check"))
        with self.assertRaises(ValueError):
            plan(self.packet)

    def test_cli_reads_only_the_named_input(self):
        original = EXAMPLE.read_bytes()
        output = io.StringIO()
        self.assertEqual(main(["next-action", str(EXAMPLE)], stdout=output), 0)
        self.assertEqual(json.loads(output.getvalue()), plan(self.packet))
        self.assertEqual(EXAMPLE.read_bytes(), original)

    def test_cli_rejects_invalid_packets_without_echo(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "private-note.json"
            for raw in (b'{}', b'{"a":1,"a":2}', b'\xfe', b'[]',
                        b'{"scope":"private-note"}', b' ' * 1048577,
                        b'{"scope":"\\udc00","goal":"a","tasks":[]}'):
                path.write_bytes(raw)
                output = io.StringIO()
                self.assertEqual(main(["next-action", str(path)], stdout=output), 2)
                self.assertNotIn("private-note", output.getvalue())

    def test_revision_does_not_erase_a_wait_on_a_later_step(self):
        self.log.extend([
            dict(result("check", 1, "waiting"), recheck="New copy."),
            result("draft", 2),
        ])
        p = plan(self.packet)
        self.assertIsNone(p["next"])
        self.assertEqual(p["deferred"][1]["recheck"], "New copy.")
        self.assertEqual(p["deferred"][1]["next_version"], 2)
        self.log.append(result("check", 2, "reopen"))
        self.assertEqual(plan(self.packet)["next"]["next_version"], 3)

    def test_invalidated_completion_keeps_version_but_not_old_evidence(self):
        self.log.extend([dict(result("check"), evidence="stale"), result("draft", 2)])
        p = plan(self.packet)
        self.assertNotIn("stale", json.dumps(p))
        self.assertEqual(p["next"]["next_version"], 2)

    def test_foreign_schemas_do_not_change_the_plan(self):
        original = plan(self.packet)
        self.log.append({"scope": "other"})
        self.packet["lessons"].append({"scope": "other"})
        self.assertEqual(plan(self.packet), original)
