from app.services.scheme_intelligence_validation import calculate_completeness, detect_field_conflicts


def test_completeness_is_deterministic_and_bounded():
    required = {"scheme_name", "department_name", "benefit_description", "description"}
    assert calculate_completeness(required, {"scheme_name", "department_name"}) == 50
    assert calculate_completeness(required, required) == 100
    assert calculate_completeness(required, set()) == 0
    assert calculate_completeness(set(), set()) == 100


def test_conflict_detection_preserves_each_snapshot_value():
    evidence = {
        "benefit_description": [
            {"value": "₹10,000 per year", "source_document_id": "doc-a", "source_url": "https://gov.example/a.pdf"},
            {"value": "₹12,000 per year", "source_document_id": "doc-b", "source_url": "https://gov.example/b.pdf"},
        ],
        "department_name": [
            {"value": "Department of Agriculture", "source_document_id": "doc-a"},
            {"value": " department of agriculture ", "source_document_id": "doc-b"},
        ],
    }
    conflicts = detect_field_conflicts(evidence)
    assert len(conflicts) == 1
    assert conflicts[0]["field"] == "benefit_description"
    assert conflicts[0]["values"] == evidence["benefit_description"]
    assert conflicts[0]["requires_review"] is True
