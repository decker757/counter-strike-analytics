"""Team-level macro analysis: what each side is doing as a unit, not per player.

First piece: a rule-based round-phase tagger (default, contact, execute A/B,
fake, CT push/stack/rotate). Maps need a ``config/maps/<map>_macro.json``;
only Dust2 has one so far.
"""

from .phase_tagger import PhaseSegment, RoundPhases, RoundPhaseTagger, extract_deaths
from .zones import MacroMap, has_macro_config

__all__ = [
    "MacroMap",
    "PhaseSegment",
    "RoundPhaseTagger",
    "RoundPhases",
    "extract_deaths",
    "has_macro_config",
]
