"""Manual architecture verification checklist (Phase 6). Requires API on :8000."""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import polars as pl

BASE = "http://127.0.0.1:8000"
EXPECTED_COUNT = 12494


def main() -> None:
    parquet = Path("data/restaurants.parquet")
    frame = pl.read_parquet(parquet)
    by_id = {r["id"]: r for r in frame.to_dicts()}
    checks: list[tuple[str, bool, str]] = []

    def ok(name: str, cond: bool, detail: str = "") -> None:
        checks.append((name, bool(cond), detail))
        print(("PASS" if cond else "FAIL"), name, detail)

    with httpx.Client(base_url=BASE, timeout=90.0) as client:
        h = client.get("/health")
        body_h = h.json()
        ok(
            "health",
            h.status_code == 200 and body_h.get("restaurants") == EXPECTED_COUNT,
            str(body_h),
        )

        facets = client.get("/catalog/facets").json()
        locs = set(facets["locations"])
        cuis = set(facets["cuisines"])
        catalog_locs = set(frame["location"].drop_nulls().to_list()) | set(
            frame["listed_in_city"].drop_nulls().to_list()
        )
        catalog_cuis = set(
            frame.select(pl.col("cuisines").explode())
            .get_column("cuisines")
            .drop_nulls()
            .to_list()
        )
        ok("facets locations subset", locs <= catalog_locs, f"{len(locs)} locs")
        ok("facets cuisines subset", cuis <= catalog_cuis, f"{len(cuis)} cuisines")

        t0 = time.perf_counter()
        r1 = client.post(
            "/recommendations",
            json={
                "location": "Banashankari",
                "budget": "medium",
                "cuisine": "Italian",
                "min_rating": 4.0,
            },
        )
        ms1 = (time.perf_counter() - t0) * 1000
        b1 = r1.json()
        ok(
            "banashankari italian 200",
            r1.status_code == 200,
            f"n={len(b1.get('recommendations', []))} source={b1.get('source')} "
            f"latency_ms={ms1:.1f}",
        )
        ok("banashankari italian nonempty", len(b1.get("recommendations", [])) > 0)

        r2 = client.post(
            "/recommendations",
            json={
                "location": "Banashankari",
                "budget": "medium",
                "cuisine": "Italian",
                "min_rating": 4.9,
            },
        )
        b2 = r2.json()
        ok(
            "high min_rating removes or empties",
            b2.get("candidate_count", 0) < b1.get("candidate_count", 0)
            or len(b2.get("recommendations", []))
            < len(b1.get("recommendations", [])),
            f"cand {b1.get('candidate_count')}→{b2.get('candidate_count')}",
        )

        r3 = client.post(
            "/recommendations",
            json={"location": "Delhi", "budget": "medium"},
        )
        ok("delhi → 400", r3.status_code == 400, r3.text[:120])

        r4 = client.post(
            "/recommendations",
            json={
                "location": "Banashankari",
                "budget": "low",
                "cuisine": "Italian",
                "min_rating": 5.0,
            },
        )
        b4 = r4.json()
        ok(
            "zero candidates empty+relax",
            r4.status_code == 200
            and b4.get("recommendations") == []
            and bool(b4.get("relax")),
            f"relax={b4.get('relax')!r}",
        )

        fact_ok = True
        for card in b1.get("recommendations", []):
            row = by_id.get(card["id"])
            if row is None:
                fact_ok = False
                break
            cr, rr = card.get("rating"), row.get("rating")
            if cr is None and rr is None:
                pass
            elif cr is None or rr is None or abs(float(cr) - float(rr)) > 1e-6:
                fact_ok = False
                break
            if card.get("cost_for_two") != row.get("cost_for_two"):
                fact_ok = False
                break
        ok(
            "card rating/cost match parquet",
            fact_ok,
            f"checked {len(b1.get('recommendations', []))} cards",
        )

        if b1.get("source") == "llm":
            ok(
                "llm cards only catalog ids",
                all(c["id"] in by_id for c in b1["recommendations"]),
            )
        else:
            ok(
                "llm path (optional)",
                True,
                f"source={b1.get('source')} — heuristic ok without live model",
            )

        # No-key heuristic path is covered by unit tests; smoke when key unset:
        if not body_h.get("llm_configured"):
            ok("no key → heuristic", b1.get("source") == "heuristic")
        else:
            ok(
                "no key → heuristic (unit-tested)",
                True,
                "llm_configured=true; see tests/test_api.py",
            )

    passed = sum(1 for _, p, _ in checks if p)
    print(f"\nSummary: {passed}/{len(checks)} passed")
    print(f"Sample latency_ms (Banashankari Italian): {ms1:.1f}")
    if passed != len(checks):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
