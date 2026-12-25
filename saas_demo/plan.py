"""Driver-based model: ARR drivers -> revenue -> EBITDA. Used for the bridge, the forecast and the scenarios."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from itertools import product

from .metrics import rows

FLOW = ("new", "transfer", "expansion", "contraction", "churn", "fx")
COST = ("cogs_rate", "services", "sm_acquisition", "sm_existing", "rnd", "gna")

# Order of the plan-to-actual bridge. Each step replaces one group of plan drivers by the actual ones.
STEPS = [("New business", ("new",)), ("Expansion and price", ("expansion",)),
         ("Churn and contraction", ("churn", "contraction", "transfer")), ("Currency", ("fx",)),
         ("Hosting cost", ("cogs_rate",)), ("Services", ("services",)),
         ("Sales and marketing", ("sm_acquisition", "sm_existing")), ("R&D", ("rnd",)), ("G&A", ("gna",))]


def simulate(opening: float, drivers: list[dict]) -> dict[str, float]:
    """Roll one entity forward. Rates apply to the opening ARR of the month; fx is actual / plan rate."""
    arr, revenue, ebitda = opening, 0.0, 0.0
    for d in drivers:
        closing = arr + d["new"] + d["transfer"] + arr * (d["expansion"] - d["contraction"] - d["churn"])
        rev = (arr + closing) / 2 / 12 * d["fx"]
        revenue += rev + d["services"]
        ebitda += rev * (1 - d["cogs_rate"]) + d["services"] - d["sm_acquisition"] - d["sm_existing"] - d["rnd"] - d["gna"]
        arr = closing
    return {"arr": arr, "revenue": revenue, "ebitda": ebitda}


def group(openings: dict[str, float], drivers: dict[str, list[dict]]) -> dict[str, float]:
    parts = [simulate(openings[e], drivers[e]) for e in openings]
    return {k: sum(p[k] for p in parts) for k in parts[0]}


def actual_drivers(con) -> dict[str, list[dict]]:
    """Monthly drivers as they happened, per entity."""
    out = defaultdict(list)
    for r in rows(con, """
        select m.month, m.entity, m.opening, m.new, m.transfer, m.expansion / m.opening as expansion,
               -m.contraction / m.opening as contraction, -m.churn / m.opening as churn, f.actual_rate / f.plan_rate as fx,
               p.cogs / p.subscription_revenue as cogs_rate, p.services_revenue as services,
               p.sm_acquisition, p.sm_existing, p.rnd, p.gna, s.reps
        from (select month, entity, sum(opening) as opening, sum(new) as new, sum(transfer) as transfer,
                     sum(expansion) as expansion, sum(contraction) as contraction, sum(churn) as churn
              from movements group by all) m
        join pnl p using (month, entity) join sales_reps s using (month, entity)
        join (values ('DE','EUR'),('AT','EUR'),('UK','GBP'),('SE','SEK')) c(entity, currency) using (entity)
        join fx_rates f on f.month = m.month and f.currency = c.currency
        order by m.month"""):
        out[r["entity"]].append(r)
    return dict(out)


def plan_drivers(con) -> dict[str, list[dict]]:
    out = defaultdict(list)
    for r in rows(con, "select * from plan_2026 order by month"):
        out[r["entity"]].append({
            "month": r["month"], "new": r["new_arr"], "transfer": 0.0, "expansion": r["expansion_rate"],
            "contraction": r["contraction_rate"], "churn": r["churn_rate"], "fx": 1.0, "cogs_rate": r["cogs_rate"],
            "services": r["services_revenue"], **{k: r[k] for k in ("sm_acquisition", "sm_existing", "rnd", "gna")}})
    return dict(out)


def ebitda_bridge(con) -> dict:
    """Plan to actual, year to date, by replacing one driver group after the other."""
    actual = {e: [d for d in ds if d["month"].year == 2026] for e, ds in actual_drivers(con).items()}
    n = len(next(iter(actual.values())))
    current = {e: [dict(d) for d in ds[:n]] for e, ds in plan_drivers(con).items()}
    openings = {e: ds[0]["opening"] for e, ds in actual.items()}
    plan = before = group(openings, current)
    steps = []
    for label, keys in STEPS:
        for e in current:
            for target, source in zip(current[e], actual[e]):
                target.update({k: source[k] for k in keys})
        after = group(openings, current)
        steps.append({"step": label, "ebitda": after["ebitda"] - before["ebitda"], "arr": after["arr"] - before["arr"]})
        before = after
    return {"months": n, "plan": plan, "steps": steps, "actual": before}


def ramp(k: int) -> float:
    """Productivity of a new sales rep k months after joining."""
    return 0.0 if k < 3 else 0.5 if k < 6 else 1.0


def forecast(con, *, history=None, churn=1.0, productivity=1.0, price=0.0, fx=1.0, hires=2, hosting=0.0, success_spend=0.0) -> dict:
    """December 2026 to December 2027 from the run rate of the last closed months.

    churn and productivity are factors, price is a change of the January uplift in points,
    hires join Germany in January 2027, success_spend is extra yearly spend on existing customers.
    """
    history = history or actual_drivers(con)
    out = {"arr": 0.0, "revenue": 0.0, "ebitda": 0.0}
    for e, ds in history.items():
        year, half, quarter = ds[-12:], ds[-6:], ds[-3:]
        mean = lambda part, k: sum(d[k] for d in part) / len(part)
        by_month = {d["month"].month: d["expansion"] for d in year}
        per_rep = sum(d["new"] for d in year) / sum(d["reps"] for d in year)
        cost_rep = sum(d["sm_acquisition"] for d in quarter) / sum(d["reps"] for d in quarter)
        base_arr = ds[-1]["opening"] + ds[-1]["new"] + ds[-1]["transfer"] + ds[-1]["opening"] * (
            ds[-1]["expansion"] - ds[-1]["contraction"] - ds[-1]["churn"])
        churn_now = sum(d["churn"] * d["opening"] for d in half) / sum(d["opening"] for d in half)
        drivers = []
        for i in range(13):
            month = date(2026 + (i > 0), 12 if i in (0, 12) else i, 1)
            extra = hires if e == "DE" and i >= 1 else 0
            effective = ds[-1]["reps"] + extra * ramp(i - 1)
            lift = 1.03 if i >= 1 else 1.0
            local = fx if e in ("UK", "SE") else 1.0  # local sales teams are paid in local currency
            drivers.append({
                "month": month, "new": per_rep * effective * productivity, "transfer": 0.0,
                "expansion": by_month[month.month] + (price if month.month == 1 else 0.0),
                "contraction": mean(year, "contraction"), "churn": churn_now * churn,
                "fx": ds[-1]["fx"] * local,
                "cogs_rate": mean(half, "cogs_rate") + hosting, "services": mean(quarter, "services"),
                "sm_acquisition": cost_rep * (ds[-1]["reps"] + extra) * lift * local,
                "sm_existing": mean(quarter, "sm_existing") * lift * local + (success_spend / 12 if e == "DE" and i >= 1 else 0),
                "rnd": mean(quarter, "rnd") * lift, "gna": mean(quarter, "gna") * lift})
        december = simulate(base_arr, drivers[:1])
        result = simulate(december["arr"], drivers[1:])
        for k in out:
            out[k] += result[k]
    return out


HIRE_COST = 2 * 14_500 * 12 * 1.09  # two sales reps for a year, at 2026 cost plus 3%

SCENARIOS = {
    "Base: two more sales reps in Germany": {},
    "No hires": {"hires": 0},
    "Retention first: same money on existing customers": {"hires": 0, "success_spend": HIRE_COST, "churn": 0.8},
    "Downside: churn +25%, new business -15%": {"churn": 1.25, "productivity": 0.85},
}
# Values the what-if panel of the dashboard offers. Each combination is calculated here, not in the browser.
WHAT_IF = {"hires": [0, 1, 2, 3, 4], "churn": [c / 100 for c in range(-30, 31, 5)],
           "price": [-0.02, -0.01, 0.0, 0.01, 0.02], "productivity": [-0.30, -0.15, 0.0, 0.15, 0.30]}
SENSITIVITIES = [
    ("Churn rate 10% lower / higher", {"churn": 0.9}, {"churn": 1.1}),
    ("New business per rep 10% higher / lower", {"productivity": 1.1}, {"productivity": 0.9}),
    ("January price uplift 1 point higher / lower", {"price": 0.01}, {"price": -0.01}),
    ("Pound and krona 5% stronger / weaker", {"fx": 1.05}, {"fx": 0.95}),
    ("Hosting cost 1 point lower / higher", {"hosting": -0.01}, {"hosting": 0.01}),
]


def scenarios(con) -> list[dict]:
    return [{"scenario": name, **forecast(con, **kw)} for name, kw in SCENARIOS.items()]


def what_if(con) -> dict:
    """Exit ARR and EBITDA 2027 for every combination of WHAT_IF, last key changing fastest."""
    history = actual_drivers(con)
    arr, ebitda = [], []
    for hires, churn, price, productivity in product(*WHAT_IF.values()):
        r = forecast(con, history=history, hires=hires, churn=1 + churn, price=price, productivity=1 + productivity)
        arr.append(round(r["arr"]))
        ebitda.append(round(r["ebitda"]))
    return {"axes": WHAT_IF, "spend": HIRE_COST, "arr": arr, "ebitda": ebitda}


def sensitivities(con) -> list[dict]:
    base = forecast(con)
    out = []
    for name, good, bad in SENSITIVITIES:
        g, b = forecast(con, **good), forecast(con, **bad)
        out.append({"driver": name, **{f"{k}_{s}": r[k] - base[k] for k in ("arr", "ebitda") for s, r in (("up", g), ("down", b))}})
    return out
