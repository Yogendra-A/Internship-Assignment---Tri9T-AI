"""
Matches nodes across two versions of the same document so we can say
"this is the same logical section" even when text, numbering, or
position changed.

Two-pass strategy, in order of trust:

  Pass 1 -- exact materialized-path match. If "1 > 1.2 > 1.2.3 Alarm
  Limits" appears unchanged in both versions, that's the same node,
  full stop. Cheap, deterministic, correct for the common case
  (content edited, structure untouched).

  Pass 2 -- fuzzy match for anything path-matching missed: heading
  text similarity (difflib) + a bonus for matching level and for
  sharing a parent whose heading is itself similar. Only accepted
  above SIMILARITY_THRESHOLD, and each old node can be claimed at most
  once (first-come, by descending score) so we don't map two new
  sections onto the same old one.

  Anything left over after both passes is either a brand-new node
  (gets a fresh logical_id) or, from the old side, a removed node
  (its logical_id simply doesn't appear in the new version -- callers
  can detect deletion by that absence).

Known failure modes (see APPROACH.md decision log for the full
discussion -- this is intentionally not hidden):
  - A section renamed AND moved to a different parent AND edited in
    the same release will likely score below threshold on both passes
    and get treated as delete-old + add-new, i.e. two logical ids
    instead of one. We accept this rather than risk false-positive
    matches, which would be worse (silently wrong traceability).
  - Two sibling sections with identical headings (a genuine duplicate
    heading case) are disambiguated only by order_index/parent, so if
    their relative order also changes between versions along with a
    content edit, the matcher can swap their identities. This is the
    single input we call out explicitly in the decision log.
"""
from __future__ import annotations

import difflib
from uuid import uuid4

SIMILARITY_THRESHOLD = 0.55


class MatchableNode:
    """Minimal shape both DB Node rows and ParsedNode objects satisfy."""

    def __init__(self, index, path, heading, level, order_index, logical_id=None):
        self.index = index
        self.path = path
        self.heading = heading
        self.level = level
        self.order_index = order_index
        self.logical_id = logical_id  # only set for "old" side


def _heading_similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio()


def _fuzzy_score(new: MatchableNode, old: MatchableNode) -> float:
    score = _heading_similarity(new.heading, old.heading)
    if new.level == old.level:
        score += 0.15
    old_parent_path = " > ".join(old.path.split(" > ")[:-1])
    new_parent_path = " > ".join(new.path.split(" > ")[:-1])
    if old_parent_path and old_parent_path == new_parent_path:
        score += 0.15
    return score


def assign_logical_ids(
    old_nodes: list[MatchableNode],
    new_nodes: list[MatchableNode],
) -> dict[int, str]:
    """
    Returns {new_node.index: logical_id} for every node in new_nodes.
    old_nodes must have .logical_id populated; new_nodes' logical_id is
    ignored (that's what we're computing).
    """
    result: dict[int, str] = {}
    used_old_ids: set[str] = set()

    # Pass 1: exact path match.
    old_by_path: dict[str, MatchableNode] = {}
    for old in old_nodes:
        old_by_path.setdefault(old.path, old)  # first one wins on dup paths

    for new in new_nodes:
        old = old_by_path.get(new.path)
        if old is not None and old.logical_id not in used_old_ids:
            result[new.index] = old.logical_id
            used_old_ids.add(old.logical_id)

    # Pass 2: fuzzy match on everything unmatched so far.
    unmatched_new = [n for n in new_nodes if n.index not in result]
    unmatched_old = [o for o in old_nodes if o.logical_id not in used_old_ids]

    # Score every candidate pair once, then greedily assign
    # highest-scoring pairs first so the best matches win contested claims.
    candidates = []
    for new in unmatched_new:
        for old in unmatched_old:
            s = _fuzzy_score(new, old)
            if s >= SIMILARITY_THRESHOLD:
                candidates.append((s, new.index, old.logical_id))
    candidates.sort(reverse=True, key=lambda c: c[0])

    claimed_new = set()
    for score, new_index, old_logical_id in candidates:
        if new_index in claimed_new or old_logical_id in used_old_ids:
            continue
        result[new_index] = old_logical_id
        used_old_ids.add(old_logical_id)
        claimed_new.add(new_index)

    # Pass 3: anything left is genuinely new.
    for new in new_nodes:
        if new.index not in result:
            result[new.index] = str(uuid4())

    return result
