"""Read a work queue and its evidence. Suggest one local step without running it."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

MAX_BYTES = 1_048_576
Row = dict[str, Any]


def _require(ok: bool) -> None:
    if not ok:
        raise ValueError("invalid work queue")


def _object(pairs: list[tuple[str, Any]]) -> Row:
    row = dict(pairs)
    _require(len(row) == len(pairs))
    return row


def _fields(row: Any, required: str, optional: str = "") -> None:
    keys = set(required.split())
    _require(isinstance(row, dict) and keys <= row.keys() <= keys.union(optional.split()))


def _text(value: Any) -> str:
    _require(isinstance(value, str) and 0 < len(value) <= 2048)
    _require(value == value.strip() and value.isprintable())
    return value


def _rows(value: Any) -> list:
    _require(isinstance(value, list))
    return value


def _tags(value: Any) -> set[str]:
    return {_text(item) for item in _rows(value)}


def _review(value: Any) -> None:
    """A review describes a boundary. It is never an execution instruction."""
    _fields(value, "kind issue context evidence", "question choices recommend why flip estimate")
    kind = _text(value["kind"])
    _require(kind in ("observation", "preference", "permission"))
    for field in ("issue", "context", "evidence"):
        _text(value[field])
    if kind == "observation":
        _fields(value, "kind issue context evidence")
        return
    for field in ("question", "why", "flip"):
        _text(value.get(field))
    choices = _rows(value.get("choices"))
    _require(len(choices) == 2)
    for choice in choices:
        _fields(choice, "label action gain cost")
        for word in choice.values():
            _text(word)
    _require(choices[0]["label"] != choices[1]["label"])
    _require(value.get("recommend") in [c["label"] for c in choices])
    if "estimate" in value:
        # Caller-supplied bounds, all in the same units. Never price permission.
        _require(kind == "preference")
        estimate = value["estimate"]
        _fields(estimate, "unit benefit_low benefit_high ask_cost basis")
        _text(estimate["unit"])
        _text(estimate["basis"])
        for k in ("benefit_low", "benefit_high", "ask_cost"):
            _require(type(estimate[k]) is int and 0 <= estimate[k] <= 10**12)
        _require(estimate["benefit_low"] <= estimate["benefit_high"])


def _review_key(review: Row, boundary: Row | None) -> str:
    # Unlike a keyword match, this binds even the cost and supporting evidence.
    return json.dumps([review, boundary], sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _owner_notes(scope: str, rows: list) -> dict[str, Row]:
    latest: dict[str, Row] = {}
    for note in rows:
        if not _in_scope(note, scope):
            continue
        _fields(note, "scope version review state source", "choice boundary feedback origin")
        review = note["review"]
        _review(review)
        _require(review["kind"] != "observation")
        _text(note["source"])
        _require(("boundary" in note) == (review["kind"] == "permission"))
        if "boundary" in note:
            boundary = note["boundary"]
            _fields(boundary, "goal task step action next_version prerequisites")
            for field in ("goal", "task", "step", "action"):
                _text(boundary[field])
            _require(type(boundary["next_version"]) is int and boundary["next_version"] > 0)
            _require(isinstance(boundary["prerequisites"], dict))
            for step, v in boundary["prerequisites"].items():
                _text(step)
                _require(type(v) is int and v > 0)
        key = _review_key(review, note.get("boundary"))
        version = note["version"]
        _require(type(version) is int and version == latest.get(key, {}).get("version", 0) + 1)
        _require(note["state"] in ("pending", "answered", "withdrawn", "needs_context"))
        _require(("choice" in note) == (note["state"] == "answered"))
        if "origin" in note:
            origin = note["origin"]
            _fields(origin, "task step next_version")
            _text(origin["task"])
            _text(origin["step"])
            _require(type(origin["next_version"]) is int and origin["next_version"] > 0)
        _require(("feedback" in note) == (note["state"] == "needs_context"))
        if "feedback" in note:
            _text(note["feedback"])
        if "choice" in note:
            _require(note["choice"] in [c["label"] for c in review["choices"]])
        latest[key] = note
    return latest


def _route(review: Row, notes: dict[str, Row], boundary: Row | None) -> Row:
    if review["kind"] == "observation":
        return {"route": "seek_evidence", "missing": review["issue"], "basis": review["evidence"]}
    prior = notes.get(_review_key(review, boundary), {})
    if prior.get("state") == "needs_context":
        return {"route": "revise_locally", "source": prior["source"], "feedback": prior["feedback"]}
    if prior.get("state") == "pending":
        return {"route": "already_asked", "source": prior["source"]}
    if prior.get("state") == "answered":
        if review["kind"] == "permission":
            return {"route": "verify_separately", "source": prior["source"]}
        return {"route": "prior_preference", "choice": prior["choice"], "source": prior["source"]}
    if review["kind"] == "preference":
        first, second = review["choices"]
        if first["action"] == second["action"]:
            return {"route": "same_next_action", "action": first["action"]}
        estimate = review.get("estimate")
        if estimate:
            if estimate["benefit_high"] <= estimate["ask_cost"]:
                return {"route": "burden_not_justified", "estimate": estimate}
            if estimate["benefit_low"] <= estimate["ask_cost"]:
                return {"route": "refine_estimate", "estimate": estimate}
    return {"route": "ask"}


def _tasks(items: list) -> dict[str, Row]:
    tasks: dict[str, Row] = {}
    for task in items:
        _fields(task, "id priority steps")
        key = _text(task["id"])
        _require(key not in tasks and type(task["priority"]) is int and task["priority"] > 0)
        steps = _rows(task["steps"])
        _require(bool(steps))
        seen: set[str] = set()
        for step in steps:
            _fields(step, "id action kind", "tags review")
            if "review" in step:
                _require(step["kind"] == "external")
                _review(step["review"])
            step_id = _text(step["id"])
            _require(step_id not in seen and step["kind"] in ("local", "external"))
            seen.add(step_id)
            _text(step["action"])
            _tags(step.get("tags", []))
        tasks[key] = task
    return tasks


def _in_scope(row: Any, scope: str, *, shared: bool = False) -> bool:
    _require(isinstance(row, dict) and "scope" in row)
    owner = _text(row["scope"])
    return owner == scope or (shared and owner == "*")


def _history(
    scope: str, tasks: dict[str, Row], records: list
) -> tuple[dict[str, int], dict[tuple[str, str], Row]]:
    """Keep a contiguous done prefix and the last observation for each step.

    Revisiting a prerequisite invalidates downstream completions. An unresolved
    wait on a later step survives until evidence for that step changes.
    """
    completed = dict.fromkeys(tasks, 0)
    latest: dict[tuple[str, str], Row] = {}
    positions = {
        (name, step["id"]): index
        for name, task in tasks.items()
        for index, step in enumerate(task["steps"])
    }
    for record in records:
        if not _in_scope(record, scope):
            continue
        _fields(record, "scope task step version state evidence", "recheck")
        task, step = _text(record["task"]), _text(record["step"])
        key = (task, step)
        _require(key in positions and positions[key] <= completed[task])
        state = record["state"]
        _require(state in ("done", "waiting", "reopen"))
        _text(record["evidence"])
        _require(("recheck" in record) == (state == "waiting"))
        if state == "waiting":
            _text(record["recheck"])
        version = record["version"]
        _require(type(version) is int and version == latest.get(key, {}).get("version", 0) + 1)
        latest[key] = record
        completed[task] = positions[key] + int(state == "done")
    return completed, latest


def _matching(scope: str, tags: set[str], lessons: list) -> list[Row]:
    """Carry an explicit lesson and its limits, never the originating task history."""
    matches = []
    latest: dict[tuple[str, str], Row] = {}
    for row in lessons:
        if not _in_scope(row, scope, shared=True):
            continue
        _fields(row, "scope id version when apply limit source", "retired")
        key = (row["scope"], _text(row["id"]))
        _require(type(row["version"]) is int)
        _require(row["version"] == latest.get(key, {}).get("version", 0) + 1)
        _require(type(row.get("retired", False)) is bool)
        for field in ("apply", "limit", "source"):
            _text(row[field])
        _tags(row["when"])
        latest[key] = row
    for key in sorted(latest):
        row = latest[key]
        why = sorted(tags.intersection(row["when"]))
        if why and not row.get("retired"):
            matches.append({**row, "when": why})
    return matches


def plan(data: Row) -> Row:
    """Lower supplied priority numbers come first. Ties use task IDs."""
    _fields(data, "scope goal tasks", "history lessons owner_notes")
    scope = _text(data["scope"])
    _require(scope != "*")
    goal = _text(data["goal"])
    tasks = _tasks(_rows(data["tasks"]))
    completed, latest = _history(scope, tasks, _rows(data.get("history", [])))
    notes = _owner_notes(scope, _rows(data.get("owner_notes", [])))
    selected = None
    question = None
    reviewed = []
    counts = {"finished": 0, "waiting": 0, "external": 0, "ready": 0}
    deferred = []
    for key in sorted(tasks, key=lambda k: (tasks[k]["priority"], k)):
        steps, index = tasks[key]["steps"], completed[key]
        if index == len(steps):
            counts["finished"] += 1
            continue
        step = steps[index]
        last = latest.get((key, step["id"]), {})
        version = last.get("version", 0) + 1
        ref = {"task": key, "step": step["id"], "next_version": version}
        if last.get("state") == "waiting":
            counts["waiting"] += 1
            deferred.append({**ref, "evidence": last["evidence"], "recheck": last["recheck"]})
        elif step["kind"] == "external":
            counts["external"] += 1
            deferred.append({**ref, "recheck": "outside local scope"})
            review = step.get("review")
            if review:
                boundary = None
                if review["kind"] == "permission":
                    boundary = {**ref, "goal": goal, "action": step["action"], "prerequisites": {
                        s["id"]: latest[key, s["id"]]["version"] for s in steps[:index]
                    }}
                reason = _route(review, notes, boundary)
                if reason["route"] == "ask":
                    if question is None:
                        key_for_note = _review_key(review, boundary)
                        question = {**ref, "scope": scope, "review": deepcopy(review),
                                    "note_version": notes.get(key_for_note, {}).get("version", 0) + 1}
                        if boundary:
                            question["boundary"] = boundary
                    else:
                        reason = {"route": "queued"}
                reviewed.append({**ref, **reason})
        else:
            counts["ready"] += 1
            if selected is None:
                prior = [latest[key, s["id"]] for s in steps[:index]]
                if last.get("state") == "reopen":
                    prior.append(last)
                selected = {"task": key, "step": step, "prior": prior, "next_version": version}
    tags = _tags(selected["step"].get("tags", [])) if selected else set()
    lessons = _matching(scope, tags, _rows(data.get("lessons", [])))
    return {
        "scope": scope,
        "goal": goal,
        "next": selected,
        "lessons": lessons,
        "deferred": deferred,
        "counts": counts,
        "execution_authorized": False,
        **({"owner_question": question, "reviewed": reviewed} if reviewed else {}),
    }


def record_owner_event(
    data: Row, question: Row, *, state: str, source: str,
    choice: str | None = None, feedback: str | None = None,
) -> Row:
    """Return a new queue, never write a file or convert text into permission.

    Keep the exact question packet that was presented. A reply must correspond
    to that pending packet, even if other work has since changed priorities.
    """
    current = plan(data)
    _fields(question, "task step scope next_version note_version review", "boundary")
    _require(question["scope"] == data["scope"])
    _require(type(question["note_version"]) is int and type(question["next_version"]) is int)
    origin = {k: question[k] for k in ("task", "step", "next_version")}
    review = question["review"]
    _review(review)
    boundary = question.get("boundary")
    notes = _owner_notes(data["scope"], data.get("owner_notes", []))
    previous = notes.get(_review_key(review, boundary), {})
    if state == "pending":
        _require(question == current.get("owner_question"))
    else:
        _require(state in ("answered", "needs_context"))
        _require(previous.get("state") == "pending")
        _require(previous["version"] == question["note_version"] and previous.get("origin") == origin)
    event = dict(scope=data["scope"], version=previous.get("version", 0) + 1,
                 state=state, source=source, review=deepcopy(review), origin=origin)
    if boundary is not None:
        event["boundary"] = deepcopy(boundary)
    if choice is not None:
        event["choice"] = choice
    if feedback is not None:
        event["feedback"] = feedback
    updated = deepcopy(data)
    updated.setdefault("owner_notes", []).append(event)
    plan(updated)
    return updated


def read_plan(path: Path) -> Row:
    if not path.is_file() or path.is_symlink():
        raise ValueError("expected a regular input file")
    with path.open("rb") as stream:
        content = stream.read(MAX_BYTES + 1)
    _require(len(content) <= MAX_BYTES)
    return plan(json.loads(content.decode("utf-8"), object_pairs_hook=_object))
