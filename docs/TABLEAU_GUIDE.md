# Tableau Build Guide — Olist E-commerce Dashboard

The Tableau equivalent of `POWER_BI_GUIDE.md`. Same data, same findings, different tool. Build time: ~30 minutes.

> **Why no `.twbx` in this repo:** the packaged workbook is a binary container only Tableau Desktop can produce. This guide plus the `exports/` CSVs is the complete build.

---

## 1. Connect

**Connect → Text file** → `exports/fact_orders_dashboard.csv`.

Tableau will type-detect most columns. Fix these in the **Data Source** tab:

| Column | Set to | Note |
|---|---|---|
| `order_purchase_timestamp` | **Date & Time** | If it lands as string, right-click → *Change Data Type* → Date & Time; locale *English (United States)* |
| `revenue`, `gmv`, `freight` | **Number (decimal)** | Same locale note — Brazilian decimal separators cause text-type errors |
| `review_score`, `is_late`, `n_items`, `max_installments` | **Number (whole)** | |
| `delivery_days`, `delay_days` | **Number (whole)** | Negative = early |

Then add the other CSVs as **additional connections**: `dim_customers.csv`, `dim_categories.csv`, `dim_state.csv`, `dim_top_products.csv`, `dim_date.csv`.

**Relationship (Tableau 2020.2+):** in the Data Source page, drag `dim_customers` next to the fact connection and relate on `customer_unique_id` (many-to-one). Same for `dim_state` on `customer_state` and `dim_date` on `date = order_purchase_timestamp`.

**Do not** relate `dim_categories` or `dim_top_products` to the order-level fact — they're at a different grain and will multiply revenue. Use them as separate datasources for their own sheets.

---

## 2. Calculated fields

Create in **Analysis → Create Calculated Field**.

```
// Core
Total Revenue       = SUM([Revenue])
Average Order Value = SUM([Revenue]) / COUNTD([Order Id])
Revenue per Cust    = SUM([Revenue]) / COUNTD([Customer Unique Id])
Freight % of GMV    = SUM([Freight]) / SUM([Gmv])

// Time intelligence — needs a TRUE date axis
MoM Growth % =
    (SUM([Revenue]) - LOOKUP(SUM([Revenue]), -1))
    / ABS(LOOKUP(SUM([Revenue]), -1))

Revenue 3M Moving Avg = WINDOW_AVG(SUM([Revenue]), -2, 0)

// Service
On-Time Rate  = 1 - AVG([Is Late])
Avg Review    = AVG([Review Score])
Low Rating %  = SUM(IF [Review Score] <= 2 THEN 1 ELSE 0 END) / COUNT([Order Id])

// Delivery bucketing (recreate the pandas bins exactly)
Delay Bucket =
IF [Delay Days] < 0 THEN "Early"
ELSEIF [Delay Days] = 0 THEN "On time"
ELSEIF [Delay Days] <= 3 THEN "1-3d late"
ELSEIF [Delay Days] <= 7 THEN "4-7d late"
ELSEIF [Delay Days] <= 15 THEN "8-15d late"
ELSE "15d+ late"
END

// Order so the axis reads correctly, not alphabetically
Delay Sort =
CASE [Delay Bucket]
  WHEN "Early" THEN 1  WHEN "On time" THEN 2  WHEN "1-3d late" THEN 3
  WHEN "4-7d late" THEN 4  WHEN "8-15d late" THEN 5  ELSE 6
END

// Revenue per category, as % of total — for the Pareto line
Category GMV % =
    SUM([Revenue]) / WINDOW_SUM(SUM([Revenue]))

// RFM convenience
Segment Revenue Share = SUM([Monetary]) / TOTAL(SUM([Monetary]))

// Dynamic subtitle
Report Subtitle =
    "Delivered orders · Sep 2016 – Aug 2018 · "
    + STR(ROUND(SUM([Revenue])/1000000, 1)) + "M BRL"
```

**Critical Tableau setting for all window calculations:** right-click the pill → **Compute Using → Table (across)** or **Pane (across)**, and set **Addressing** to the category/date dimension. `LOOKUP`/`WINDOW_AVG` return nulls if the addressing is wrong — this is the #1 Tableau gotcha on this project.

---

## 3. Worksheets

### Sheet 1 — Revenue & AOV trend

- Columns: `order_purchase_timestamp` set to **MONTH** (continuous — this is essential; discrete dates break the line and the LOOKUP calc).
- Rows: `Total Revenue` (bar) + `Average Order Value` (dual axis, line).
- Dual axis: right-click the second pill → **Dual Axis**; right-click the right axis → **Synchronise Axis** = off (AOV is on a different scale).
- Mark: bar `#2563EB`, line `#F59E0B`.
- Add a **Reference Band** across Nov–Dec 2017 with the annotation *"Black Friday +53.6% MoM"*.
- Format the revenue axis as custom `R$#,##0,,"M"`.

Filter to **`order_purchase_timestamp` ≥ 2017-01-01 and ≤ 2018-08-31** — the 2016 launch months and the partial final month distort the axis (both are partial periods).

### Sheet 2 — Revenue by state

- Rows: `customer_state`. Columns: `Total Revenue`. Sort descending, **Top 10 by revenue**.
- Colour: `Late %` (`AVG([Is Late])`) with a red→teal diverging palette. This makes the chart do double duty — the finding is that RJ and BA are high-revenue *and* high-lateness.
- Label: revenue + share %.

### Sheet 3 — Pareto (categories)

- Columns: `category` sorted by `SUM(revenue)` descending.
- Rows: dual axis — `SUM([revenue])` as bar, `RUNNING_SUM(SUM([Revenue])) / TOTAL(SUM([Revenue]))` as line.
- Compute the running sum **Table (across)**. Add a reference line at 0.80.
- Annotate: *"18 of 74 categories = 80% of GMV."*

### Sheet 4 — Category quadrant scatter

- X = `units` (SUM), Y = `avg_price` (AVG), Detail = `category`, Size = `revenue` (SUM), Label = `category`.
- Add constant reference lines at the medians → four quadrants: high-volume/low-price (bed_bath_table), low-volume/high-price (watches_gifts).

### Sheet 5 — RFM heatmap

Use `dim_customers.csv` as the datasource (customer grain — do **not** mix with the order-level fact for this sheet).

- Columns: `M` (discrete), Rows: `R` (discrete), Marks: **Square**.
- Colour: `SUM([monetary])` — sequential blue. Label: revenue in R$k and customer count.
- Format the mark to be large, and set the square cell size in the Marks card so the grid reads as a proper matrix.

### Sheet 6 — Segment revenue bar

- Rows: `segment`, Columns: `SUM([monetary])`. Sort descending.
- Colour: highlight `Cannot Lose Them` in amber (`#F59E0B`) — everything else in blue. A one-colour-highlight chart is far more readable than a rainbow.

### Sheet 7 — Delivery vs review (the money chart)

- Columns: `Delay Bucket` — but sort by `Delay Sort` (right-click → **Sort → Field → Delay Sort**), because alphabetical order would put "15d+ late" first and destroy the story.
- Rows: `Avg Review`.
- Colour by bucket: Early `#14B8A6`, On time `#2563EB`, 1–3d `#F59E0B`, 4–7d `#EF4444`, 8–15d `#991B1B`, 15d+ `#7F1D1D`.
- Label: avg review + order count. Fix axis 0–5.
- Annotate *"4.30★ → 2.11★ at 4–7 days late"*.

### Sheet 8 — State scatter (delivery vs satisfaction)

- X = `AVG([delivery_days])`, Y = `AVG([review_score])`, Detail = `customer_state`, Label = state abbreviation.
- Add a **trend line** (Analysis → Trend Lines → Linear) — the negative slope is the operational thesis in one image.

### Sheet 9 — KPI text cards

Build with **text marks**: place a single `MIN(1)` on Text, then write the KPI label + formatted measure. Cards: Total Revenue R$15.4M · Orders 96,478 · Customers 93,358 · AOV R$159.86 · On-Time 93.2% · Avg Review 4.16.

---

## 4. Dashboard assembly

Canvas **1366 × 768** (fixed size, not automatic).

**Dashboard 1 — Executive Overview**
```
┌────────────────────────────────────────────────────────────┐
│ Title + subtitle (dynamic calcs)          [Year] [Segment] │
├──────┬──────┬──────┬──────┬──────┬─────────────────────────┤
│ Rev  │ Ord  │ Cust │ AOV  │ OTD  │ Review  ← 6 KPI cards   │
├──────┴──────┴──────┴──────┴──────┴─────────────────────────┤
│                                                            │
│  Sheet 1: Revenue & AOV trend            (full width)      │
│                                                            │
├──────────────────────────────┬─────────────────────────────┤
│ Sheet 2: Revenue by state    │ Sheet 7: Delivery vs review │
└──────────────────────────────┴─────────────────────────────┘
```

**Dashboard 2 — Product & Category:** Sheet 3 (Pareto), Sheet 4 (quadrant scatter), plus a top-10 category table.

**Dashboard 3 — Customer Segmentation:** Sheet 5 (RFM heatmap), Sheet 6 (segment bar), plus a segment summary table and the 97%-one-order callout text box.

**Dashboard 4 — Operations:** Sheet 7, Sheet 8, plus a filled map of Brazil by `Late %`.

**Interactivity:**
- **Apply to Worksheets → Selected Worksheets** on the Segment filter (so it doesn't nuke the company-level KPI cards).
- **Actions → Filter** from the state map to a drill-down sheet.
- **Actions → Highlight** on the category scatter so hovering isolates a category everywhere.
- **Tooltips** — replace defaults with formatted measures; add a `viz in tooltip` mini-chart on the state map.

---

## 5. Formatting checklist

- [ ] **Rename every sheet to its finding**, not "Sheet 1" — the tab names show in the dashboard title area.
- [ ] **Hide gridlines and zero lines** where they add noise; keep them on the trend chart.
- [ ] **Consistent palette:** `#2563EB` / `#0EA5E9` / `#14B8A6` / `#F59E0B` / `#EF4444`.
- [ ] **Number format** all currency as `R$#,##0` (or `R$#,##0.00` on AOV).
- [ ] **Remove "Abc" placeholders** from empty sheets.
- [ ] **Fixed dashboard size** so it never reflows on a different monitor.
- [ ] **Export as PNG** (Dashboard → Export Image) for the README; publish to Tableau Public if you want a live link.

---

## 6. QA before you publish

| Check | Expected |
|---|---|
| `SUM([Revenue])` | **15,422,461.77** |
| `COUNTD([Order Id])` | 96,478 |
| `COUNTD([Customer Unique Id])` | 93,358 |
| AOV | 159.86 |
| Avg review | 4.16 |
| On-time | 0.932 |
| Date range | 2016-09-15 → 2018-08-29 |

If revenue reads ~3× too high, you've related a multi-row table (categories/products) to the order fact and fanned out the join. Remove the relationship.

If `MoM Growth %` is entirely null, the date pill is **discrete** or the table calc's addressing is wrong — set Compute Using → Table (across).

---

## 7. Power BI ↔ Tableau translation crib

| Power BI | Tableau |
|---|---|
| `CALCULATE(...)` | `{ FIXED ... }` LOD or a table calc with Compute Using |
| `DATEADD(date, -1, MONTH)` | `LOOKUP(SUM(x), -1)` with Table (across) |
| `TOTALYTD` | `RUNNING_SUM` with Date (year) addressing |
| `ALLEXCEPT` | `{ EXCLUDE dim : SUM(x) }` |
| Measure filter context | `INCLUDE` / `EXCLUDE` LOD or `Filter` on the Marks card |
| Bookmark + button | Dashboard Action (Go to Sheet) |
| Tooltip page | Viz in Tooltip |
| Drill-through page | Dashboard Action → Filter + a hidden detail sheet |
