import math
import os
import re
import time
from datetime import datetime, timezone

import pandas as pd
import requests

ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/html, */*",
}

TEAM_COLUMNS = [
    "league",
    "season",
    "game",
    "league_id",
    "season_id",
    "game_id",
    "date",
    "home_team_id",
    "away_team_id",
    "home_team",
    "away_team",
    "away_team_code",
    "home_team_code",
    "away_points",
    "away_expected_points",
    "away_goals",
    "away_xg",
    "away_np_xg",
    "away_np_xg_difference",
    "away_ppda",
    "away_deep_completions",
    "home_points",
    "home_expected_points",
    "home_goals",
    "home_xg",
    "home_np_xg",
    "home_np_xg_difference",
    "home_ppda",
    "home_deep_completions",
]

SHOT_COLUMNS = [
    "league",
    "season",
    "game",
    "team",
    "player",
    "league_id",
    "season_id",
    "game_id",
    "date",
    "shot_id",
    "team_id",
    "player_id",
    "assist_player_id",
    "assist_player",
    "xg",
    "location_x",
    "location_y",
    "minute",
    "body_part",
    "situation",
    "result",
]

ESPN_TEAM_MAP = {
    "AFC Bournemouth": "Bournemouth",
    "Brighton & Hove Albion": "Brighton",
    "Coventry City": "Coventry",
    "Hull City": "Hull",
    "Ipswich Town": "Ipswich",
    "Leeds United": "Leeds",
    "Leicester City": "Leicester",
    "Luton Town": "Luton",
    "Man City": "Manchester City",
    "Man Utd": "Manchester United",
    "Newcastle": "Newcastle United",
    "Nott'm Forest": "Nottingham Forest",
    "Sheffield Utd": "Sheffield United",
    "Spurs": "Tottenham",
    "Tottenham Hotspur": "Tottenham",
    "West Ham United": "West Ham",
    "Wolves": "Wolverhampton Wanderers",
}

TEAM_CODES = {
    "Arsenal": "ARS",
    "Aston Villa": "AVL",
    "Bournemouth": "BOU",
    "Brentford": "BRE",
    "Brighton": "BRI",
    "Burnley": "BUR",
    "Chelsea": "CHE",
    "Coventry": "COV",
    "Crystal Palace": "CRY",
    "Everton": "EVE",
    "Fulham": "FLH",
    "Hull": "HUL",
    "Ipswich": "IPS",
    "Leeds": "LEE",
    "Leicester": "LEI",
    "Liverpool": "LIV",
    "Luton": "LUT",
    "Manchester City": "MCI",
    "Manchester United": "MUN",
    "Newcastle United": "NEW",
    "Nottingham Forest": "NFO",
    "Sheffield United": "SHU",
    "Southampton": "SOU",
    "Sunderland": "SUN",
    "Tottenham": "TOT",
    "West Ham": "WHU",
    "Wolverhampton Wanderers": "WOL",
}


def standardize_club(name: str) -> str:
    clean = str(name or "").strip()
    return ESPN_TEAM_MAP.get(clean, clean)


def club_code(name: str) -> str:
    std = standardize_club(name)
    if std in TEAM_CODES:
        return TEAM_CODES[std]
    letters = re.sub(r"[^A-Za-z]", "", std).upper()
    return letters[:3] or "UNK"


def get_current_season_info():
    now = datetime.now(timezone.utc)
    start_year = now.year if now.month >= 7 else now.year - 1
    season_str = f"{str(start_year)[-2:]}{str(start_year + 1)[-2:]}"
    return start_year, season_str


def get_rolling_seasons(window: int = 3):
    start_year, _ = get_current_season_info()
    seasons = []
    for i in range(window - 1, -1, -1):
        y1 = start_year - i
        y2 = y1 + 1
        seasons.append(f"{str(y1)[-2:]}{str(y2)[-2:]}")
    return seasons


def is_understat_online() -> bool:
    """Quick health check before invoking soccerdata so maintenance outages fail fast."""
    try:
        r = requests.get("https://understat.com/league/EPL", headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return False
        body = r.text
        if "We will come back soon" in body or "datesData" not in body:
            return False
        return True
    except Exception:
        return False


def try_understat_soccerdata(rolling_seasons):
    import soccerdata as sd

    understat = sd.Understat(leagues=["ENG-Premier League"], seasons=rolling_seasons)
    df_teams = understat.read_team_match_stats().reset_index()
    if isinstance(df_teams.columns, pd.MultiIndex):
        df_teams.columns = ["_".join(col).strip("_") for col in df_teams.columns.values]

    df_shots = understat.read_shot_events().reset_index()
    if isinstance(df_shots.columns, pd.MultiIndex):
        df_shots.columns = ["_".join(col).strip("_") for col in df_shots.columns.values]

    return df_teams, df_shots


def parse_minute(clock_str: str) -> int:
    text = str(clock_str or "").strip()
    m = re.match(r"(\d+)(?:\+(\d+))?", text)
    if not m:
        return 45
    base = int(m.group(1))
    extra = int(m.group(2)) if m.group(2) else 0
    return min(105, base + extra)


def parse_body_part(commentary_text: str, play_type: str) -> str:
    combined = f"{play_type} {commentary_text}".lower()
    if "header" in combined or "head" in combined:
        return "Head"
    if "left footed" in combined or "left foot" in combined:
        return "Left Foot"
    if "right footed" in combined or "right foot" in combined:
        return "Right Foot"
    return "Other"


def parse_situation(commentary_text: str, play_type: str) -> str:
    combined = f"{play_type} {commentary_text}".lower()
    if "penalty" in combined:
        return "Penalty"
    if "free-kick" in combined or "free kick" in combined:
        return "Direct Freekick"
    if "following a corner" in combined or "from a corner" in combined:
        return "From Corner"
    if "set piece" in combined:
        return "Set Piece"
    return "Open Play"


def parse_result(play_type: str, scoring_play: bool) -> str:
    t = (play_type or "").lower()
    if "own goal" in t:
        return "Own Goal"
    if scoring_play or ("goal" in t and "miss" not in t and "save" not in t):
        return "Goal"
    if "woodwork" in t or "post" in t or "bar" in t:
        return "Shot On Post"
    if "block" in t:
        return "Blocked Shot"
    if "on target" in t or "saved" in t:
        return "Saved Shot"
    return "Missed Shot"


def compute_geometric_xg(x: float, y: float, body_part: str, situation: str, commentary: str) -> float:
    """
    Calibrated logistic geometric xG model using exact Opta/ESPN pitch coordinates
    (x, y in [0, 1] where x=1.0 is attacked goal line and y=0.5 is goal center).
    """
    if situation == "Penalty":
        return 0.76

    # Standard 105m x 68m pitch; goal posts at x=105, y=34 +/- 3.66
    dx = max(0.4, (1.0 - max(0.0, min(1.0, x))) * 105.0)
    dy = abs(max(0.0, min(1.0, y)) - 0.5) * 68.0
    dist = math.hypot(dx, dy)

    # Visible goal angle (radians)
    goal_half = 3.66
    denom = dx * dx + dy * dy - goal_half * goal_half
    if denom <= 0:
        angle = math.pi / 2.0
    else:
        angle = math.atan2(2.0 * goal_half * dx, denom)
        if angle < 0:
            angle += math.pi

    logit = -1.22 - 0.118 * dist + 1.52 * angle
    if body_part == "Head":
        logit -= 0.52
    if situation == "Direct Freekick":
        logit -= 0.35
    elif situation == "From Corner":
        logit -= 0.12

    text_lower = (commentary or "").lower()
    if "very close range" in text_lower or "six yard box" in text_lower:
        logit += 0.45
    elif "outside the box" in text_lower:
        logit -= 0.20

    prob = 1.0 / (1.0 + math.exp(-logit))
    return round(max(0.015, min(0.92, prob)), 6)


def poisson_expected_points(home_xg: float, away_xg: float):
    def pmf(lam: float, k: int) -> float:
        return math.exp(-lam) * (lam**k) / math.factorial(k)

    h_lam = max(0.05, home_xg)
    a_lam = max(0.05, away_xg)
    hw = dr = aw = 0.0
    for h in range(9):
        ph = pmf(h_lam, h)
        for a in range(9):
            pa = pmf(a_lam, a)
            p = ph * pa
            if h > a:
                hw += p
            elif h == a:
                dr += p
            else:
                aw += p
    return round(hw * 3.0 + dr, 4), round(aw * 3.0 + dr, 4)


def iter_season_months(start_year: int):
    now = datetime.now(timezone.utc)
    y, m = start_year, 8
    while (y < now.year) or (y == now.year and m <= now.month):
        yield f"{y}{m:02d}"
        m += 1
        if m > 12:
            m = 1
            y += 1


def is_shot_event(play_type: str) -> bool:
    t = (play_type or "").lower()
    if not t:
        return False
    if "own goal" in t:
        return True
    if any(k in t for k in ("shot", "goal", "penalty - scored", "penalty - saved", "penalty - missed")):
        return True
    return False


def fetch_missing_espn_matches(existing_teams: pd.DataFrame):
    """
    Fetches all finished current-season Premier League matches from ESPN's free public
    API that are not yet present in team_shooting.csv, extracting full shot coordinates.
    """
    start_year, season_str = get_current_season_info()

    existing_keys = set()
    if not existing_teams.empty:
        curr_df = existing_teams[existing_teams["season"].astype(str) == str(season_str)]
        for _, row in curr_df.iterrows():
            existing_keys.add(
                (standardize_club(row["home_team"]), standardize_club(row["away_team"]))
            )

    completed_events = []
    seen_event_ids = set()

    for ym in iter_season_months(start_year):
        url = f"{ESPN_BASE}/scoreboard?dates={ym}"
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code != 200:
                continue
            data = r.json()
        except Exception as exc:
            print(f"⚠️ ESPN scoreboard fetch failed for {ym}: {exc}")
            continue

        for ev in data.get("events", []):
            ev_id = str(ev.get("id", ""))
            if not ev_id or ev_id in seen_event_ids:
                continue
            status = ev.get("status", {}).get("type", {})
            if not status.get("completed"):
                continue
            comps = ev.get("competitions", [])
            if not comps:
                continue
            comp = comps[0]
            competitors = comp.get("competitors", [])
            home_c = next((c for c in competitors if c.get("homeAway") == "home"), None)
            away_c = next((c for c in competitors if c.get("homeAway") == "away"), None)
            if not home_c or not away_c:
                continue

            home_name = standardize_club(home_c["team"]["displayName"])
            away_name = standardize_club(away_c["team"]["displayName"])
            if (home_name, away_name) in existing_keys:
                continue

            seen_event_ids.add(ev_id)
            completed_events.append(
                {
                    "event_id": ev_id,
                    "date_iso": ev.get("date", ""),
                    "home_id": int(home_c["team"].get("id", 0)),
                    "away_id": int(away_c["team"].get("id", 0)),
                    "home_team": home_name,
                    "away_team": away_name,
                    "home_goals": int(home_c.get("score", 0) or 0),
                    "away_goals": int(away_c.get("score", 0) or 0),
                }
            )

    print(f"📡 ESPN fallback found {len(completed_events)} new finished matches for season {season_str}.")

    new_team_rows = []
    new_shot_rows = []

    for idx, ev in enumerate(completed_events, start=1):
        ev_id = ev["event_id"]
        try:
            sr = requests.get(f"{ESPN_BASE}/summary?event={ev_id}", headers=HEADERS, timeout=15)
            if sr.status_code != 200:
                continue
            summary = sr.json()
        except Exception as exc:
            print(f"⚠️ ESPN summary failed for {ev_id}: {exc}")
            continue

        raw_date = ev["date_iso"]
        try:
            dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
            date_str = dt.strftime("%Y-%m-%d %H:%M:%S")
            date_short = dt.strftime("%Y-%m-%d")
        except Exception:
            date_str = raw_date
            date_short = raw_date[:10]

        game_label = f"{date_short} {ev['home_team']}-{ev['away_team']}"
        home_xg = 0.0
        away_xg = 0.0
        home_np_xg = 0.0
        away_np_xg = 0.0

        for c in summary.get("commentary", []):
            play = c.get("play") or {}
            play_type = (play.get("type") or {}).get("text", "")
            if not is_shot_event(play_type):
                continue

            text = c.get("text") or play.get("text") or ""
            raw_x = play.get("fieldPositionX")
            raw_y = play.get("fieldPositionY")
            if raw_x is None or raw_y is None:
                continue

            x = round(max(0.0, min(1.0, float(raw_x) / 100.0)), 6)
            y = round(max(0.0, min(1.0, float(raw_y) / 100.0)), 6)

            team_raw = (play.get("team") or {}).get("displayName", "")
            team_name = standardize_club(team_raw)
            team_id = int((play.get("team") or {}).get("id", 0) or 0)

            participants = play.get("participants") or []
            shooter_obj = (participants[0].get("athlete") or {}) if len(participants) > 0 else {}
            assist_obj = (participants[1].get("athlete") or {}) if len(participants) > 1 else {}
            player_name = shooter_obj.get("displayName") or "Unknown"
            player_id = shooter_obj.get("id") or ""
            assist_name = assist_obj.get("displayName") or ""
            assist_id = assist_obj.get("id") or ""

            minute = parse_minute((c.get("time") or {}).get("displayValue") or (play.get("clock") or {}).get("displayValue"))
            body_part = parse_body_part(text, play_type)
            situation = parse_situation(text, play_type)
            result = parse_result(play_type, bool(play.get("scoringPlay")))

            if result == "Own Goal":
                xg = 0.0
            else:
                xg = compute_geometric_xg(x, y, body_part, situation, text)

            is_home_shot = team_name == ev["home_team"]
            if result != "Own Goal":
                if is_home_shot:
                    home_xg += xg
                    if situation != "Penalty":
                        home_np_xg += xg
                else:
                    away_xg += xg
                    if situation != "Penalty":
                        away_np_xg += xg

            shot_id = str(play.get("id") or f"{ev_id}_{minute}_{len(new_shot_rows)}")
            new_shot_rows.append(
                {
                    "league": "ENG-Premier League",
                    "season": season_str,
                    "game": game_label,
                    "team": team_name,
                    "player": player_name,
                    "league_id": 1,
                    "season_id": start_year,
                    "game_id": int(ev_id),
                    "date": date_str,
                    "shot_id": shot_id,
                    "team_id": team_id,
                    "player_id": player_id,
                    "assist_player_id": assist_id,
                    "assist_player": assist_name,
                    "xg": xg,
                    "location_x": x,
                    "location_y": y,
                    "minute": minute,
                    "body_part": body_part,
                    "situation": situation,
                    "result": result,
                }
            )

        home_pts = 3 if ev["home_goals"] > ev["away_goals"] else (1 if ev["home_goals"] == ev["away_goals"] else 0)
        away_pts = 3 if ev["away_goals"] > ev["home_goals"] else (1 if ev["away_goals"] == ev["home_goals"] else 0)
        home_xpts, away_xpts = poisson_expected_points(home_xg, away_xg)

        new_team_rows.append(
            {
                "league": "ENG-Premier League",
                "season": season_str,
                "game": game_label,
                "league_id": 1,
                "season_id": start_year,
                "game_id": int(ev_id),
                "date": date_str,
                "home_team_id": ev["home_id"],
                "away_team_id": ev["away_id"],
                "home_team": ev["home_team"],
                "away_team": ev["away_team"],
                "away_team_code": club_code(ev["away_team"]),
                "home_team_code": club_code(ev["home_team"]),
                "away_points": away_pts,
                "away_expected_points": away_xpts,
                "away_goals": ev["away_goals"],
                "away_xg": round(away_xg, 6),
                "away_np_xg": round(away_np_xg, 6),
                "away_np_xg_difference": round(away_np_xg - home_np_xg, 6),
                "away_ppda": 0.0,
                "away_deep_completions": 0,
                "home_points": home_pts,
                "home_expected_points": home_xpts,
                "home_goals": ev["home_goals"],
                "home_xg": round(home_xg, 6),
                "home_np_xg": round(home_np_xg, 6),
                "home_np_xg_difference": round(home_np_xg - away_np_xg, 6),
                "home_ppda": 0.0,
                "home_deep_completions": 0,
            }
        )

        if idx % 15 == 0:
            time.sleep(0.25)

    return pd.DataFrame(new_team_rows, columns=TEAM_COLUMNS), pd.DataFrame(new_shot_rows, columns=SHOT_COLUMNS)


def write_season_shot_shards(df_shots: pd.DataFrame, out_dir: str = "data"):
    """Writes lightweight per-season shot CSV shards (shots_2627.csv, etc.) for fast PWA loads."""
    if df_shots.empty or "season" not in df_shots.columns:
        return
    os.makedirs(out_dir, exist_ok=True)
    for season_val, group in df_shots.groupby(df_shots["season"].astype(str)):
        clean_code = re.sub(r"[^0-9]", "", str(season_val))
        if not clean_code:
            continue
        shard_path = os.path.join(out_dir, f"shots_{clean_code}.csv")
        group.to_csv(shard_path, index=False)
        print(f"✅ Wrote shot shard {shard_path} ({len(group)} rows)")


def extract_and_save():
    os.makedirs("data", exist_ok=True)
    teams_path = "data/team_shooting.csv"
    shots_path = "data/understat_shots.csv"

    rolling_seasons = get_rolling_seasons(3)
    print(f"Extracting data for rolling seasons: {rolling_seasons}")

    # 1. Try official Understat via soccerdata if Understat is online
    if is_understat_online():
        print("✅ Understat is online — extracting via soccerdata...")
        try:
            df_teams, df_shots = try_understat_soccerdata(rolling_seasons)
            if not df_teams.empty:
                df_teams.to_csv(teams_path, index=False)
                print(f"✅ Team stats saved to {teams_path} ({len(df_teams)} rows)")
            if not df_shots.empty:
                df_shots.to_csv(shots_path, index=False)
                write_season_shot_shards(df_shots)
                print(f"✅ Shot events saved to {shots_path} ({len(df_shots)} rows)")
            return
        except Exception as exc:
            print(f"⚠️ soccerdata Understat extraction failed ({exc}); falling back to ESPN public API...")
    else:
        print("⚠️ Understat.com is currently offline/maintenance — using ESPN public API fallback while preserving historical Understat data.")

    # 2. Load existing historical CSVs (preserves 2425, 2526, and existing Understat 2627 matches)
    existing_teams = pd.read_csv(teams_path) if os.path.exists(teams_path) else pd.DataFrame(columns=TEAM_COLUMNS)
    existing_shots = pd.read_csv(shots_path) if os.path.exists(shots_path) else pd.DataFrame(columns=SHOT_COLUMNS)

    new_teams, new_shots = fetch_missing_espn_matches(existing_teams)

    if not new_teams.empty:
        combined_teams = pd.concat([existing_teams, new_teams], ignore_index=True)
        combined_teams["season_str"] = combined_teams["season"].astype(str)
        combined_teams = combined_teams[combined_teams["season_str"].isin(rolling_seasons)]
        combined_teams = combined_teams.drop_duplicates(subset=["season_str", "home_team", "away_team"], keep="first")
        combined_teams = combined_teams.sort_values(["season_str", "date"]).drop(columns=["season_str"])
        combined_teams.to_csv(teams_path, index=False)
        print(f"✅ Updated {teams_path}: +{len(new_teams)} new matches (total {len(combined_teams)} rows)")
    else:
        print(f"ℹ️ No new matches to append to {teams_path} (total {len(existing_teams)} rows)")

    if not new_shots.empty:
        combined_shots = pd.concat([existing_shots, new_shots], ignore_index=True)
        combined_shots["season_str"] = combined_shots["season"].astype(str)
        combined_shots = combined_shots[combined_shots["season_str"].isin(rolling_seasons)]
        combined_shots = combined_shots.drop_duplicates(subset=["game_id", "shot_id"], keep="first")
        combined_shots = combined_shots.sort_values(["season_str", "date", "minute"]).drop(columns=["season_str"])
        combined_shots.to_csv(shots_path, index=False)
        write_season_shot_shards(combined_shots)
        print(f"✅ Updated {shots_path}: +{len(new_shots)} new shots (total {len(combined_shots)} rows)")
    else:
        write_season_shot_shards(existing_shots)
        print(f"ℹ️ No new shots to append to {shots_path} (total {len(existing_shots)} rows)")


if __name__ == "__main__":
    extract_and_save()
