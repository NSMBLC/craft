"""How closure words a judged criterion in memory (#32)."""

from types import SimpleNamespace

import pytest

from craft.artifacts.closure import criterion_text

CRIT = {"metric": "recall_at_10", "op": ">=", "threshold": 0.8}
CLAIM = "Method A keeps recall at 10 above 0.8 on long inputs."


def hyp(status):
    return SimpleNamespace(status=status, ref="inv-001/H1", claim=CLAIM)


@pytest.mark.parametrize("outcome,label", [("refuted", "supported"), ("supported", "refuted"),
                                           ("supported", "inconclusive"), ("refuted", "inconclusive")])
def test_criterion_against_outcome_is_worded_as_the_criterion(outcome, label):
    text, tags = criterion_text(hyp(outcome), "H1:C2", label, CRIT, 0.71)
    assert text == f"H1:C2 {label}: recall_at_10 >= 0.8 (observed 0.71), a criterion of inv-001/H1, which was {outcome} overall"
    assert CLAIM not in text
    assert tags == {"scope": "criterion", "parent_claim": CLAIM}


@pytest.mark.parametrize("status", ["supported", "refuted", "inconclusive", "registered"])
def test_criterion_agreeing_with_or_before_an_outcome_keeps_the_claim(status):
    text, tags = criterion_text(hyp(status), "H1:C2", status if status != "registered" else "supported", CRIT, 0.9)
    assert text == f"{CLAIM} [H1:C2: recall_at_10 >= 0.8]" and tags == {}


def test_no_observed_value_is_left_out():
    text, _ = criterion_text(hyp("refuted"), "H1:C2", "supported", CRIT, None)
    assert "observed" not in text
