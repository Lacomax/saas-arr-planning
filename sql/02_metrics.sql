-- name: arr_bridge
-- Opening + new + expansion + contraction + churn + transfer = closing, per entity and month
select month, entity, sum(opening) as opening, sum(new) as new, sum(expansion) as expansion,
       sum(contraction) as contraction, sum(churn) as churn, sum(transfer) as transfer, sum(closing) as closing
from movements group by all order by month, entity;

-- name: retention
-- Customers with ARR 12 months ago. NRR: what they pay today. GRR: the same, without any growth above
-- the old level. The home entity is the one with most ARR 12 months ago.
with cust as (
  select month, customer, arg_max(entity, arr) as home, any_value(segment) as segment, sum(arr) as arr
  from arr_account group by all
), pair as (
  select c.month + interval 12 month as month, c.home, c.segment, c.customer, c.arr as then_arr, coalesce(n.arr, 0) as now_arr
  from cust c left join cust n on n.customer = c.customer and n.month = c.month + interval 12 month
  where c.month + interval 12 month <= (select max(month) from calendar)
)
select cast(month as date) as month, coalesce(home, 'Group') as home, coalesce(segment, 'All') as segment,
       count(*) as customers, sum(then_arr) as base_arr, sum(now_arr) / sum(then_arr) as nrr,
       sum(least(now_arr, then_arr)) / sum(then_arr) as grr,
       avg(case when now_arr = 0 then 1.0 else 0 end) as logo_churn
from pair
group by grouping sets ((month), (month, home), (month, segment), (month, home, segment))
order by 1, 2, 3;

-- name: naive_entity_churn
-- What an entity report shows when it looks only at its own accounts: transfers count as churn and new
select entity, sum(case when closing = 0 then opening else 0 end) as churn_seen_by_entity, -sum(churn) as churn_group_view
from movements where month >= date '2026-01-01' group by all order by entity;

-- name: revenue_tie_out
-- ARR model against the ledger: average of opening and closing ARR / 12 at actual rates = booked revenue
with a as (select month, entity, sum(arr_actual_fx) as arr_fx, sum(arr) as arr from arr_account group by all),
r as (
  select k.month, c.entity, (o.arr + c.arr) / 2 / 12 * (c.arr_fx / c.arr) as model_revenue
  from calendar k join a o on o.month = k.prev_month join a c on c.month = k.month and c.entity = o.entity
)
select r.month, r.entity, r.model_revenue, p.subscription_revenue as booked, r.model_revenue - p.subscription_revenue as difference
from r join pnl p on p.month = r.month and p.entity = r.entity order by 1, 2;
