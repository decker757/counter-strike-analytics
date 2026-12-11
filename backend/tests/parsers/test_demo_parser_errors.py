"""DemoParser logs demo data it can't read instead of dropping it silently."""

import pandas as pd
import pytest
from loguru import logger

from src.parsers import DemoParser


class _FakeDemo:
    """Stands in for demoparser2: named events either raise or return given rows."""

    def __init__(self, rows: dict[str, pd.DataFrame], failing: set[str] = frozenset()):
        self.rows = rows
        self.failing = failing

    def parse_event(self, name: str) -> pd.DataFrame:
        if name in self.failing:
            raise RuntimeError("corrupt event")
        return self.rows.get(name, pd.DataFrame())


def parser_over(fake: _FakeDemo) -> DemoParser:
    """A DemoParser over fake events, with no rounds, so no demo file is needed."""
    parser = DemoParser.__new__(DemoParser)
    parser._parser = fake
    parser._rounds = []
    return parser


@pytest.fixture
def warnings() -> list[str]:
    messages: list[str] = []
    handler = logger.add(messages.append, level="WARNING", format="{message}")
    yield messages
    logger.remove(handler)


def test_failing_event_parse_is_logged(warnings: list[str]):
    parser = parser_over(_FakeDemo({}, failing={"round_end"}))

    assert parser._parse_event_or_empty("round_end").empty
    assert any("round_end" in message for message in warnings)


def test_unreadable_bomb_plants_are_logged(warnings: list[str]):
    bad_plant = pd.DataFrame({"tick": ["not-a-tick"], "user_steamid": ["1"], "user_name": ["p"]})
    parser = parser_over(_FakeDemo({"bomb_planted": bad_plant}))

    assert parser.get_bomb_events() == []
    assert any("bomb_planted" in message for message in warnings)
