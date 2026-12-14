"""Where an overlay's rules go (`runtimes/order.py`), against shipped A, B, G, W, C: G a guard rule, W a catch-all."""

from muxtower.runtimes.order import Entry, place, skeleton

S = ["A", "B", "G", "W", "C"]
GUARDS = frozenset({"G"})


def order(*entries: Entry | str, shipped: list[str] = S) -> list[str]:
    return place(shipped, [e if isinstance(e, Entry) else Entry(e) for e in entries], GUARDS).order


def test_a_new_rule_alone_goes_right_after_the_last_guard() -> None:
    assert order("N") == ["A", "B", "G", "N", "W", "C"]


def test_a_new_rule_before_a_shipped_one_in_the_file_goes_right_before_it() -> None:
    assert order("N", "W") == ["A", "B", "G", "N", "W", "C"]


def test_a_new_rule_after_a_shipped_one_in_the_file_goes_right_after_it_never_behind_the_next() -> None:
    assert order("W", "N") == ["A", "B", "G", "W", "N", "C"]


def test_a_neighbour_above_the_guards_does_not_lift_a_new_rule_above_them() -> None:
    placed = place(S, [Entry("A"), Entry("N")], GUARDS)
    assert placed.order == ["A", "B", "G", "N", "W", "C"]  # M1': the default slot, no guard warning
    assert placed.notes == ["rule N: placed after the guard rules, not next to A"]


def test_a_full_copy_keeps_its_own_rule_where_the_owner_put_it_and_a_new_shipped_rule_joins_its_neighbour() -> None:
    shipped = ["A", "B", "G", "W", "D", "C"]  # D added since the copy was made
    assert order("A", "B", "X", "G", "W", "C", shipped=shipped) == ["A", "B", "X", "G", "W", "D", "C"]


def test_an_explicit_anchor_onto_a_guard_puts_the_rule_there() -> None:
    assert order(Entry("N", before="G")) == ["A", "B", "N", "G", "W", "C"]
    assert order(Entry("N", after="A")) == ["A", "N", "B", "G", "W", "C"]


def test_an_anchored_rule_lifts_its_run_with_it_past_the_guard_check() -> None:
    """A run with an explicit anchor keeps its neighbour's slot (M1' is for anchor-free runs)."""
    assert order("A", Entry("N", after="A"), "M") == ["A", "N", "M", "B", "G", "W", "C"]


def test_a_run_of_two_new_rules_stays_together() -> None:
    assert order("N1", "N2", "W") == ["A", "B", "G", "N1", "N2", "W", "C"]
    assert order("W", "N1", "N2") == ["A", "B", "G", "W", "N1", "N2", "C"]
    assert order("N1", "N2") == ["A", "B", "G", "N1", "N2", "W", "C"]


def test_an_unknown_anchor_leaves_the_rule_where_it_was_placed_and_is_told() -> None:
    placed = place(S, [Entry("N", before="nope")], GUARDS)
    assert placed.order == ["A", "B", "G", "N", "W", "C"]
    assert placed.unknown_anchors == [("N", "nope")]


def test_a_reordered_current_copy_keeps_its_order() -> None:
    assert order("B", "A", "G", "C", "W") == ["B", "A", "G", "C", "W"]


def test_the_skeleton_places_each_unnamed_shipped_entry_next_to_its_nearest_placed_neighbour() -> None:
    assert skeleton(S, ["W"]) == S
    assert skeleton(S, ["C", "A"]) == ["C", "A", "B", "G", "W"]
    assert skeleton(S, []) == S


def test_without_guards_the_default_slot_is_first() -> None:
    assert place(S, [Entry("N")]).order == ["N", *S]
