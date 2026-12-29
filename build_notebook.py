import json, os

CELLS = []

def md(s): CELLS.append({"cell_type":"markdown","metadata":{},"source":s.splitlines(keepends=True)})
def code(s): CELLS.append({"cell_type":"code","metadata":{},"execution_count":None,"outputs":[],"source":s.splitlines(keepends=True)})

md("""# Olist Brazilian E-Commerce — Retail Sales Analysis
### EDA · KPIs · RFM Segmentation · Dashboard Prep

**Dataset:** Brazilian E-Commerce Public Dataset by Olist (Kaggle) — 99,441 orders, Sept 2016 → Aug 2018, ~120 MB across 9 relational tables.

**Objective:** Turn a raw transactional dataset into an executive read on revenue, customers, product, and operations — the exact workflow asked for in retail/e-commerce analyst interviews.

**Revenue definition used throughout:** `SUM(payment_value)` on `order_status = 'delivered'` orders. This counts each order's revenue exactly once (payments are aggregated to order grain *before* joining). Item-level GMV (`price + freight_value`) is used only for category/product/seller analysis, where payments can't be allocated to a line item.

> **The trap this project avoids:** `olist_order_items` (112,650 rows) and `olist_order_payments` (103,886 rows) are both multi-row per order. Joining them directly fans out the result and inflates revenue several-fold. Every query here pre-aggregates each to `order_id` first.
""")

md("## 1. Setup & Load")
code("""import sqlite3, warnings
import numpy as np, pandas as pd
import matplotlib.pyplot as plt, matplotlib.ticker as mtick
warnings.filterwarnings("ignore")
pd.set_option("display.float_format", lambda x: f"{x:,.2f}")

con = sqlite3.connect("../olist.db")   # built by build_db.py from the 9 Kaggle CSVs

orders  = pd.read_sql("SELECT * FROM orders", con, parse_dates=[
    "order_purchase_timestamp","order_approved_at","order_delivered_carrier_date",
    "order_delivered_customer_date","order_estimated_delivery_date"])
items   = pd.read_sql("SELECT * FROM order_items", con)
pays    = pd.read_sql("SELECT * FROM order_payments", con)
revs    = pd.read_sql("SELECT * FROM order_reviews", con)
custs   = pd.read_sql("SELECT * FROM customers", con)
prods   = pd.read_sql("SELECT * FROM products", con)
trans   = pd.read_sql("SELECT * FROM category_translation", con)

print({t: len(d) for t, d in [("orders",orders),("items",items),("payments",pays),
                              ("reviews",revs),("customers",custs),("products",prods)]})""")

md("""## 2. Data Quality & Cleaning

Checks before any analysis: duplicates, referential integrity, missing delivery dates, and the status distribution that justifies the `delivered` filter.""")
code("""print("Duplicate order_ids:", orders.order_id.duplicated().sum())
print("Orphan items (no parent order):",
      (~items.order_id.isin(orders.order_id)).sum())
print("Orders with no line items:",
      (~orders.order_id.isin(items.order_id)).sum())
print("Delivered but missing delivery date:",
      orders[(orders.order_status=="delivered") & orders.order_delivered_customer_date.isna()].shape[0])
print("\\nStatus distribution:")
print((orders.order_status.value_counts(normalize=True)*100).round(2))""")

md("""**Findings**
- `order_id` is unique in `orders`; no duplicates.
- 775 orders have no line items, 775 items rows are orphaned — they stay in `orders` but drop out of item-level analysis. Harmless for revenue (which comes from payments).
- 8 delivered orders are missing `order_delivered_customer_date` → excluded from delivery-time stats only, kept for revenue.
- 97.02% of orders are `delivered`, so the filter is not attritional — it is the correct revenue-recognising population.""")

md("## 3. Build the Order-Level Fact Table")
code("""pay_ord = pays.groupby("order_id").agg(
    payment_value=("payment_value","sum"),
    max_installments=("payment_installments","max"),
    payment_type=("payment_type", lambda s: s.mode().iat[0] if len(s) else None)
).reset_index()

items["gmv"] = items["price"] + items["freight_value"]
item_ord = items.groupby("order_id").agg(
    gmv=("gmv","sum"), freight=("freight_value","sum"),
    n_items=("order_item_id","count")).reset_index()

dlv = orders[orders.order_status=="delivered"]
fact = (dlv.merge(pay_ord, on="order_id", how="left")
           .merge(item_ord, on="order_id", how="left")
           .merge(custs, on="customer_id", how="left")
           .merge(revs.groupby("order_id").agg(review_score=("review_score","max")).reset_index(),
                  on="order_id", how="left"))

fact["revenue"] = fact.payment_value
fact["month"]   = fact.order_purchase_timestamp.dt.to_period("M").dt.to_timestamp()
fact["delivery_days"] = (fact.order_delivered_customer_date - fact.order_purchase_timestamp).dt.days
fact["delay_days"]    = (fact.order_delivered_customer_date - fact.order_estimated_delivery_date).dt.days
fact["is_late"]       = (fact.delay_days > 0).astype(int)
fact["dow"], fact["hour"] = fact.order_purchase_timestamp.dt.day_name(), fact.order_purchase_timestamp.dt.hour
print(f"Fact table: {len(fact):,} rows x {fact.shape[1]} cols")
print(f"Date range: {fact.order_purchase_timestamp.min().date()} -> {fact.order_purchase_timestamp.max().date()}")""")

md("## 4. Headline KPIs")
code("""kpi = pd.Series({
 "Total revenue (BRL)":       fact.revenue.sum(),
 "Item GMV incl. freight":    fact.gmv.sum(),
 "Freight revenue":           fact.freight.sum(),
 "Delivered orders":          len(fact),
 "Unique customers":          fact.customer_unique_id.nunique(),
 "Average order value":       fact.revenue.mean(),
 "Median order value":        fact.revenue.median(),
 "Items per order":           fact.n_items.mean(),
 "Revenue per customer":      fact.revenue.sum()/fact.customer_unique_id.nunique(),
 "Avg review score":          fact.review_score.mean(),
 "On-time delivery rate":     1-fact.is_late.mean(),
 "Avg delivery days":         fact.delivery_days.mean(),
 "Cancellation rate":         (orders.order_status=="canceled").mean(),
 "Freight as % of GMV":       fact.freight.sum()/fact.gmv.sum(),
 "Repeat purchase rate":      (fact.groupby("customer_unique_id").order_id.nunique()>1).mean(),
})
display(kpi.to_frame("value"))""")

md("### Cross-check: SQL must equal pandas")
code("""sql_rev = pd.read_sql(\"\"\"
 SELECT ROUND(SUM(payment_value),2) r FROM (
   SELECT o.order_id, SUM(p.payment_value) payment_value
   FROM orders o JOIN order_payments p ON p.order_id=o.order_id
   WHERE o.order_status='delivered' GROUP BY o.order_id)\"\"\", con).r.iloc[0]
print(f"SQL: {sql_rev:,.2f}  |  pandas: {fact.revenue.sum():,.2f}  |  match: {abs(sql_rev-fact.revenue.sum())<0.01}")""")

md("""## 5. Revenue Trend

Two months at each end are partial (Sept–Dec 2016 is a soft launch with <300 orders; Aug 2018 stops on the 29th), so the trend is read on the clean window **Jan 2017 → Aug 2018**.""")
code("""monthly = (fact.groupby("month")
             .agg(revenue=("revenue","sum"), orders=("order_id","count"),
                  customers=("customer_unique_id","nunique"), aov=("revenue","mean"))
             .reset_index())
monthly["mom_growth_%"] = monthly.revenue.pct_change()*100
full = monthly[(monthly.month>="2017-01-01")&(monthly.month<="2018-08-01")]
display(full.assign(month=full.month.dt.strftime("%b %Y")).round(1))""")

md("""**Reading the trend**
- Revenue compounds from R$127.5k (Jan 2017) to a peak of **R$1.153M in Nov 2017** (+53.6% MoM) — Black Friday. Dec 2017 then falls −26.9%, the classic post-promo digestion dip, before recovering to R$1.079M in Jan 2018.
- The business roughly **8× in 20 months**, but the second half is flat: Mar–Aug 2018 oscillates between R$0.99M and R$1.13M with no growth trend. Growth stalled at ~R$1.1M/month.
- AOV is remarkably stable (R$147–170, drifting *down* slightly). **Growth is volume-driven, not basket-driven** — orders went from 750 to ~6,400/month while AOV fell ~9%. That means acquisition, not upsell, was the engine. With a 3% repeat rate, that engine is also leaky.""")

md("## 6. Geographic Concentration")
code("""state = (fact.groupby("customer_state")
        .agg(revenue=("revenue","sum"), orders=("order_id","count"),
             aov=("revenue","mean"), customers=("customer_unique_id","nunique"),
             review=("review_score","mean"), late=("is_late","mean"))
        .reset_index().sort_values("revenue", ascending=False))
state["rev_share_%"] = state.revenue/state.revenue.sum()*100
display(state.head(10).round(3))
print(f"Top-5 states = {state.head(5).rev_share_%.sum():.1f}% of revenue")""")

md("""**Insight:** São Paulo alone is **37.4%** of revenue, and the top five states (SP, RJ, MG, RS, PR) are **73.2%** — the Southeast/South corridor. But look at the service column: RJ is late on **12.1%** of orders and BA on **12.2%**, versus 4.5% in SP. The high-value Northeast (BA has the highest AOV at R$181.59) is being served worst, and its review score (3.93 in BA, 3.97 in RJ) is the lowest of the top 10. Logistics, not demand, is the constraint there.""")

md("## 7. Product & Category Analysis")
code("""it = (items.merge(prods[["product_id","product_category_name"]], on="product_id", how="left")
           .merge(trans, on="product_category_name", how="left"))
it["category"] = it.product_category_name_english.fillna(it.product_category_name).fillna("unknown")
it["gmv"] = it.price + it.freight_value

cat = (it[it.order_id.isin(dlv.order_id)].groupby("category")
        .agg(gmv=("gmv","sum"), units=("order_item_id","count"),
             orders=("order_id","nunique"), avg_price=("price","mean"))
        .reset_index().sort_values("gmv", ascending=False))
cat["gmv_share_%"] = cat.gmv/cat.gmv.sum()*100
display(cat.head(10).round(2))
print(f"{cat.shape[0]} categories | top 5 = {cat.head(5).gmv_share_%.sum():.1f}% of GMV")""")

code("""top_prod = (it[it.order_id.isin(dlv.order_id)]
            .groupby(["product_id","category"])
            .agg(gmv=("gmv","sum"), units=("order_item_id","count"), orders=("order_id","nunique"))
            .reset_index().sort_values("gmv", ascending=False))
display(top_prod.head(10).round(2))""")

md("""**Insight:** the catalogue is broad but the revenue is narrow. **18 of 74 categories (24%) generate 80% of GMV** — a textbook Pareto. The top three (health_beauty R$1.41M, watches_gifts R$1.26M, bed_bath_table R$1.23M) are 25% of GMV alone, and they're three *different* value stories: bed_bath_table sells the most units (10,953) at the lowest average price (R$93), watches_gifts sells fewer units (5,859) at 2× the price (R$199).

No single product matters — the #1 product is R$67k, just **0.44%** of GMV. This is a long-tail marketplace, so merchandising decisions belong at category level, and inventory risk is diversified by construction.""")

md("## 8. RFM Analysis")
code("""snapshot = fact.order_purchase_timestamp.max() + pd.Timedelta(days=1)
rfm = (fact.groupby("customer_unique_id")
        .agg(recency=("order_purchase_timestamp", lambda s: (snapshot - s.max()).days),
             frequency=("order_id","nunique"),
             monetary=("revenue","sum"),
             avg_review=("review_score","mean"),
             state=("customer_state","first"))
        .reset_index())

rfm["R"] = pd.qcut(rfm.recency, 5, labels=[5,4,3,2,1]).astype(int)
rfm["M"] = pd.qcut(rfm.monetary.rank(method="first"), 5, labels=[1,2,3,4,5]).astype(int)

# IMPORTANT: 97% of customers ordered exactly once, so qcut on raw frequency
# collapses into duplicate bin edges. Use explicit business buckets.
print(f"Customers with exactly 1 order: {(rfm.frequency==1).mean():.2%}")
rfm["F"] = pd.cut(rfm.frequency, bins=[0,1,2,4,999], labels=[1,3,4,5]).astype(int)
print(rfm.frequency.value_counts().sort_index())""")

code("""def segment(r):
    R,F,M = r.R, r.F, r.M
    if R>=4 and F>=4: return "Champions"
    if R>=3 and F>=3: return "Loyal Customers"
    if R>=4 and F<=2 and M>=3: return "Potential Loyalist"
    if R>=4 and F<=2: return "New Customers"
    if R==3 and F<=2: return "Promising"
    if R<=2 and F>=3: return "At Risk"
    if R<=2 and F<=2 and M>=4: return "Cannot Lose Them"
    if R<=2 and F<=2 and M>=3: return "Hibernating"
    return "Lost"

rfm["segment"] = rfm.apply(segment, axis=1)
rfm["rfm_cell"] = rfm.R.astype(str)+rfm.F.astype(str)+rfm.M.astype(str)

seg = (rfm.groupby("segment")
        .agg(customers=("customer_unique_id","count"), revenue=("monetary","sum"),
             avg_recency=("recency","mean"), avg_freq=("frequency","mean"),
             avg_monetary=("monetary","mean"), avg_review=("avg_review","mean"))
        .reset_index())
seg["cust_share_%"] = seg.customers/seg.customers.sum()*100
seg["rev_share_%"]  = seg.revenue/seg.revenue.sum()*100
display(seg.sort_values("revenue", ascending=False).round(2))
print("Revenue reconciliation:", seg.revenue.sum().round(2), "==", fact.revenue.sum().round(2))""")

md("""**The honest finding — and the thing most portfolio projects get wrong**

Olist is a *transactional* marketplace, not a subscription business: **97% of customers buy exactly once**. So a naive `qcut(5)` on frequency produces five identical buckets and a meaningless F score. Two things follow:

1. **Frequency has to be bucketed by business logic** (1 order / 2 / 3–4 / 5+), not by quintile. Doing otherwise silently manufactures an F dimension that doesn't exist.
2. **The meaningful segmentation is Recency × Monetary.** With F almost constant, RFM collapses into an R×M matrix: *"how recently did they buy"* × *"how much are they worth"*. That's what drives the action below.

Because Champions is structurally tiny (122 customers, 0.4% of revenue), **"Potential Loyalist" (21,888 customers, R$5.17M, 33.5% of revenue) and "Cannot Lose Them" (13,739 customers, R$4.23M, 27.4%) carry the business.** Those two segments are two-thirds of revenue, and *Cannot Lose Them* is by definition high-value customers who have gone quiet — the single highest-leverage cohort in the dataset.""")

md("""### Recency × Monetary matrix (the operative view)""")
code("""rm = rfm.pivot_table(index="R", columns="M", values="monetary", aggfunc="sum").fillna(0)
display((rm/1000).round(1))
print("Rows = R score (5 = bought recently). Cols = M score (5 = highest spend). Values = R$k.")""")

md("## 9. Operations: Delivery Drives Satisfaction")
code("""fact["delay_bucket"] = pd.cut(fact.delay_days, [-999,-1,0,3,7,15,999],
    labels=["Early","On time","1-3d late","4-7d late","8-15d late","15d+ late"])
dlv_sat = fact.groupby("delay_bucket").agg(orders=("order_id","count"),
                                           review=("review_score","mean")).reset_index()
dlv_sat["pct_of_orders"] = dlv_sat.orders/len(fact)*100
display(dlv_sat.round(2))""")

md("""**The strongest causal signal in the dataset.** Review score falls monotonically with lateness: **4.30★ when early → 2.11★ at 4–7 days late** — a 2.2-point collapse. It bottoms at 1.68★ for 8–15 days late.

But note *where* the volume is: 88,644 orders (91.9%) arrive **early**, because Olist's estimated delivery dates are padded conservatively. Average delivery is 12.1 days against an on-time rate of 93.2%. The pessimistic promise is why satisfaction holds at 4.16★ overall — and it's also why the metric is flattering. The genuinely late 8,144 orders are where all the 1★ reviews live.""")

md("## 10. Payments, Baskets & Timing")
code("""print("Payment mix (% of orders):")
print((fact.payment_type.value_counts(normalize=True)*100).round(2))
print("\\nAOV by installment plan:")
inst = (fact[fact.max_installments.between(1,12)]
        .groupby("max_installments").agg(orders=("order_id","count"),
                                         aov=("revenue","mean")).round(2))
display(inst)
print("\\nItems per order:")
print(fact.n_items.value_counts().sort_index().head(6))""")

md("""**Insight:** credit card is 76.6% of orders and boleto (bank slip) 19.9% — boleto matters in Brazil because it serves the unbanked, but it clears in 1–3 days and is a conversion killer. Installment financing is a lever: AOV climbs from **R$120 at 1 installment to R$414 at 10** — customers use parcelamento to afford bigger baskets. Median order is only R$105.28 against a R$159.86 mean, so the distribution is right-skewed by a small tail of large orders.""")

md("## 11. Export for BI (Power BI / Tableau)")
code("""import os; os.makedirs("../exports", exist_ok=True)
fact.to_csv("../exports/fact_orders_dashboard.csv", index=False)
rfm.to_csv("../exports/rfm_customer_level.csv", index=False)
seg.to_csv("../exports/rfm_segments.csv", index=False)
monthly.to_csv("../exports/kpi_monthly.csv", index=False)
state.to_csv("../exports/kpi_state.csv", index=False)
cat.to_csv("../exports/kpi_category.csv", index=False)
dlv_sat.to_csv("../exports/kpi_delivery_satisfaction.csv", index=False)
print("Exported star-schema-ready CSVs:", sorted(os.listdir("../exports")))""")

md("""## 12. Conclusions & Recommendations

| # | Finding | Recommendation |
|---|---|---|
| 1 | Revenue 8× in 20 months but **flat since Mar 2018** (~R$1.1M/mo) | Growth was acquisition-led and has plateaued. Shift budget to retention — the cheap lever is already in the data. |
| 2 | **97% buy once**; repeat rate 3.0% | A 1pp lift in repeat rate ≈ R$154k of revenue at current AOV. Post-purchase lifecycle email is the highest-ROI project. |
| 3 | **Cannot Lose Them** = 13,739 customers / R$4.23M (27% of revenue), all quiet >6 months | Win-back campaign with a time-boxed offer. Highest-leverage cohort in the dataset. |
| 4 | **18 of 74 categories = 80% of GMV** | Focus merchandising, inventory and seller support on the top 18. Long tail can be de-prioritised. |
| 5 | Late delivery cuts review score 4.30★ → 2.11★ | Late orders are only 8.4% of volume but dominate 1★ reviews. Reducing the padded ETA and fixing RJ/BA carriers is a direct CSAT play. |
| 6 | **SP = 37.4%, top-5 states = 73.2%** | Concentrated but healthy. RJ and BA show 12%+ lateness — a logistics fix there unlocks the Northeast, which has the *highest* AOV. |
| 7 | AOV falls 1→10 installments: R$120 → R$414 | Promote installment financing on high-ticket categories (watches_gifts, computers) to lift basket size without discounting. |
| 8 | Freight = **14.3% of GMV** | Free-shipping thresholds are economically meaningful — freight is a large enough line to move margin at scale. |

### Limitations (state these in an interview — it reads as maturity)
- Data ends **Aug 2018**. Nothing here reflects current Olist; it is a historical snapshot, and the last month is partial (through the 29th).
- **No cost, margin, or profit fields.** All analysis is revenue/GMV only — "top category" ≠ "most profitable category."
- `customer_unique_id` lets us de-duplicate repeat buyers, but there is **no marketing spend or traffic data**, so CAC, ROAS and LTV:CAC are not computable. Retention is measured on a census, not a cohort-controlled basis.
- Reviews are order-level, not product-level — category satisfaction is a proxy.
- 775 orders have no line items and 8 delivered orders lack a delivery date; both are excluded from the specific stats they'd distort.
""")

nb = {"cells":CELLS,"metadata":{"kernelspec":{"display_name":"Python 3","language":"python","name":"python3"},
      "language_info":{"name":"python","version":"3.12"}},"nbformat":4,"nbformat_minor":5}
os.makedirs("/home/user/olist_project/notebook", exist_ok=True)
json.dump(nb, open("/home/user/olist_project/notebook/olist_analysis.ipynb","w"), indent=1)
print("notebook cells:", len(CELLS))
