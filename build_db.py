import sqlite3, os, pandas as pd

BASE = "/home/user/olist_project"
DATA = f"{BASE}/data"
DB = f"{BASE}/olist.db"
if os.path.exists(DB):
    os.remove(DB)

tables = {
    "orders": "olist_orders_dataset.csv",
    "order_items": "olist_order_items_dataset.csv",
    "order_payments": "olist_order_payments_dataset.csv",
    "order_reviews": "olist_order_reviews_dataset.csv",
    "customers": "olist_customers_dataset.csv",
    "products": "olist_products_dataset.csv",
    "sellers": "olist_sellers_dataset.csv",
    "category_translation": "product_category_name_translation.csv",
    "geolocation": "olist_geolocation_dataset.csv",
}

con = sqlite3.connect(DB)
for t, f in tables.items():
    df = pd.read_csv(f"{DATA}/{f}")
    df.to_sql(t, con, index=False, if_exists="replace")
    print(f"{t:22s} rows={len(df):>7,}  cols={list(df.columns)[:4]}...")
con.close()
print("DB built:", DB, os.path.getsize(DB))
