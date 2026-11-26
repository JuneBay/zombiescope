#!/usr/bin/env python3
"""
refresh_prices.py – Rewrite scanner/zombiescope/prices/*.json from the
AWS Price List Bulk API.

No AWS credentials are required; the endpoint is publicly accessible via HTTPS.

Usage:
    python scanner/tools/refresh_prices.py          # use cache when available
    python scanner/tools/refresh_prices.py --refresh # force re-download

Cache location: scanner/tools/.cache/<ServiceCode>/<region>.json

Service code / file mapping:
  AmazonEC2  → ebs.json, ec2.json (EBS volumes + snapshot), nat.json (NAT Gateway)
  AWSELB     → elb.json (ALB, NLB, CLB hourly)
  AmazonVPC  → eip.json (idle public IPv4)
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_PRICES_DIR = _REPO_ROOT / "scanner" / "zombiescope" / "prices"
_CACHE_DIR = Path(__file__).resolve().parent / ".cache"
_BULK_BASE = "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws"

# ---------------------------------------------------------------------------
# Regions present in the existing price tables (all five files share this set)
# ---------------------------------------------------------------------------

TARGET_REGIONS: list[str] = [
    "us-east-1",
    "us-east-2",
    "us-west-1",
    "us-west-2",
    "eu-west-1",
    "eu-west-2",
    "eu-central-1",
    "ap-southeast-1",
    "ap-southeast-2",
    "ap-northeast-1",
    "ap-northeast-2",
    "ap-south-1",
    "sa-east-1",
    "ca-central-1",
]


def _bulk_url(service_code: str, region: str) -> str:
    return f"{_BULK_BASE}/{service_code}/current/{region}/index.json"


# ---------------------------------------------------------------------------
# Download with caching
# ---------------------------------------------------------------------------

def fetch_index(service_code: str, region: str, force: bool = False) -> dict[str, Any]:
    """Download (or load from cache) the bulk-API index for one service+region."""
    cache_path = _CACHE_DIR / service_code / f"{region}.json"
    cache_path.parent.mkdir(parents=True, exist_ok=True)

    if cache_path.exists() and not force:
        print(f"  [cache] {service_code}/{region}", flush=True)
        return json.loads(cache_path.read_text(encoding="utf-8"))

    url = _bulk_url(service_code, region)
    print(f"  [fetch] {url}", flush=True)
    try:
        with urllib.request.urlopen(url, timeout=120) as resp:
            raw = resp.read()
    except Exception as exc:
        raise RuntimeError(f"Failed to download {url}: {exc}") from exc

    cache_path.write_bytes(raw)
    return json.loads(raw)


# ---------------------------------------------------------------------------
# Price extraction helpers
# ---------------------------------------------------------------------------

def _extract_price_from_term(term: dict[str, Any]) -> float | None:
    """Pull the first non-zero USD price from a term's PriceDimensions."""
    for pd in term.get("priceDimensions", {}).values():
        usd = pd.get("pricePerUnit", {}).get("USD", "")
        if usd and usd != "0.0000000000":
            try:
                return float(usd)
            except ValueError:
                pass
    return None


def _get_on_demand_price(index: dict[str, Any], sku: str) -> float | None:
    """Return the first non-zero USD OnDemand price for a SKU."""
    for term in index.get("terms", {}).get("OnDemand", {}).get(sku, {}).values():
        price = _extract_price_from_term(term)
        if price is not None:
            return price
    return None


# ---------------------------------------------------------------------------
# Per-service extractors
# ---------------------------------------------------------------------------

def _extract_ebs_prices(index: dict[str, Any]) -> dict[str, float | None]:
    """
    EBS volume storage (productFamily="Storage", volumeApiName=<type>)
    and snapshot (productFamily="Storage Snapshot", usagetype="EBS:SnapshotUsage").

    Only considers AWS Region locationType entries.
    """
    result: dict[str, float | None] = {}
    on_demand = index.get("terms", {}).get("OnDemand", {})

    # Volume types: volumeApiName → price key
    vol_type_map = {
        "gp2": "gp2",
        "gp3": "gp3",
        "io1": "io1",
        "io2": "io2",
        "st1": "st1",
        "sc1": "sc1",
    }
    for api_name, key in vol_type_map.items():
        result[key] = None

    result["snapshot"] = None

    for sku, product in index.get("products", {}).items():
        attrs = product.get("attributes", {})
        family = product.get("productFamily", "")
        loc = attrs.get("locationType", "")

        if loc != "AWS Region":
            continue

        price = _get_on_demand_price(index, sku)
        if price is None:
            continue

        if family == "Storage":
            api_name = attrs.get("volumeApiName", "")
            if api_name in vol_type_map and result[vol_type_map[api_name]] is None:
                result[vol_type_map[api_name]] = price

        elif family == "Storage Snapshot":
            usagetype = attrs.get("usagetype", "")
            # Match the standard snapshot storage charge by suffix.
            # Excludes archive storage, early-delete fees, and time-based copy tiers.
            if usagetype.endswith("EBS:SnapshotUsage") and result["snapshot"] is None:
                result["snapshot"] = price

    return result


def _extract_eip_price(index: dict[str, Any]) -> float | None:
    """
    Idle public IPv4 from AmazonVPC:
    usagetype ends with "PublicIPv4:IdleAddress"
    """
    suffix = "PublicIPv4:IdleAddress".lower()
    for sku, product in index.get("products", {}).items():
        attrs = product.get("attributes", {})
        if not attrs.get("usagetype", "").lower().endswith(suffix):
            continue
        price = _get_on_demand_price(index, sku)
        if price is not None:
            return price
    return None


def _extract_elb_prices(index: dict[str, Any]) -> dict[str, float | None]:
    """
    ALB: productFamily="Load Balancer-Application", usagetype ends with
         "LoadBalancerUsage" (but NOT "TS-LoadBalancerUsage"),
         locationType="AWS Region"  → e.g. 0.0225
    NLB: productFamily="Load Balancer-Network",  same filter  → e.g. 0.0225
    CLB: productFamily="Load Balancer",          same filter  → e.g. 0.025

    The usagetype has a region prefix in most regions (e.g. "USE2-LoadBalancerUsage"),
    so we match by suffix rather than exact value.
    LCU-hour entries ("LCUUsage", "ReservedLCUUsage") and data-processing bytes
    ("DataProcessing-Bytes") and Thin-Streams entries ("TS-LoadBalancerUsage")
    are all excluded.
    Outpost entries are excluded by locationType check.
    """
    result: dict[str, float | None] = {"alb": None, "nlb": None, "clb": None}

    for sku, product in index.get("products", {}).items():
        attrs = product.get("attributes", {})
        family = product.get("productFamily", "")
        usagetype = attrs.get("usagetype", "")
        location_type = attrs.get("locationType", "")

        if location_type != "AWS Region":
            continue

        # Must end with "LoadBalancerUsage" (not "TS-LoadBalancerUsage")
        if not usagetype.endswith("LoadBalancerUsage"):
            continue
        # Exclude Thin Streams tier
        if "TS-" in usagetype:
            continue

        price = _get_on_demand_price(index, sku)
        if price is None:
            continue

        if family == "Load Balancer-Application" and result["alb"] is None:
            result["alb"] = price
        elif family == "Load Balancer-Network" and result["nlb"] is None:
            result["nlb"] = price
        elif family == "Load Balancer" and result["clb"] is None:
            result["clb"] = price

    return result


def _extract_nat_price(index: dict[str, Any]) -> float | None:
    """
    NAT Gateway hourly from AmazonEC2:
    productFamily="NAT Gateway", usagetype ends with "NatGateway-Hours"
    or "RegionalNatGateway-Hours", locationType="AWS Region".

    The usagetype has a region prefix in most regions (e.g.
    "USE2-NatGateway-Hours"), so we match by suffix.
    The scanner reports only zonal NAT gateways, so we prefer the zonal
    "NatGateway-Hours" usage type and fall back to "RegionalNatGateway-Hours"
    only when the region has no zonal one.
    """
    best_price: float | None = None
    best_is_zonal = False

    for sku, product in index.get("products", {}).items():
        attrs = product.get("attributes", {})
        if product.get("productFamily", "") != "NAT Gateway":
            continue
        if attrs.get("locationType", "") != "AWS Region":
            continue
        usagetype = attrs.get("usagetype", "")
        is_regional = usagetype.endswith("RegionalNatGateway-Hours")
        is_zonal = usagetype.endswith("NatGateway-Hours") and not is_regional

        if not (is_regional or is_zonal):
            continue

        price = _get_on_demand_price(index, sku)
        if price is None:
            continue

        # Prefer zonal over regional
        if best_price is None or (is_zonal and not best_is_zonal):
            best_price = price
            best_is_zonal = is_zonal

    return best_price


# ---------------------------------------------------------------------------
# File writers (preserve existing structure, update regions and metadata)
# ---------------------------------------------------------------------------

def _load_existing(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def update_ebs_and_ec2(
    regions_data: dict[str, dict[str, float | None]],
    today: str,
    service_code: str,
    sample_region: str,
) -> None:
    """Rewrite both ebs.json and ec2.json (they share the same structure)."""
    source_url = _bulk_url(service_code, sample_region)
    for fname in ("ebs.json", "ec2.json"):
        path = _PRICES_DIR / fname
        existing = _load_existing(path)
        for region, prices in regions_data.items():
            if region not in existing["regions"]:
                continue
            for key, val in prices.items():
                if val is not None:
                    existing["regions"][region][key] = val
        existing["source_url"] = source_url
        existing["captured_date"] = today
        path.write_text(
            json.dumps(existing, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(f"  Wrote {fname}")


def update_eip(
    regions_data: dict[str, float | None],
    today: str,
    service_code: str,
    sample_region: str,
) -> None:
    source_url = _bulk_url(service_code, sample_region)
    path = _PRICES_DIR / "eip.json"
    existing = _load_existing(path)
    for region, val in regions_data.items():
        if val is not None and region in existing["regions"]:
            existing["regions"][region]["idle_per_hour"] = val
    existing["source_url"] = source_url
    existing["captured_date"] = today
    path.write_text(
        json.dumps(existing, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print("  Wrote eip.json")


def update_elb(
    regions_data: dict[str, dict[str, float | None]],
    today: str,
    service_code: str,
    sample_region: str,
) -> None:
    source_url = _bulk_url(service_code, sample_region)
    path = _PRICES_DIR / "elb.json"
    existing = _load_existing(path)
    for region, prices in regions_data.items():
        if region not in existing["regions"]:
            continue
        for key, val in prices.items():
            if val is not None:
                existing["regions"][region][key] = val
    existing["source_url"] = source_url
    existing["captured_date"] = today
    path.write_text(
        json.dumps(existing, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print("  Wrote elb.json")


def update_nat(
    regions_data: dict[str, float | None],
    today: str,
    service_code: str,
    sample_region: str,
) -> None:
    source_url = _bulk_url(service_code, sample_region)
    path = _PRICES_DIR / "nat.json"
    existing = _load_existing(path)
    for region, val in regions_data.items():
        if val is not None and region in existing["regions"]:
            existing["regions"][region]["per_hour"] = val
    existing["source_url"] = source_url
    existing["captured_date"] = today
    path.write_text(
        json.dumps(existing, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print("  Wrote nat.json")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run(force: bool = False) -> None:
    today = date.today().isoformat()

    # Snapshot old prices for the diff report
    old_prices: dict[str, dict[str, Any]] = {}
    for fname in ("ebs.json", "ec2.json", "eip.json", "elb.json", "nat.json"):
        old_prices[fname] = _load_existing(_PRICES_DIR / fname)

    # --- AmazonEC2 (EBS volumes + snapshot + NAT Gateway) -------------------
    print("\n=== AmazonEC2 (EBS + NAT Gateway) ===")
    ec2_ebs: dict[str, dict[str, float | None]] = {}
    ec2_nat: dict[str, float | None] = {}

    for region in TARGET_REGIONS:
        print(f"  Region: {region}")
        try:
            index = fetch_index("AmazonEC2", region, force=force)
        except RuntimeError as exc:
            print(f"  WARNING: {exc}", file=sys.stderr)
            continue
        ec2_ebs[region] = _extract_ebs_prices(index)
        ec2_nat[region] = _extract_nat_price(index)

    print("\nWriting EBS/EC2 price files …")
    update_ebs_and_ec2(ec2_ebs, today, "AmazonEC2", "us-east-1")
    print("\nWriting NAT price file …")
    update_nat(ec2_nat, today, "AmazonEC2", "us-east-1")

    # --- AWSELB (ALB, NLB, CLB) ---------------------------------------------
    print("\n=== AWSELB ===")
    elb_data: dict[str, dict[str, float | None]] = {}

    for region in TARGET_REGIONS:
        print(f"  Region: {region}")
        try:
            index = fetch_index("AWSELB", region, force=force)
        except RuntimeError as exc:
            print(f"  WARNING: {exc}", file=sys.stderr)
            continue
        elb_data[region] = _extract_elb_prices(index)

    print("\nWriting ELB price file …")
    update_elb(elb_data, today, "AWSELB", "us-east-1")

    # --- AmazonVPC (idle public IPv4 / EIP) ---------------------------------
    print("\n=== AmazonVPC (EIP) ===")
    vpc_eip: dict[str, float | None] = {}

    for region in TARGET_REGIONS:
        print(f"  Region: {region}")
        try:
            index = fetch_index("AmazonVPC", region, force=force)
        except RuntimeError as exc:
            print(f"  WARNING: {exc}", file=sys.stderr)
            continue
        vpc_eip[region] = _extract_eip_price(index)

    print("\nWriting EIP price file …")
    update_eip(vpc_eip, today, "AmazonVPC", "us-east-1")

    # --- Print diff ---------------------------------------------------------
    _print_diff(old_prices)


def _print_diff(old_prices: dict[str, dict[str, Any]]) -> None:
    new_prices: dict[str, dict[str, Any]] = {}
    for fname in ("ebs.json", "ec2.json", "eip.json", "elb.json", "nat.json"):
        new_prices[fname] = _load_existing(_PRICES_DIR / fname)

    diff_regions = ["us-east-1", "ap-northeast-2"]
    print("\n" + "=" * 60)
    print("PRICE CHANGES")
    print("=" * 60)

    any_change = False
    for fname in ("ebs.json", "ec2.json", "eip.json", "elb.json", "nat.json"):
        old_r = old_prices[fname].get("regions", {})
        new_r = new_prices[fname].get("regions", {})
        for region in diff_regions:
            if region not in old_r or region not in new_r:
                continue
            for key in new_r[region]:
                old_val = old_r[region].get(key)
                new_val = new_r[region].get(key)
                if old_val != new_val:
                    print(
                        f"  {fname}  {region}  {key}: "
                        f"{old_val} -> {new_val}"
                    )
                    any_change = True

    if not any_change:
        print("  (no changes in us-east-1 or ap-northeast-2)")
    print("=" * 60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Refresh price tables from AWS Price List Bulk API."
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Force re-download even if cache exists.",
    )
    args = parser.parse_args()
    run(force=args.refresh)
