"""A local handoff between two fictional coding jobs. No account or setup."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from decision_os.next_action import plan, record_owner_event


def job(name, clients):
    review = {
        "kind": "preference",
        "issue": "Export compatibility",
        "context": "Next release of the reporting service",
        "evidence": f"Clients still using CSV: {clients}.",
        "question": "Should we keep CSV alongside JSON?",
        "choices": [
            {"label": "Keep CSV", "action": "Draft a two-format plan.",
             "gain": "No forced migration", "cost": "Maintain two exporters"},
            {"label": "JSON only", "action": "Draft a migration plan.",
             "gain": "Maintain one exporter", "cost": "Check remaining clients"},
        ],
        "recommend": "Keep CSV" if clients else "JSON only",
        "why": "Clients still rely on CSV." if clients else "No known CSV clients remain.",
        "flip": "Reconsider when the number of remaining CSV clients changes.",
    }
    return {"scope": "example", "goal": "Plan an export change.",
            "tasks": [{"id": name, "priority": 1, "steps": [
                {"kind": "external", "id": "format", "action": "Choose a plan.",
                 "review": review}]}]}


def demo():
    first = job("export-design", 2)
    packet = plan(first)["owner_question"]
    print("Job A  | Ask:", packet["review"]["question"])
    pending = record_owner_event(first, packet, state="pending", source="Demo question")
    answered = record_owner_event(pending, packet, state="answered",
                                  source="Demo reply", choice="Keep CSV")
    print("Owner  |", answered["owner_notes"][-1]["choice"])

    # Only the recorded preference crosses the handoff.
    saved = json.dumps(answered["owner_notes"])
    for clients in (2, 0):
        later = job("release-plan", clients)
        later["owner_notes"] = json.loads(saved)
        result = plan(later)
        route = result["reviewed"][0]
        if result["execution_authorized"] or result["next"] is not None:
            raise RuntimeError("A preference cannot authorize a change.")
        if clients == 2 and route["route"] == "prior_preference" and not result["owner_question"]:
            print("Job B  | Two CSV clients remain. Reuse:", route["choice"])
        elif clients == 0 and route["route"] == "ask":
            review = result["owner_question"]["review"]
            print("Update | No CSV clients remain. Ask again. Suggest:", review["recommend"])
        else:
            raise RuntimeError("Unexpected review route.")


if __name__ == "__main__":
    demo()
