"""Intent helpers. src.ml.intent imports torch, which isn't in requirements.txt yet."""

import math

import pytest

pytest.importorskip("torch")

from src.ml.intent.geometry import turn_angle
from src.ml.intent.zone_graph import MapZoneGraph


def test_turn_angle():
    assert turn_angle((0, 0), (1, 0), (2, 0)) == 0
    assert turn_angle((0, 0), (1, 0), (1, 1)) == pytest.approx(math.pi / 2)
    assert turn_angle((0, 0), (1, 0), (0, 0)) == pytest.approx(math.pi)


def test_next_zone_follows_velocity():
    graph = MapZoneGraph("de_dust2")
    # long_doors centre is east of t_spawn's centre
    assert graph.predict_next_zone("t_spawn", vel_x=3.0, vel_y=0.5) == "long_doors"


def test_next_zone_stays_put_when_stationary():
    graph = MapZoneGraph("de_dust2")
    assert graph.predict_next_zone("mid", vel_x=0.2, vel_y=0.1) == "mid"
    assert graph.predict_next_zone(None, vel_x=3.0, vel_y=0.0) is None
