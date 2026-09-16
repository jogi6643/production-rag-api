"""
Index builder — OFFLINE step. API se ALAG.

Chalao:  python -m app.ingest
         python -m app.ingest --reset

Ye script API ka hissa nahi hai. API sirf index KHOLTI hai (retriever.load()),
banati kabhi nahi. Wahi farq jo aapke backend me migration aur query me hai.
"""

import argparse
import os
import sys

import chromadb

from app.chunker import chunk_document
from app.config import get_settings
from app.embeddings import make_embedder


def build(reset: bool = False) -> int:
    settings = get_settings()

    doc_path = settings.doc_path
    if not os.path.exists(doc_path):
        sys.exit(f"ERROR: document not found: {doc_path}")

    with open(doc_path, encoding="utf-8") as f:
        text = f.read()

    source = os.path.basename(doc_path)
    chunks = chunk_document(text, source=source)
    print(f"[ingest] {source}: {len(chunks)} chunks")

    embed = make_embedder(settings)
    db = chromadb.PersistentClient(path=settings.chroma_path)

    if reset:
        try:
            db.delete_collection(settings.collection)
            print(f"[ingest] dropped old collection '{settings.collection}'")
        except Exception:
            pass

    # Ingest me get_or_create SAHI hai -- ye script ka kaam HI banana hai.
    collection = db.get_or_create_collection(
        name=settings.collection,
        metadata={"hnsw:space": "cosine"},
    )

    print(f"[ingest] embedding with '{settings.embed_model}' ...")
    embeddings = []
    for i, c in enumerate(chunks, 1):
        embeddings.append(embed(c["text"]))
        if i % 5 == 0 or i == len(chunks):
            print(f"[ingest]   {i}/{len(chunks)}")

    collection.upsert(
        ids=[f"{source}#{i}" for i in range(len(chunks))],
        documents=[c["text"] for c in chunks],
        embeddings=embeddings,
        metadatas=[{"source": c["source"], "section": c["section"]} for c in chunks],
    )

    count = collection.count()
    print(f"[ingest] done. collection '{settings.collection}' has {count} chunks "
          f"at {settings.chroma_path}")
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build the ShopKart policy index.")
    parser.add_argument("--reset", action="store_true",
                        help="Drop the collection first (use after changing the model)")
    args = parser.parse_args()
    build(reset=args.reset)
