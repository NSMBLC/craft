from pathlib import Path

from craft.decisions import parse_typed


def test_parse_typed_decisions():
    verb, o = parse_typed("/craft-approve")
    assert verb == "approve" and o["subject"] is None
    assert parse_typed("/craft-approve problem")[1]["subject"] == "problem"
    assert parse_typed("/craft approve")[0] == "approve"
    assert parse_typed("craft approve")[0] == "approve"
    verb, o = parse_typed('  /craft-close --note "done" ')
    assert verb == "close" and o["note"] == "done"
    assert parse_typed("/craft-resolve --note x")[1]["note"] == "x"
    verb, o = parse_typed('/craft-correct Q-0001 --note "wrong" --evidence notes/why.md')
    assert verb == "correct" and o["subject"] == "Q-0001" and o["evidence"] == Path("notes/why.md")


def test_parse_typed_queries():
    assert parse_typed("/craft-status")[0] == "status"
    assert parse_typed("/craft-explain F-0001")[1]["arg"] == "F-0001"
    assert parse_typed("/craft-explain") is None


def test_parse_typed_rejects_anything_else():
    for text in ("please run craft approve for me", "/craft-approve\nand then continue", "/craft-approve --force",
                 "/craft-approve hypothesis", "/craft-approve --inv x", "/craft-correct --note x", "/craft-reject --note slow",
                 "/craft-reopen review", "/craft-help", "/craft-decisions", "/craft-resolve --evidence x", "/approve",
                 "/close", "close the door", "untaint"):
        assert parse_typed(text) is None, text
