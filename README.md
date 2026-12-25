# SaaS metrics and driver-based planning: from two billing systems to an EBITDA bridge

A small, complete example of finance steering for a subscription business: ARR bridge, net and
gross retention, CAC payback, a driver-based plan with an EBITDA bridge, scenarios and
sensitivities, and a commentary whose figures are checked by code. Rebuilt with one command.
SQL on [DuckDB](https://duckdb.org/), Python for the planning model, one HTML page as dashboard.

**All data is synthetic.** It describes a fictional software company with entities in Germany,
Austria, the UK and Sweden, generated from a fixed seed. No real company data is used.

![Dashboard](reports/dashboard.png)

Open [`reports/dashboard.html`](reports/dashboard.html) in a browser for the interactive version.

## What the sample data shows

- **ARR is 777k EUR above plan and EBITDA 848k below it.** Price and expansion carry the topline;
  hosting, currency and overhead take more than that away.
- **Net retention hides a leak.** NRR is up to 103.9%, while small customers in Sweden leave (35 in
  twelve months, 12 in the year to December):
  gross retention there fell from 96.4% to 90.1% in eleven months.
  In euros the group looks fine (GRR 93.3%, churn slightly better than plan); the loss shows in the
  number of customers, 13.4% in a year against 11.0% in December.
- **Hire or retain?** Two more sales reps cost 345k of EBITDA in 2027 and add 188k of ARR by the end
  of the year. The same money on existing customers gets there if it cuts churn by about 9%.

The generated page is written by code. The [commentary](reports/commentary.md) was drafted with an
AI assistant from [`facts.json`](reports/facts.json).

## The data problem: two systems, two ideas of a subscription

| | System A (DE, AT) | System B (UK, SE) |
|---|---|---|
| Export | contract versions with validity dates | monthly invoice lines |
| Value | per year, EUR | per month, GBP and SEK |
| Trap | every price change opens a new version | one-off setup fees sit next to subscriptions |

Two rules matter more than the formulas:

- **The customer is defined at group level.** Three customers move their contract from the UK to
  Germany. The UK's own report shows 311k of churn, the group view 179k.
- **ARR has to tie to the ledger.** Average ARR / 12 at actual rates must equal the booked
  subscription revenue for every entity and month. A test checks it to the cent.

## Metrics

| Metric | Definition used here |
|---|---|
| ARR bridge | opening + new + expansion − contraction − churn ± transfers = closing, at constant currency |
| NRR | ARR today of the customers of 12 months ago / their ARR then |
| GRR | the same, each customer capped at the old level |
| Logo churn | share of those customers that pay nothing today |
| CAC payback | acquisition spend / (new ARR / 12 × gross margin), last 12 months |

CAC payback is shown in three common definitions, because the same company gets 18, 20 or 25
months depending on the one chosen. Compare benchmarks only after checking the definition.

## Planning model

Drivers per entity and month: new ARR, expansion, contraction and churn rates, currency, hosting
cost rate and spend lines. They roll ARR forward, ARR gives revenue, revenue and costs give EBITDA.

- **EBITDA bridge:** the plan drivers are replaced by the actual ones, one group at a time, so the
  steps add up exactly to the ledger result. The order is a convention: another order moves small
  amounts between neighbouring steps.
- **Forecast 2027:** new business from sales reps with a ramp of six months, churn at the rate of the
  last six months.
- **Scenarios and sensitivities** change the drivers and run the same model again.
- **What-if panel** in the dashboard: hires, churn, price and sales productivity. Every combination is
  calculated by this model beforehand, so the page contains no second version of the logic.

## AI commentary with a check

A language model writes a good first draft and sometimes a wrong number. Here it only gets
`facts.json`, a list of named, already formatted figures, and
[`check_commentary`](saas_demo/report.py) rejects any figure in the text that is not on that list.
The build fails if the text and the data no longer match. The check covers figures, not reasoning:
a person still reads the text.

## Code

| Step | File |
|---|---|
| Synthetic exports | [`saas_demo/data.py`](saas_demo/data.py) |
| ARR model and movements | [`sql/01_model.sql`](sql/01_model.sql) |
| Bridge, retention, tie-out | [`sql/02_metrics.sql`](sql/02_metrics.sql) |
| CAC payback | [`saas_demo/metrics.py`](saas_demo/metrics.py) |
| Drivers, EBITDA bridge, scenarios | [`saas_demo/plan.py`](saas_demo/plan.py) |
| Facts, commentary check, dashboard | [`saas_demo/report.py`](saas_demo/report.py) |

## Run it

```bash
pip install -r requirements.txt
python -m saas_demo      # data/ and reports/
pytest -q
```

## Simplifications

- A customer that returns after leaving counts as new.
- Only a complete move between entities in the same month is a transfer.
- No capitalised commissions, no deferred revenue, no tax, no cash flow.
- In the currency sensitivity, sales and marketing and hosting of the UK and Sweden move with the
  currency; R&D and G&A are in EUR.
- The effect of the retention spend on churn is an assumption, which is why the break-even is shown.

## License

MIT, see [LICENSE](LICENSE).
