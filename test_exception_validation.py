import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import _recalculate_policy


def valid_policy():
    names = [
        ("Bodily Injury Liability", "$30k/$60k", "N/A", 10),
        ("Property Damage Liability", "$25k", "N/A", 10),
        ("Personal Injury Protection (PIP)", "$2.5k", "N/A", 10),
        ("Uninsured/Underinsured Motorist BI", "$30k/$60k", "N/A", 10),
        ("Comprehensive", "ACV", "$500", 10),
        ("Collision", "ACV", "$1,000", 10),
    ]
    return {
        "insurer_name": "Example Mutual", "policy_number": "P-1", "policy_term": "6 months",
        "base_premium": 100, "declared_total": 100,
        "coverages": [{"coverage_name": n, "limit": l, "deductible": d, "base_premium": prem} for n,l,d,prem in names],
        "premium_adjustments": [],
    }


def test_missing_coverage_value_requires_review():
    p = valid_policy()
    p["coverages"][0]["limit"] = ""
    result = _recalculate_policy(p)
    assert result["review_required"] is True
    assert any("limit is missing" in r for r in result["review_reasons"])


def test_duplicate_endorsement_excluded_until_confirmed():
    p = valid_policy()
    p["base_premium"] = 100
    p["declared_total"] = 118
    p["premium_adjustments"] = [
        {"adjustment_name":"Roadside assistance", "adjustment_type":"endorsement", "amount":10},
        {"adjustment_name":"Roadside  assistance", "adjustment_type":"endorsement", "amount":8},
    ]
    result = _recalculate_policy(p)
    assert result["calculated_total"] == 110
    assert result["premium_adjustments"][1]["is_duplicate"] is True
    assert result["premium_adjustments"][1]["include_in_calculation"] is False
    p["premium_adjustments"][1]["include_in_calculation"] = True
    confirmed = _recalculate_policy(p)
    assert confirmed["calculated_total"] == 118


def test_premium_variance_and_unreconciled_amount():
    p = valid_policy()
    p["base_premium"] = 100
    p["declared_total"] = 125
    result = _recalculate_policy(p)
    assert result["calculated_total"] == 100
    assert result["premium_variance"] == 25
    assert result["unreconciled_amount"] == 25
    assert result["review_required"] is True
