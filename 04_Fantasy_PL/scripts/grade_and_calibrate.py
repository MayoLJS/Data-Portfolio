#!/usr/bin/env python3
"""
EPL Hub — Weekly Pre-Deadline Prediction Snapshot, Post-GW Honest Grader,
Clamped Online Self-Calibrator, and New-Season FPL Rule Schema Watcher.

Pure Python stdlib (zero external pip packages). Runs in ~3 seconds.
Outputs consumed live by EPL Hub:
  - 04_Fantasy_PL/data/model_calibration.json
  - 04_Fantasy_PL/data/rules_config.json
  - 04_Fantasy_PL/data/snapshots/gw_<N>.json
  - 04_Fantasy_PL/data/fpl_schema_baseline.json
"""

from __future__ import annotations

import json
import math
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
SNAP_DIR = DATA_DIR / "snapshots"
CALIBRATION_PATH = DATA_DIR / "model_calibration.json"
RULES_PATH = DATA_DIR / "rules_config.json"
BASELINE_PATH = DATA_DIR / "fpl_schema_baseline.json"
ALERT_PATH = DATA_DIR / "schema_alert.txt"

FPL_BASE = "https://fantasy.premierleague.com/api"
USER_AGENT = "EPL-Hub-Calibrator/2.2"

POSITION_MAP = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
PRIORS = {
    "GKP": {"xG90": 0.00, "xA90": 0.01, "bonus90": 0.14, "yellows90": 0.05},
    "DEF": {"xG90": 0.05, "xA90": 0.07, "bonus90": 0.22, "yellows90": 0.16},
    "MID": {"xG90": 0.16, "xA90": 0.15, "bonus90": 0.24, "yellows90": 0.16},
    "FWD": {"xG90": 0.32, "xA90": 0.11, "bonus90": 0.28, "yellows90": 0.12},
}

DEFAULT_RULES = {
    "seasonVersion": "2026/27",
    "goalPoints": {"GKP": 10, "DEF": 6, "MID": 5, "FWD": 4},
    "assistPoints": 3,
    "cleanSheetPoints": {"GKP": 4, "DEF": 4, "MID": 1, "FWD": 0},
    "appearanceFullPoints": 2,
    "appearanceCameoPoints": 1,
    "defConEnabled": True,
    "defConBonusPoints": 2,
    "defConThresholdDef": 10,
    "defConThresholdMidFwd": 12,
    "goalsConcededStep": 2,
    "yellowCardPoints": -1,
    "transferHitCost": 4,
    "maxBankedFreeTransfers": 5,
    "horizonDecay": 0.94,
}


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def fetch_json(url: str) -> dict | list:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def poisson_pmf(lam: float, k: int) -> float:
    safe = max(0.02, lam)
    return math.exp(-safe) * (safe ** k) / math.factorial(k)


def exact_conceded_penalty(lam: float) -> float:
    safe = clamp(lam, 0.1, 5.0)
    return -sum((k // 2) * poisson_pmf(safe, k) for k in range(2, 11))


def load_or_init_rules() -> dict:
    if RULES_PATH.exists():
        try:
            loaded = json.loads(RULES_PATH.read_text(encoding="utf-8"))
            merged = {**DEFAULT_RULES, **loaded}
            return merged
        except Exception:
            pass
    RULES_PATH.write_text(json.dumps(DEFAULT_RULES, indent=2) + "\n", encoding="utf-8")
    return dict(DEFAULT_RULES)


def check_fpl_schema_changes(bootstrap: dict) -> None:
    elements = bootstrap.get("elements") or []
    if not elements:
        return
    current_keys = sorted(elements[0].keys())
    game_settings = bootstrap.get("game_settings") or {}
    watched_settings = {
        "squad_squadsize": game_settings.get("squad_squadsize"),
        "squad_team_limit": game_settings.get("squad_team_limit"),
        "transfers_cap": game_settings.get("transfers_cap"),
        "transfers_sell_on_fee": game_settings.get("transfers_sell_on_fee"),
    }
    current_baseline = {
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "elementKeys": current_keys,
        "gameSettings": watched_settings,
    }

    if not BASELINE_PATH.exists():
        BASELINE_PATH.write_text(json.dumps(current_baseline, indent=2) + "\n", encoding="utf-8")
        if ALERT_PATH.exists():
            ALERT_PATH.unlink()
        return

    prev = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    prev_keys = set(prev.get("elementKeys") or [])
    new_keys = sorted(set(current_keys) - prev_keys)
    prev_settings = prev.get("gameSettings") or {}
    changed_settings = {
        k: {"old": prev_settings.get(k), "new": v}
        for k, v in watched_settings.items()
        if prev_settings.get(k) != v
    }

    if new_keys or changed_settings:
        lines = [
            "### Automated FPL Season Rule / API Schema Change Detected",
            "",
            f"Detected at: `{current_baseline['updatedAt']}`",
            "",
        ]
        if new_keys:
            lines.append("**New `bootstrap-static.elements` fields:**")
            lines.extend(f"- `{k}`" for k in new_keys)
            lines.append("")
        if changed_settings:
            lines.append("**Changed `game_settings` values:**")
            for k, diff in changed_settings.items():
                lines.append(f"- `{k}`: `{diff['old']}` -> `{diff['new']}`")
            lines.append("")
        lines.append("Review `src/core/fplRules.ts` in `MayoLJS/epl-hub` and `04_Fantasy_PL/data/rules_config.json`.")
        ALERT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
        BASELINE_PATH.write_text(json.dumps(current_baseline, indent=2) + "\n", encoding="utf-8")
    else:
        if ALERT_PATH.exists():
            ALERT_PATH.unlink()


def get_next_unplayed_gw(events: list[dict], fixtures: list[dict]) -> int | None:
    unplayed = sorted({f["event"] for f in fixtures if f.get("event") and not f.get("finished")})
    if unplayed:
        return int(unplayed[0])
    nxt = next((e["id"] for e in events if e.get("is_next")), None)
    return int(nxt) if nxt else None


def predict_gw_snapshot(
    bootstrap: dict,
    fixtures: list[dict],
    target_gw: int,
    rules: dict,
) -> dict:
    teams = {t["id"]: t for t in bootstrap.get("teams") or []}
    played_gws = max(1, sum(1 for e in bootstrap.get("events") or [] if e.get("finished")))
    gw_fixtures = [f for f in fixtures if f.get("event") == target_gw and not f.get("finished")]

    # Map team_id -> list of (attack_mult, defense_mult, cs_prob, expected_conceded)
    team_fx: dict[int, list[tuple[float, float, float, float]]] = {}
    for fx in gw_fixtures:
        th = teams.get(fx["team_h"])
        ta = teams.get(fx["team_a"])
        if not th or not ta:
            continue
        h_att = clamp((1150 / max(920, ta.get("strength_defence_away", 1150))) * 1.075, 0.66, 1.45)
        a_att = clamp((1150 / max(920, th.get("strength_defence_home", 1150))) * 0.935, 0.66, 1.45)
        h_exp_con = clamp(1.38 * (ta.get("strength_attack_away", 1150) / max(920, th.get("strength_defence_home", 1150))) * 0.935, 0.35, 3.2)
        a_exp_con = clamp(1.38 * (th.get("strength_attack_home", 1150) / max(920, ta.get("strength_defence_away", 1150))) * 1.075, 0.35, 3.2)
        h_cs = clamp(math.exp(-h_exp_con) * 1.08, 0.06, 0.64)
        a_cs = clamp(math.exp(-a_exp_con) * 1.08, 0.06, 0.64)
        team_fx.setdefault(th["id"], []).append((h_att, clamp(1.38 / h_exp_con, 0.65, 1.48), h_cs, h_exp_con))
        team_fx.setdefault(ta["id"], []).append((a_att, clamp(1.38 / a_exp_con, 0.65, 1.48), a_cs, a_exp_con))

    players_out: list[dict] = []
    for p in bootstrap.get("elements") or []:
        fxs = team_fx.get(p["team"], [])
        if not fxs:
            continue
        pos = POSITION_MAP.get(p.get("element_type"), "MID")
        prior = PRIORS[pos]
        chance = p.get("chance_of_playing_next_round")
        if chance is not None:
            fitness = clamp(float(chance), 0.0, 100.0) / 100.0
        elif p.get("status") == "a":
            fitness = 1.0
        elif p.get("status") == "d":
            fitness = 0.75
        else:
            fitness = 0.0

        minutes = float(p.get("minutes") or 0)
        form = float(p.get("form") or 0)
        if minutes == 0 and form <= 0:
            continue

        season_ratio = clamp((minutes / played_gws) / 82.0, 0.0, 1.0)
        recent_act = clamp(form / 4.2, 0.48, 0.94) if (fitness >= 0.75 and form >= 2.0) else 0.0
        starts_ratio = clamp(max(season_ratio, recent_act * 0.88), 0.0, 1.0)
        play_prob = starts_ratio * fitness
        cameo_prob = max(0.0, fitness - play_prob) * 0.45

        prior_matches = 5.0
        played_matches = minutes / 90.0
        denom = played_matches + prior_matches

        xg = float(p.get("expected_goals") or 0)
        xa = float(p.get("expected_assists") or 0)
        bonus = float(p.get("bonus") or 0)
        yellows = float(p.get("yellow_cards") or 0)
        influence = float(p.get("influence") or 0)
        threat = float(p.get("threat") or 0)

        xg90 = (xg + prior["xG90"] * prior_matches) / denom
        xa90 = (xa + prior["xA90"] * prior_matches) / denom
        bonus90 = (bonus + prior["bonus90"] * prior_matches) / denom
        yellows90 = (yellows + prior["yellows90"] * prior_matches) / denom

        defcon_prob = 0.0
        if rules.get("defConEnabled", True) and pos != "GKP":
            thresh = rules["defConThresholdDef"] if pos == "DEF" else rules["defConThresholdMidFwd"]
            api_dc = float(p.get("defensive_contribution") or 0)
            if api_dc > 0 and played_matches >= 1:
                defcon_prob = clamp(1.0 / (1.0 + math.exp(-((api_dc / played_matches) - thresh) * 0.55)), 0.02, 0.68)
            else:
                inf90 = (influence + 15.0 * prior_matches) / denom
                if pos == "DEF":
                    defcon_prob = clamp(0.16 + (inf90 - 14.0) * 0.012, 0.12, 0.42)
                elif pos == "MID":
                    tilt = clamp((inf90 - threat / max(1.0, played_matches)) / 40.0, 0.0, 1.0)
                    defcon_prob = clamp(0.06 + tilt * 0.22, 0.04, 0.30)
                else:
                    defcon_prob = 0.02

        g_pts = rules["goalPoints"][pos]
        cs_pts = rules["cleanSheetPoints"][pos]

        app_xp = 0.0
        att_xp = 0.0
        def_xp = 0.0
        dc_xp = 0.0
        bon_xp = 0.0
        for att_m, def_m, cs_p, exp_con in fxs:
            app_xp += play_prob * rules["appearanceFullPoints"] + cameo_prob * rules["appearanceCameoPoints"]
            att_xp += (xg90 * g_pts + xa90 * rules["assistPoints"]) * att_m * play_prob
            gc_pen = exact_conceded_penalty(exp_con) * play_prob if pos in ("GKP", "DEF") else 0.0
            save_bon = clamp(0.18 + 0.34 * exp_con, 0.25, 1.15) * play_prob if pos == "GKP" else 0.0
            dc_part = defcon_prob * rules["defConBonusPoints"] * play_prob
            card_pen = rules["yellowCardPoints"] * yellows90 * play_prob
            def_xp += max(0.0, cs_pts * cs_p * play_prob + save_bon + gc_pen + card_pen)
            dc_xp += dc_part
            bon_xp += clamp(bonus90 * ((att_m + def_m) / 2.0) * play_prob, 0.0, 1.45)

        total_xp = round(max(0.0, app_xp + att_xp + def_xp + dc_xp + bon_xp), 3)
        if total_xp < 0.4:
            continue

        players_out.append({
            "id": p["id"],
            "webName": p["web_name"],
            "position": pos,
            "appXP": round(app_xp, 3),
            "attXP": round(att_xp, 3),
            "defXP": round(def_xp, 3),
            "defConXP": round(dc_xp, 3),
            "bonXP": round(bon_xp, 3),
            "totalXP": total_xp,
        })

    players_out.sort(key=lambda x: x["totalXP"], reverse=True)
    return {
        "gameweek": target_gw,
        "frozenAt": datetime.now(timezone.utc).isoformat(),
        "modelVersion": "v2.0",
        "players": players_out,
    }


def grade_and_calibrate(bootstrap: dict) -> dict:
    events_by_id = {e["id"]: e for e in bootstrap.get("events") or []}
    graded_gws: list[dict] = []

    # Accumulators for Ridge-shrunk component calibration (sum_pred vs sum_residual)
    obs_rows: list[tuple[float, float, float, float, float, float]] = []  # (app, att, def, dc, bon, actual)
    total_abs_err = 0.0
    total_obs = 0
    cap_avgs: list[float] = []

    for snap_file in sorted(SNAP_DIR.glob("gw_*.json")):
        snap = json.loads(snap_file.read_text(encoding="utf-8"))
        gw = int(snap["gameweek"])
        ev = events_by_id.get(gw)
        if not ev or not ev.get("finished"):
            continue

        live = fetch_json(f"{FPL_BASE}/event/{gw}/live/")
        live_map = {el["id"]: el.get("stats") or {} for el in live.get("elements") or []}

        gw_errs: list[float] = []
        top5_actuals: list[float] = []
        best_cap_name = "—"
        best_cap_pts = -1

        for idx, pred in enumerate(snap.get("players") or []):
            stats = live_map.get(pred["id"])
            if not stats:
                continue
            mins = int(stats.get("minutes") or 0)
            actual = float(stats.get("total_points") or 0)
            # Grade all players who either played or were projected >= 1.5 xP
            if mins == 0 and pred["totalXP"] < 1.5:
                continue

            err = abs(actual - pred["totalXP"])
            gw_errs.append(err)
            total_abs_err += err
            total_obs += 1
            obs_rows.append((
                pred["appXP"],
                pred["attXP"],
                pred["defXP"],
                pred["defConXP"],
                pred["bonXP"],
                actual,
            ))

            if idx < 5:
                top5_actuals.append(actual)
                if actual > best_cap_pts:
                    best_cap_pts = int(actual)
                    best_cap_name = pred["webName"]

        if not gw_errs:
            continue

        top5_avg = sum(top5_actuals) / len(top5_actuals) if top5_actuals else 0.0
        cap_avgs.append(top5_avg)
        graded_gws.append({
            "gameweek": gw,
            "playersGraded": len(gw_errs),
            "mae": round(sum(gw_errs) / len(gw_errs), 2),
            "top5PredictedAvgActual": round(top5_avg, 1),
            "gwAverageScore": int(ev.get("average_entry_score") or 0),
            "bestCaptainName": best_cap_name,
            "bestCaptainActualPts": max(0, best_cap_pts),
            "gradedAt": datetime.now(timezone.utc).isoformat(),
        })

    graded_gws.sort(key=lambda g: g["gameweek"], reverse=True)

    # Clamped Ridge self-calibration activates once >= 4 completed GWs are graded
    weights = {"attackScale": 1.0, "defenseScale": 1.0, "defConScale": 1.0, "bonusScale": 1.0}
    active_cal = len(graded_gws) >= 4 and len(obs_rows) >= 600

    if active_cal:
        # Regularized coordinate ratio fit with heavy L2 prior toward 1.0 (prior_strength = 350)
        prior_strength = 350.0
        comp_idx = {"attackScale": 1, "defenseScale": 2, "defConScale": 3, "bonusScale": 4}
        for key, c_i in comp_idx.items():
            num = prior_strength
            den = prior_strength
            for row in obs_rows:
                comp_val = row[c_i]
                if comp_val <= 0.05:
                    continue
                other_pred = (row[0] + row[1] + row[2] + row[3] + row[4]) - comp_val
                implied_comp = max(0.0, row[5] - other_pred)
                num += comp_val * implied_comp
                den += comp_val * comp_val
            raw_scale = num / max(1e-6, den)
            weights[key] = round(clamp(raw_scale, 0.75, 1.25), 3)

    payload = {
        "modelVersion": "v2.0",
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "gradedGameweeks": len(graded_gws),
        "totalObservations": total_obs,
        "overallMAE": round(total_abs_err / total_obs, 2) if total_obs > 0 else None,
        "top5CaptainAvg": round(sum(cap_avgs) / len(cap_avgs), 1) if cap_avgs else None,
        "weights": weights,
        "recentGameweeks": graded_gws[:8],
        "activeSelfCalibration": active_cal,
    }
    CALIBRATION_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SNAP_DIR.mkdir(parents=True, exist_ok=True)

    rules = load_or_init_rules()
    bootstrap = fetch_json(f"{FPL_BASE}/bootstrap-static/")
    fixtures = fetch_json(f"{FPL_BASE}/fixtures/")

    check_fpl_schema_changes(bootstrap)

    next_gw = get_next_unplayed_gw(bootstrap.get("events") or [], fixtures)
    if next_gw is not None:
        snap_path = SNAP_DIR / f"gw_{next_gw}.json"
        ev = next((e for e in bootstrap.get("events") or [] if e["id"] == next_gw), None)
        deadline_str = ev.get("deadline_time") if ev else None
        should_write = not snap_path.exists()
        if deadline_str:
            dl = datetime.fromisoformat(deadline_str.replace("Z", "+00:00"))
            hours_left = (dl - datetime.now(timezone.utc)).total_seconds() / 3600.0
            # Refresh snapshot right up until deadline (never overwrite after lockout!)
            if 0.05 < hours_left <= 36.0:
                should_write = True
        if should_write:
            snapshot = predict_gw_snapshot(bootstrap, fixtures, next_gw, rules)
            snap_path.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
            print(f"Froze pre-deadline snapshot for GW {next_gw} ({len(snapshot['players'])} players).")

    cal = grade_and_calibrate(bootstrap)
    print(
        f"Calibration updated: {cal['gradedGameweeks']} graded GWs, "
        f"activeSelfCalibration={cal['activeSelfCalibration']}, weights={cal['weights']}"
    )


if __name__ == "__main__":
    main()
