"""Privacy and cost numbers shown on the dashboard.

Cost saved is an ESTIMATE: tokens ~ bytes / 4, priced at a typical small cloud model rate.
Change CLOUD_PRICE_PER_MTOK to match your provider.
"""
from __future__ import annotations

CLOUD_PRICE_PER_MTOK = 0.50  # USD per million tokens (assumption, label it as an estimate)


def compute_stats(bytes_local: int, bytes_cloud: int, claims_ok: int, claims_flagged: int) -> dict:
    total = bytes_local + bytes_cloud
    local_pct = 100.0 if total == 0 else round(100 * bytes_local / total, 1)
    saved = (bytes_local / 4) / 1_000_000 * CLOUD_PRICE_PER_MTOK
    return {
        "bytes_local": bytes_local, "bytes_cloud": bytes_cloud, "local_pct": local_pct,
        "est_cost_saved_usd": round(saved, 6), "claims_verified": claims_ok,
        "claims_flagged": claims_flagged,
    }
