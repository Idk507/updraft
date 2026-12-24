"""The planner must see the end of a long box, or it cannot tell that its text was added there."""

from updraft_host.uia import live


class Box:
    def __init__(self, text: str) -> None:
        self.Value = text

    def GetValuePattern(self) -> "Box":
        return self


def test_a_long_value_keeps_its_start_and_its_end() -> None:
    value = live._short(live._value_of(Box("start " + "x" * 500 + " ZEBRA-END"), "Edit") or "")
    assert value is not None and len(value) <= live.MAX_VALUE
    assert value.startswith("start ") and value.endswith(" ZEBRA-END")


def test_inv9_a_box_named_after_its_long_text_is_still_named_after_its_value() -> None:
    box = Box("secret " * 80)
    box.Name = box.Value
    assert live._name_of(box, "Edit") == live._short(box.Value)


def test_inv5_the_whole_value_is_kept_for_comparing() -> None:
    before, after = "a" * 400, "a" * 150 + "EDITED" + "a" * 244
    assert live._value_of(Box(before), "Edit") != live._value_of(Box(after), "Edit")


def test_a_short_value_is_unchanged() -> None:
    assert live._value_of(Box("short"), "Edit") == "short"
