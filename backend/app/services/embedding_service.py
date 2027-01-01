"""Embedding provider abstraction (local sentence-transformers or Gemini)."""

import asyncio
import logging

import httpx
import numpy as np

from app.core.config import settings

logger = logging.getLogger(__name__)


class EmbeddingService:
    def __init__(self) -> None:
        self.provider = settings.embedding_provider
        self.model_name = (
            settings.gemini_embedding_model if self.provider == "gemini" else settings.embedding_model
        )
        self._model = None
        self._lock = asyncio.Lock()

    @property
    def local_model_loading(self) -> bool:
        return self.provider == "local" and self._model is None

    async def _get_local_model(self):
        if self._model is not None:
            return self._model
        async with self._lock:
            if self._model is None:
                def _load():
                    if settings.embedding_onnx_path and settings.embedding_model == (
                        "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
                    ):
                        try:
                            from app.services.onnx_embedding import MiniLMOnnx

                            model = MiniLMOnnx(settings.embedding_onnx_path)
                            logger.info("Using the local MiniLM ONNX export")
                            return model
                        except Exception:
                            logger.exception("MiniLM ONNX startup failed; using the regular local model")
                    from sentence_transformers import SentenceTransformer

                    return SentenceTransformer(settings.embedding_model)

                self._model = await asyncio.to_thread(_load)
        return self._model

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if self.provider == "gemini":
            return await self._embed_gemini(texts)
        return await self._embed_local(texts)

    async def _embed_local(self, texts: list[str]) -> list[list[float]]:
        model = await self._get_local_model()
        clean = [t if t.strip() else " " for t in texts]

        def _encode():
            arr = model.encode(clean, normalize_embeddings=True, batch_size=32, show_progress_bar=False)
            return np.asarray(arr, dtype=np.float32).tolist()

        return await asyncio.to_thread(_encode)

    async def _embed_gemini(self, texts: list[str]) -> list[list[float]]:
        api_key = settings.gemini_api_key.strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is required for Gemini embeddings")
        model = settings.gemini_embedding_model
        url = f"https://generativelanguage.googleapis.com/v1beta/{model}:batchEmbedContents"
        headers = {"x-goog-api-key": api_key}
        out: list[list[float]] = []
        async with httpx.AsyncClient(timeout=60.0) as client:
            for i in range(0, len(texts), 32):
                batch = texts[i : i + 32]
                payload = {
                    "requests": [
                        {
                            "model": model,
                            "content": {"parts": [{"text": t or " "}]},
                            "outputDimensionality": settings.embedding_dim,
                        }
                        for t in batch
                    ]
                }
                resp = await client.post(url, json=payload, headers=headers)
                if resp.status_code >= 400:
                    raise RuntimeError(f"Gemini embeddings HTTP {resp.status_code}: {resp.text[:300]}")
                data = resp.json()
                batch_out = data.get("embeddings", [])
                if len(batch_out) != len(batch):
                    raise RuntimeError(
                        f"Gemini embeddings returned {len(batch_out)} vectors for {len(batch)} inputs"
                    )
                for emb in batch_out:
                    vec = emb.get("values", [])
                    arr = np.asarray(vec, dtype=np.float32)
                    norm = np.linalg.norm(arr)
                    if norm > 0:
                        arr = arr / norm
                    out.append(arr.tolist())
        return out

    async def embed_query(self, text: str) -> list[float]:
        vectors = await self.embed_texts([text])
        return vectors[0]


embedding_service = EmbeddingService()
