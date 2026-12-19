"""Ingest project documents into Pinecone using the configured namespace.

The configured Pinecone document-schema index generates embeddings from the
text field; source metadata travels with each record.
"""

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codebase"))

from setuforge_app.config import Settings
from setuforge_app.rag import document_chunks
from setuforge_app.repositories import PineconeEvidenceStore


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="rag/input", help="Folder containing new documents")
    parser.add_argument("--archive", default="rag/archive", help="Folder for successfully upserted documents")
    parser.add_argument("--batch-size", type=int, default=100)
    args = parser.parse_args()
    settings = Settings()
    input_path, archive_path = Path(args.input), Path(args.archive)
    archive_path.mkdir(parents=True, exist_ok=True)
    files = [path for path in sorted(input_path.glob("**/*")) if path.is_file() and path.name.lower() != "readme.md" and path.suffix.lower() in {".txt", ".md"}]
    report = {"files": len(files), "chunks": 0, "upserted": 0, "archived": [], "pending": [], "namespace": settings.pinecone_namespace}
    try:
        store = PineconeEvidenceStore(settings)
    except Exception as exc:
        report["pending"] = [{"file": path.name, "error": str(exc)} for path in files]
        report["provider_error"] = "Pinecone could not be reached; no files were moved."
        print(json.dumps(report))
        return
    for path in files:
        chunks = document_chunks(str(path.parent))
        chunks = [chunk for chunk in chunks if Path(chunk["metadata"]["path"]) == path]
        vectors = [{"_id": chunk["id"], "chunk_text": chunk["text"], **chunk["metadata"]} for chunk in chunks]
        report["chunks"] += len(vectors)
        if not vectors:
            report["pending"].append(path.name)
            continue
        try:
            count = sum(store.upsert_documents(vectors[start : start + args.batch_size]) for start in range(0, len(vectors), args.batch_size))
        except Exception as exc:
            report["pending"].append({"file": path.name, "error": str(exc)})
            continue
        report["upserted"] += count
        if count == len(vectors):
            destination = archive_path / path.name
            if destination.exists():
                destination.unlink()
            shutil.move(str(path), str(destination))
            report["archived"].append(path.name)
        else:
            report["pending"].append(path.name)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
