"""
Goal Closeness, Daily Pace & ETA Analytics Engine
-------------------------------------------------
Computes how close a user truly is to every goal based on REAL daily effort:
- For activities with `total_target > 0` (e.g. 1000 apps in 1000 days, or 6000 mins = 100 hours):
    progress_pct = min(100, (total_logged / total_target) * 100)
    remaining = max(0, total_target - total_logged)
    avg_daily_14d = sum(last 14 days) / active_days_or_14
    eta_days = ceil(remaining / avg_daily_14d) if avg_daily_14d > 0 else None
- For ongoing daily-habit activities (`total_target == 0`):
    progress_pct = min(100, (avg_daily_7d / daily_target) * 100)
- Goal closeness_pct = average progress_pct across its activities.
"""

import math
from datetime import date, timedelta
from typing import List


def compute_dashboard(goals: List[dict], activities: List[dict], logs: List[dict], today_str: str) -> dict:
    today_dt = date.fromisoformat(today_str)
    last_14_dates = [(today_dt - timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
    last_7_set = set(last_14_dates[-7:])
    last_14_set = set(last_14_dates)

    # Aggregate logs per activity and per day
    total_by_act = {}
    today_by_act = {}
    sum_7d_by_act = {}
    sum_14d_by_act = {}
    days_logged_by_act = {}

    daily_time_series = {d: 0.0 for d in last_14_dates}
    daily_count_series = {d: 0.0 for d in last_14_dates}

    act_map = {a["id"]: a for a in activities}

    for l in logs:
        aid = l["activity_id"]
        val = float(l["value"])
        d = l["log_date"]
        total_by_act[aid] = total_by_act.get(aid, 0.0) + val
        days_logged_by_act.setdefault(aid, set()).add(d)

        if d == today_str:
            today_by_act[aid] = today_by_act.get(aid, 0.0) + val
        if d in last_7_set:
            sum_7d_by_act[aid] = sum_7d_by_act.get(aid, 0.0) + val
        if d in last_14_set:
            sum_14d_by_act[aid] = sum_14d_by_act.get(aid, 0.0) + val
            act = act_map.get(aid)
            if act:
                if act["mode"] == "TIME":
                    daily_time_series[d] += val
                else:
                    daily_count_series[d] += val

    enriched_activities = []
    acts_by_goal = {g["id"]: [] for g in goals}

    for a in activities:
        aid = a["id"]
        tot = round(total_by_act.get(aid, 0.0), 2)
        tod = round(today_by_act.get(aid, 0.0), 2)
        daily_target = float(a["daily_target"])
        total_target = float(a["total_target"])
        active_days = len(days_logged_by_act.get(aid, set()))
        avg_daily = round(tot / active_days, 2) if active_days > 0 else 0.0
        avg_7d = round(sum_7d_by_act.get(aid, 0.0) / 7.0, 2)

        today_pct = round(min(100.0, (tod / daily_target) * 100.0), 1) if daily_target > 0 else 0.0

        if total_target > 0:
            goal_pct = round(min(100.0, (tot / total_target) * 100.0), 2)
            remaining = round(max(0.0, total_target - tot), 2)
            pace = avg_daily if avg_daily > 0 else 0.0
            eta_days = math.ceil(remaining / pace) if (pace > 0 and remaining > 0) else (0 if remaining == 0 else None)
            eta_date = (today_dt + timedelta(days=eta_days)).isoformat() if eta_days is not None else None
        else:
            goal_pct = round(min(100.0, (avg_7d / daily_target) * 100.0), 1) if daily_target > 0 else 0.0
            remaining = None
            eta_days = None
            eta_date = None

        item = {
            **a,
            "today_logged": tod,
            "today_pct": today_pct,
            "total_logged": tot,
            "active_days": active_days,
            "avg_daily": avg_daily,
            "avg_7d": avg_7d,
            "goal_pct": goal_pct,
            "remaining": remaining,
            "eta_days": eta_days,
            "eta_date": eta_date,
        }
        enriched_activities.append(item)
        acts_by_goal.setdefault(a["goal_id"], []).append(item)

    enriched_goals = []
    for g in goals:
        g_acts = acts_by_goal.get(g["id"], [])
        closeness = round(sum(x["goal_pct"] for x in g_acts) / len(g_acts), 2) if g_acts else 0.0
        today_adherence = round(sum(x["today_pct"] for x in g_acts) / len(g_acts), 1) if g_acts else 0.0
        total_time_mins = round(sum(x["total_logged"] for x in g_acts if x["mode"] == "TIME"), 1)
        total_count_units = round(sum(x["total_logged"] for x in g_acts if x["mode"] == "COUNT"), 1)

        # Bottleneck ETA: latest ETA among activities that have a finite total_target
        etas = [x["eta_date"] for x in g_acts if x["eta_date"]]
        projected_eta = max(etas) if etas else None

        enriched_goals.append({
            **g,
            "closeness_pct": closeness,
            "today_adherence_pct": today_adherence,
            "total_time_mins": total_time_mins,
            "total_count_units": total_count_units,
            "projected_eta": projected_eta,
            "activities": g_acts,
        })

    today_time_total = round(sum(x["today_logged"] for x in enriched_activities if x["mode"] == "TIME"), 1)
    today_time_target = round(sum(x["daily_target"] for x in enriched_activities if x["mode"] == "TIME"), 1)
    today_count_total = round(sum(x["today_logged"] for x in enriched_activities if x["mode"] == "COUNT"), 1)
    today_count_target = round(sum(x["daily_target"] for x in enriched_activities if x["mode"] == "COUNT"), 1)
    overall_closeness = round(sum(g["closeness_pct"] for g in enriched_goals) / len(enriched_goals), 1) if enriched_goals else 0.0

    return {
        "today": today_str,
        "summary": {
            "overall_closeness_pct": overall_closeness,
            "today_time_mins": today_time_total,
            "today_time_target": today_time_target,
            "today_count_total": today_count_total,
            "today_count_target": today_count_target,
            "goals_count": len(enriched_goals),
            "activities_count": len(enriched_activities),
            "total_logs_count": len(logs),
        },
        "goals": enriched_goals,
        "activities": enriched_activities,
        "daily_series": [
            {"date": d, "time_mins": round(daily_time_series[d], 1), "count_units": round(daily_count_series[d], 1)}
            for d in last_14_dates
        ],
    }
