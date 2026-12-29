# When to ask again

A coding agent has already asked whether to keep a CSV export. A second job
receives only the earlier answer and the information that explained it. If the
client count is still two, it reuses the preference. If the recorded count
drops to zero, it proposes a fresh question.

Run the [example](../examples/ask_once.py) from the repository root with
Python 3.10 or newer.

```sh
python3 -IB examples/ask_once.py
```

Expected output from the fictional records:

```text
Job A  | Ask: Should we keep CSV alongside JSON?
Owner  | Keep CSV
Job B  | Two CSV clients remain. Reuse: Keep CSV
Update | No CSV clients remain. Ask again. Suggest: JSON only
```

The example supplies both the reply and the client counts. It sends no
messages, changes no application code and writes no owner history. The caller
defines what counts as a material change. In this exercise the evidence field
changes. For the input format see [next action](../docs/next_action.md).

## Verification

The CLI examples and local regression tests cover scope, changed evidence,
pending questions, revisions, invalid input and the distinction between a
preference and permission. The owner review tests also cover an unclear reply
and a late reply to a withdrawn question. Those checks concern the program's
behavior on the supplied examples. Live time savings and reliability across
different agents remain unmeasured.

```sh
python3 -B -m decision_os next-action examples/next_action.json
python3 -B -m decision_os next-action examples/owner_review.json
python3 -B -m unittest discover -s tests -p 'test_next_action.py'
python3 -B -m unittest discover -s tests -p 'test_owner_review.py'
```

This change adds an optional path to the existing CLI. Existing queues do
not need owner review records. Omit the new fields to keep the original
selection behavior. A new queue can be tried without changing personal hub
setup or recording a decision. Keep real queues out of version control.

For release verification compare the pull request's changed paths with the
fetched main tree and verify both state files retain their earlier contents.
If a later change breaks the example, recheck the two outputs for unchanged
and changed evidence before promoting any claim about reuse.
