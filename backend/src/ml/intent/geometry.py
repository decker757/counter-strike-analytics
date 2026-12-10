"""Small 2D geometry helpers shared by the intent labeler and predictor."""

import math

Point = tuple[float, float]


def turn_angle(start: Point, mid: Point, end: Point) -> float:
    """Change of direction at mid, in radians (0 = straight on, pi = full reversal)."""
    first_heading = math.atan2(mid[1] - start[1], mid[0] - start[0])
    second_heading = math.atan2(end[1] - mid[1], end[0] - mid[0])
    difference = abs(second_heading - first_heading)
    if difference > math.pi:
        difference = 2 * math.pi - difference
    return difference
