import sqlite3, json, os, warnings
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
from matplotlib.gridspec import GridSpec

warnings.filterwarnings("ignore")
BASE = "/home/user/olist_project"
FIG = f"{BASE}/charts"; os.makedirs(FIG, exist_ok=True)
OUT = f"{BASE}/exports"; os.makedirs(OUT, exist_ok=True)
DB = f"{BASE}/olist.db"
con = sqlite3.connect(DB)

C = ["#2563eb","#0ea5e9","#14b8a6","#f59e0b","#ef4444","#8b5cf6","#64748b"]
plt.rcParams.update({
    "figure.facecolor":"white","axes.facecolor":"white","axes.edgecolor":"#e2e8f0",
    "axes.grid":True,"grid.color":"#eef2f7","grid.linewidth":1,"axes.axisbelow":True,
    "font.size":10,"axes.titlesize":13,"axes.titleweight":"bold","axes.labelsize":10.5,
    "axes.labelcolor":"#334155","xtick.color":"#64748b","ytick.color":"#64748b",
    "axes.spines.top":False,"axes.spines.right":False,
})
def brl(x):
    if x >= 1e6: return f"R${x/1e6:.1f}M"
    if x >= 1e3: return f"R${x/1e3:.0f}k"
    return f"R${x:.0f}"

# ------------------------------------------------------------------ 1. LOAD
orders = pd.read_sql("SELECT * FROM orders", con, parse_dates=[
    "order_purchase_timestamp","order_approved_at","order_delivered_carrier_date",
    "order_delivered_customer_date","order_estimated_delivery_date"])
items  = pd.read_sql("SELECT * FROM order_items", con)
pays   = pd.read_sql("SELECT * FROM order_payments", con)
revs   = pd.read_sql("SELECT * FROM order_reviews", con)
custs  = pd.read_sql("SELECT * FROM customers", con)
prods  = pd.read_sql("SELECT * FROM products", con)
sells  = pd.read_sql("SELECT * FROM sellers", con)
trans  = pd.read_sql("SELECT * FROM category_translation", con)

print("orders columns:", list(orders.columns))
print("items columns:", list(items.columns))

# ------------------------------------------------------- 2. CLEANING / MODEL
# delivered orders only (the revenue-recognising population)
dlv = orders[orders.order_status == "delivered"].copy()
print(f"\nAll orders={len(orders):,}  delivered={len(dlv):,} ({len(dlv)/len(orders):.2%})")

# payments are many-to-one with order -> aggregate first (no double counting of installments)
pay_ord = pays.groupby("order_id").agg(
    payment_value=("payment_value","sum"),
    n_payments=("payment_sequential","max"),
    max_installments=("payment_installments","max"),
    payment_type=("payment_type", lambda s: s.mode().iat[0] if len(s) else None)
).reset_index()

# item-level GMV
it = items.merge(prods[["product_id","product_category_name"]], on="product_id", how="left") \
          .merge(trans, on="product_category_name", how="left")
it["category"] = it["product_category_name_english"].fillna(it["product_category_name"]).fillna("unknown")
items["gmv"] = items["price"] + items["freight_value"]
it["gmv"]  = it["price"] + it["freight_value"]

item_ord = items.groupby("order_id").agg(
    gmv=("gmv","sum"), price=("price","sum"), freight=("freight_value","sum"),
    n_items=("order_item_id","count"), n_distinct_prod=("product_id","nunique")
).reset_index()

fact = dlv.merge(pay_ord, on="order_id", how="left") \
          .merge(item_ord, on="order_id", how="left") \
          .merge(custs, on="customer_id", how="left") \
          .merge(revs.groupby("order_id").agg(review_score=("review_score","max")).reset_index(),
                 on="order_id", how="left")
fact["revenue"] = fact["payment_value"]
fact["month"] = fact.order_purchase_timestamp.dt.to_period("M").dt.to_timestamp()
fact["year"]  = fact.order_purchase_timestamp.dt.year
fact["dow"]   = fact.order_purchase_timestamp.dt.day_name()
fact["hour"]  = fact.order_purchase_timestamp.dt.hour
fact["delivery_days"] = (fact.order_delivered_customer_date - fact.order_purchase_timestamp).dt.days
fact["delay_days"]    = (fact.order_delivered_customer_date - fact.order_estimated_delivery_date).dt.days
fact["is_late"] = (fact.delay_days > 0).astype(int)
fact["approval_hours"] = (fact.order_approved_at - fact.order_purchase_timestamp).dt.total_seconds()/3600

print("Date range:", fact.order_purchase_timestamp.min().date(), "->", fact.order_purchase_timestamp.max().date())

# ---------------------------------------------------------------- 3. KPIs
K = {}
K["total_revenue"]      = float(fact.revenue.sum())
K["gmv_items"]          = float(fact.gmv.sum())
K["freight_total"]      = float(fact.freight.sum())
K["delivered_orders"]   = int(len(fact))
K["unique_customers"]   = int(fact.customer_unique_id.nunique())
K["aov"]                = float(fact.revenue.mean())
K["median_order"]       = float(fact.revenue.median())
K["items_per_order"]    = float(fact.n_items.mean())
K["avg_review"]         = float(fact.review_score.mean())
K["on_time_rate"]       = float(1 - fact.is_late.mean())
K["avg_delivery_days"]  = float(fact.delivery_days.mean())
K["cancel_rate"]        = float((orders.order_status=="canceled").mean())
K["freight_share"]      = float(fact.freight.sum()/fact.gmv.sum())
K["n_products"]         = int(items.product_id.nunique())
K["n_sellers"]          = int(items.seller_id.nunique())
K["n_categories"]       = int(it.category.nunique())

# repeat purchase
buy = fact.groupby("customer_unique_id").order_id.nunique()
K["repeat_customers"]   = int((buy>1).sum())
K["repeat_rate"]        = float((buy>1).mean())
K["purch_freq_mean"]    = float(buy.mean())

# Pareto products
prod_rev = it[it.order_id.isin(dlv.order_id)].groupby("category").gmv.sum().sort_values(ascending=False)
cum = prod_rev.cumsum()/prod_rev.sum()
K["cat_pareto_80"] = int((cum<=0.8).sum()+1)

print("\n=== HEADLINE KPIs ===")
for k,v in K.items():
    print(f"{k:22s} {v:,.4f}" if isinstance(v,float) else f"{k:22s} {v:,}")

# --------------------------------------------- 4. SQL CROSS-CHECK (parity)
sql_rev = pd.read_sql("""
SELECT ROUND(SUM(p.payment_value),2) AS revenue
FROM orders o
JOIN (SELECT order_id, SUM(payment_value) payment_value
      FROM order_payments GROUP BY order_id) p ON p.order_id=o.order_id
WHERE o.order_status='delivered';
""", con).revenue.iloc[0]
print(f"\nSQL revenue={sql_rev:,.2f} | pandas revenue={K['total_revenue']:,.2f} | match={abs(sql_rev-K['total_revenue'])<0.01}")

# ------------------------------------------------------- 5. MONTHLY TREND
monthly = fact.groupby("month").agg(revenue=("revenue","sum"), orders=("order_id","count"),
                                    aov=("revenue","mean"),
                                    customers=("customer_unique_id","nunique")).reset_index()
monthly["mom_growth"] = monthly.revenue.pct_change()
monthly["aov"] = monthly.aov
# clean coverage window: drop partial / launch months
full = monthly[(monthly.month >= "2017-01-01") & (monthly.month <= "2018-08-01")].copy()
monthly.to_csv(f"{OUT}/kpi_monthly.csv", index=False)
print("\n=== MONTHLY (full months) ===")
print(full[["month","revenue","orders","aov","mom_growth"]].to_string(index=False))
K["best_month"] = str(full.loc[full.revenue.idxmax(),"month"].date())
K["best_month_rev"] = float(full.revenue.max())
K["cagr_note_months"] = len(full)

# --------------------------------------------------------- 6. STATE / GEO
geo = fact.copy()
state = geo.groupby("customer_state").agg(revenue=("revenue","sum"), orders=("order_id","count"),
                                          aov=("revenue","mean"), cust=("customer_unique_id","nunique"),
                                          review=("review_score","mean"),
                                          late=("is_late","mean")).reset_index().sort_values("revenue",ascending=False)
state["rev_share"] = state.revenue/state.revenue.sum()
state.to_csv(f"{OUT}/kpi_state.csv", index=False)
K["top5_state_share"] = float(state.head(5).rev_share.sum())
K["sp_state_share"]   = float(state[state.customer_state=="SP"].rev_share.iat[0])
print("\n=== TOP 10 STATES ==="); print(state.head(10).to_string(index=False))

# ------------------------------------------------------------- 7. CATEGORY
cat = it[it.order_id.isin(dlv.order_id)].groupby("category").agg(
    revenue=("gmv","sum"), units=("order_item_id","count"), orders=("order_id","nunique"),
    avg_price=("price","mean")).reset_index()
cat["rev_share"] = cat.revenue/cat.revenue.sum()
cat = cat.sort_values("revenue",ascending=False)
cat.to_csv(f"{OUT}/kpi_category.csv", index=False)
print("\n=== TOP 10 CATEGORIES ==="); print(cat.head(10).to_string(index=False))

# top products
top_prod = it[it.order_id.isin(dlv.order_id)].groupby("product_id").agg(
    revenue=("gmv","sum"), units=("order_item_id","count"), orders=("order_id","nunique"),
    cat=("category","first")).reset_index().sort_values("revenue",ascending=False)
top_prod.to_csv(f"{OUT}/kpi_top_products.csv", index=False)
print("\n=== TOP 5 PRODUCTS ==="); print(top_prod.head(5).to_string(index=False))

# --------------------------------------------------------------- 8. RFM
snap = fact.order_purchase_timestamp.max() + pd.Timedelta(days=1)
rfm = fact.groupby("customer_unique_id").agg(
    recency=("order_purchase_timestamp", lambda s: (snap - s.max()).days),
    frequency=("order_id","nunique"),
    monetary=("revenue","sum"),
    first_order=("order_purchase_timestamp","min"),
    last_order=("order_purchase_timestamp","max"),
    avg_review=("review_score","mean"),
    state=("customer_state","first")
).reset_index()

# Frequency is ~97% == 1, qcut on raw values collapses -> rank first
rfm["R"] = pd.qcut(rfm.recency, 5, labels=[5,4,3,2,1]).astype(int)
# Frequency is degenerate: ~97% of customers ordered exactly once, so qcut collapses.
# Use explicit business buckets instead of arbitrary tie-breaking.
rfm["F"] = pd.cut(rfm.frequency, bins=[0,1,2,4,999], labels=[1,3,4,5]).astype(int)
rfm["M"] = pd.qcut(rfm.monetary.rank(method="first"), 5, labels=[1,2,3,4,5]).astype(int)
rfm["RFM_score"] = rfm.R.astype(str)+rfm.F.astype(str)+rfm.M.astype(str)
rfm["RFM_sum"] = rfm[["R","F","M"]].sum(axis=1)

def seg(r):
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
rfm["segment"] = rfm.apply(seg, axis=1)

seg_sum = rfm.groupby("segment").agg(
    customers=("customer_unique_id","count"), revenue=("monetary","sum"),
    avg_recency=("recency","mean"), avg_freq=("frequency","mean"),
    avg_monetary=("monetary","mean"), avg_review=("avg_review","mean")).reset_index()
seg_sum["cust_share"] = seg_sum.customers/seg_sum.customers.sum()
seg_sum["rev_share"]  = seg_sum.revenue/seg_sum.revenue.sum()
seg_sum = seg_sum.sort_values("revenue",ascending=False)
rfm.to_csv(f"{OUT}/rfm_customer_level.csv", index=False)
seg_sum.to_csv(f"{OUT}/rfm_segments.csv", index=False)
print("\n=== RFM SEGMENTS ==="); print(seg_sum.round(2).to_string(index=False))
print("\nRFM totals check: revenue", seg_sum.revenue.sum(), "vs", K["total_revenue"])

# secondary R x M matrix (the operative view when F is degenerate)
rm = rfm.pivot_table(index="R", columns="M", values="monetary", aggfunc="sum").fillna(0)
rm.to_csv(f"{OUT}/rfm_r_m_matrix.csv")
K["f_degenerate_share"] = float((rfm.frequency==1).mean())

# ------------------------------------------------- 9. DELIVERY / SATISFACTION
fact["delay_bucket"] = pd.cut(fact.delay_days, [-999,-1,0,3,7,15,999],
    labels=["Early","On time","1-3d late","4-7d late","8-15d late","15d+ late"])
dlv_sat = fact.groupby("delay_bucket").agg(orders=("order_id","count"), review=("review_score","mean")).reset_index()
dlv_sat.to_csv(f"{OUT}/kpi_delivery_satisfaction.csv", index=False)
print("\n=== DELIVERY VS REVIEW ==="); print(dlv_sat.round(2).to_string(index=False))

# payments
pay_mix = fact.payment_type.value_counts(normalize=True).rename("share").reset_index()
pay_mix.columns = ["payment_type","share"]
print("\n=== PAYMENT MIX ==="); print(pay_mix.to_string(index=False))
inst = fact.groupby("max_installments").revenue.agg(["count","mean"]).reset_index()

# -------------------------------------------------------------- 10. CHARTS
def save(fig, name):
    p = f"{FIG}/{name}"
    fig.savefig(p, dpi=155, bbox_inches="tight", facecolor="white")
    plt.close(fig); print("saved", p)

# F1 monthly trend
fig, ax = plt.subplots(figsize=(12,5.2))
ax.bar(full.month, full.revenue, color=C[0], width=20, label="Revenue")
ax.set_ylabel("Revenue (BRL)"); ax.yaxis.set_major_formatter(mtick.FuncFormatter(lambda x,_: brl(x)))
ax2 = ax.twinx(); ax2.plot(full.month, full.aov, color=C[3], lw=2.4, marker="o", ms=4, label="AOV")
ax2.set_ylabel("AOV (BRL)", color=C[3]); ax2.grid(False); ax2.tick_params(colors=C[3])
ax.set_title("Monthly Revenue & Average Order Value — Olist (delivered orders, 2017-01 → 2018-08)")
ax.axvspan(pd.Timestamp("2017-11-01"), pd.Timestamp("2017-12-01"), color=C[3], alpha=.13)
ax.annotate("Black Friday\nNov 2017 peak", xy=(pd.Timestamp("2017-11-15"), full.revenue.max()*.93),
            ha="center", fontsize=9, color="#92400e", fontweight="bold")
h1,l1=ax.get_legend_handles_labels(); h2,l2=ax2.get_legend_handles_labels()
ax.legend(h1+h2,l1+l2,loc="upper left",frameon=False)
save(fig,"fig01_monthly_revenue_aov.png")

# F2 state
top = state.head(10)
fig, ax = plt.subplots(figsize=(10,5.4))
b = ax.barh(top.customer_state[::-1], top.revenue[::-1], color=[C[0] if s!="SP" else C[4] for s in top.customer_state[::-1]])
for i,(v,s) in enumerate(zip(top.revenue[::-1], top.rev_share[::-1])):
    ax.text(v+top.revenue.max()*.012, i, f"{brl(v)}  ({s:.1%})", va="center", fontsize=9, color="#475569")
ax.set_xlabel("Revenue (BRL)"); ax.xaxis.set_major_formatter(mtick.FuncFormatter(lambda x,_: brl(x)))
ax.set_title(f"Revenue by Customer State — Top 10 (SP = São Paulo, {K['sp_state_share']:.1%} of revenue)")
ax.set_xlim(0, top.revenue.max()*1.28)
save(fig,"fig02_revenue_by_state.png")

# F3 categories
topc = cat.head(12)
fig, ax = plt.subplots(figsize=(10.5,5.8))
ax.barh(topc.category[::-1].str.replace("_"," "), topc.revenue[::-1], color=C[1])
for i,v in enumerate(topc.revenue[::-1]):
    ax.text(v+topc.revenue.max()*.01, i, brl(v), va="center", fontsize=8.5, color="#475569")
ax.set_xlabel("GMV (item price + freight)"); ax.xaxis.set_major_formatter(mtick.FuncFormatter(lambda x,_: brl(x)))
ax.set_title("Top 12 Product Categories by GMV")
ax.set_xlim(0, topc.revenue.max()*1.16)
save(fig,"fig03_top_categories.png")

# F4 pareto
fig, ax = plt.subplots(figsize=(10,5))
ax.plot(np.arange(1,len(cum)+1)/len(cum)*100, cum.values*100, color=C[0], lw=2.4)
ax.axhline(80, ls="--", color=C[4], lw=1.5); ax.axvline(K["cat_pareto_80"]/len(cum)*100, ls="--", color=C[4], lw=1.5)
ax.annotate(f"{K['cat_pareto_80']} of {len(cum)} categories\n= 80% of GMV ({K['cat_pareto_80']/len(cum):.0%} of catalogue)",
            xy=(K["cat_pareto_80"]/len(cum)*100, 80), xytext=(30,45), fontsize=9.5, color=C[4],
            arrowprops=dict(arrowstyle="->", color=C[4]))
ax.set_xlabel("% of categories (ranked by GMV)"); ax.set_ylabel("Cumulative % of GMV")
ax.set_title("Pareto Analysis — Revenue Concentration Across Categories")
ax.yaxis.set_major_formatter(mtick.PercentFormatter()); ax.xaxis.set_major_formatter(mtick.PercentFormatter())
save(fig,"fig04_pareto_categories.png")

# F5 RFM segments (2 panels)
fig = plt.figure(figsize=(13,5.2)); gs = GridSpec(1,2,figure=fig,width_ratios=[1.15,1])
ax=fig.add_subplot(gs[0])
ss = seg_sum.sort_values("revenue")
ax.barh(ss.segment, ss.revenue, color=C[0])
for i,(v,s,n) in enumerate(zip(ss.revenue, ss.rev_share, ss.customers)):
    ax.text(v+ss.revenue.max()*.012, i, f"{brl(v)} · {s:.1%} · {n:,} cust", va="center", fontsize=8.5, color="#475569")
ax.set_title("Revenue by RFM Segment"); ax.xaxis.set_major_formatter(mtick.FuncFormatter(lambda x,_: brl(x)))
ax.set_xlim(0, ss.revenue.max()*1.5); ax.set_xlabel("Revenue (BRL)")
ax=fig.add_subplot(gs[1])
ax.scatter(seg_sum.avg_recency, seg_sum.revenue/seg_sum.customers, s=(seg_sum.customers/seg_sum.customers.sum())*9000+40,
           color=C[2], alpha=.75, edgecolor="white", lw=1.5)
for _,r in seg_sum.iterrows():
    ax.annotate(r.segment, (r.avg_recency, r.revenue/r.customers), textcoords="offset points",
                xytext=(0,-16), ha="center", fontsize=8.3, color="#334155")
ax.set_xlabel("Avg Recency (days since last order)"); ax.set_ylabel("Avg Monetary (BRL / customer)")
ax.set_title("Segment Map — Recency vs Value\n(bubble = # customers)")
save(fig,"fig05_rfm_segments.png")

# F6 RFM heatmap
pivot = rfm.pivot_table(index="R", columns="F", values="monetary", aggfunc="mean")
cnt   = rfm.pivot_table(index="R", columns="F", values="monetary", aggfunc="count")
fig, ax = plt.subplots(figsize=(7.4,5.4))
im = ax.imshow(pivot.values/1000, cmap="Blues", aspect="auto")
ax.set_xticks(range(len(pivot.columns))); ax.set_xticklabels(pivot.columns)
ax.set_yticks(range(len(pivot.index)));  ax.set_yticklabels(pivot.index)
for i in range(pivot.shape[0]):
    for j in range(pivot.shape[1]):
        v=pivot.values[i,j]; n=cnt.values[i,j]
        if not np.isnan(v):
            ax.text(j,i,f"{v/1000:.1f}k\n({int(n)})",ha="center",va="center",fontsize=8,
                    color="white" if v/1000>pivot.values.max()/1000*.55 else "#0f172a")
ax.set_xlabel("Frequency score (1 = one order)"); ax.set_ylabel("Recency score (5 = most recent)")
ax.set_title("RFM Heatmap — Avg Monetary (R$k) and Customer Count")
ax.grid(False); fig.colorbar(im, ax=ax, label="Avg monetary (R$k)", shrink=.85)
save(fig,"fig06_rfm_heatmap.png")

# F7 delivery vs review
fig, ax = plt.subplots(figsize=(9.6,5))
cols=[C[2],C[0],C[3],"#fb923c",C[4],"#991b1b"]
bars=ax.bar(dlv_sat.delay_bucket.astype(str), dlv_sat.review, color=cols[:len(dlv_sat)])
for b,(v,n) in zip(bars, zip(dlv_sat.review, dlv_sat.orders)):
    ax.text(b.get_x()+b.get_width()/2, v+0.06, f"{v:.2f}★\n{n:,}", ha="center", fontsize=8.8, color="#475569")
ax.set_ylim(0,5.4); ax.set_ylabel("Average review score (1-5)")
ax.axhline(K["avg_review"], ls="--", color="#94a3b8", lw=1.2)
ax.text(5.35, K["avg_review"]+.08, f"avg {K['avg_review']:.2f}", color="#64748b", fontsize=8.5, ha="right")
ax.set_title("Delivery Performance Drives Satisfaction — Review Score by Lateness")
save(fig,"fig07_delivery_vs_review.png")

# F8 payments
fig, axs = plt.subplots(1,2, figsize=(12.5,4.6))
ax=axs[0]
ax.bar(pay_mix.payment_type, pay_mix.share*100, color=[C[0],C[3],C[1],C[4],C[5]][:len(pay_mix)])
for i,v in enumerate(pay_mix.share*100):
    ax.text(i, v+.8, f"{v:.1f}%", ha="center", fontsize=9, color="#475569")
ax.set_title("Payment Method Mix (% of orders)"); ax.set_ylabel("% of orders"); ax.set_ylim(0,85)
ax=axs[1]
inst2 = inst[(inst.max_installments>=1)&(inst.max_installments<=12)]
ax.bar(inst2.max_installments, inst2["mean"], color=C[2])
ax.set_title("AOV by Number of Installments"); ax.set_xlabel("Max installments on the order")
ax.set_ylabel("Avg order value (BRL)"); ax.yaxis.set_major_formatter(mtick.FuncFormatter(lambda x,_:brl(x)))
save(fig,"fig08_payments_installments.png")

# F9 repeat purchase
freq_tab = buy.value_counts().sort_index()
freq_tab = pd.concat([freq_tab[freq_tab.index<=4], pd.Series({5: freq_tab[freq_tab.index>4].sum()})])
freq_tab.index = ["1 order","2","3","4","5+"]
fig, axs = plt.subplots(1,2, figsize=(12.5,4.6))
ax=axs[0]
b=ax.bar(freq_tab.index, freq_tab.values, color=C[0])
for x,v in zip(b, freq_tab.values):
    ax.text(x.get_x()+x.get_width()/2, v+freq_tab.max()*.02, f"{v:,}\n{v/len(buy):.1%}", ha="center", fontsize=8.6, color="#475569")
ax.set_title("Purchase Frequency per Customer"); ax.set_ylabel("Customers"); ax.set_ylim(0, freq_tab.max()*1.18)
ax=axs[1]
coh = fact.assign(cohort=fact.groupby("customer_unique_id").order_purchase_timestamp.transform("min").dt.to_period("M"),
                  off=((fact.order_purchase_timestamp.dt.to_period("M") - fact.groupby("customer_unique_id").order_purchase_timestamp.transform("min").dt.to_period("M")).apply(lambda x: x.n)))
base = coh.groupby("cohort").customer_unique_id.nunique()
ret = coh[coh.off<=6].groupby(["cohort","off"]).customer_unique_id.nunique().unstack(fill_value=0)
ret = (ret.div(base,axis=0)*100)
ret = ret.loc[(ret.index>="2017-01")&(ret.index<="2018-03")]
im=ax.imshow(ret.values, cmap="Blues", aspect="auto", vmin=0, vmax=10)
ax.set_xticks(range(ret.shape[1])); ax.set_xticklabels([f"M+{c}" for c in ret.columns], fontsize=8.5)
ax.set_yticks(range(len(ret))); ax.set_yticklabels([str(i) for i in ret.index], fontsize=7.5)
for i in range(ret.shape[0]):
    for j in range(ret.shape[1]):
        v=ret.values[i,j]
        if v>0: ax.text(j,i,f"{v:.1f}", ha="center", va="center", fontsize=6.6,
                        color="white" if v>5 else "#334155")
ax.set_title("Monthly Cohort Retention (% of cohort ordering again)"); ax.grid(False)
fig.colorbar(im, ax=ax, shrink=.85, label="%")
save(fig,"fig09_repeat_and_cohort.png")

# F10 order status funnel
st = orders.order_status.value_counts()
fig, ax = plt.subplots(figsize=(9,4.4))
ax.barh(st.index[::-1], st.values[::-1], color=[C[4] if i=="unavailable" else C[0] for i in st.index[::-1]])
for i,v in enumerate(st.values[::-1]):
    ax.text(v+st.max()*.01, i, f"{v:,} ({v/len(orders):.1%})", va="center", fontsize=8.5, color="#475569")
ax.set_xlabel("Orders"); ax.set_title("Order Status Distribution — 99,441 orders")
ax.set_xlim(0, st.max()*1.22)
save(fig,"fig10_order_status.png")

# F11 monthly orders by weekday/hour heatmap
wd = ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"]
hm = fact.pivot_table(index="dow", columns="hour", values="order_id", aggfunc="count").reindex(wd)
fig, ax = plt.subplots(figsize=(12,3.8))
im=ax.imshow(hm.values, cmap="YlGnBu", aspect="auto")
ax.set_yticks(range(7)); ax.set_yticklabels([d[:3] for d in wd])
ax.set_xticks(range(0,24)); ax.set_xticklabels(range(0,24), fontsize=8)
ax.set_xlabel("Hour of purchase"); ax.set_title("When Brazilians Buy — Orders by Weekday × Hour")
ax.grid(False); fig.colorbar(im, ax=ax, shrink=.8, label="orders")
save(fig,"fig11_when_they_buy.png")

# F12 executive dashboard composite
fig = plt.figure(figsize=(14.5,8.6)); gs = GridSpec(2,3, figure=fig, hspace=.42, wspace=.28)
ax = fig.add_subplot(gs[0,:2])
ax.plot(full.month, full.revenue, color=C[0], lw=2.6); ax.fill_between(full.month, full.revenue, color=C[0], alpha=.14)
ax.set_title("Revenue trend"); ax.yaxis.set_major_formatter(mtick.FuncFormatter(lambda x,_:brl(x)))
ax = fig.add_subplot(gs[0,2])
ax.barh(state.head(6).customer_state[::-1], state.head(6).rev_share[::-1]*100, color=C[1])
ax.set_title("Revenue share by state (%)"); ax.tick_params(labelsize=9)
ax = fig.add_subplot(gs[1,0])
ax.bar(range(len(seg_sum)), seg_sum.rev_share*100, color=C[2])
ax.set_xticks(range(len(seg_sum))); ax.set_xticklabels([s.replace(" ","\n") for s in seg_sum.segment], fontsize=7.2)
ax.set_title("RFM revenue share (%)")
ax = fig.add_subplot(gs[1,1])
ax.plot(np.arange(1,len(cum)+1)/len(cum)*100, cum.values*100, color=C[5], lw=2.4)
ax.axhline(80, ls="--", color=C[4]); ax.set_title("Cumulative GMV by category"); ax.set_xlim(0,100); ax.set_ylim(0,102)
ax = fig.add_subplot(gs[1,2])
ax.bar(dlv_sat.delay_bucket.astype(str), dlv_sat.review, color=[C[2],C[0],C[3],"#fb923c",C[4],"#991b1b"][:len(dlv_sat)])
ax.set_title("Review vs lateness"); ax.tick_params(axis="x", labelsize=7, rotation=30); ax.set_ylim(0,5.2)
fig.suptitle("Olist E-commerce — Executive Dashboard", fontsize=16, fontweight="bold", y=.99)
save(fig,"fig00_executive_dashboard.png")

# ------------------------------------------------- 11. DASHBOARD EXPORTS
fact[["order_id","customer_unique_id","customer_state","order_purchase_timestamp","month","revenue",
      "gmv","freight","n_items","max_installments","payment_type","review_score","delivery_days",
      "delay_days","is_late"]].to_csv(f"{OUT}/fact_orders_dashboard.csv", index=False)

# dim tables
dim_date = pd.DataFrame({"date": pd.date_range(full.month.min(), fact.order_purchase_timestamp.max())})
dim_date["year"]=dim_date.date.dt.year; dim_date["quarter"]="Q"+dim_date.date.dt.quarter.astype(str)
dim_date["month"]=dim_date.date.dt.month; dim_date["month_name"]=dim_date.date.dt.strftime("%b %Y")
dim_date["month_start"]=dim_date.date.dt.to_period("M").dt.to_timestamp()
dim_date["weekday"]=dim_date.date.dt.day_name()
dim_date.to_csv(f"{OUT}/dim_date.csv", index=False)

dim_cust = rfm[["customer_unique_id","state","segment","R","F","M","RFM_score","recency","frequency","monetary"]]
dim_cust.to_csv(f"{OUT}/dim_customers.csv", index=False)
cat.to_csv(f"{OUT}/dim_categories.csv", index=False)
top_prod.head(500).to_csv(f"{OUT}/dim_top_products.csv", index=False)
monthly.to_csv(f"{OUT}/dim_month.csv", index=False)
state.to_csv(f"{OUT}/dim_state.csv", index=False)
print("\nexports:", sorted(os.listdir(OUT)))

json.dump({k:(round(v,4) if isinstance(v,float) else v) for k,v in K.items()},
          open(f"{BASE}/kpis.json","w"), indent=2)
print("\nDONE")
