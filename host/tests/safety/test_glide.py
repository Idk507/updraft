"""R4: the path of the pointer."""

from updraft_host.input.glide import GLIDE_STEPS, NEAR_PX, ease_out, glide_path


def test_the_path_ends_exactly_on_the_target_and_is_ease_out() -> None:
    path = glide_path((0, 0), (1000, 400))
    assert len(path) == GLIDE_STEPS and path[-1] == (1000, 400)
    xs = [p[0] for p in path]
    assert xs == sorted(xs)
    gaps = [b - a for a, b in zip([0, *xs], xs, strict=False)]
    assert gaps[0] > gaps[-1]  # fast first, gentle last
    assert ease_out(0) == 0 and ease_out(1) == 1


def test_a_target_that_is_already_there_needs_no_path() -> None:
    assert glide_path((100, 100), (100 + NEAR_PX - 1, 100)) == []
    assert glide_path((100, 100), (100, 100)) == []


def test_it_works_in_every_direction() -> None:
    assert glide_path((500, 500), (0, 0))[-1] == (0, 0)
    assert glide_path((0, 500), (500, 0))[-1] == (500, 0)
