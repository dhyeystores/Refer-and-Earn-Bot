"""IP geolocation helper powered by geoip2, Vercel edge headers, and safe fallback."""

from __future__ import annotations

import ipaddress
import os
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import geoip2.database
import geoip2.errors
import geoip2.webservice
import httpx

_DEFAULT_DB_CANDIDATES = (
    Path(__file__).resolve().parent / "data" / "GeoLite2-City.mmdb",
    Path(__file__).resolve().parent / "data" / "GeoLite2-Country.mmdb",
)


@lru_cache(maxsize=4)
def _get_mmdb_reader(db_path: str) -> geoip2.database.Reader | None:
    if not db_path or not Path(db_path).is_file():
        return None
    try:
        return geoip2.database.Reader(db_path)
    except Exception:
        return None


def _find_mmdb_path() -> str:
    env_path = os.getenv("GEOIP2_DB_PATH", "").strip()
    if env_path and Path(env_path).is_file():
        return env_path
    for cand in _DEFAULT_DB_CANDIDATES:
        if cand.is_file():
            return str(cand)
    return ""


def _format_region_label(
    city: str = "",
    region: str = "",
    country_name: str = "",
    country_code: str = "",
) -> str:
    parts = [p.strip() for p in (city, region, country_name or country_code) if p and p.strip()]
    if not parts:
        return "Unknown"
    # Deduplicate consecutive identical tokens (e.g. Singapore, Singapore)
    deduped: list[str] = []
    for p in parts:
        if not deduped or deduped[-1].lower() != p.lower():
            deduped.append(p)
    return ", ".join(deduped)


def _lookup_with_geoip2(ip_address: str) -> dict[str, str] | None:
    db_path = _find_mmdb_path()
    reader = _get_mmdb_reader(db_path) if db_path else None
    if reader is not None:
        try:
            if "City" in Path(db_path).name:
                resp = reader.city(ip_address)
                city = resp.city.name or ""
                region = resp.subdivisions.most_specific.name or ""
                c_name = resp.country.name or ""
                c_code = resp.country.iso_code or ""
            else:
                resp = reader.country(ip_address)
                city = ""
                region = ""
                c_name = resp.country.name or ""
                c_code = resp.country.iso_code or ""
            return {
                "city": city,
                "region": region,
                "country_name": c_name,
                "country_code": c_code,
                "label": _format_region_label(city, region, c_name, c_code),
            }
        except (geoip2.errors.AddressNotFoundError, ValueError, Exception):
            pass

    acct_id = os.getenv("GEOIP2_ACCOUNT_ID", "").strip()
    license_key = os.getenv("GEOIP2_LICENSE_KEY", "").strip()
    if acct_id.isdigit() and license_key:
        try:
            with geoip2.webservice.Client(int(acct_id), license_key, timeout=2.0) as client:
                resp = client.city(ip_address)
                city = resp.city.name or ""
                region = resp.subdivisions.most_specific.name or ""
                c_name = resp.country.name or ""
                c_code = resp.country.iso_code or ""
                return {
                    "city": city,
                    "region": region,
                    "country_name": c_name,
                    "country_code": c_code,
                    "label": _format_region_label(city, region, c_name, c_code),
                }
        except Exception:
            pass
    return None


@lru_cache(maxsize=512)
def resolve_ip_region(
    ip_address: str,
    header_country: str = "",
    header_region: str = "",
    header_city: str = "",
) -> dict[str, str]:
    """Resolve user region/city/country from IP using geoip2, headers, or HTTP fallback."""
    ip_clean = (ip_address or "").strip()
    h_country = (header_country or "").strip().upper()
    h_region = unquote((header_region or "").strip())
    h_city = unquote((header_city or "").strip())

    if not ip_clean or ip_clean == "unknown":
        return {
            "city": h_city,
            "region": h_region,
            "country_name": "",
            "country_code": h_country,
            "label": _format_region_label(h_city, h_region, "", h_country),
        }

    is_global = False
    try:
        is_global = ipaddress.ip_address(ip_clean).is_global
    except ValueError:
        is_global = False

    if is_global:
        g2 = _lookup_with_geoip2(ip_clean)
        if g2 and g2.get("label") != "Unknown":
            return g2

    if h_country or h_region or h_city:
        return {
            "city": h_city,
            "region": h_region,
            "country_name": "",
            "country_code": h_country,
            "label": _format_region_label(h_city, h_region, "", h_country),
        }

    if not is_global:
        return {
            "city": "",
            "region": "Private Network",
            "country_name": "",
            "country_code": "",
            "label": "Local / Private Network",
        }

    # Lightweight HTTP fallback for public IPs when no .mmdb database is bundled
    try:
        with httpx.Client(timeout=1.5) as client:
            res = client.get(
                f"http://ip-api.com/json/{ip_clean}?fields=status,country,countryCode,regionName,city"
            )
            data: dict[str, Any] = res.json()
            if data.get("status") == "success":
                city = str(data.get("city") or "")
                region = str(data.get("regionName") or "")
                c_name = str(data.get("country") or "")
                c_code = str(data.get("countryCode") or "").upper()
                return {
                    "city": city,
                    "region": region,
                    "country_name": c_name,
                    "country_code": c_code,
                    "label": _format_region_label(city, region, c_name, c_code),
                }
    except Exception:
        pass

    return {
        "city": "",
        "region": "",
        "country_name": "",
        "country_code": "",
        "label": "Unknown",
    }
