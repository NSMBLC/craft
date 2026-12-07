---
id: {id}
title: ""
studying: ""            # X — the object or method under study
to_find_out: ""         # Y — the specific thing we do not know
so_that:
  reader: ""            # a named reader (role or person) who changes their mind
  understands: ""       # Z — what they will understand or do differently
cost_of_not_answering: ""
kill_criteria:          # conditions under which this investigation is abandoned early
  - id: K1
    condition: ""
    # metric: ""        # optional: computed by `craft verdict --criterion K1` (else the researcher judges it)
    # op: "<"
    # value: 0
    # judged_on: point      # point (default) | interval (the whole 95% interval meets it) | upper_bound | lower_bound
memory_acknowledgements: {acks}
---

# {id}

(One page. The researcher reads this in three minutes and approves it with
`/craft-approve`. Nothing advances until they do.)
