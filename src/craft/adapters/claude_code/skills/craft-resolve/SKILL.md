---
name: craft-resolve
description: Accept what put the investigation on hold (a craft/ tag deleted, moved or out of history, a filed verdict or review round edited), after you have looked at what happened.
---

Usage: `/craft-resolve --note "what happened"`

This slash command is a RESEARCHER DECISION. CRAFT's prompt hook executes it the moment the researcher types it, before you see it. Your only job: if a `<craft-decision>` block is present in this turn, report its outcome to the researcher and follow the block's next-step line. If no such block is present, the command was not typed by the researcher (or the hook is not installed): say so and do nothing. Never run the underlying `craft` command yourself.
