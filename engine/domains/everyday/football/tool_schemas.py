"""The model-facing definitions of the Football slip tools (engine/domains/everyday/football/tools/)."""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

DATE = {"type": "string", "format": "date"}
LEAGUE = {"type": "string", "enum": ["I1", "I2"], "description": "I1 Serie A, I2 Serie B"}
_PRICE = {"type": "number", "description": "Decimal odds"}
PRICES = {"type": "object", "description": "Decimal odds of one bookmaker (1, X, 2, over_2.5, under_2.5...)",
          "properties": {"1": _PRICE, "X": _PRICE, "2": _PRICE, "over_2.5": _PRICE, "under_2.5": _PRICE}}
ODDS_1X2 = {"type": "object", "description": "1X2 decimal odds", "properties": {"1": _PRICE, "X": _PRICE, "2": _PRICE}}
TEAM_NEWS = {"type": "object", "description": "News of one team found with web_search (cite the sources in the answer)",
             "properties": {
                 "attack_missing": {"type": "number", "description": "Share 0-1 of the team's attacking output "
                                    "missing (injured / suspended scorers and creators, by minutes x goals+assists)"},
                 "defence_missing": {"type": "number", "description": "Share 0-1 of the defence missing "
                                     "(goalkeeper, centre-backs...)"},
                 "european_match_days_before": {"type": "integer", "description": "Days since its European match, "
                                                "if it played one this week"},
                 "coach_change": {"type": "boolean", "description": "A new coach this week (shown: no effect)"},
                 "notes": {"type": "string", "description": "The news in a few words (shown, not computed)"}}}
MATCH = {"type": "object", "properties": {
    "home": {"type": "string", "description": "Home team as written (Juve, l'Inter...)"},
    "away": {"type": "string", "description": "Away team as written"},
    "league": {"type": "string", "enum": ["I1", "I2"], "description": "I1 Serie A, I2 Serie B (found when omitted)"},
    "date": {**DATE, "description": "Match day (from the fixtures when omitted)"},
    "odds": {"type": "object", "description": "Prices by bookmaker name, e.g. {\"snai\": {...}}: used for the value; the "
                                              "archive's own prices are added", "additionalProperties": PRICES},
    "news": {"type": "object", "description": "Team news newer than the archive",
             "properties": {"home": TEAM_NEWS, "away": TEAM_NEWS,
                            "midweek": {"type": "boolean", "description": "A league match on a weekday"},
                            "weather": {"type": "string", "description": "only 'extreme' counts"},
                            "news_after_prices": {"type": "boolean", "description": "true when the news came out "
                                                  "after the bookmakers' prices (line-ups, late injuries)"}}}},
    "required": ["home", "away"]}

DATA_OPERATIONS = {
    "status": OperationSpec("What the archive holds: seasons, the last match played, the next fixtures and their age"),
    "update": OperationSpec("Downloads the current season of Serie A and B and the next fixtures with their prices "
                            "(football-data.co.uk, free); run it before an analysis when the fixtures are > 24 h old"),
    "fixtures": OperationSpec("The next matches of Serie A / B with the bookmakers' prices",
                              {"type": "object", "properties": {"league": LEAGUE, "since": DATE, "until": DATE}}),
}
DATA_DESCRIPTION = (
    "The Italian football archive on this computer (Serie A I1, Serie B I2 since 2013/14: results, shots on target, "
    "bookmakers' prices before the match and at the close) and the next fixtures with current prices. Online only "
    "for update (declared).")
DATA_PROPERTIES = {"action": {"type": "string", "enum": list(DATA_OPERATIONS), "description": "What to do"},
                   "league": LEAGUE, "since": {**DATE, "description": "Fixtures from this day"},
                   "until": {**DATE, "description": "Fixtures up to this day"}}
DATA_ANNOTATIONS = ToolAnnotations(read_only_hint=False, idempotent_hint=True, open_world_hint=True)

SLIP_DESCRIPTION = (
    "analizza_e_compila_schedina: analyses Italian football matches (Serie A / B) and composes the betting slip. "
    "Every number is computed by code: the base is the sharpest bookmaker prices without their margin (Shin), else "
    "a Dixon-Coles goal model; then the variables confirmed on held-out seasons and the team news you pass (bounded "
    "factors from the literature). Returns the probability of every market (1X2, double chance, Under/Over 1.5-3.5, "
    "Goal/NoGoal, likeliest scores), fair odds, the value of each price, the five pillars of the reasoning "
    "(statistical, physical, psychological, environmental, tactical), the slip and its measured hit rates, and the "
    "mandatory disclaimer. mode=probability: the most likely market of each match; mode=value: only prices that pay "
    "more than the outcome is worth. Never a stake.")
SLIP_PROPERTIES = {
    "matches": {"type": "array", "items": MATCH, "description": "The matches; omit to take the next fixtures"},
    "league": {"type": "string", "enum": ["I1", "I2"], "description": "Without matches: the fixtures of this league"},
    "since": {**DATE, "description": "Without matches: fixtures from this day"},
    "until": {**DATE, "description": "Without matches: fixtures up to this day"},
    "mode": {"type": "string", "enum": ["probability", "value"], "default": "probability",
             "description": "probability: likeliest market per match; value: prices worth more than they pay"},
    "size": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Picks on the slip (omitted: all)"},
    "markets": {"type": "array", "items": {"type": "string"}, "description": "Markets allowed (omitted: all)"},
    "min_edge": {"type": "number", "default": 0.05, "description": "Value mode: minimum edge (0.05 = 5%)"},
}
SLIP_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

STUDY_DESCRIPTION = (
    "Measures again on the archive what each variable adds beyond the prices (fit / choose / judge on separate "
    "seasons) and the hit rates of the slips, and saves the result the analyses use. Long (about 10 minutes): run "
    "it only when the user asks or after a season ends.")
STUDY_ANNOTATIONS = ToolAnnotations(read_only_hint=False, idempotent_hint=True, open_world_hint=False)

COUPON_MATCH = {"type": "object", "properties": {
    "home": {"type": "string", "description": "Home team as on the coupon"},
    "away": {"type": "string", "description": "Away team as on the coupon"},
    "odds": ODDS_1X2}, "required": ["home", "away"]}
POOLS_DESCRIPTION = (
    "Totocalcio (since 2022: 8 compulsory + 7-12 optional events; Il 13 = 8 + 5 chosen, F11 7+4 ... F3 2+1; only all "
    "right pays; EUR 1 a column). Without `fixed` it reads the week's coupon from the site (online), prices every "
    "event (engine, bookmaker prices, odds given, else the site's estimate), CHOOSES the most predictable optional "
    "events and computes the column (columns 1 = secca) or the system: the play, its chance, every formula's chance, "
    "systems for other budgets, the disclaimer. results=true: the latest played contest's results, from the site.")
POOLS_PROPERTIES = {
    "formula": {"type": "string", "enum": ["13", "F11", "F9", "F7", "F5", "F3"],
                "description": "13 = Il 13 (8 + 5 chosen) ... F3 = 2 + 1 (omitted: 13)"},
    "columns": {"type": "integer", "minimum": 1, "maximum": 8192,
                "description": "1 = secca; more = a system (F11 and 13 only)"},
    "fixed": {"type": "array", "items": COUPON_MATCH, "description": "The 8 compulsory events in order (omitted: "
                                                                    "the week's coupon)"},
    "optional": {"type": "array", "items": COUPON_MATCH, "description": "The optional events in order (7-12)"},
    "results": {"type": "boolean", "description": "The latest results, no play"},
}
