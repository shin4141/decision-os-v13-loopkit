from copy import deepcopy
import io
import json
from pathlib import Path
import unittest

from decision_os.cli import main
from decision_os.next_action import plan, record_owner_event


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "owner_review.json"


class OwnerReviewTests(unittest.TestCase):
    def setUp(self):
        self.q = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.task, self.other = self.q["tasks"]
        self.step = self.task["steps"][-1]
        self.review = self.step["review"]

    def route(self):
        p = plan(self.q)
        self.assertFalse(p["execution_authorized"])
        return p["reviewed"][0]["route"]

    def note(self, state="answered", version=1, packet=None):
        question = packet or plan(self.q)["owner_question"]
        note = dict(scope="studio", version=version, state=state, source="Owner note 1",
                    review=deepcopy(question["review"]))
        if "boundary" in question:
            note["boundary"] = deepcopy(question["boundary"])
        if state == "answered":
            note["choice"] = "Attendance"
        self.q.setdefault("owner_notes", []).append(note)
        return note

    def test_do_local_check_first(self):
        self.q["history"] = []
        p = plan(self.q)
        self.assertEqual(p["next"]["step"]["id"], "check")
        self.assertIsNone(p["owner_question"])
        self.assertNotIn("Feedback", json.dumps(p))
        self.assertEqual(self.route(), "seek_evidence")

    def test_ask_with_reason_tradeoffs_and_flip(self):
        original = deepcopy(self.q)
        p = plan(self.q)
        self.assertEqual(self.route(), "ask")
        self.assertEqual(p["owner_question"]["review"], self.review)
        self.assertEqual(p["reviewed"][1]["route"], "seek_evidence")
        self.assertEqual(self.q, original)
        self.assertIsNone(p["next"])

    def test_bad_packets_do_not_reach_owner(self):
        for field in ("why", "flip", "recommend", "evidence", "context", "question", "choices"):
            tmp = self.review.pop(field)
            with self.subTest(field=field), self.assertRaises(ValueError):
                plan(self.q)
            self.review[field] = tmp
        del self.review["choices"][1]["cost"]
        with self.assertRaises(ValueError):
            plan(self.q)

    def test_no_duplicate_question_and_answer_has_a_source(self):
        packet = plan(self.q)["owner_question"]
        self.note("pending")
        self.assertEqual(self.route(), "already_asked")
        self.assertIsNone(plan(self.q)["owner_question"])
        self.note("answered", 2, packet)
        result = plan(self.q)
        self.assertEqual(self.route(), "prior_preference")
        self.assertEqual(result["reviewed"][0]["choice"], "Attendance")
        self.assertEqual(result["reviewed"][0]["source"], "Owner note 1")
        self.assertIsNone(result["next"])
        self.note("withdrawn", 3, packet)
        self.assertEqual(self.route(), "ask")

    def test_changed_cost_or_evidence_requires_new_review(self):
        self.note()
        self.review["evidence"] = "The room changed."
        self.assertEqual(self.route(), "ask")
        self.review["evidence"] = self.q["owner_notes"][0]["review"]["evidence"]
        self.review["choices"][0]["cost"] = "Three arrivals"
        self.assertEqual(self.route(), "ask")

    def test_foreign_note_never_becomes_advice(self):
        note = self.note()
        note.update(scope="elsewhere",source="private-source")
        self.assertEqual(self.route(), "ask")
        self.assertNotIn("private-source", json.dumps(plan(self.q)))
        self.assertNotIn("source", plan(self.q)["reviewed"][0])

    def test_same_next_action_needs_no_interruption(self):
        self.review["choices"][0]["action"] = self.review["choices"][1]["action"]
        self.assertEqual(self.route(), "same_next_action")
        self.assertIsNone(plan(self.q)["owner_question"])

    def test_permission_is_not_priced_or_reused(self):
        self.review["kind"] = "permission"
        self.review["choices"][0]["action"] = self.review["choices"][1]["action"]
        self.assertEqual(self.route(), "ask")
        self.note()
        self.assertEqual(self.route(), "verify_separately")
        p = plan(self.q)
        self.assertIsNone(p["owner_question"])
        self.assertIsNone(p["next"])
        self.assertNotIn("choice",p["reviewed"][0])
        self.review["estimate"] = dict(unit="min", benefit_low=0, benefit_high=0, ask_cost=9, basis="test")
        with self.assertRaises(ValueError):
            plan(self.q)

    def test_changed_prerequisite_invalidates_pending_permission(self):
        self.review["kind"] = "permission"
        self.note("pending")
        self.assertEqual(self.route(), "already_asked")
        self.q["history"].append(dict(self.q["history"][0],version=2))
        self.assertEqual(self.route(), "ask")

    def test_unrelated_jobs_do_not_share_a_permission(self):
        self.review["kind"] = "permission"
        self.note("pending")
        self.other["steps"][0]["review"] = deepcopy(self.review)
        self.assertEqual(plan(self.q)["owner_question"]["task"], "access")

    def test_only_one_question_and_unrelated_work_continues(self):
        self.other["steps"][0]["review"] = dict(self.review,issue="Second choice")
        self.q["tasks"].append(dict(id="prep",priority=3,steps=[dict(id="copy",kind="local",action="Read.")]))
        self.q["tasks"].reverse()
        p = plan(self.q)
        self.assertEqual(p["next"]["task"], "prep")
        self.assertEqual(p["owner_question"]["task"], "rehearsal")
        self.assertEqual(p["reviewed"][1]["route"], "queued")
        self.assertNotIn("Second choice", json.dumps(p))

    def test_explicit_wait_wins(self):
        self.q["history"].append(dict(self.q["history"][0],step="format",state="waiting",recheck="Call arrives."))
        self.assertIsNone(plan(self.q)["owner_question"])
        self.assertEqual(plan(self.q)["counts"]["waiting"], 1)

    def test_value_bounds_use_same_units_and_compare_at_equality(self):
        for low, high, expect in ((0,2,"burden_not_justified"),(2,5,"refine_estimate"),(3,6,"ask")):
            self.review["estimate"] = dict(unit="min",benefit_low=low,benefit_high=high,ask_cost=2,basis="fixture")
            self.assertEqual(self.route(), expect)
        for invalid in (dict(benefit_low=10),dict(ask_cost=-1),dict(benefit_high=True),dict(basis="")):
            saved = self.review["estimate"]
            self.review["estimate"] = dict(saved,**invalid)
            with self.assertRaises(ValueError):
                plan(self.q)
            self.review["estimate"] = saved

    def test_notes_must_be_consecutive_and_no_approval_field(self):
        note = self.note()
        for invalid in (dict(choice="unknown"),dict(version=2),dict(approved=True),dict(source="")):
            self.q["owner_notes"] = [dict(note,**invalid)]
            with self.assertRaises(ValueError):
                plan(self.q)

    def test_no_advice_on_a_local_step(self):
        self.step["kind"] = "local"
        with self.assertRaises(ValueError):
            plan(self.q)

    def test_cli_replays_example(self):
        output=io.StringIO()
        self.assertEqual(main(["next-action",str(EXAMPLE)],stdout=output),0)
        self.assertEqual(json.loads(output.getvalue()),plan(self.q))

    def test_unclear_response_goes_back_to_agent(self):
        packet = plan(self.q)["owner_question"]
        q = record_owner_event(self.q, packet, state="pending", source="Example")
        updated = record_owner_event(q, packet, state="needs_context", source="Reply",
                                     feedback="Show how much time each choice loses.")
        status = plan(updated)
        self.assertIsNone(status["owner_question"])
        self.assertEqual(status["reviewed"][0]["route"], "revise_locally")
        self.assertNotIn("choice", updated["owner_notes"][-1])
        self.assertFalse(status["execution_authorized"])
        self.assertNotIn("owner_notes", self.q)
        self.assertEqual(len(q["owner_notes"]), 1)

    def test_answer_is_scoped_to_the_presented_packet(self):
        packet = plan(self.q)["owner_question"]
        q = record_owner_event(self.q, packet, state="pending", source="Example")
        changed = deepcopy(packet)
        changed["review"]["why"] = "Other reason"
        with self.assertRaises(ValueError):
            record_owner_event(q, changed, state="answered", source="Reply", choice="Feedback")
        updated = record_owner_event(q, packet, state="answered", source="Reply", choice="Attendance")
        self.assertEqual(plan(updated)["reviewed"][0]["choice"], "Attendance")
        with self.assertRaises(ValueError):
            record_owner_event(updated, packet, state="answered", source="Duplicate", choice="Feedback")

    def test_bare_feedback_cannot_be_attached_to_a_choice(self):
        self.review["kind"] = "permission"
        packet = plan(self.q)["owner_question"]
        q = record_owner_event(self.q, packet, state="pending", source="Example")
        for entry in (dict(state="answered"), dict(state="needs_context"),
                      dict(state="needs_context",feedback="Why?",choice="Feedback"),
                      dict(state="answered",choice="Attendance",feedback="Why?")):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                record_owner_event(q, packet, source="Reply", **entry)
        updated = record_owner_event(q, packet, state="needs_context",source="Reply", feedback="Why?")
        self.assertFalse(plan(updated)["execution_authorized"])
        self.assertEqual(plan(updated)["reviewed"][0]["route"],"revise_locally")

    def test_reply_must_match_scope_origin_and_attempt(self):
        packet = plan(self.q)["owner_question"]
        q = record_owner_event(self.q, packet, state="pending",source="Example")
        for delta in (dict(scope="other"),dict(task="new"),dict(note_version=3),dict(step="other")):
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                record_owner_event(q, dict(packet, **delta), state="answered",source="Reply",choice="Feedback")
        q["owner_notes"].append(dict(q["owner_notes"][0],state="withdrawn",version=2))
        next_question = plan(q)["owner_question"]
        repeated = record_owner_event(q,next_question,state="pending",source="New question")
        with self.assertRaises(ValueError):
            record_owner_event(repeated, packet, state="answered",source="Late reply",choice="Feedback")

    def test_question_cannot_edit_input(self):
        packet = plan(self.q)["owner_question"]
        packet["review"]["choices"][0]["gain"] = "Unrelated gain"
        with self.assertRaises(ValueError):
            record_owner_event(self.q,packet,state="pending",source="Other")
