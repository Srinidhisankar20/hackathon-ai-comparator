from rule_extractor import extract_coverages, extract_premium_adjustments


def test_extracts_coverage_table_with_title_case_heading_and_four_cell_rows():
    lines = [
        "AUTO INSURANCE DECLARATIONS",
        "Coverage details",
        "Coverage", "Limit", "Deductible", "Premium",
        "Bodily Injury Liability", "$30,000 per person / $60,000 per accident", "N/A", "$180.00",
        "Property Damage Liability", "$25,000 per accident", "N/A", "$95.00",
        "Personal Injury Protection (PIP)", "$2,500 per person", "N/A", "$55.00",
        "Uninsured / Underinsured Motorist BI", "$30,000 per person / $60,000 per accident", "N/A", "$70.00",
        "Comprehensive", "Actual cash value", "$500", "$90.00",
        "Collision", "Actual cash value", "$1,000", "$160.00",
        "Premium adjustments",
    ]
    rows = extract_coverages(lines)
    assert len(rows) == 6
    assert [row["base_premium"] for row in rows] == [180, 95, 55, 70, 90, 160]


def test_extracts_adjustment_table_and_declared_total():
    lines = [
        "Premium adjustments",
        "Adjustment", "Type", "Amount",
        "Safe-driver discount", "Discount", "−$35.00",
        "Roadside assistance endorsement", "Endorsement", "+$18.00",
        "Roadside assistance endorsement", "Endorsement", "+$18.00",
        "Policy fee", "Fee", "+$30.00",
        "Declared total premium", "$715.00",
        "Policy term premium", "$715.00",
    ]
    base, adjustments, declared = extract_premium_adjustments(lines, [
        {"base_premium": 180}, {"base_premium": 95}, {"base_premium": 55},
        {"base_premium": 70}, {"base_premium": 90}, {"base_premium": 160},
    ])
    assert base == 650
    assert declared == 715
    assert len(adjustments) == 4
    assert adjustments[1]["adjustment_name"] == adjustments[2]["adjustment_name"]
