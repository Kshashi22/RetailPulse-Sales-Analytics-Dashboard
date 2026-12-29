# Power BI Build Guide — Olist E-commerce Dashboard

A complete, page-by-page specification. Build time: ~30 minutes.

> **Why no `.pbix` in this repo:** `.pbix` is a proprietary binary that only Power BI Desktop can write. What follows is the full build — data model, 14 DAX measures, page layouts, and formatting — plus the star-schema CSVs in `exports/`. That's everything needed to produce the file.

---

## 1. Import the data

**Get Data → Text/CSV**, load all seven files from `exports/`:

| File | Rows | Purpose |
|---|---|---|
| `fact_orders_dashboard.csv` | 96,478 | Order-level fact (revenue, dates, delivery, review) |
| `dim_customers.csv` | 93,358 | Customer dimension with RFM segment + scores |
| `dim_categories.csv` | 74 | Category dimension (GMV, units, share) |
| `dim_top_products.csv` | 500 | Top 500 products by GMV |
| `dim_date.csv` | 700 | Contiguous date table (non-negotiable for time intelligence) |
| `dim_month.csv` | 25 | Pre-aggregated monthly KPI table (optional; for a fast trend visual) |
| `dim_state.csv` | 27 | State reference with lateness and review |

**Power Query transforms to apply on import:**

1. `fact_orders_dashboard`
   - `order_purchase_timestamp` → **Date/Time** type.
   - `revenue`, `gmv`, `freight` → **Decimal Number** (locale: use *English (United States)* at import — Brazilian CSVs use `.` decimals and `,` thousands in some exports; if values land as text, change type with the US locale).
   - `review_score` → Whole Number; `is_late` → Whole Number.
2. `dim_date` → `date` column to **Date**; set **Mark as date table** → `date`.
3. `dim_customers` → `R`, `F`, `M`, `RFM_score` → Whole/Text as appropriate.
4. Remove the auto-generated `Date hierarchy` from `fact[order_purchase_timestamp]` (it fragments the model) — right-click the field → *Date hierarchy* off.

---

## 2. Data model (star schema)

```
                       ┌──────────────┐
                       │  dim_date    │
                       │  date (PK)   │
                       └──────┬───────┘
                              │ 1:*
   ┌──────────────┐    ┌──────┴───────────────────┐    ┌──────────────────┐
   │ dim_customers│    │  fact_orders_dashboard   │    │ dim_categories   │
   │ customer_    │1:* │  order_id (PK)           │*:1 │ category         │
   │ unique_id(PK)├────┤  customer_unique_id (FK) │    │ (via bridge —    │
   └──────────────┘    │  order_purchase_timestamp│    │  see note)       │
                       │  revenue, gmv, freight   │    └──────────────────┘
   ┌──────────────┐    │  delivery_days           │
   │  dim_state   │1:* │  delay_days, is_late     │    ┌──────────────────┐
   │ customer_    ├────┤  review_score            │*:1 │ dim_top_products │
   │ state (PK)   │    │  max_installments        │    │ product_id (PK)  │
   └──────────────┘    │  payment_type            │    └──────────────────┘
                       └──────────────────────────┘
```

**Relationships to create (Model view → drag):**

| From | To | Cardinality | Cross-filter |
|---|---|---|---|
| `fact_orders_dashboard[customer_unique_id]` | `dim_customers[customer_unique_id]` | Many-to-one | Single |
| `fact_orders_dashboard[order_purchase_timestamp]` | `dim_date[date]` | Many-to-one | Single |
| `fact_orders_dashboard[customer_state]` | `dim_state[customer_state]` | Many-to-one | Single |

**Note on category/product:** the fact table is at *order* grain and the category dimension is at *category* grain — an order can span categories, so a direct join would fan out and double-count revenue. Two options:
- **Recommended for the revenue pages:** do *not* relate them. Build category visuals from `dim_categories` directly (it already carries GMV, units and share). This keeps the revenue fact uncompromised.
- If you need category slicers to filter the fact table, use `dim_categories` as a **slicer-only** table with a bridge, and never show `SUM(fact[revenue])` alongside a category axis.

---

## 3. DAX measures

Create them in a dedicated `_Measures` table (Model view → *Enter data*, one dummy column, then delete the column).

```dax
-- Core revenue
Total Revenue = SUM ( fact_orders_dashboard[revenue] )

Total GMV = SUM ( fact_orders_dashboard[gmv] )

Total Freight = SUM ( fact_orders_dashboard[freight] )

Freight % of GMV = DIVIDE ( [Total Freight], [Total GMV] )

-- Orders & customers
Delivered Orders = COUNTROWS ( fact_orders_dashboard )

Unique Customers = DISTINCTCOUNT ( fact_orders_dashboard[customer_unique_id] )

Average Order Value = DIVIDE ( [Total Revenue], [Delivered Orders] )

Revenue per Customer = DIVIDE ( [Total Revenue], [Unique Customers] )

Orders per Customer = DIVIDE ( [Delivered Orders], [Unique Customers] )

-- Time intelligence (requires dim_date marked as date table)
Revenue LM =
CALCULATE ( [Total Revenue], DATEADD ( dim_date[date], -1, MONTH ) )

MoM Growth % =
VAR Curr = [Total Revenue]
VAR Prev = [Revenue LM]
RETURN DIVIDE ( Curr - Prev, Prev )

Revenue YTD = TOTALYTD ( [Total Revenue], dim_date[date] )

Revenue 3M Moving Avg =
CALCULATE ( [Total Revenue],
    DATESINPERIOD ( dim_date[date], MAX ( dim_date[date] ), -3, MONTH ) ) / 3

-- Service quality
On-Time Rate = 1 - DIVIDE ( SUM ( fact_orders_dashboard[is_late] ), [Delivered Orders] )

Avg Delivery Days = AVERAGE ( fact_orders_dashboard[delivery_days] )

Avg Review Score = AVERAGE ( fact_orders_dashboard[review_score] )

Review Score (Low Rating %) =
DIVIDE (
    CALCULATE ( [Delivered Orders], fact_orders_dashboard[review_score] <= 2 ),
    [Delivered Orders]
)

-- RFM
Customers in Segment =
CALCULATE ( [Unique Customers], ALLEXCEPT ( dim_customers, dim_customers[segment] ) )

Segment Revenue Share % =
DIVIDE ( [Total Revenue], CALCULATE ( [Total Revenue], ALL ( dim_customers ) ) )

-- Pareto
Category Cumulative GMV % =
VAR CurrGMV = SUM ( dim_categories[revenue] )
VAR AllCats = ALL ( dim_categories[category] )
VAR HigherOrEqual =
    FILTER ( AllCats, SUM ( dim_categories[revenue] ) >= CurrGMV )
RETURN DIVIDE ( SUMX ( HigherOrEqual, SUM ( dim_categories[revenue] ) ),
                CALCULATE ( SUM ( dim_categories[revenue] ), ALL ( dim_categories ) ) )

-- Dynamic title (makes the deck feel finished)
Report Subtitle =
"Delivered orders only · Sept 2016 – Aug 2018 · "
    & FORMAT ( [Total Revenue], "R$ #,##0" )
    & " revenue · AOV " & FORMAT ( [Average Order Value], "R$ #,##0" )
```

Formatting: `Total Revenue`/`AOV` → **Currency, R$, 0 decimals**. `MoM Growth %`, `On-Time Rate`, `Freight % of GMV` → **Percentage, 1 decimal**. `Avg Review Score` → **Decimal, 2 places**.

---

## 4. Page-by-page layout

Canvas: **1280 × 720** (View → Page view → Actual size). Theme: light, accent `#2563EB` blue, `#F59E0B` amber for alerts, `#EF4444` red for negative.

### Page 1 — Executive Overview

```
┌───────────────────────────────────────────────────────────────────────┐
│  OLIST E-COMMERCE · EXECUTIVE OVERVIEW            [Slicer: Year]      │
│  Dynamic subtitle measure                                             │
├────────────┬────────────┬────────────┬────────────┬───────────────────┤
│ Total      │ Delivered  │ Unique     │ Average    │ On-Time Rate      │
│ Revenue    │ Orders     │ Customers  │ Order Value│                   │
│ R$15.4M    │ 96,478     │ 93,358     │ R$159.86   │ 93.2%             │
├────────────┴────────────┴────────────┴────────────┴───────────────────┤
│                                                                       │
│   Revenue & MoM growth — line + column combo (60% width)              │
│   X = dim_date[month], Col Y = Total Revenue, Line Y = MoM Growth %   │
│                                                                       │
│                          ┌──────────────────────────────┐             │
│                          │ Revenue by state (bar, top 8)│             │
│                          └──────────────────────────────┘             │
├────────────────────────────────────┬──────────────────────────────────┤
│ Revenue by RFM segment (bar)       │ Review score vs lateness (column)│
└────────────────────────────────────┴──────────────────────────────────┘
```

**Card visuals** (5 KPI cards, top row): `Total Revenue`, `Delivered Orders`, `Unique Customers`, `Average Order Value`, `On-Time Rate`. Label font 24pt semibold, callout colour `#0F172A`, category label 10pt `#64748B`.

**Combo chart** (Line and clustered column chart):
- Column: `Total Revenue` · Line: `MoM Growth %` · Secondary axis on.
- Turn **off** the auto date hierarchy; use `dim_date[date]` at Month level.
- Add a **constant line** at the Nov 2017 peak with a text annotation "Black Friday +53.6% MoM".
- Add a **shaded rectangle** shape over Nov–Dec 2017, fill `#F59E0B` at 12% transparency.

**Bar chart** — Revenue by state, Top N filter = 8, sorted descending, data labels on with `R$0.0,,"M"` custom format.

**Conditional formatting** for the review chart: rules on the column colour → `#14B8A6` if late bucket is Early, `#EF4444` if 4+ days late.

### Page 2 — Product & Category

- **Pareto combo:** X = `dim_categories[category]` sorted by revenue; Column = `SUM(dim_categories[revenue])`; Line = `Category Cumulative GMV %` on the secondary axis. Add a reference line at 80% and a text box: *"18 of 74 categories drive 80% of GMV."*
- **Top 10 categories table:** category, GMV, units, avg price, share % — with **data bars** on GMV and a background colour scale on share.
- **Scatter:** units (X) vs avg price (Y), bubble size = GMV. This is the "volume vs price" quadrant that separates bed_bath_table from watches_gifts.
- **Decomposition tree** (bonus): Analyze = `Total GMV`, Explain by = category → state → payment type. Screenshot it — interviewers like this one.

### Page 3 — Customer Segmentation (RFM)

- **RFM heatmap:** Matrix visual. Rows = `dim_customers[R]`, Columns = `dim_customers[M]`, Values = `Revenue`. Conditional formatting → background colour scale (white → `#1E3A8A`). Turn off row/column subtotals.
- **Segment table:** segment, customers, % of customers, revenue, % of revenue, avg recency, avg monetary. Sort by revenue descending.
- **Scatter:** X = avg recency, Y = avg monetary, size = customers, legend = segment.
- **Card + text box callout:** *"97% of customers order once. Champions = 122 customers (0.4% of revenue). Cannot Lose Them = 13,739 customers, R$4.23M — silent ~13 months."*
- **Slicer:** `dim_customers[segment]`, single-select, with "All" option.

> Set **Edit interactions** carefully: the segment slicer should filter the segment table and the scatter, but **not** the "total revenue" cards (which should stay at company level). Use *Format → Edit interactions → None* on those.

### Page 4 — Operations & Fulfilment

- **Column chart:** review score by delay bucket (Early / On time / 1–3d / 4–7d / 8–15d / 15d+). Data labels on. This is the money chart — annotate the 4.30★ → 2.11★ drop.
- **Map:** filled map or bubble map by `customer_state` (Azure Maps visual), colour saturation = late %, tooltip = revenue, AOV, review. Enable **Drill through** to a state detail page.
- **Scatter:** X = avg delivery days by state, Y = avg review score. The negative correlation is the story.
- **KPI cards:** `Avg Delivery Days` (12.1), `On-Time Rate` (93.2%), `Avg Review Score` (4.16), `Review Score (Low Rating %)`.

**Drill-through page** ("State Detail"): add `customer_state` to the drill-through well, show state KPIs, top categories in that state, and lateness trend. Hide the page.

---

## 5. Formatting checklist (what separates a portfolio dashboard from a screenshot)

- [ ] **No default titles.** Every visual title states the finding: "Revenue plateaued after Mar 2018", not "Sum of revenue by month".
- [ ] **Axis titles spelled out** — "Revenue (R$)", "Month".
- [ ] **Currency formatted as R$ 15.4M**, thousands separators, 0 decimals on cards.
- [ ] **Gridlines off** on bar charts; **data labels on** wherever there are <12 bars.
- [ ] **Consistent palette**: `#2563EB` primary, `#0EA5E9` secondary, `#14B8A6` positive, `#F59E0B` caution, `#EF4444` negative.
- [ ] **Bookmarks + buttons** for page navigation (Insert → Buttons → Navigator).
- [ ] **Sync slicers** across pages (View → Sync slicers) for Year and Segment.
- [ ] **Tooltip pages** — build a 320×240 tooltip page for state and category visuals.
- [ ] **Mobile layout** (View → Mobile layout) — 5 minutes of work, and it's the first thing a reviewer checks.
- [ ] **Publish to Power BI Service** and capture a clean screenshot for your portfolio. Interactive links need a Pro licence; a PNG + GIF is fine for a repo.

---

## 6. QA before you publish

1. **Reconcile:** card `Total Revenue` must read **R$ 15,422,462**. If it reads ~R$18M or ~R$30M, the category relationship is fanning out revenue — remove it.
2. **Check row counts:** `Delivered Orders` = 96,478; `Unique Customers` = 93,358.
3. **AOV** = 159.86 (not 165 or 170 — those indicate the wrong denominator).
4. **Date range:** min 2016-09-15, max 2018-08-29. Add a card in a hidden QA page with both, so you can prove it.
5. **Nulls:** `review_score` has nulls for orders without a review — the `Avg Review Score` measure ignores them by default, which is correct (4.16★).
6. **Filter defaults:** add a page-level filter `order_status` if you extend the fact table beyond delivered — with these exports it's already pre-filtered, so document that instead of double-filtering.
