import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _retriever(monkeypatch, provider):
    import retriever as R
    if provider is None:
        monkeypatch.delenv("EMBEDDING_PROVIDER", raising=False)
    else:
        monkeypatch.setenv("EMBEDDING_PROVIDER", provider)
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://example.openai.azure.com/")
    return R, R.Retriever()


def test_azure_is_the_fallback(monkeypatch):
    R, r = _retriever(monkeypatch, "azure")
    assert r._provider == "azure"
    assert r._cache_file == R.EMBEDDING_CACHE_FILE
    assert r._embed_extra == {} and r._batch_size == 96


def test_sarvam_is_the_default_with_its_own_model_cache_and_small_batches(monkeypatch):
    R, r = _retriever(monkeypatch, None)
    assert r._provider == "sarvam"
    assert r._embedding_deployment == "embeddinggemma-2"
    assert r._cache_file != R.EMBEDDING_CACHE_FILE  # switching back must not re-embed
    assert r._embed_extra == {"encoding_format": "float"} and r._batch_size == 16
    assert str(r._client.base_url).startswith("https://api.sarvam.ai/v2")


def test_unknown_provider_is_refused(monkeypatch):
    with pytest.raises(RuntimeError):
        _retriever(monkeypatch, "openai")
