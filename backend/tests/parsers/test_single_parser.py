"""Guard: DemoParser is the only code that talks to demoparser2.

A second parser path is how the web server and the analysis code came to disagree
about rounds. New demo data goes through src/parsers/demo_parser.py.
"""

import re
from pathlib import Path

BACKEND = Path(__file__).parents[2]
IMPORTS_DEMOPARSER2 = re.compile(r"^\s*(from|import)\s+demoparser2\b", re.MULTILINE)


def test_only_demo_parser_imports_demoparser2():
    importers = set()
    for folder in ("src", "examples"):
        for path in (BACKEND / folder).rglob("*.py"):
            if IMPORTS_DEMOPARSER2.search(path.read_text()):
                importers.add(path.relative_to(BACKEND))

    assert importers == {Path("src/parsers/demo_parser.py")}
