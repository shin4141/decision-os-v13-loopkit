# Pick up one unfinished step

From the repository root, run this read-only example with Python 3.10 or later.

```sh
python3 -B -m decision_os next-action examples/next_action.json
```

The [example](../examples/next_action.json) describes a fictional event notice.
The highest-priority task lacks a confirmed time. The next task already has a
draft. The command returns the seat-count check, the recorded reason for the
change, a related lesson, and the condition for revisiting the schedule.

To try the next turn, append the following object to the history array in a
local copy of the example. Then run the command against that copy.

```json
{"scope":"studio","task":"notice","step":"check","version":1,"state":"done","evidence":"Both copies list 16 seats."}
```

Now `next` is null. The schedule is still waiting, and sending the notice is
external. The command cannot send anything. It never interprets an observation
as permission, calls an agent, or writes to the queue.

## Input and output

Use one trusted local JSON file per working scope. Keep real records outside
version control. The file must be regular, UTF-8 and at most 1 MiB. Text fields
take up to 2,048 printable characters without leading or trailing whitespace.

- Supply a `scope`, a `goal`, and a list of `tasks`. Give each task a stable
  `id`, a positive integer `priority` and ordered `steps`. Smaller numbers come
  first. Ties use the task ID. The caller sets these priorities and evaluates
  tradeoffs. The command makes no forecast.
- Every step has a unique ID within its task, an `action` description, a
  `kind` of `local` or `external`, and optional string `tags`. Step order defines
  prerequisites. Use new IDs if the meaning of a step or its prerequisites
  changes. Never execute action text as a command.
- Optional `history` records use the fields in the example. Version numbers
  advance by one from 1 for each scope, task and step. Use `waiting` with
  a `recheck` condition to park a step. When new evidence arrives, record a
  new version as `reopen` or `done` with evidence and omit `recheck`.
  Updating a prerequisite invalidates later completions. Waiting conditions
  remain in force until a new observation for that step supersedes them.
- Optional `lessons` use the example's fields. Each scope and lesson ID has
  its own version sequence from 1. Mark a later version `retired: true` to
  withdraw it. Only tags shared with the selected step are returned in
  `when`. Use scope `*` only for lessons explicitly cleared for reuse across
  scopes. Filtering is a relevance aid, not access control. Check that the
  source and limits fit before applying a lesson.
- `next` contains the first eligible local step, current supporting history
  and next version number. `deferred` lists the first outstanding wait or
  external dependency per blocked task. Counts refer to tasks. A valid
  result exits 0 even with no local work available. Invalid input exits 2
  with a generic diagnostic. The command checks structure and sequence.
  Evidence text is supplied by the caller and requires independent verification.

This optional selector leaves the [personal hub workflow](personal_hub_roundtrip_quickstart.md)
and its distinction between selection and actual reuse unchanged.

## Regression example

In the synthetic run `next-action-wait-01`, changing a prerequisite used to
erase a later wait. That could surface a blocked step as ready. Keep the wait
until a new observation about that step arrives. In contrast, a later success
no longer proves completion after its input changes. Preserve the version for
the next observation in both cases. The [regression tests](../tests/test_next_action.py)
cover both outcomes. Recheck them if history replay or step identity changes.
This exercise does not measure time saved in a live workflow.

## When to ask the owner

The [rehearsal](../examples/owner_review.json) shows a decision and a missing
fact in the same queue. Try it with the same command, substituting
`examples/owner_review.json`. Remove its first history entry in a temporary
copy to see the local schedule check take precedence.

An external step can have an optional `review`. Place work that can settle
the question locally before that step in the **same task**. The caller supplies
the evidence, sets the kind, defines the two alternatives for this comparison
and chooses the steps. The selector cannot infer those from prose.

* An `observation` describes an issue, context and evidence. It stays in
  `reviewed` as missing information. Missing customer data is not an owner vote.
* A `preference` adds a question, two choices with their gain, cost and next
  action, a recommended label, why, and the condition that would change it
  (`flip`). If both answers lead to the exact same action, do that analysis
  before interrupting the owner. If no estimate is supplied, distinct actions
  qualify for a question by default. No probability is inferred.
* A `permission` describes the same tradeoff for a specific operation. Only
  place it at a real authorization boundary. Reaching it produces a question,
  even if the following local action is the same. The answer is checked
  outside this selector. Approval is never inferred or transferred.

A preference may include `estimate` with a `basis`, one `unit`, and integer
`benefit_low`, `benefit_high`, `ask_cost` (0 through 10^12). Estimate the
incremental value of resolving this choice over the best work possible without
the owner. Include time and attention in cost. If the upper bound cannot cover
the cost, defer. If only the upper end beats cost, refine the estimate locally
or wait for evidence. If the lower bound beats cost, ask. These are supplied
bounds, not measured gains. Never enter a fictitious zero for missing data.

Only the first eligible question appears in `owner_question`, in the same
priority order as tasks. Unrelated local work can still appear in `next`.
No question is sent. If no active review exists, both new fields are omitted.
A held step remains held until reopened through history.

### Remember a question without turning it into authority

Only after asking, the caller can append a record to `owner_notes` using the
queue scope, a copy of the question's `review`, its `boundary` if present,
`version` 1, `state` "pending", and a `source` identifying the event. On reply
append version 2 with state "answered", the exact label in `choice` and the
source of the reply. A later "withdrawn" record without a choice removes the
advice. An open-ended reply can instead be recorded as a new lesson or a
revised question. Never assign a label the owner did not choose.

Notes are trusted caller records, not proof of identity. Matching requires the
same scope and full review, including costs, alternatives and evidence.
Preferences can guide an equivalent later task. Describe material conditions
in `context` and revise them when they change. Permission notes additionally
bind to the goal, task, step, action and relevant versions in `boundary`.
A match returns "verify_separately", never a grant. No note marks work done,
records a purchase, or authorizes execution. Keep the queue private.

In the synthetic regression `owner-review-01`, the same recorded question is
suppressed while pending. Changing an upstream version brings a permission
question back. The [checks](../tests/test_owner_review.py) also keep observation
requests, consent, and preference reuse separate. Recheck these tests when
changing equality or step replay. The number of interruptions avoided in live
use remains unknown.

For a reply that challenges the framing, use state `needs_context`, with a
`feedback` string and no choice. It returns `revise_locally` for the same
review. Reconsider whether a question is necessary before asking again.
The caller classifies the response. Free text is never parsed as consent.

The pure Python helper `record_owner_event` returns a new queue. Preserve
the original question packet when recording a real interaction. For example,
with the fictional rehearsal queue already loaded as `data`:

```python
from decision_os.next_action import plan, record_owner_event

packet = plan(data)["owner_question"]
pending = record_owner_event(data, packet, state="pending", source="Rehearsal example")
revised = record_owner_event(
    pending, packet, state="needs_context", source="Rehearsal example reply",
    feedback="How much review time is lost?",
)
assert plan(revised)["reviewed"][0]["route"] == "revise_locally"
```

A recording is still the caller's responsibility. This helper never sends a
message or persists a file. Keep the returned queue in trusted local storage.

For the helper, keep `scope`, `note_version` and the originating step in the
packet. A late answer to a withdrawn attempt cannot answer its replacement.
In the `owner-review-02` regression an ambiguous reply leads to a local revision
and leaves the decision unanswered. Recheck both cases when changing the
record format. Neither a test nor an owner note supplies execution authority.
