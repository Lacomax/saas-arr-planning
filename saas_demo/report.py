"""Facts for the commentary, CSV exports and the dashboard page."""
from __future__ import annotations

import csv
import json
import re
from datetime import date
from pathlib import Path

from . import metrics, plan
from .data import ROOT

m = lambda v: f"{v / 1e6:.1f}M"
k = lambda v: f"{abs(v) / 1e3:,.0f}k"
pct = lambda v: f"{v * 100:.1f}%"
mon = lambda v: f"{v:.0f} months"


def break_even_churn(con) -> float:
    """Churn reduction that gives the retention scenario the same exit ARR as the two hires."""
    target = plan.forecast(con)["arr"]
    low, high = 0.0, 1.0
    for _ in range(12):
        mid = (low + high) / 2
        if plan.forecast(con, hires=0, churn=1 - mid)["arr"] < target:
            low = mid
        else:
            high = mid
    return high


def collect(con) -> dict:
    r = metrics.run(con)
    last = max(x["month"] for x in r["arr_bridge"])
    year = [x for x in r["arr_bridge"] if x["month"].year == last.year]
    first = min(x["month"] for x in year)
    flows = {f: sum(x[f] for x in year) for f in ("new", "expansion", "contraction", "churn", "transfer")}
    opening = sum(x["opening"] for x in year if x["month"] == first)
    closing = sum(x["closing"] for x in year if x["month"] == last)
    before = sum(x["closing"] for x in r["arr_bridge"] if x["month"] == date(last.year - 1, last.month, 1))
    pnl = metrics.rows(con, """select sum(subscription_revenue + services_revenue) as revenue,
        sum(subscription_revenue + services_revenue - cogs - sm_acquisition - sm_existing - rnd - gna) as ebitda
        from pnl where month > (select max(month) from calendar) - interval 12 month""")[0]
    ret = {(str(x["month"]), x["home"], x["segment"]): x for x in r["retention"]}
    return {
        "as_of": str(last), "opening": opening, "closing": closing, "flows": flows, "growth": closing / before - 1,
        "margin": pnl["ebitda"] / pnl["revenue"], "bridge": plan.ebitda_bridge(con), "cac": metrics.cac(con),
        "retention": r["retention"], "ret": ret, "entity_churn": r["naive_entity_churn"],
        "tie_out": max(abs(x["difference"]) for x in r["revenue_tie_out"]),
        "scenarios": plan.scenarios(con), "sensitivities": plan.sensitivities(con),
        "what_if": plan.what_if(con), "tie_out_months": len(r["revenue_tie_out"]),
        "break_even": break_even_churn(con), "arr_bridge": r["arr_bridge"],
    }


def facts(d: dict) -> dict[str, str]:
    """Every figure the commentary may use, already formatted. Nothing else is allowed in the text."""
    now, then = d["as_of"], f"{int(d['as_of'][:4]) - 1}-12-01"
    g, g0 = d["ret"][now, "Group", "All"], d["ret"][then, "Group", "All"]
    se, se0 = d["ret"][now, "SE", "All"], d["ret"][then, "SE", "All"]
    b, s = d["bridge"], {x["scenario"].split(":")[0]: x for x in d["scenarios"]}
    uk = next(x for x in d["entity_churn"] if x["entity"] == "UK")
    lost = lambda month, home, seg: round(d["ret"][month, home, seg]["customers"] * d["ret"][month, home, seg]["logo_churn"])
    out = {
        "Lost customers": f"{lost(now, 'Group', 'All')}", "Lost customers December": f"{lost(then, 'Group', 'All')}",
        "Lost small customers": f"{lost(now, 'Group', 'Small')}",
        "Lost small customers Sweden": f"{lost(now, 'SE', 'Small')}",
        "Lost small customers Sweden December": f"{lost(then, 'SE', 'Small')}",
        "ARR now": m(d["closing"]), "ARR January": m(d["opening"]), "ARR plan": m(b["plan"]["arr"]),
        "ARR against plan": k(d["closing"] - b["plan"]["arr"]), "ARR growth, 12 months": pct(d["growth"]),
        "NRR": pct(g["nrr"]), "NRR December": pct(g0["nrr"]), "GRR": pct(g["grr"]), "GRR December": pct(g0["grr"]),
        "Logo churn": pct(g["logo_churn"]), "Logo churn December": pct(g0["logo_churn"]),
        "GRR Sweden": pct(se["grr"]), "GRR Sweden December": pct(se0["grr"]), "Logo churn Sweden": pct(se["logo_churn"]),
        "GRR Sweden small customers": pct(d["ret"][now, "SE", "Small"]["grr"]),
        "EBITDA": m(b["actual"]["ebitda"]), "EBITDA plan": m(b["plan"]["ebitda"]),
        "EBITDA against plan": k(b["actual"]["ebitda"] - b["plan"]["ebitda"]), "EBITDA margin, 12 months": pct(d["margin"]),
        "Rule of 40": f"{(d['growth'] + d['margin']) * 100:.0f}",
        "CAC payback group": mon(d["cac"]["Group"]["new_margin"]), "CAC payback UK": mon(d["cac"]["UK"]["new_margin"]),
        "CAC payback group without margin": mon(d["cac"]["Group"]["new_no_margin"]),
        "CAC payback group blended": mon(d["cac"]["Group"]["blended"]),
        "UK churn, own report": k(uk["churn_seen_by_entity"]), "UK churn, group view": k(uk["churn_group_view"]),
        "Hires: EBITDA 2027": k(s["Base"]["ebitda"] - s["No hires"]["ebitda"]),
        "Hires: exit ARR 2027": k(s["Base"]["arr"] - s["No hires"]["arr"]),
        "Break-even churn reduction": f"{d['break_even'] * 100:.0f}%",
    }
    for step in b["steps"]:
        out[f"EBITDA step: {step['step']}"] = k(step["ebitda"])
    return out


NUMBER = re.compile(r"\d[\d,.]*\d|\d")


def check_commentary(text: str, allowed: dict[str, str]) -> list[str]:
    """Figures of the text that are not in the fact list. Years and markdown list numbers are ignored."""
    known = {n for v in allowed.values() for n in NUMBER.findall(v)}
    text = re.sub(r"Rule of 40|\b20\d\d\b", "", text)
    return [n for n in NUMBER.findall(text) if n not in known]


def export(d: dict, folder: Path = ROOT / "reports") -> None:
    folder.mkdir(exist_ok=True)

    def table(name: str, data: list[dict]) -> None:
        with open(folder / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, list(data[0]), lineterminator="\n")
            w.writeheader()
            w.writerows({a: round(v, 4) if isinstance(v, float) else v for a, v in row.items()} for row in data)

    table("arr_bridge.csv", d["arr_bridge"])
    table("retention.csv", d["retention"])
    table("ebitda_bridge.csv", d["bridge"]["steps"])
    table("scenarios.csv", d["scenarios"])
    table("sensitivities.csv", d["sensitivities"])
    table("cac_payback.csv", [{"entity": e, **v} for e, v in d["cac"].items()])
    f = facts(d)
    (folder / "facts.json").write_text(json.dumps(f, indent=2) + "\n", encoding="utf-8")
    page = {a: d[a] for a in ("as_of", "opening", "closing", "flows", "growth", "margin", "bridge", "cac", "entity_churn",
                              "scenarios", "sensitivities", "what_if", "tie_out", "tie_out_months")}
    page["facts"] = f
    page["retention"] = [x for x in d["retention"] if x["segment"] == "All" or str(x["month"]) == d["as_of"]]
    data = json.dumps(page, default=str).replace("<", "\\u003c")
    template = (ROOT / "saas_demo/template.html").read_text(encoding="utf-8")
    (folder / "dashboard.html").write_text(template.replace("/*DATA*/null", data), encoding="utf-8", newline="\n")
