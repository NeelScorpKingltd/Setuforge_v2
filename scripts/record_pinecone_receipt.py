"""Search the configured Pinecone evidence index and write redacted metadata."""

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codebase"))

from setuforge_app.config import Settings
from setuforge_app.repositories import PineconeEvidenceStore


def main() -> None:
    """Run one evidence query without persisting document contents in the receipt."""

    root = Path(__file__).resolve().parents[1]
    settings = Settings()
    started = time.perf_counter()
    receipt = {
        "provider": "Pinecone",
        "operation": "documents.search",
        "observed_at_utc": datetime.now(timezone.utc).isoformat(),
        "index_name": settings.pinecone_index_name,
        "namespace": settings.pinecone_namespace,
        "api_key_redacted": True,
        "query_redacted": True,
    }
    try:
        store = PineconeEvidenceStore(settings)
        hits = store.search_text("supplier qualification expiry alternate source", top_k=3)
        receipt.update(
            {
                "provider_reachable": store.index is not None,
                "hit_count": len(hits),
                "hit_ids_redacted": [str(hit.get("id", ""))[-8:] for hit in hits],
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                "outcome": "MATCHED" if hits else "NO_MATCHES",
            }
        )
    except Exception as exc:  # pragma: no cover - provider/network dependent
        receipt.update(
            {
                "provider_reachable": False,
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                "outcome": "FAILED",
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
        )
    destination = root / "evidence" / "live_integration_receipts" / "pinecone_test.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"receipt": str(destination), "outcome": receipt["outcome"], "hits": receipt.get("hit_count", 0)}))


if __name__ == "__main__":
    main()
