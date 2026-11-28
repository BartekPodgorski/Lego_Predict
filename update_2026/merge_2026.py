"""Join Brickset features + promoklocki history + BrickLink prices into one table.

Input : the original lego_retail_price.xlsx and the files written by
        promoklocki_update.py / bricklink_prices.py (any of them may be missing).
Output: data/work/prototypes/lego_2026_merged.csv, one row per set.

Only observed values are used. When a value is not observed (no offers in that
month, no BrickLink sales, no retail price) the cell stays empty (NaN).
No interpolation, no imputation, no filtering of outliers here - cleaning is
done and documented in the analysis notebook.

Columns added:
  pl_rrp            PLN catalog price ("Cena katalogowa" on promoklocki) from the new scrape,
                    else the old value if it was a plain number, else empty
  pk_months         number of months with at least one offer
  pk_first_month, pk_last_month
  pk_last_price     published minimum in the last observed month, PLN
  pk_price_y1/y2/y3 published minimum in the calendar month exactly 1/2/3 years after
                    retirement (empty if that month is missing)
  growth_pk         pk_last_price / pl_rrp
  bl_avg_new        BrickLink average sold price, new, last 6 months (EUR, incl. VAT)
  bl_qty_new        number of units sold in those 6 months
  bl_last_sale      date of the most recent sale in the guide
  growth_bl         bl_avg_new / DE_retailPrice   (both EUR incl. VAT)
  years_since_retired  from retirement date to the last observed price
"""
import pandas as pd

from common import OUT, load_sets

KEEP = ["set_no", "number", "numberVariant", "name", "year", "theme", "themeGroup", "subtheme",
        "category", "pieces", "minifigs", "ownedBy", "wantedBy", "rating", "reviewCount",
        "availability", "packagingType", "US_retailPrice", "UK_retailPrice", "DE_retailPrice",
        "retired_date", "retired_source", "is_retired", "status", "url_all_history"]


def promoklocki_features(sets):
    history_file = OUT / "promoklocki_history.csv"
    daily_file = OUT / "promoklocki_daily.csv"
    if history_file.exists():
        status_file = OUT / "promoklocki_history_status.csv"
        history = pd.read_csv(history_file, parse_dates=["period_start"]).drop_duplicates(
            ["url", "period_type", "period_start"]
        )
        catalog = history.sort_values("period_start").groupby("url")["catalog_price_pln"].last()
        published = history.loc[history["period_type"].eq("month")].copy()
        published["month"] = published["period_start"].dt.to_period("M")
        monthly = published.groupby(["url", "month"])["lowest_price_pln"].min().rename("price")
    elif daily_file.exists():
        # Older downloads retain their original mean-of-daily-prices definition.
        status_file = OUT / "promoklocki_status.csv"
        catalog = pd.Series(dtype=float)
        daily = pd.read_csv(daily_file, parse_dates=["date"]).drop_duplicates(["url", "date"])
        daily["month"] = daily["date"].dt.to_period("M")
        monthly = daily.groupby(["url", "month"])["price_pln"].mean().rename("price")
    else:
        print("No Promoklocki history found - skipping its columns")
        return pd.DataFrame(columns=["url_all_history"])

    feats = monthly.reset_index().sort_values("month").groupby("url").agg(
        pk_months=("price", "size"),
        pk_first_month=("month", "first"),
        pk_last_month=("month", "last"),
        pk_last_price=("price", "last"),
    )
    # price exactly k years after retirement (same calendar month), observed values only
    ret = sets.dropna(subset=["retired_date"]).drop_duplicates("url_all_history") \
              .set_index("url_all_history")["retired_date"]
    for k in (1, 2, 3):
        vals = {}
        for url, d in ret.items():
            vals[url] = monthly.get((url, (d + pd.DateOffset(years=k)).to_period("M")))
        feats[f"pk_price_y{k}"] = pd.Series(vals)

    if not catalog.empty:
        feats = feats.join(catalog.rename("pk_catalog_last"), how="outer")
    if status_file.exists():
        st = pd.read_csv(status_file).drop_duplicates("url", keep="last").set_index("url")
        feats = feats.join(st[["pl_rrp", "result"]].rename(
            columns={"pl_rrp": "pl_rrp_new", "result": "pk_result"}), how="outer")
    return feats.rename_axis("url_all_history").reset_index()


def bricklink_features():
    f = OUT / "bricklink_prices.csv"
    if not f.exists():
        print("bricklink_prices.csv not found - skipping BrickLink columns")
        return pd.DataFrame(columns=["set_no"])
    bl = pd.read_csv(f, dtype={"set_no": str})
    bl = bl[(bl["guide_type"] == "sold") & (bl["new_or_used"] == "N")]
    bl = bl.drop_duplicates("set_no", keep="last")
    for c in ("avg_price", "qty_avg_price", "total_quantity"):
        bl[c] = pd.to_numeric(bl[c], errors="coerce")
    bl.loc[bl["total_quantity"].fillna(0) == 0, ["avg_price", "qty_avg_price"]] = None
    return bl.rename(columns={"avg_price": "bl_avg_new", "qty_avg_price": "bl_qty_avg_new",
                              "total_quantity": "bl_qty_new", "last_sale": "bl_last_sale",
                              "fetched_at_utc": "bl_fetched_at"})[
        ["set_no", "bl_avg_new", "bl_qty_avg_new", "bl_qty_new", "bl_last_sale", "bl_fetched_at"]]


def main():
    sets = load_sets()
    df = sets[KEEP + ["pl_rrp_old"]].copy()
    df = df.merge(promoklocki_features(sets), on="url_all_history", how="left")
    df = df.merge(bricklink_features(), on="set_no", how="left")

    df["pl_rrp"] = df["pl_rrp_old"]
    df["pl_rrp_source"] = "old_plain_number"
    for column, source in (("pk_catalog_last", "new_scrape_table"), ("pl_rrp_new", "new_scrape_label")):
        if column in df:
            observed = pd.to_numeric(df[column], errors="coerce")
            df.loc[observed.notna(), "pl_rrp"] = observed.dropna()
            df.loc[observed.notna(), "pl_rrp_source"] = source
    df.loc[df["pl_rrp"].isna(), "pl_rrp_source"] = ""

    if "pk_last_price" in df:
        df["growth_pk"] = df["pk_last_price"] / df["pl_rrp"]
        last = df["pk_last_month"].map(lambda p: p.to_timestamp() if pd.notna(p) else pd.NaT)
        df["years_since_retired"] = (last - df["retired_date"]).dt.days / 365.25
    if "bl_avg_new" in df:
        df["growth_bl"] = df["bl_avg_new"] / df["DE_retailPrice"]

    out = OUT / "lego_2026_merged.csv"
    df.to_csv(out, index=False)
    print(f"Saved {out} : {len(df)} sets, {df.shape[1]} columns")
    for c in ("growth_pk", "growth_bl"):
        if c in df:
            print(f"  {c}: observed for {df[c].notna().sum()} sets, median {df[c].median():.2f}")


if __name__ == "__main__":
    main()
