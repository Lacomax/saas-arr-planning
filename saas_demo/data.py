"""Generate the synthetic exports: two billing systems that do not agree on format, FX, P&L, plan.

The story planted in the data (the metrics have to find it):
- small customers in Sweden churn about three times faster from March 2026;
- a price increase in Germany in January 2026 is twice the planned one and hides it in total ARR;
- three customers move their contract from the UK to Germany: churn for one entity, new business
  for the other, and nothing at all for the group.
"""
from __future__ import annotations

import csv
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTITIES = {"DE": "EUR", "AT": "EUR", "UK": "GBP", "SE": "SEK"}
SYSTEM_A = ("DE", "AT")  # contract versions with validity dates; the other two export invoice lines
PLAN_FX = {"EUR": 1.0, "GBP": 1.17, "SEK": 0.088}
SEGMENTS = {"Small": (0.60, 9_000), "Mid": (0.31, 38_000), "Enterprise": (0.09, 170_000)}
CHURN = {"Small": 0.0105, "Mid": 0.0055, "Enterprise": 0.0025}
START = {"DE": 260, "AT": 70, "UK": 150, "SE": 130}
NEW_PER_MONTH = {"DE": 3.6, "AT": 1.0, "UK": 2.4, "SE": 2.0}
FIRST, LAST = (2023, 12), (2026, 11)  # opening balance month, last closed month


def months(first=FIRST, last=LAST) -> list[tuple[int, int]]:
    out, (y, m) = [], first
    while (y, m) <= last:
        out.append((y, m))
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def iso(ym: tuple[int, int]) -> str:
    return f"{ym[0]}-{ym[1]:02d}-01"


def write(folder: Path, name: str, header: list[str], rows: list) -> None:
    with open(folder / name, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


def simulate(rng: random.Random) -> list[dict]:
    """One dict per account: entity, segment, customer, arr = {month: annual value in local currency}."""
    accounts: list[dict] = []
    timeline = months()

    def add(entity: str, start: int, customer: str | None = None, segment: str | None = None) -> dict:
        seg = segment or rng.choices(list(SEGMENTS), [s[0] for s in SEGMENTS.values()])[0]
        value = SEGMENTS[seg][1] * rng.lognormvariate(0, 0.45) / PLAN_FX[ENTITIES[entity]]
        acc = {"entity": entity, "segment": seg, "customer": customer or f"C{len(accounts):04d}",
               "analytics": rng.random() < 0.35, "arr": {timeline[start]: value}}
        accounts.append(acc)
        return acc

    for entity, n in START.items():
        for _ in range(n):
            add(entity, 0)
    # Customers that buy from two entities: one logo for the group, two accounts in the exports
    for base in [a for a in accounts if a["entity"] == "DE" and a["segment"] != "Small"][:14]:
        add("UK", 0, base["customer"], base["segment"])

    for i, ym in enumerate(timeline[1:], start=1):
        prev = timeline[i - 1]
        for acc in accounts:
            value = acc["arr"].get(prev)
            if value is None:
                continue
            seg, entity = acc["segment"], acc["entity"]
            churn = CHURN[seg]
            if entity == "SE" and seg == "Small" and ym >= (2026, 3):
                churn *= 3.2
            if rng.random() < churn:
                continue
            if ym[1] == 1:
                value *= 1.06 if (entity == "DE" and ym[0] == 2026) else 1.03
            r = rng.random()
            if r < 0.016:
                value *= rng.uniform(1.10, 1.45)
            elif r < 0.021:
                value *= rng.uniform(0.60, 0.90)
            acc["arr"][ym] = value
        for entity, mean in NEW_PER_MONTH.items():
            if entity == "UK" and ym >= (2025, 12):
                mean *= 0.75
            n = int(mean) + (rng.random() < mean - int(mean))
            for _ in range(n):
                add(entity, i)

    move = (2026, 5)
    movers = [a for a in accounts if a["entity"] == "UK" and a["segment"] == "Mid"
              and timeline[-1] in a["arr"] and timeline[0] in a["arr"]
              and sum(b["customer"] == a["customer"] for b in accounts) == 1][:3]
    for acc in movers:
        new = {**acc, "entity": "DE", "arr": {}}
        for ym in [m for m in acc["arr"] if m >= move]:
            new["arr"][ym] = acc["arr"].pop(ym) * PLAN_FX["GBP"]
        accounts.append(new)
    return accounts


def generate(folder: Path, seed: int = 42) -> None:
    rng = random.Random(seed)
    folder.mkdir(parents=True, exist_ok=True)
    timeline = months()
    accounts = simulate(rng)

    fx, level = [], {"EUR": 1.0, "GBP": 1.17, "SEK": 0.088}
    rate: dict = {}
    for ym in timeline:
        for cur in level:
            if cur != "EUR":
                target = PLAN_FX[cur] * (0.965 if ym[0] == 2026 else 1.0)
                level[cur] += 0.3 * (target - level[cur]) + rng.gauss(0, 0.004) * PLAN_FX[cur]
            rate[cur, ym] = round(level[cur], 5)
            fx.append([iso(ym), cur, rate[cur, ym], PLAN_FX[cur]])
    write(folder, "fx_rates.csv", ["month", "currency", "actual_rate", "plan_rate"], fx)

    contracts, invoices, mapping = [], [], []
    arr = {(e, ym): 0.0 for e in ENTITIES for ym in timeline}  # local currency, as exported
    for k, acc in enumerate(accounts):
        entity = acc["entity"]
        system = "A" if entity in SYSTEM_A else "B"
        number = f"{system}-{10_000 + k}"
        mapping.append([system, number, acc["customer"], entity, acc["segment"]])
        parts = {"Core": 0.75, "Analytics": 0.25} if acc["analytics"] else {"Core": 1.0}
        active = sorted(acc["arr"])
        for product, share in parts.items():
            line = None
            for ym in active:
                if system == "A":
                    value = round(acc["arr"][ym] * share, 2)
                    arr[entity, ym] += value
                    if line is None or value != line[4]:
                        if line is not None:
                            line[3] = iso(ym)
                        line = [number, product, iso(ym), "", value]
                        contracts.append(line)
                else:
                    fee = round(acc["arr"][ym] * share / 12, 2)
                    arr[entity, ym] += fee * 12
                    invoices.append([iso(ym), number, f"SUB-{product.upper()}", fee, ENTITIES[entity]])
            if system == "A" and active and active[-1] != timeline[-1]:
                line[3] = iso(timeline[timeline.index(active[-1]) + 1])
        if system == "B" and active and active[0] != timeline[0]:
            # One-off setup fee in the same export: never recurring revenue
            invoices.append([iso(active[0]), number, "SETUP", round(acc["arr"][active[0]] * 0.15, 2), ENTITIES[entity]])
    write(folder, "billing_a_contracts.csv", ["account", "product", "valid_from", "valid_to", "annual_value_eur"], contracts)
    write(folder, "billing_b_invoices.csv", ["month", "account", "item", "amount", "currency"], sorted(invoices))
    write(folder, "customer_map.csv", ["system", "account", "customer", "entity", "segment"], mapping)

    # P&L in EUR. Subscription revenue of a month = average of opening and closing ARR / 12
    pnl, reps_rows = [], []
    reps = {"DE": 9, "AT": 3, "UK": 6, "SE": 5}
    for i, ym in enumerate(timeline[1:], start=1):
        t = i / 12
        for entity, cur in ENTITIES.items():
            if entity == "UK" and ym == (2026, 1):
                reps["UK"] += 2
            if entity == "DE" and ym == (2025, 1):
                reps["DE"] += 1
            revenue = (arr[entity, timeline[i - 1]] + arr[entity, ym]) / 2 / 12 * rate[cur, ym]
            hosting = 0.215 if ym[0] < 2026 else 0.228
            noise = lambda s=0.02: 1 + rng.gauss(0, s)
            pnl.append([iso(ym), entity, round(revenue, 2), round(revenue * 0.06 * noise(0.1), 2),
                        round(revenue * hosting * noise(), 2), round(reps[entity] * 14_500 * 1.03**t * noise(0.04), 2),
                        round(revenue * 0.085 * noise(), 2), round(revenue * 0.20 * noise(), 2),
                        round(revenue * 0.15 * noise(), 2)])
            reps_rows.append([iso(ym), entity, reps[entity]])
    write(folder, "pnl.csv", ["month", "entity", "subscription_revenue", "services_revenue", "cogs",
                              "sm_acquisition", "sm_existing", "rnd", "gna"], pnl)
    write(folder, "sales_reps.csv", ["month", "entity", "reps"], reps_rows)

    # Plan 2026: monthly drivers per entity, set before the year started
    plan = []
    for entity, cur in ENTITIES.items():
        opening = arr[entity, (2025, 12)] * PLAN_FX[cur]
        monthly_rev = opening / 12
        new = {"DE": 98_000, "AT": 26_000, "UK": 84_000, "SE": 58_000}[entity]
        for m in range(1, 13):
            plan.append([f"2026-{m:02d}-01", entity, new, 0.0045 + (0.029 if m == 1 else 0), 0.0012, 0.0046, 0.215,
                         round(monthly_rev * 0.06), round(reps[entity] * 14_500 * 1.075), round(monthly_rev * 0.088),
                         round(monthly_rev * 0.205), round(monthly_rev * 0.153)])
    write(folder, "plan_2026.csv", ["month", "entity", "new_arr", "expansion_rate", "contraction_rate", "churn_rate",
                                    "cogs_rate", "services_revenue", "sm_acquisition", "sm_existing", "rnd", "gna"], plan)


if __name__ == "__main__":
    generate(ROOT / "data")
