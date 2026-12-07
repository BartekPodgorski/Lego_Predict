"""Check calibration and provenance of a frozen research dataset."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd


def read_table(directory: Path, name: str) -> pd.DataFrame:
    csv = directory / f"{name}.csv"
    path = csv if csv.is_file() else csv.with_suffix(".csv.gz")
    return pd.read_csv(path, dtype={"set_id": "string"}, low_memory=False)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def observed_prices(table: pd.DataFrame, catalogue: pd.DataFrame) -> pd.DataFrame:
    observed = table["observation_status"].eq("observed")
    known = table.loc[observed, ["set_id", "month", "price_pln"]]
    require(known["set_id"].isin(catalogue["set_id"]).all(), "Unknown ID in observed prices")
    require(not known.duplicated(["set_id", "month"]).any(), "Duplicate set/month observation")
    require(np.isfinite(known["price_pln"]).all() and known["price_pln"].gt(0).all(), "Invalid observed price")
    require(table.loc[~observed, "price_pln"].isna().all(), "Unobserved price has a numeric value")
    return known


def validate(directory: Path) -> dict:
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    catalogue = read_table(directory, "set_catalog")
    legacy = read_table(directory, "promoklocki_monthly_history")
    monthly = read_table(directory, "promoklocki_current_monthly_min")
    cpi = read_table(directory, "poland_cpi")
    candidates = read_table(directory, "analysis_3y_current_candidates")
    usable = read_table(directory, "analysis_3y_current_provisional")

    for name, table in (("catalogue", catalogue), ("candidates", candidates), ("provisional", usable)):
        require(table["set_id"].notna().all() and table["set_id"].is_unique, f"Missing or duplicate IDs in {name}")
    require(candidates["set_id"].isin(catalogue["set_id"]).all(), "Candidate absent from catalogue")
    require(len(catalogue) == manifest["catalog_sets"], "Catalogue count differs from manifest")
    require(candidates["outcome_status"].value_counts().to_dict() == manifest["promoklocki_current_targets_status"],
            "Candidate status counts differ from manifest")
    pd.testing.assert_frame_equal(
        usable.set_index("set_id").sort_index(),
        candidates[candidates["outcome_status"].eq("provisional_usable")].set_index("set_id").sort_index(),
        check_dtype=False,
    )

    old = observed_prices(legacy, catalogue)
    new = observed_prices(monthly, catalogue)
    require(len(new) == manifest["promoklocki_current_observed_minima"], "Current price count differs from manifest")
    cutoff = pd.Timestamp(manifest["as_of"])
    calendar_month = str(cutoff.to_period("M"))
    incomplete = monthly["month"].eq(calendar_month) & (not cutoff.is_month_end)
    require(monthly["month_in_progress"].eq(incomplete).all(), "Incorrect incomplete-month flag")
    require(monthly["month"].le(calendar_month).all(), "Price month after snapshot date")
    require(cpi["month"].is_unique and cpi["cpi_level"].gt(0).all(), "Invalid CPI table")
    require(cpi["month"].max() == manifest["cpi_last_month"], "CPI end month differs from manifest")

    expected_month = (pd.PeriodIndex(usable["retirement_date_proxy"], freq="M") + 36).astype(str)
    require(usable["target_month"].tolist() == expected_month.tolist(), "Incorrect 36-month target")
    last_full_month = str((cutoff if cutoff.is_month_end else cutoff - pd.offsets.MonthEnd(1)).to_period("M"))
    require(usable["target_month"].le(last_full_month).all(), "Incomplete endpoint in the derived dataset")
    price_key = pd.MultiIndex.from_arrays([usable["set_id"], usable["target_month"]])
    expected_price = new.set_index(["set_id", "month"])["price_pln"].reindex(price_key)
    np.testing.assert_allclose(usable["price_36m_pln"], expected_price, equal_nan=False)
    cpi_levels = cpi.set_index("month")["cpi_level"]
    np.testing.assert_allclose(usable["cpi_base"], usable["base_month_proxy"].map(cpi_levels), equal_nan=False)
    np.testing.assert_allclose(usable["cpi_36m"], usable["target_month"].map(cpi_levels), equal_nan=False)
    ratio = (usable["price_36m_pln"] / usable["pl_rrp_legacy_candidate"]) / (usable["cpi_36m"] / usable["cpi_base"])
    require(np.isfinite(ratio).all() and ratio.gt(0).all(), "Invalid inflation-adjusted ratio")
    np.testing.assert_allclose(usable["real_growth_pct"], 100 * (ratio - 1), equal_nan=False)
    np.testing.assert_allclose(usable["real_log_growth_3y"], np.log(ratio), equal_nan=False)

    overlap = new.merge(old, on=["set_id", "month"], suffixes=("_min", "_max"), validate="one_to_one")
    disagreements = usable.loc[usable["current_rrp_matches_legacy"].eq(False), "set_id"]
    return {
        "as_of": manifest["as_of"],
        "catalogue_ids": len(catalogue),
        "observed_monthly_minima": len(new),
        "candidate_outcomes": candidates["outcome_status"].value_counts().to_dict(),
        "latest_observed_price_month": new["month"].max(),
        "latest_cpi_month": cpi["month"].max(),
        "latest_available_36m_target": usable["target_month"].max(),
        "overlap_with_archived_maxima": len(overlap),
        "overlap_where_minimum_exceeds_archived_maximum": int(overlap["price_pln_min"].gt(overlap["price_pln_max"]).sum()),
        "catalogue_price_disagreement_ids": disagreements.tolist(),
        "missing_original_minifig_counts_in_provisional": int(usable["minifigs"].isna().sum()),
        "missing_piece_counts_in_provisional": int(usable["pieces"].isna().sum()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_dir", type=Path)
    arguments = parser.parse_args()
    print(json.dumps(validate(arguments.data_dir), indent=2))
