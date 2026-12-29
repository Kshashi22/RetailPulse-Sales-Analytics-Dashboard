-- =====================================================================================
--  Olist Brazilian E-commerce — KPI Query Library
--  Engine: SQLite (also valid on PostgreSQL / BigQuery / Snowflake with minor type tweaks)
--  Grain notes:
--    * order_items is at (order_id, order_item_id) grain  -> 112,650 rows
--    * order_payments is at (order_id, payment_sequential) grain -> 103,886 rows
--    * Therefore: NEVER join items and payments directly. It fans out and
--      multiplies revenue by (#items x #payments). Always pre-aggregate each
--      to order_id first (see Q1) — this is THE classic Olist interview trap.
--    * Revenue definition used throughout: SUM(payment_value) for delivered orders.
--      It includes freight. Item-level GMV (price + freight_value) is used only
--      for category/product analysis, where payments cannot be allocated.
-- =====================================================================================


-- -------------------------------------------------------------------------------------
-- Q0. Data-quality / sanity profile. Run this before anything else.
-- -------------------------------------------------------------------------------------
SELECT 'orders'          AS tbl, COUNT(*) AS rows FROM orders
UNION ALL SELECT 'order_items',    COUNT(*) FROM order_items
UNION ALL SELECT 'order_payments', COUNT(*) FROM order_payments
UNION ALL SELECT 'customers',      COUNT(*) FROM customers
UNION ALL SELECT 'products',       COUNT(*) FROM products
UNION ALL SELECT 'sellers',        COUNT(*) FROM sellers;


-- Q0b. Order status distribution — establishes the "delivered only" filter.
SELECT order_status,
       COUNT(*)                                        AS orders,
       ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM orders), 2) AS pct
FROM orders
GROUP BY order_status
ORDER BY orders DESC;


-- Q0c. Duplicate / referential-integrity checks.
SELECT
  (SELECT COUNT(*) FROM (SELECT order_id FROM orders
                          GROUP BY order_id HAVING COUNT(*) > 1))   AS dup_order_ids,
  (SELECT COUNT(*) FROM order_items oi
    WHERE NOT EXISTS (SELECT 1 FROM orders o WHERE o.order_id = oi.order_id))
                                                                     AS orphan_items,
  (SELECT COUNT(*) FROM orders o
    WHERE NOT EXISTS (SELECT 1 FROM order_items i WHERE i.order_id = o.order_id))
                                                                     AS orders_without_items,
  (SELECT COUNT(*) FROM orders
    WHERE order_status = 'delivered' AND order_delivered_customer_date IS NULL)
                                                                     AS delivered_missing_date;


-- -------------------------------------------------------------------------------------
-- Q1. THE SINGLE SOURCE OF TRUTH: order-level fact table.
--     One row per delivered order, revenue counted exactly once.
--     Everything downstream reads from this CTE.
-- -------------------------------------------------------------------------------------
WITH pay AS (               -- collapse installments -> one row per order
    SELECT order_id,
           SUM(payment_value)              AS revenue,
           MAX(payment_installments)       AS max_installments,
           MAX(payment_sequential)         AS n_payment_records
    FROM order_payments
    GROUP BY order_id
),
itm AS (                    -- collapse line items -> one row per order
    SELECT order_id,
           SUM(price)                      AS product_revenue,
           SUM(freight_value)              AS freight,
           SUM(price + freight_value)      AS gmv,
           COUNT(*)                        AS units,
           COUNT(DISTINCT product_id)      AS distinct_products
    FROM order_items
    GROUP BY order_id
)
SELECT o.order_id,
       o.customer_id,
       c.customer_unique_id,
       c.customer_state,
       c.customer_city,
       DATE(o.order_purchase_timestamp)    AS order_date,
       STRFTIME('%Y-%m', o.order_purchase_timestamp) AS year_month,
       p.revenue,
       i.gmv,
       i.freight,
       i.units,
       p.max_installments,
       CAST(JULIANDAY(o.order_delivered_customer_date)
            - JULIANDAY(o.order_purchase_timestamp) AS INT) AS delivery_days,
       CAST(JULIANDAY(o.order_delivered_customer_date)
            - JULIANDAY(o.order_estimated_delivery_date) AS INT) AS delay_days
FROM orders o
JOIN pay p  ON p.order_id = o.order_id
JOIN itm i  ON i.order_id = o.order_id
LEFT JOIN customers c ON c.customer_id = o.customer_id
WHERE o.order_status = 'delivered';


-- -------------------------------------------------------------------------------------
-- Q2. HEADLINE KPI CARD  (single row — paste straight into a Power BI KPI card)
-- -------------------------------------------------------------------------------------
WITH pay AS (SELECT order_id, SUM(payment_value) revenue FROM order_payments GROUP BY order_id)
SELECT
    ROUND(SUM(p.revenue), 2)                           AS total_revenue_brl,
    COUNT(*)                                           AS delivered_orders,
    COUNT(DISTINCT c.customer_unique_id)               AS unique_customers,
    ROUND(AVG(p.revenue), 2)                           AS avg_order_value,
    ROUND(SUM(p.revenue) / COUNT(DISTINCT c.customer_unique_id), 2) AS revenue_per_customer,
    ROUND(1.0 * COUNT(*) / COUNT(DISTINCT c.customer_unique_id), 3) AS orders_per_customer
FROM orders o
JOIN pay p ON p.order_id = o.order_id
JOIN customers c ON c.customer_id = o.customer_id
WHERE o.order_status = 'delivered';


-- -------------------------------------------------------------------------------------
-- Q3. MONTHLY REVENUE TREND + MoM GROWTH  (window function)
-- -------------------------------------------------------------------------------------
WITH pay AS (SELECT order_id, SUM(payment_value) revenue FROM order_payments GROUP BY order_id),
m AS (
    SELECT STRFTIME('%Y-%m', o.order_purchase_timestamp) AS ym,
           SUM(p.revenue)                                AS revenue,
           COUNT(*)                                      AS orders,
           COUNT(DISTINCT c.customer_unique_id)          AS active_customers,
           AVG(p.revenue)                                AS aov
    FROM orders o
    JOIN pay p ON p.order_id = o.order_id
    JOIN customers c ON c.customer_id = o.customer_id
    WHERE o.order_status = 'delivered'
    GROUP BY ym
)
SELECT ym,
       ROUND(revenue, 2)                                            AS revenue,
       orders,
       active_customers,
       ROUND(aov, 2)                                                AS aov,
       LAG(revenue) OVER (ORDER BY ym)                              AS prev_month_revenue,
       ROUND(100.0 * (revenue - LAG(revenue) OVER (ORDER BY ym))
                   / LAG(revenue) OVER (ORDER BY ym), 1)            AS mom_growth_pct,
       ROUND(SUM(revenue) OVER (ORDER BY ym), 2)                    AS running_total
FROM m
ORDER BY ym;


-- -------------------------------------------------------------------------------------
-- Q4. TOP CATEGORIES BY GMV  (item grain, with English translation)
-- -------------------------------------------------------------------------------------
SELECT COALESCE(t.product_category_name_english, p.product_category_name, 'unknown') AS category,
       COUNT(*)                     AS units_sold,
       COUNT(DISTINCT i.order_id)   AS orders,
       ROUND(SUM(i.price + i.freight_value), 2) AS gmv,
       ROUND(AVG(i.price), 2)       AS avg_item_price,
       ROUND(SUM(i.price + i.freight_value) * 100.0
             / (SELECT SUM(oi.price + oi.freight_value)
                FROM order_items oi JOIN orders o ON o.order_id = oi.order_id
                WHERE o.order_status = 'delivered'), 2) AS gmv_share_pct
FROM order_items i
JOIN orders o     ON o.order_id = i.order_id AND o.order_status = 'delivered'
LEFT JOIN products p ON p.product_id = i.product_id
LEFT JOIN category_translation t ON t.product_category_name = p.product_category_name
GROUP BY category
ORDER BY gmv DESC
LIMIT 15;


-- -------------------------------------------------------------------------------------
-- Q5. PARETO TEST — how few categories drive 80% of GMV?
-- -------------------------------------------------------------------------------------
WITH cat AS (
    SELECT COALESCE(t.product_category_name_english, p.product_category_name) AS category,
           SUM(i.price + i.freight_value) AS gmv
    FROM order_items i
    JOIN orders o ON o.order_id = i.order_id AND o.order_status = 'delivered'
    LEFT JOIN products p ON p.product_id = i.product_id
    LEFT JOIN category_translation t ON t.product_category_name = p.product_category_name
    GROUP BY category
),
ranked AS (
    SELECT category, gmv,
           ROW_NUMBER() OVER (ORDER BY gmv DESC) AS rn,
           SUM(gmv) OVER () AS total_gmv,
           SUM(gmv) OVER (ORDER BY gmv DESC
                          ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS cum_gmv
    FROM cat
)
SELECT COUNT(*) FILTER (WHERE cum_gmv <= 0.8 * total_gmv) + 1 AS categories_for_80pct,
       COUNT(*)                                                AS total_categories,
       ROUND(100.0 * (COUNT(*) FILTER (WHERE cum_gmv <= 0.8 * total_gmv) + 1)
             / COUNT(*), 1)                                    AS pct_of_catalogue
FROM ranked;


-- -------------------------------------------------------------------------------------
-- Q6. REVENUE BY STATE  (concentration + service quality in one pass)
-- -------------------------------------------------------------------------------------
WITH pay AS (SELECT order_id, SUM(payment_value) revenue FROM order_payments GROUP BY order_id)
SELECT c.customer_state,
       COUNT(*)                                    AS orders,
       ROUND(SUM(p.revenue), 2)                    AS revenue,
       ROUND(SUM(p.revenue) * 100.0
             / (SELECT SUM(p2.payment_value)
                FROM order_payments p2 JOIN orders o2 ON o2.order_id = p2.order_id
                WHERE o2.order_status = 'delivered'), 1) AS revenue_share_pct,
       ROUND(AVG(p.revenue), 2)                    AS aov,
       ROUND(AVG(CAST(JULIANDAY(o.order_delivered_customer_date)
                      - JULIANDAY(o.order_purchase_timestamp) AS REAL)), 1) AS avg_delivery_days,
       ROUND(100.0 * SUM(CASE WHEN o.order_delivered_customer_date
                                  > o.order_estimated_delivery_date
                             THEN 1 ELSE 0 END) / COUNT(*), 1)   AS late_pct
FROM orders o
JOIN pay p ON p.order_id = o.order_id
JOIN customers c ON c.customer_id = o.customer_id
WHERE o.order_status = 'delivered'
GROUP BY c.customer_state
ORDER BY revenue DESC;


-- -------------------------------------------------------------------------------------
-- Q7. RFM — full scored table, done entirely in SQL.
--     NTILE(5) handles recency and monetary. Frequency is degenerate
--     (~97% of customer_unique_id have exactly 1 order), so NTILE on raw
--     frequency would be arbitrary tie-breaking — use explicit buckets.
-- -------------------------------------------------------------------------------------
WITH pay AS (SELECT order_id, SUM(payment_value) revenue FROM order_payments GROUP BY order_id),
base AS (
    SELECT c.customer_unique_id,
           MAX(DATE(o.order_purchase_timestamp)) AS last_order,
           COUNT(DISTINCT o.order_id)            AS frequency,
           SUM(p.revenue)                        AS monetary,
           MIN(DATE(o.order_purchase_timestamp)) AS first_order
    FROM orders o
    JOIN pay p ON p.order_id = o.order_id
    JOIN customers c ON c.customer_id = o.customer_id
    WHERE o.order_status = 'delivered'
    GROUP BY c.customer_unique_id
),
snap AS (SELECT DATE(MAX(order_purchase_timestamp), '+1 day') AS d FROM orders),
scored AS (
    SELECT b.*,
           CAST(JULIANDAY((SELECT d FROM snap)) - JULIANDAY(last_order) AS INT) AS recency,
           NTILE(5) OVER (ORDER BY JULIANDAY((SELECT d FROM snap)) - JULIANDAY(last_order) DESC) AS r_score,
           CASE WHEN frequency = 1 THEN 1 WHEN frequency = 2 THEN 3
                WHEN frequency <= 4 THEN 4 ELSE 5 END AS f_score,
           NTILE(5) OVER (ORDER BY monetary) AS m_score
    FROM base b
)
SELECT customer_unique_id, recency, frequency, ROUND(monetary, 2) AS monetary,
       r_score, f_score, m_score,
       CAST(r_score AS TEXT) || CAST(f_score AS TEXT) || CAST(m_score AS TEXT) AS rfm_cell,
       CASE
           WHEN r_score >= 4 AND f_score >= 4 THEN 'Champions'
           WHEN r_score >= 3 AND f_score >= 3 THEN 'Loyal Customers'
           WHEN r_score >= 4 AND f_score <= 2 AND m_score >= 3 THEN 'Potential Loyalist'
           WHEN r_score >= 4 AND f_score <= 2 THEN 'New Customers'
           WHEN r_score  = 3 AND f_score <= 2 THEN 'Promising'
           WHEN r_score <= 2 AND f_score >= 3 THEN 'At Risk'
           WHEN r_score <= 2 AND f_score <= 2 AND m_score >= 4 THEN 'Cannot Lose Them'
           WHEN r_score <= 2 AND f_score <= 2 AND m_score >= 3 THEN 'Hibernating'
           ELSE 'Lost'
       END AS segment
FROM scored
ORDER BY monetary DESC;


-- -------------------------------------------------------------------------------------
-- Q8. RFM SEGMENT ROLL-UP — the table that goes on the dashboard.
--     Same CTE chain; swap the final SELECT.
-- -------------------------------------------------------------------------------------
WITH pay AS (SELECT order_id, SUM(payment_value) revenue FROM order_payments GROUP BY order_id),
base AS (
    SELECT c.customer_unique_id,
           MAX(DATE(o.order_purchase_timestamp)) AS last_order,
           COUNT(DISTINCT o.order_id)            AS frequency,
           SUM(p.revenue)                        AS monetary
    FROM orders o
    JOIN pay p ON p.order_id = o.order_id
    JOIN customers c ON c.customer_id = o.customer_id
    WHERE o.order_status = 'delivered'
    GROUP BY c.customer_unique_id
),
snap AS (SELECT DATE(MAX(order_purchase_timestamp), '+1 day') AS d FROM orders),
scored AS (
    SELECT b.*,
           NTILE(5) OVER (ORDER BY JULIANDAY((SELECT d FROM snap)) - JULIANDAY(last_order) DESC) AS r_score,
           CASE WHEN frequency = 1 THEN 1 WHEN frequency = 2 THEN 3
                WHEN frequency <= 4 THEN 4 ELSE 5 END AS f_score,
           NTILE(5) OVER (ORDER BY monetary) AS m_score
    FROM base b
),
seg AS (
    SELECT *, CASE
           WHEN r_score >= 4 AND f_score >= 4 THEN 'Champions'
           WHEN r_score >= 3 AND f_score >= 3 THEN 'Loyal Customers'
           WHEN r_score >= 4 AND f_score <= 2 AND m_score >= 3 THEN 'Potential Loyalist'
           WHEN r_score >= 4 AND f_score <= 2 THEN 'New Customers'
           WHEN r_score  = 3 AND f_score <= 2 THEN 'Promising'
           WHEN r_score <= 2 AND f_score >= 3 THEN 'At Risk'
           WHEN r_score <= 2 AND f_score <= 2 AND m_score >= 4 THEN 'Cannot Lose Them'
           WHEN r_score <= 2 AND f_score <= 2 AND m_score >= 3 THEN 'Hibernating'
           ELSE 'Lost' END AS segment
    FROM scored
)
SELECT segment,
       COUNT(*)                                                        AS customers,
       ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM seg), 1)          AS customer_share_pct,
       ROUND(SUM(monetary), 2)                                         AS revenue,
       ROUND(100.0 * SUM(monetary) / (SELECT SUM(monetary) FROM seg), 1) AS revenue_share_pct,
       ROUND(AVG(monetary), 2)                                         AS avg_monetary,
       ROUND(AVG(frequency), 2)                                        AS avg_frequency
FROM seg
GROUP BY segment
ORDER BY revenue DESC;


-- -------------------------------------------------------------------------------------
-- Q9. DELIVERY LATENESS vs REVIEW SCORE  — the causal story in the dataset.
-- -------------------------------------------------------------------------------------
WITH pay AS (SELECT order_id, SUM(payment_value) revenue FROM order_payments GROUP BY order_id),
r AS (SELECT order_id, MAX(review_score) review_score FROM order_reviews GROUP BY order_id)
SELECT CASE
         WHEN o.order_delivered_customer_date < o.order_estimated_delivery_date THEN 'Early'
         WHEN o.order_delivered_customer_date = o.order_estimated_delivery_date THEN 'On time'
         WHEN JULIANDAY(o.order_delivered_customer_date) - JULIANDAY(o.order_estimated_delivery_date) <= 3 THEN '1-3d late'
         WHEN JULIANDAY(o.order_delivered_customer_date) - JULIANDAY(o.order_estimated_delivery_date) <= 7 THEN '4-7d late'
         WHEN JULIANDAY(o.order_delivered_customer_date) - JULIANDAY(o.order_estimated_delivery_date) <= 15 THEN '8-15d late'
         ELSE '15d+ late' END AS delay_bucket,
       COUNT(*)                       AS orders,
       ROUND(AVG(r.review_score), 2)  AS avg_review,
       ROUND(100.0 * SUM(CASE WHEN r.review_score <= 2 THEN 1 ELSE 0 END) / COUNT(*), 1) AS pct_1_or_2_star
FROM orders o
JOIN r ON r.order_id = o.order_id
WHERE o.order_status = 'delivered'
  AND o.order_delivered_customer_date IS NOT NULL
GROUP BY delay_bucket
ORDER BY avg_review DESC;


-- -------------------------------------------------------------------------------------
-- Q10. REPEAT-PURCHASE / RETENTION REALITY CHECK
-- -------------------------------------------------------------------------------------
WITH pay AS (SELECT order_id, SUM(payment_value) revenue FROM order_payments GROUP BY order_id)
SELECT orders_per_customer,
       COUNT(*)                                        AS customers,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) AS pct
FROM (
    SELECT c.customer_unique_id, COUNT(DISTINCT o.order_id) AS orders_per_customer
    FROM orders o
    JOIN pay p ON p.order_id = o.order_id
    JOIN customers c ON c.customer_id = o.customer_id
    WHERE o.order_status = 'delivered'
    GROUP BY c.customer_unique_id
)
GROUP BY orders_per_customer
ORDER BY orders_per_customer;


-- -------------------------------------------------------------------------------------
-- Q11. PAYMENT BEHAVIOUR  (AVG order value by installment plan)
-- -------------------------------------------------------------------------------------
WITH pay AS (SELECT order_id, SUM(payment_value) revenue,
                    MAX(payment_installments) inst FROM order_payments GROUP BY order_id)
SELECT p.inst                              AS installments,
       COUNT(*)                            AS orders,
       ROUND(AVG(p.revenue), 2)            AS avg_order_value,
       ROUND(AVG(p.revenue) * p.inst, 2)   AS avg_monthly_instalment
FROM orders o JOIN pay p ON p.order_id = o.order_id
WHERE o.order_status = 'delivered' AND p.inst BETWEEN 1 AND 12
GROUP BY p.inst
ORDER BY p.inst;


-- -------------------------------------------------------------------------------------
-- Q12. SELLER SCORECARD (top 20 by revenue, with quality flags)
-- -------------------------------------------------------------------------------------
SELECT s.seller_id, s.seller_state,
       COUNT(DISTINCT i.order_id)                    AS orders,
       COUNT(*)                                      AS units,
       ROUND(SUM(i.price + i.freight_value), 2)      AS gmv,
       ROUND(AVG(i.price), 2)                        AS avg_price
FROM order_items i
JOIN orders o ON o.order_id = i.order_id AND o.order_status = 'delivered'
JOIN sellers s ON s.seller_id = i.seller_id
GROUP BY s.seller_id, s.seller_state
ORDER BY gmv DESC
LIMIT 20;


-- -------------------------------------------------------------------------------------
-- Q13. COHORT RETENTION MATRIX (first-purchase month x months since acquisition)
-- -------------------------------------------------------------------------------------
WITH pay AS (SELECT order_id, SUM(payment_value) revenue FROM order_payments GROUP BY order_id),
base AS (
    SELECT c.customer_unique_id,
           STRFTIME('%Y-%m', MIN(o.order_purchase_timestamp)) AS cohort
    FROM orders o
    JOIN pay p ON p.order_id = o.order_id
    JOIN customers c ON c.customer_id = o.customer_id
    WHERE o.order_status = 'delivered'
    GROUP BY c.customer_unique_id
),
act AS (
    SELECT c.customer_unique_id,
           STRFTIME('%Y-%m', o.order_purchase_timestamp) AS ym
    FROM orders o
    JOIN pay p ON p.order_id = o.order_id
    JOIN customers c ON c.customer_id = o.customer_id
    WHERE o.order_status = 'delivered'
    GROUP BY c.customer_unique_id, ym
)
SELECT b.cohort,
       COUNT(DISTINCT b.customer_unique_id) AS cohort_size,
       COUNT(DISTINCT CASE WHEN act.ym = b.cohort THEN act.customer_unique_id END) AS m0,
       COUNT(DISTINCT CASE WHEN act.ym = STRFTIME('%Y-%m', DATE(b.cohort || '-01', '+1 month'))
                           THEN act.customer_unique_id END) AS m1,
       COUNT(DISTINCT CASE WHEN act.ym = STRFTIME('%Y-%m', DATE(b.cohort || '-01', '+3 months'))
                           THEN act.customer_unique_id END) AS m3,
       COUNT(DISTINCT CASE WHEN act.ym = STRFTIME('%Y-%m', DATE(b.cohort || '-01', '+6 months'))
                           THEN act.customer_unique_id END) AS m6
FROM base b
LEFT JOIN act ON act.customer_unique_id = b.customer_unique_id
GROUP BY b.cohort
ORDER BY b.cohort;


-- -------------------------------------------------------------------------------------
-- Q14. MOMENTUM: which categories are growing vs declining?
--      Compares last 6 full months (2018-03..2018-08) to prior 6 (2017-09..2018-02)
-- -------------------------------------------------------------------------------------
WITH catm AS (
    SELECT COALESCE(t.product_category_name_english, p.product_category_name) AS category,
           STRFTIME('%Y-%m', o.order_purchase_timestamp) AS ym,
           SUM(i.price + i.freight_value) AS gmv
    FROM order_items i
    JOIN orders o ON o.order_id = i.order_id AND o.order_status = 'delivered'
    LEFT JOIN products p ON p.product_id = i.product_id
    LEFT JOIN category_translation t ON t.product_category_name = p.product_category_name
    GROUP BY category, ym
)
SELECT category,
       ROUND(SUM(CASE WHEN ym BETWEEN '2018-03' AND '2018-08' THEN gmv ELSE 0 END), 2) AS last_6m,
       ROUND(SUM(CASE WHEN ym BETWEEN '2017-09' AND '2018-02' THEN gmv ELSE 0 END), 2) AS prior_6m,
       ROUND(100.0 * (SUM(CASE WHEN ym BETWEEN '2018-03' AND '2018-08' THEN gmv ELSE 0 END)
                    - SUM(CASE WHEN ym BETWEEN '2017-09' AND '2018-02' THEN gmv ELSE 0 END))
             / NULLIF(SUM(CASE WHEN ym BETWEEN '2017-09' AND '2018-02' THEN gmv ELSE 0 END), 0), 1)
         AS growth_pct
FROM catm
GROUP BY category
HAVING prior_6m > 50000
ORDER BY growth_pct DESC;
