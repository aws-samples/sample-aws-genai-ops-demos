"""The scoring rules used before the 100-point budget (Settings > Scoring rules).

Older scoring tests pin their numbers to these rules and pass them explicitly,
which also proves that the scorers follow the rules they are given rather than
the built-in defaults. They do NOT pass scoring_rules.normalize: the highest
possible priority is 125 and complexity 114, which is why the defaults changed.
"""
import copy

import scoring_rules

LEGACY = copy.deepcopy(scoring_rules.DEFAULTS)
LEGACY["priority"].update({
    "startRed": 75, "startYellow": 50, "novaLimit": 15,
    "secCritical": 15, "secHigh": 10, "secModerate": 5,
    "bandCritical": 80, "bandHigh": 60, "bandMedium": 40, "bandLow": 20,
})
LEGACY["complexity"].update({"breakingCap": 45, "deprecatedCap": 24, "depsCap": 15})
