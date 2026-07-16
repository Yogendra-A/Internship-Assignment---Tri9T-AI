from app.versioning import MatchableNode, assign_logical_ids


def _old(index, path, heading, level, order_index, logical_id):
    return MatchableNode(index, path, heading, level, order_index, logical_id)


def _new(index, path, heading, level, order_index):
    return MatchableNode(index, path, heading, level, order_index)


def test_exact_path_match_survives_content_change():
    """Path unchanged -> same logical_id, regardless of body text (body
    text isn't part of MatchableNode/path at all, which is the point:
    content changing should never break identity via path matching)."""
    old = [_old(0, "1 Overview", "1 Overview", 1, 1, "LID-A")]
    new = [_new(0, "1 Overview", "1 Overview", 1, 1)]
    result = assign_logical_ids(old, new)
    assert result[0] == "LID-A"


def test_renumbered_heading_matches_via_fuzzy_fallback():
    """Heading text stable but numbering/path shifted (e.g. a section
    inserted before it bumps '1.2' to '1.3') should still match."""
    old = [_old(0, "1 > 1.2 Alarm Limits", "1.2 Alarm Limits", 2, 2, "LID-B")]
    new = [_new(0, "1 > 1.3 Alarm Limits", "1.3 Alarm Limits", 2, 3)]
    result = assign_logical_ids(old, new)
    assert result[0] == "LID-B"


def test_duplicate_headings_get_distinct_logical_ids_by_parent():
    """Two sections titled identically under different parents must not
    collapse into the same logical_id."""
    old = [
        _old(0, "1 Setup > Notes", "Notes", 2, 1, "LID-C1"),
        _old(1, "2 Maintenance > Notes", "Notes", 2, 1, "LID-C2"),
    ]
    new = [
        _new(0, "1 Setup > Notes", "Notes", 2, 1),
        _new(1, "2 Maintenance > Notes", "Notes", 2, 1),
    ]
    result = assign_logical_ids(old, new)
    assert result[0] == "LID-C1"
    assert result[1] == "LID-C2"
    assert result[0] != result[1]


def test_genuinely_new_section_gets_fresh_logical_id():
    old = [_old(0, "1 Overview", "1 Overview", 1, 1, "LID-D")]
    new = [
        _new(0, "1 Overview", "1 Overview", 1, 1),
        _new(1, "2 New Feature", "2 New Feature", 1, 2),
    ]
    result = assign_logical_ids(old, new)
    assert result[0] == "LID-D"
    assert result[1] not in ("LID-D",)
    assert len(result[1]) > 0  # a uuid string was assigned


def test_removed_section_is_simply_absent_from_result():
    old = [
        _old(0, "1 Overview", "1 Overview", 1, 1, "LID-E1"),
        _old(1, "2 Deprecated", "2 Deprecated", 1, 2, "LID-E2"),
    ]
    new = [_new(0, "1 Overview", "1 Overview", 1, 1)]
    result = assign_logical_ids(old, new)
    assert list(result.values()) == ["LID-E1"]
    assert "LID-E2" not in result.values()


def test_two_old_nodes_never_map_to_same_new_node():
    """Each old logical_id should be claimed at most once even under
    fuzzy matching -- otherwise two different new sections could report
    the same logical_id."""
    old = [
        _old(0, "1 Setup", "Setup", 1, 1, "LID-F1"),
        _old(1, "2 Setup Guide", "Setup Guide", 1, 2, "LID-F2"),
    ]
    new = [
        _new(0, "1 Setup Instructions", "Setup Instructions", 1, 1),
        _new(1, "2 Setup", "Setup", 1, 2),
    ]
    result = assign_logical_ids(old, new)
    assert len(set(result.values())) == len(result)
