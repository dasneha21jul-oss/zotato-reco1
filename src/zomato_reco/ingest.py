"""Offline ingest: Hugging Face dataset → cleaned parquet + meta.json."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import polars as pl

from zomato_reco.config import get_settings

logger = logging.getLogger(__name__)

DATASET_ID = "ManikaSaini/zomato-restaurant-recommendation"
DISH_LIKED_MAX = 180

# Serving columns only — never keep reviews_list / menu_item / url / phone.
SOURCE_COLUMNS = [
    "name",
    "address",
    "location",
    "listed_in(city)",
    "listed_in(type)",
    "cuisines",
    "rate",
    "votes",
    "approx_cost(for two people)",
    "rest_type",
    "online_order",
    "book_table",
    "dish_liked",
]

# Cheap mojibake fixes (latin1 misread as utf-8 style artifacts).
_MOJIBAKE_MAP = (
    ("Ã©", "é"),
    ("Ã¨", "è"),
    ("Ã ", "à"),
    ("Ã¡", "á"),
    ("Ã­", "í"),
    ("Ã³", "ó"),
    ("Ãº", "ú"),
    ("Ã±", "ñ"),
    ("Â", ""),
)


def fix_mojibake(value: str) -> str:
    out = value
    for bad, good in _MOJIBAKE_MAP:
        out = out.replace(bad, good)
    return out


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null"}:
        return ""
    return fix_mojibake(text)


def parse_rating(value: Any) -> float | None:
    """Parse Zomato rate strings like '4.1/5'; NEW/-/blank → null."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in {"-", "NEW", "New", "new"} or text.lower() in {"nan", "none"}:
        return None
    # Prefer number before '/' (e.g. 4.1/5); also accept bare floats.
    head = text.split("/", 1)[0].strip()
    try:
        rating = float(head)
    except ValueError:
        match = re.search(r"\d+(?:\.\d+)?", text)
        if not match:
            return None
        rating = float(match.group(0))
    if rating < 0 or rating > 5:
        return None
    return rating


def parse_cost(value: Any) -> int | None:
    """Parse approx cost for two: strip commas and non-digits."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null"}:
        return None
    digits = re.sub(r"[^\d]", "", text)
    if not digits:
        return None
    return int(digits)


def parse_cuisines(value: Any) -> list[str]:
    if value is None:
        return []
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null"}:
        return []
    return [part.strip() for part in text.split(",") if part.strip()]


def parse_yes_no(value: Any) -> bool:
    if value is None:
        return False
    return str(value).strip().lower() == "yes"


def parse_votes(value: Any) -> int:
    if value is None:
        return 0
    try:
        votes = int(float(str(value).strip().replace(",", "")))
    except (TypeError, ValueError):
        return 0
    return max(0, votes)


def truncate_dish_liked(value: Any, max_len: int = DISH_LIKED_MAX) -> str | None:
    text = normalize_text(value)
    if not text:
        return None
    if len(text) > max_len:
        return text[:max_len]
    return text


def make_id(name: str, address: str) -> str:
    """Stable id from normalized name + address."""
    norm_name = normalize_text(name).casefold()
    norm_address = normalize_text(address).casefold()
    payload = f"{norm_name}\0{norm_address}".encode("utf-8")
    digest = hashlib.sha1(payload).hexdigest()[:12]
    return f"rest_{digest}"


def dedupe_key(name: str, address: str) -> str:
    return f"{normalize_text(name).casefold()}\0{normalize_text(address).casefold()}"


def clean_records(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Clean raw HF rows into serving records (before dedupe)."""
    cleaned: list[dict[str, Any]] = []
    for row in rows:
        name = normalize_text(row.get("name"))
        if not name:
            continue
        address = normalize_text(row.get("address"))
        location = normalize_text(row.get("location"))
        listed_in_city = normalize_text(row.get("listed_in(city)"))
        listed_in_type = normalize_text(row.get("listed_in(type)"))
        rest_type = normalize_text(row.get("rest_type")) or None
        cuisines = parse_cuisines(row.get("cuisines"))
        cleaned.append(
            {
                "id": make_id(name, address),
                "name": name,
                "address": address,
                "location": location,
                "listed_in_city": listed_in_city,
                "listed_in_type": listed_in_type,
                "cuisines": cuisines,
                "rating": parse_rating(row.get("rate")),
                "votes": parse_votes(row.get("votes")),
                "cost_for_two": parse_cost(row.get("approx_cost(for two people)")),
                "rest_type": rest_type,
                "online_order": parse_yes_no(row.get("online_order")),
                "book_table": parse_yes_no(row.get("book_table")),
                "dish_liked": truncate_dish_liked(row.get("dish_liked")),
                "_dedupe_key": dedupe_key(name, address),
            }
        )
    return cleaned


def deduplicate_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep highest votes, then highest rating, per normalized name+address."""
    if not records:
        return []

    def sort_key(rec: dict[str, Any]) -> tuple[int, float, str]:
        rating = rec["rating"]
        rating_key = float(rating) if rating is not None else float("-inf")
        return (int(rec["votes"]), rating_key, str(rec["name"]))

    best: dict[str, dict[str, Any]] = {}
    for rec in records:
        key = rec["_dedupe_key"]
        prev = best.get(key)
        if prev is None or sort_key(rec) > sort_key(prev):
            best[key] = rec

    # Deterministic output order: name then id.
    out = list(best.values())
    out.sort(key=lambda r: (r["name"].casefold(), r["id"]))
    for rec in out:
        rec.pop("_dedupe_key", None)
    return out


def records_to_frame(records: list[dict[str, Any]]) -> pl.DataFrame:
    if not records:
        return pl.DataFrame(
            schema={
                "id": pl.Utf8,
                "name": pl.Utf8,
                "address": pl.Utf8,
                "location": pl.Utf8,
                "listed_in_city": pl.Utf8,
                "listed_in_type": pl.Utf8,
                "cuisines": pl.List(pl.Utf8),
                "rating": pl.Float64,
                "votes": pl.Int64,
                "cost_for_two": pl.Int64,
                "rest_type": pl.Utf8,
                "online_order": pl.Boolean,
                "book_table": pl.Boolean,
                "dish_liked": pl.Utf8,
            }
        )
    return pl.DataFrame(records)


def _null_rate(frame: pl.DataFrame, column: str) -> float:
    if frame.height == 0:
        return 0.0
    return float(frame[column].null_count()) / float(frame.height)


def _sample_locations(frame: pl.DataFrame, n: int = 10) -> list[str]:
    if frame.height == 0:
        return []
    locs = (
        pl.concat(
            [
                frame.select(pl.col("location").alias("loc")),
                frame.select(pl.col("listed_in_city").alias("loc")),
            ]
        )
        .filter(pl.col("loc").is_not_null() & (pl.col("loc") != ""))
        .unique()
        .sort("loc")
        .head(n)
        .get_column("loc")
        .to_list()
    )
    return list(locs)


def _sample_cuisines(frame: pl.DataFrame, n: int = 10) -> list[str]:
    if frame.height == 0:
        return []
    return (
        frame.select(pl.col("cuisines").explode().alias("cuisine"))
        .filter(pl.col("cuisine").is_not_null() & (pl.col("cuisine") != ""))
        .unique()
        .sort("cuisine")
        .head(n)
        .get_column("cuisine")
        .to_list()
    )


def load_source_rows() -> tuple[list[dict[str, Any]], str | None]:
    """Load train split keeping only serving columns (drops heavy review fields)."""
    from datasets import load_dataset

    logger.info("Loading dataset %s (train split)…", DATASET_ID)
    ds = load_dataset(DATASET_ID, split="train")
    available = [c for c in SOURCE_COLUMNS if c in ds.column_names]
    missing = sorted(set(SOURCE_COLUMNS) - set(available))
    if missing:
        logger.warning("Source missing expected columns: %s", missing)
    # Drop reviews_list / menu_item / url / phone before materializing rows.
    ds = ds.select_columns(available)

    revision = _resolve_dataset_revision()

    rows = [dict(row) for row in ds]
    logger.info("Loaded %s raw rows with columns %s", len(rows), available)
    return rows, revision


def _resolve_dataset_revision() -> str | None:
    """Best-effort Hugging Face commit / revision id for meta.json."""
    try:
        from huggingface_hub import dataset_info

        info = dataset_info(DATASET_ID)
        sha = getattr(info, "sha", None)
        if sha:
            return str(sha)
    except Exception:  # noqa: BLE001 — metadata only
        logger.debug("Could not resolve dataset revision", exc_info=True)
    return None


def run_ingest(
    *,
    output_path: Path | None = None,
    meta_path: Path | None = None,
) -> dict[str, Any]:
    """Download, clean, dedupe, and write restaurants.parquet + meta.json."""
    settings = get_settings()
    parquet_path = Path(output_path or settings.zomato_data_path)
    meta_file = Path(meta_path or parquet_path.with_name("meta.json"))
    parquet_path.parent.mkdir(parents=True, exist_ok=True)

    raw_rows, revision = load_source_rows()
    cleaned = clean_records(raw_rows)
    before_dedupe = len(cleaned)
    deduped = deduplicate_records(cleaned)
    after_dedupe = len(deduped)
    frame = records_to_frame(deduped)

    # Write parquet to a temp file then replace for safer re-runs.
    tmp_path = parquet_path.with_suffix(".parquet.tmp")
    frame.write_parquet(tmp_path)
    tmp_path.replace(parquet_path)

    sample_locations = _sample_locations(frame)
    sample_cuisines = _sample_cuisines(frame)
    meta: dict[str, Any] = {
        "source": DATASET_ID,
        "source_revision": revision,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "rows_raw": len(raw_rows),
        "rows_before_dedupe": before_dedupe,
        "rows_after_dedupe": after_dedupe,
        "null_rate_rating": round(_null_rate(frame, "rating"), 4),
        "null_rate_cost_for_two": round(_null_rate(frame, "cost_for_two"), 4),
        "output_path": str(parquet_path.as_posix()),
        "sample_locations": sample_locations,
        "sample_cuisines": sample_cuisines,
    }
    meta_file.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    logger.info(
        "Ingest complete: raw=%s before_dedupe=%s after_dedupe=%s "
        "null_rate_rating=%.4f null_rate_cost_for_two=%.4f → %s",
        len(raw_rows),
        before_dedupe,
        after_dedupe,
        meta["null_rate_rating"],
        meta["null_rate_cost_for_two"],
        parquet_path,
    )
    logger.info("Sample locations: %s", sample_locations)
    logger.info("Sample cuisines: %s", sample_cuisines)
    logger.info("Wrote meta: %s", meta_file)
    return meta


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    meta = run_ingest()
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
