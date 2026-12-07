"""H2 pipeline with a configurable horizon (months after retirement). Exploratory re-run.

Usage: python3 h2_horizon.py <snapshot_dir> <horizon_months> <max_shift>
Same filters, labelling, features, model and tests as research/h2/h2_top25_logit.ipynb.
"""
import sys
import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats
from statsmodels.stats.proportion import proportions_ztest

snap, H, SHIFT = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
TRAIN_YEARS = range(2015, 2020)

cand = pd.read_csv(f"{snap}/analysis_3y_current_candidates.csv.gz", dtype={"set_id": "string"})
prices = pd.read_csv(f"{snap}/promoklocki_current_monthly_min.csv.gz", dtype={"set_id": "string"})
cpi = pd.read_csv(f"{snap}/poland_cpi.csv")

# candidates table only covers sets retired 2015-2023 -> fine for any horizon (later sets lack prices anyway)
funnel = [("кандидати, знято 2015–2023", len(cand))]
df = cand[~cand["category"].isin(["Gear", "Random", "Extended"])]
df = df[~df["theme"].isin(["Gear", "Promotional"])]
df = df[df["pl_rrp_legacy_candidate"] >= 5]
df = df[df["release_year"] >= 2015].copy()
funnel.append(("після фільтрів H1", len(df)))

ok = (prices["observation_status"] == "observed") & (prices["price_pln"] > 0) & (~prices["month_in_progress"])
price_lookup = prices[ok].set_index(["set_id", "month"])["price_pln"]
cpi_lookup = cpi.set_index("month")["cpi_level"]
last_price_month = prices.loc[ok, "month"].max()


def rr(row, month):
    p = price_lookup.get((row["set_id"], month)); c = cpi_lookup.get(month)
    if p is None or c is None:
        return None
    return (p / row["pl_rrp_legacy_candidate"]) / (c / cpi_lookup[row["base_month_proxy"]])


def after(row):
    t = pd.Period(row["retirement_date_proxy"], freq="M") + H
    for d in range(0, SHIFT + 1):
        found = [r for s in ([0] if d == 0 else [-d, d]) if (r := rr(row, str(t + s))) is not None]
        if found:
            return pd.Series({"real_ratio": np.mean(found), "shift": d})
    return pd.Series({"real_ratio": np.nan, "shift": np.nan})


df = pd.concat([df, df.apply(after, axis=1)], axis=1)
df = df[df["real_ratio"].notna()].copy()
funnel.append((f"є ціна через {H} міс. (±{SHIFT}) і CPI", len(df)))
df["ln_real_growth"] = np.log(df["real_ratio"])
df["minifigs_filled"] = df["minifigs"].fillna(df["rebrickable_minifigs"])
df["ln_rrp"] = np.log(df["pl_rrp_legacy_candidate"])
df["pieces_100"] = df["pieces"] / 100
df["channel"] = df["sales_channel"].replace({"{Not specified}": "Not specified"})
df["split"] = np.where(df["retirement_year_proxy"].isin(TRAIN_YEARS), "train", "test")

thr = df.groupby("retirement_year_proxy")["ln_real_growth"].quantile(0.75)
df["is_top"] = (df["ln_real_growth"] >= df["retirement_year_proxy"].map(thr)).astype(int)

train, test = df[df.split == "train"].copy(), df[df.split == "test"].copy()
cnt = train["theme_group"].value_counts()
small = [g for g in df["theme_group"].unique() if cnt.get(g, 0) < 30 and g != "Licensed"]
df["grp"] = df["theme_group"].where(~df["theme_group"].isin(small), "Small_groups")
train, test = df[df.split == "train"].copy(), df[df.split == "test"].copy()
BASE = cnt.drop("Licensed").idxmax()


def X(t, cols=None):
    x = pd.get_dummies(t[["grp", "channel"]], prefix=["grp", "ch"], prefix_sep=": ", dtype=int)
    x = x.drop(columns=[f"grp: {BASE}", "ch: Retail"], errors="ignore")
    x = pd.concat([t[["ln_rrp", "pieces_100", "minifigs_filled"]], x], axis=1)
    if cols is not None:
        unknown = set(x.columns) - set(cols)
        assert not unknown, unknown
        x = x.reindex(columns=cols, fill_value=0)
    return sm.add_constant(x.astype(float), has_constant="add")


Xtr = X(train)
m = sm.Logit(train["is_top"], Xtr).fit(disp=0)
Xte = X(test, Xtr.columns[1:])

print(f"=== Горизонт {H} міс., вікно ±{SHIFT}; останній місяць цін: {last_price_month}")
for a, b in funnel:
    print(f"  {a}: {b}")
print("  наборів за роком зняття:", df.groupby("retirement_year_proxy").size().to_dict())
print(f"  train {len(train)} (топ {train.is_top.mean():.1%}), test {len(test)} (топ {test.is_top.mean():.1%}); роки test: {sorted(test.retirement_year_proxy.unique())}")
print("  межа топу (реальний приріст):", {int(k): f"{np.expm1(v)*100:+.0f}%" for k, v in thr.items()})
print(f"  Small_groups: {sorted(small)}; база: {BASE}")
print(f"  logit зійшовся: {m.mle_retvals['converged']}; LR = {2*(m.llf-m.llnull):.1f}, df = {int(m.df_model)}, p = {m.llr_pvalue:.3g}; псевдо-R² = {m.prsquared:.3f}")
coef = pd.DataFrame({"OR": np.exp(m.params), "p": m.pvalues}).drop("const")
print("  коефіцієнти (OR, p):")
print(coef.round(3).to_string())

for name, t, x in [("train", train, Xtr), ("test", test, Xte)]:
    p = m.predict(x); pred = (p > 0.5).astype(int); y = t["is_top"]
    TP = int(((pred == 1) & (y == 1)).sum()); FP = int(((pred == 1) & (y == 0)).sum())
    FN = int(((pred == 0) & (y == 1)).sum()); TN = int(((pred == 0) & (y == 0)).sum()); n = len(y)
    prec = TP / (TP + FP) if TP + FP else float("nan")
    print(f"  {name}: TP {TP}, FP {FP}, FN {FN}, TN {TN} | accuracy {(TP+TN)/n:.1%} vs «завжди ні» {(FP+TN)/n:.1%} | precision {prec:.1%} vs {(TP+FN)/n:.1%} | recall {TP/(TP+FN):.1%}")
    if name == "test":
        O = np.array([[TP, FP], [FN, TN]])
        if TP + FP == 0:
            print("  сценарій A: модель жодного разу не сказала «купуй» — χ² і z не рахуються")
        else:
            chi = stats.chi2_contingency(O, correction=False)
            z, pz = proportions_ztest([TP, FN], [TP + FP, FN + TN], alternative="larger")
            scen = "B (є очікувана частота < 5)" if chi.expected_freq.min() < 5 else "C"
            print(f"  мін. очікувана частота {chi.expected_freq.min():.2f} -> сценарій {scen}")
            print(f"  χ² = {chi.statistic:.3f}, p = {chi.pvalue:.3f} | z = {z:.3f}, p = {pz:.3f} | Z² - χ² = {z**2 - chi.statistic:.1e}")
            buy = t.assign(p=p)[pred == 1]
            print("  порад «купуй» за темою:", buy.groupby("theme")["is_top"].agg(["size", "sum"]).sort_values("size", ascending=False).head(6).to_dict("index"))
