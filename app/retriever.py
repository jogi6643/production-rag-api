"""
Chroma retriever.

Project 2 ke store_chroma.py se teen farq, aur teeno jaan-boojhkar hain:

  1. `get_collection`, na ki `get_or_create` — API index BANATI nahi hai
  2. Client ek baar khulta hai (lifespan me), har search me nahi
  3. Khaali collection par boot par CRASH — chup-chaap galat jawab se behtar
"""

import chromadb
from app.embeddings import EmbedFn


class ChromaRetriever:
    def __init__(self, path: str, collection: str, embed_fn: EmbedFn,
                 embed_model: str):
        self._path = path
        self._collection_name = collection
        self._embed = embed_fn
        self.embed_model = embed_model
        self._col = None
        self._sections: list[str] = []
        self.ready = False

    # ---------- lifespan ----------
    def load(self) -> None:
        """Index KHOLO. Build mat karo — wo ingest.py ka kaam hai."""
        db = chromadb.PersistentClient(path=self._path)
        self._col = db.get_collection(self._collection_name)   # nahi mila -> NotFoundError
        if self._col.count() == 0:
            raise RuntimeError(
                f"Collection '{self._collection_name}' is empty. Run the ingest step first."
            )
        meta = self._col.get(include=["metadatas"])["metadatas"]
        self._sections = sorted({m["section"] for m in meta if m.get("section")})
        self.ready = True

    def close(self) -> None:
        self._col = None
        self.ready = False

    # ---------- info ----------
    def count(self) -> int:
        return self._col.count() if self._col is not None else 0

    def sections(self) -> list[str]:
        """Index me kaunse sections maujood hain. load() par ek baar nikalte hain."""
        return self._sections

    # ---------- query ----------
    def search(self, query: str, top_k: int, section: str | None = None,
               min_score: float = 0.0) -> list[dict]:
        if not self.ready:
            raise RuntimeError("Retriever is not loaded")

        results = self._col.query(
            query_embeddings=[self._embed(query)],
            n_results=top_k,
            where={"section": section} if section else None,
        )

        hits = []
        for text, meta, distance in zip(results["documents"][0],
                                        results["metadatas"][0],
                                        results["distances"][0]):
            score = 1 - distance                 # cosine distance -> similarity
            if score < min_score:
                continue
            hits.append({"text": text, "section": meta["section"],
                         "source": meta["source"], "score": round(score, 4)})
        return hits