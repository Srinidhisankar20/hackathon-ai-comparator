from server import _recalculate_policy, delete_document, DOCUMENTS, DOCUMENT_HASHES


def _policy():
    return {
        "insurer_name": "Colton Creek Mutual",
        "policy_number": "CCM-TX-26-10482",
        "policy_term": "01/01/2026 - 07/01/2026",
        "declared_total": 715.0,
        "coverages": [
            {"coverage_name": "Bodily Injury Liability", "limit": "$30,000/$60,000", "deductible": "N/A", "base_premium": 180.0},
            {"coverage_name": "Property Damage Liability", "limit": "$25,000", "deductible": "N/A", "base_premium": 95.0},
            {"coverage_name": "Personal Injury Protection (PIP)", "limit": "$2,500", "deductible": "N/A", "base_premium": 55.0},
            {"coverage_name": "Uninsured/Underinsured Motorist BI", "limit": "$30,000/$60,000", "deductible": "N/A", "base_premium": 70.0},
            {"coverage_name": "Comprehensive", "limit": "ACV", "deductible": "$500", "base_premium": 90.0},
            {"coverage_name": "Collision", "limit": "ACV", "deductible": "$1,000", "base_premium": 160.0},
        ],
        "premium_adjustments": [
            {"adjustment_name": "Safe-driver discount", "adjustment_type": "discount", "amount": 35.0},
            {"adjustment_name": "Multi-policy discount", "adjustment_type": "discount", "amount": 30.0},
            {"adjustment_name": "Autopay discount", "adjustment_type": "discount", "amount": 15.0},
            {"adjustment_name": "At-fault accident surcharge", "adjustment_type": "surcharge", "amount": 45.0},
            {"adjustment_name": "Roadside assistance endorsement", "adjustment_type": "endorsement", "amount": 18.0},
            {"adjustment_name": "Roadside assistance endorsement", "adjustment_type": "endorsement", "amount": 18.0},
            {"adjustment_name": "Rental reimbursement endorsement", "adjustment_type": "endorsement", "amount": 34.0},
            {"adjustment_name": "Policy fee", "adjustment_type": "fee", "amount": 30.0},
        ],
    }


def test_duplicate_endorsement_is_excluded_once_and_reported():
    result = _recalculate_policy(_policy())
    assert result["base_premium"] == 650.0
    assert result["calculated_total"] == 697.0
    assert result["duplicate_endorsement_deduction"] == 18.0
    assert result["premium_variance"] == 18.0
    assert result["review_required"] is True


def test_delete_document_removes_document_and_hash():
    doc_id, digest = "test-doc-id", "test-hash"
    DOCUMENTS[doc_id] = {"policy": {"source_document": "test.pdf"}, "sha256": digest}
    DOCUMENT_HASHES[digest] = doc_id
    response = delete_document(doc_id)
    assert response == {"deleted": True, "id": doc_id}
    assert doc_id not in DOCUMENTS
    assert digest not in DOCUMENT_HASHES
