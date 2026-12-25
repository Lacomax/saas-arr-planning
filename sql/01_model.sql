-- From two billing exports to one row per account and month, then to ARR movements.
-- Constant currency: every month at the plan rate, so ARR movements contain no FX effect.

create or replace table calendar as
select distinct month, lag(month) over (order by month) as prev_month
from (select distinct month from fx_rates);

create or replace view arr_lines as
-- System A: contract versions. A version counts in a month when it is valid at the start of that month's ARR
select 'A' as system, c.account, k.month, c.annual_value_eur as arr_local, 'EUR' as currency
from billing_a_contracts c
join calendar k on k.month >= c.valid_from and (c.valid_to is null or k.month < c.valid_to)
union all
-- System B: monthly invoice lines. Only subscription items recur; setup fees are not ARR
select 'B', account, month, amount * 12, currency
from billing_b_invoices
where item like 'SUB-%';

create or replace table arr_account as
select l.month, m.entity, m.customer, m.segment, l.account,
       sum(l.arr_local * f.plan_rate) as arr, sum(l.arr_local * f.actual_rate) as arr_actual_fx
from arr_lines l
join customer_map m on m.account = l.account and m.system = l.system
join fx_rates f on f.month = l.month and f.currency = l.currency
group by all;

-- Movement per customer, entity and month. The type is decided for the CUSTOMER in the group:
-- a customer that leaves one entity and appears in another in the same month is a transfer,
-- not churn plus new business.
create or replace table movements as
with entity_month as (
  select customer, entity, month, sum(arr) as arr from arr_account group by all
), pairs as (
  select customer, entity, month from entity_month
  union
  select e.customer, e.entity, k.month from entity_month e join calendar k on k.prev_month = e.month
), delta as (
  select p.customer, p.entity, p.month, coalesce(o.arr, 0) as opening, coalesce(c.arr, 0) as closing,
         coalesce(c.arr, 0) - coalesce(o.arr, 0) as d
  from pairs p
  join calendar k on k.month = p.month and k.prev_month is not null
  left join entity_month o on o.customer = p.customer and o.entity = p.entity and o.month = k.prev_month
  left join entity_month c on c.customer = p.customer and c.entity = p.entity and c.month = p.month
), grouped as (
  select *, sum(opening) over w as cust_opening, sum(closing) over w as cust_closing,
         sum(case when opening = 0 then d else 0 end) over w as arrived,
         sum(case when closing = 0 then -d else 0 end) over w as departed
  from delta window w as (partition by customer, month)
), split as (
  select *, case when opening = 0 and arrived > 0 then d / arrived * least(arrived, departed)
                 when closing = 0 and departed > 0 then d / departed * least(arrived, departed) else 0 end as transfer
  from grouped
)
select customer, entity, month, opening, closing, transfer,
       case when cust_opening = 0 then d - transfer else 0 end as new,
       case when cust_opening > 0 and cust_closing > 0 then greatest(d - transfer, 0) else 0 end as expansion,
       case when cust_opening > 0 and cust_closing > 0 then least(d - transfer, 0) else 0 end as contraction,
       case when cust_closing = 0 then d - transfer else 0 end as churn
from split;
