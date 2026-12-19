import pytest

from app.services.ratings import SCALE, compute_overall, label_for, round_rating


def test_scale_has_five_labelled_levels():
    assert SCALE == {1: "Needs Improvement", 2: "Below Expectations", 3: "Meets Expectations",
                     4: "Exceeds Expectations", 5: "Outstanding"}


def test_weighted_average():
    assert compute_overall([(4, 60), (5, 40)]) == 4.4
    assert compute_overall([(5, 100)]) == 5.0
    assert compute_overall([(1, 50), (5, 50)]) == 3.0
    assert compute_overall([(2, 1), (3, 2)]) == 2.7  # 8/3 = 2.666...


def test_equal_weights_when_every_weight_is_zero():
    assert compute_overall([(4, 0), (5, 0)]) == 4.5
    # a zero weight next to real weights means "does not count"
    assert compute_overall([(1, 0), (5, 10)]) == 5.0


@pytest.mark.parametrize("pairs,expected", [
    ([(3, 1), (4, 1)], 3.5),            # 3.5 exactly
    ([(3, 11), (4, 9)], 3.5),           # 3.45 -> rounds half up, not banker's
    ([(3, 12), (4, 8)], 3.4),           # 3.4
    ([(2, 1), (3, 1)], 2.5),
    ([(4, 1), (5, 1)], 4.5),
    ([(1, 1), (2, 1)], 1.5),
])
def test_rounding_is_half_up(pairs, expected):
    assert compute_overall(pairs) == expected


@pytest.mark.parametrize("rating,label", [
    (1.0, "Needs Improvement"), (1.4, "Needs Improvement"), (1.5, "Below Expectations"),
    (2.4, "Below Expectations"), (2.5, "Meets Expectations"), (3.0, "Meets Expectations"),
    (3.4, "Meets Expectations"), (3.5, "Exceeds Expectations"), (4.4, "Exceeds Expectations"),
    (4.5, "Outstanding"), (5.0, "Outstanding"),
])
def test_label_boundaries(rating, label):
    assert label_for(rating) == label


def test_label_follows_the_displayed_rating():
    assert label_for(3.45) == label_for(round_rating(3.45)) == "Exceeds Expectations"


@pytest.mark.parametrize("bad", [[], [(0, 10)], [(6, 10)], [(3, -1)]])
def test_invalid_input_raises(bad):
    with pytest.raises(ValueError):
        compute_overall(bad)
