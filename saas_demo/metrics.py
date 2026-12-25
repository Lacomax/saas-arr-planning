"""Run the SQL model on the exports and return the metrics as lists of dicts."""
from __future__ import annotations

import re
from pathlib import Path

import duckdb

from .data import ROOT

TABLES = ("billing_a_contracts", "billing_b_invoices", "customer_map", "fx_rates", "pnl", "sales_reps", "plan_2026")


def connect(folder: Path = ROOT / "data") -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    for t in TABLES:
        path = (folder / f"{t}.csv").as_posix().replace("'", "''")
        con.execute(f"create table {t} as select * from read_csv('{path}', header=true)")
    con.execute((ROOT / "sql/01_model.sql").read_text(encoding="utf-8"))
    return con


def rows(con, sql: str) -> list[dict]:
    cur = con.execute(sql)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def run(con) -> dict[str, list[dict]]:
    text = (ROOT / "sql/02_metrics.sql").read_text(encoding="utf-8")
    parts = re.split(r"^-- name: (\w+)$", text, flags=re.M)[1:]
    return {name: rows(con, sql) for name, sql in zip(parts[::2], parts[1::2])}


def cac(con) -> dict[str, dict[str, float]]:
    """CAC payback in months over the last 12 months, in three definitions that are all in use."""
    out = {}
    data = rows(con, """
        with last as (select max(month) as m from calendar),
        a as (select entity, sum(new) as new, sum(expansion) as expansion from movements, last
              where month > m - interval 12 month group by entity),
        p as (select entity, sum(sm_acquisition) as acq, sum(sm_existing) as existing, sum(cogs) as cogs,
                     sum(subscription_revenue) as rev from pnl, last where month > m - interval 12 month group by entity)
        select * from a join p using (entity) order by entity""")
    total = {k: sum(r[k] for r in data) for k in data[0] if k != "entity"}
    for r in [*data, {"entity": "Group", **total}]:
        margin = 1 - r["cogs"] / r["rev"]
        out[r["entity"]] = {
            "gross_margin": margin,
            "new_no_margin": r["acq"] / (r["new"] / 12),
            "new_margin": r["acq"] / (r["new"] / 12 * margin),
            "blended": (r["acq"] + r["existing"]) / ((r["new"] + r["expansion"]) / 12 * margin),
        }
    return out
