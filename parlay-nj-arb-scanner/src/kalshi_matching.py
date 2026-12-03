"""Strict allowlisted game-winner matching; no fuzzy matching or futures."""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .kalshi import SERIES

# Full sportsbook names -> exchange ticker codes, not generic city substrings.
# Unknown/renamed teams fail closed until their mapping is reviewed.
TEAMS = {
    "basketball_nba": dict(line.split("|") for line in """
Atlanta Hawks|ATL
Boston Celtics|BOS
Brooklyn Nets|BKN
Charlotte Hornets|CHA
Chicago Bulls|CHI
Cleveland Cavaliers|CLE
Dallas Mavericks|DAL
Denver Nuggets|DEN
Detroit Pistons|DET
Golden State Warriors|GSW
Houston Rockets|HOU
Indiana Pacers|IND
Los Angeles Clippers|LAC
Los Angeles Lakers|LAL
Memphis Grizzlies|MEM
Miami Heat|MIA
Milwaukee Bucks|MIL
Minnesota Timberwolves|MIN
New Orleans Pelicans|NOP
New York Knicks|NYK
Oklahoma City Thunder|OKC
Orlando Magic|ORL
Philadelphia 76ers|PHI
Phoenix Suns|PHX
Portland Trail Blazers|POR
Sacramento Kings|SAC
San Antonio Spurs|SAS
Toronto Raptors|TOR
Utah Jazz|UTA
Washington Wizards|WAS
""".strip().splitlines()),
    "icehockey_nhl": dict(line.split("|") for line in """
Anaheim Ducks|ANA
Boston Bruins|BOS
Buffalo Sabres|BUF
Calgary Flames|CGY
Carolina Hurricanes|CAR
Chicago Blackhawks|CHI
Colorado Avalanche|COL
Columbus Blue Jackets|CBJ
Dallas Stars|DAL
Detroit Red Wings|DET
Edmonton Oilers|EDM
Florida Panthers|FLA
Los Angeles Kings|LA
Minnesota Wild|MIN
Montreal Canadiens|MTL
Nashville Predators|NSH
New Jersey Devils|NJ
New York Islanders|NYI
New York Rangers|NYR
Ottawa Senators|OTT
Philadelphia Flyers|PHI
Pittsburgh Penguins|PIT
San Jose Sharks|SJ
Seattle Kraken|SEA
St Louis Blues|STL
Tampa Bay Lightning|TB
Toronto Maple Leafs|TOR
Utah Mammoth|UTA
Vancouver Canucks|VAN
Vegas Golden Knights|VGK
Washington Capitals|WSH
Winnipeg Jets|WPG
""".strip().splitlines()),
}
# Only documented alternate spellings, never fuzzy abbreviations.
TEAMS["icehockey_nhl"]["St. Louis Blues"] = "STL"


def game_key(sport, event):
    teams = TEAMS.get(sport, {})
    home, away = teams.get(event.get("home_team")), teams.get(event.get("away_team"))
    if not home or not away or home == away:
        return None
    try:
        start = datetime.fromisoformat(str(event["commence_time"]).replace("Z", "+00:00"))
        if start.tzinfo is None:
            return None
    except (ValueError, TypeError, KeyError):
        return None
    # Kalshi game tickers use the original US/Eastern game date, not UTC date.
    local = start.astimezone(ZoneInfo("America/New_York"))
    months = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
    return f"{local.year % 100:02d}{months[local.month-1]}{local.day:02d}{away}{home}"


def match_market(sport, event, market):
    key = game_key(sport, event)
    if not key or market.get("event_ticker") != f"{SERIES[sport]}-{key}":
        return None
    if market.get("market_type") != "binary" or market.get("status") not in ("active", "open"):
        return None
    if str(market.get("notional_value_dollars")) not in ("1", "1.0", "1.00", "1.0000"):
        return None
    if market.get("result") or market.get("mve_collection_ticker"):
        return None
    # Keep only winner rules; never a spread, total, regulation-only, or combo.
    rule = str(market.get("rules_primary", "")).strip()
    if not re.match(r"^If .+ wins the .+ game originally scheduled for .+, then the market resolves to Yes\.$", rule, re.I):
        return None
    if any(word in rule.lower() for word in ("regulation", "quarter", "period", "half", "spread", "points")):
        return None
    if not str(market.get("rules_secondary", "")).strip():
        return None
    for team in (event["home_team"], event["away_team"]):
        if market.get("ticker") == f"{SERIES[sport]}-{key}-{TEAMS[sport][team]}":
            return team
    return None
