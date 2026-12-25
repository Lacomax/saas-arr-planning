import csv
from datetime import date

import pytest

from saas_demo import data, metrics, plan, report


@pytest.fixture(scope="module", params=[42, 7])
def con(request, tmp_path_factory):
    folder = tmp_path_factory.mktemp(f"seed{request.param}")
    data.generate(folder, request.param)
    connection = metrics.connect(folder)
    return connection


@pytest.fixture(scope="module")
def result(con):
    return metrics.run(con)


def test_arr_bridge_adds_up_for_every_entity_and_month(result):
    for r in result["arr_bridge"]:
        moves = r["new"] + r["expansion"] + r["contraction"] + r["churn"] + r["transfer"]
        assert r["opening"] + moves == pytest.approx(r["closing"], abs=0.01)


def test_closing_is_the_opening_of_the_next_month(result):
    closing = {(r["entity"], r["month"]): r["closing"] for r in result["arr_bridge"]}
    for r in result["arr_bridge"]:
        y, m = r["month"].year, r["month"].month
        previous = date(y - (m == 1), 12 if m == 1 else m - 1, 1)
        if (r["entity"], previous) in closing:
            assert r["opening"] == pytest.approx(closing[r["entity"], previous], abs=0.01)


def test_transfers_are_zero_for_the_group_and_found_between_uk_and_germany(con, result):
    assert sum(r["transfer"] for r in result["arr_bridge"]) == pytest.approx(0, abs=0.01)
    moved = metrics.rows(con, "select distinct customer from movements where abs(transfer) > 100")
    assert len(moved) == 3
    uk = next(r for r in result["naive_entity_churn"] if r["entity"] == "UK")
    assert uk["churn_seen_by_entity"] > uk["churn_group_view"]


def test_arr_ties_to_booked_revenue(result):
    assert max(abs(r["difference"]) for r in result["revenue_tie_out"]) < 0.02


def test_setup_fees_are_not_arr(con):
    assert con.execute("select count(*) from billing_b_invoices where item = 'SETUP'").fetchone()[0] > 0
    recurring = con.execute("select sum(amount) * 12 from billing_b_invoices where item <> 'SETUP'").fetchone()[0]
    model = con.execute("select sum(arr_local) from arr_lines where system = 'B'").fetchone()[0]
    assert model == pytest.approx(recurring)


def test_gross_retention_is_never_above_net_or_100_percent(result):
    for r in result["retention"]:
        assert r["grr"] <= min(1, r["nrr"]) + 1e-9


def test_retention_on_a_small_example_by_hand(con):
    """A 100 -> 150, B 100 -> 80, C 100 -> gone: NRR 230/300, GRR 180/300."""
    example = metrics.connect.__globals__["duckdb"].connect()
    example.execute("""create table arr_account as select * from (values
        (date '2025-01-01','DE','A','Mid',100.0),(date '2025-01-01','DE','B','Mid',100.0),(date '2025-01-01','DE','C','Mid',100.0),
        (date '2026-01-01','DE','A','Mid',150.0),(date '2026-01-01','DE','B','Mid',80.0),(date '2026-01-01','DE','D','Mid',500.0)
        ) t(month, entity, customer, segment, arr)""")
    example.execute("create table calendar as select distinct month from arr_account")
    sql = (data.ROOT / "sql/02_metrics.sql").read_text(encoding="utf-8").split("-- name: retention")[1].split("-- name:")[0]
    row = next(r for r in metrics.rows(example, sql) if r["home"] == "Group" and r["segment"] == "All")
    assert (row["nrr"], row["grr"], row["logo_churn"]) == pytest.approx((230 / 300, 180 / 300, 1 / 3))


def test_ebitda_bridge_ends_at_the_ledger(con):
    bridge = plan.ebitda_bridge(con)
    booked = con.execute("""select sum(subscription_revenue + services_revenue - cogs - sm_acquisition - sm_existing - rnd - gna)
                            from pnl where month >= date '2026-01-01'""").fetchone()[0]
    assert bridge["actual"]["ebitda"] == pytest.approx(booked, abs=1)
    assert bridge["plan"]["ebitda"] + sum(s["ebitda"] for s in bridge["steps"]) == pytest.approx(booked, abs=1)


def test_the_metrics_find_the_leak_in_sweden(result):
    last = max(r["month"] for r in result["retention"])
    grr = {r["home"]: r["grr"] for r in result["retention"] if r["month"] == last and r["segment"] == "Small"}
    assert min(grr, key=grr.get) == "SE"


def test_sensitivities_point_the_right_way(con):
    for r in plan.sensitivities(con):
        assert r["ebitda_up"] > 0 > r["ebitda_down"]


def test_what_if_panel_gives_the_same_result_as_the_scenarios(con):
    w = plan.what_if(con)
    axes = list(w["axes"].values())

    def pick(*values):
        i = 0
        for axis, v in zip(axes, values):
            i = i * len(axis) + axis.index(v)
        return w["arr"][i], w["ebitda"][i]

    s = {x["scenario"].split(":")[0]: x for x in plan.scenarios(con)}
    for name, values, spend in [("Base", (2, 0, 0, 0), 0), ("No hires", (0, 0, 0, 0), 0),
                                ("Retention first", (0, -0.2, 0, 0), w["spend"]), ("Downside", (2, 0.25, 0, -0.15), 0)]:
        arr, ebitda = pick(*values)
        assert arr == pytest.approx(s[name]["arr"], abs=1)
        assert ebitda - spend == pytest.approx(s[name]["ebitda"], abs=1)


def test_commentary_check_catches_an_invented_figure():
    allowed = {"ARR": "35.3M", "NRR": "103.9%"}
    assert report.check_commentary("ARR is 35.3M in 2026, NRR 103.9%", allowed) == []
    assert report.check_commentary("ARR is 36.3M", allowed) == ["36.3"]


def test_committed_commentary_matches_the_default_data(tmp_path):
    data.generate(tmp_path, 42)
    allowed = report.facts(report.collect(metrics.connect(tmp_path)))
    text = (data.ROOT / "reports/commentary.md").read_text(encoding="utf-8")
    assert report.check_commentary(text, allowed) == []


def test_exports_contain_no_blank_accounts():
    with open(data.ROOT / "data/customer_map.csv", encoding="utf-8") as f:
        assert all(r["account"] and r["customer"] for r in csv.DictReader(f))
