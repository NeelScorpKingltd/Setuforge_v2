"""Small, dependency-light document chunking and retrieval utilities."""

import hashlib
import math
import re
from pathlib import Path
from typing import Any


def embed_text(text: str, dimension: int = 256) -> list[float]:
    """Create a deterministic hashed-token vector for Pinecone and local tests."""

    vector = [0.0] * dimension
    for token in re.findall(r"[a-z0-9]+", text.lower()):
        digest = hashlib.sha256(token.encode()).digest()
        index = int.from_bytes(digest[:4], "big") % dimension
        vector[index] += 1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [round(value / norm, 8) for value in vector]


_STOP_WORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "did", "do", "does",
    "for", "from", "had", "has", "have", "how", "i", "in", "is", "it", "me",
    "my", "of", "on", "or", "our", "should", "show", "tell", "that", "the",
    "their", "there", "these", "this", "those", "to", "us", "was", "we", "were",
    "what", "when", "where", "which", "who", "why", "will", "with", "would",
    "after", "before", "about", "into", "get", "give", "list",
})


def document_chunks(documents_path: str, chunk_size: int = 1200) -> list[dict[str, Any]]:
    """Read supported project documents and return stable, provenance-rich chunks."""

    root = Path(documents_path)
    chunks: list[dict[str, Any]] = []
    for path in sorted(root.glob("**/*")):
        if not path.is_file() or path.suffix.lower() not in {".txt", ".md"}:
            continue
        if path.name.lower() == "readme.md":
            continue
        text = path.read_text(encoding="utf-8")
        for offset in range(0, len(text), chunk_size):
            content = text[offset : offset + chunk_size].strip()
            if not content:
                continue
            # Use the filename, not its input/archive folder, so reprocessing a
            # successfully archived file upserts the same Pinecone IDs.
            chunk_id = hashlib.sha256(f"{path.name}:{offset}".encode()).hexdigest()[:20]
            chunks.append({
                "id": f"doc-{chunk_id}",
                "text": content,
                "metadata": {"source_id": path.name, "path": str(path), "offset": offset},
            })
    return chunks


def local_search(chunks: list[dict[str, Any]], query: str, top_k: int = 5) -> list[dict[str, Any]]:
    """Return lexical matches when Pinecone is unavailable, preserving the same shape."""

    raw_terms = set(re.findall(r"[a-z0-9]+", query.lower()))
    filtered_terms = raw_terms - _STOP_WORDS
    query_terms = filtered_terms if filtered_terms else raw_terms
    ranked = []
    for chunk in chunks:
        terms = set(re.findall(r"[a-z0-9]+", chunk["text"].lower()))
        score = len(query_terms & terms) / max(1, len(query_terms))
        if score:
            ranked.append({"id": chunk["id"], "score": score, "metadata": {**chunk["metadata"], "text": chunk["text"]}})
    return sorted(ranked, key=lambda item: item["score"], reverse=True)[:top_k]
