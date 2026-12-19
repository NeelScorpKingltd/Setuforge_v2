from setuforge_app.rag import document_chunks, embed_text, local_search


def test_document_ingestion_and_local_retrieval_are_deterministic():
    chunks = document_chunks("documents")
    assert len(chunks) >= 27
    assert embed_text("tariff notice") == embed_text("tariff notice")
    results = local_search(chunks, "tariff China HS 8542", top_k=3)
    assert results
    assert "text" in results[0]["metadata"]
