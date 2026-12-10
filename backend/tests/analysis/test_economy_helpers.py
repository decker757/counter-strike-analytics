import pytest

from src.analysis.economy_analyzer import (
    _money_bracket,
    _money_difference_bucket,
    _swing_between,
)


@pytest.mark.parametrize(
    ("difference", "bucket"),
    [
        (-5001, "disadvantage_large"),
        (-5000, "disadvantage_small"),
        (-1001, "disadvantage_small"),
        (-1000, "even"),
        (1000, "even"),
        (1001, "advantage_small"),
        (5000, "advantage_small"),
        (5001, "advantage_large"),
    ],
)
def test_money_difference_bucket_boundaries(difference, bucket):
    assert _money_difference_bucket(difference) == bucket


@pytest.mark.parametrize(
    ("average", "bracket"),
    [(2499, "low_money"), (2500, "medium_money"), (3999, "medium_money"), (4000, "high_money")],
)
def test_money_bracket(average, bracket):
    assert _money_bracket(average) == bracket


def test_swing_detects_reset_and_recovery():
    assert _swing_between(4000, 1500) == ("reset", "was economically reset")
    assert _swing_between(1500, 4000) == ("recovery", "recovered economy to full buy")


def test_no_swing_without_crossing_both_thresholds():
    assert _swing_between(3000, 1500) is None
    assert _swing_between(1500, 3000) is None
    assert _swing_between(0, 0) is None
