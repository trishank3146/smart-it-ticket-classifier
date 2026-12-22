"""
Retrieval for the AI agent (the "R" in RAG: retrieval-augmented generation).

Before the LLM writes anything, the agent looks up relevant facts and passes
them to the model, so its answer is grounded in our own runbooks and past
tickets instead of the model's general knowledge.

- search_knowledge_base(): finds the most relevant runbook articles in
  knowledge_base/*.md using TF-IDF vectors and cosine similarity.
- find_similar_tickets(): finds past tickets with similar text in the database.
"""

import os
import re

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

import db

KB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "knowledge_base")

_kb_cache = None


def _load_kb():
    """Load the articles and build the TF-IDF index once."""
    global _kb_cache
    if _kb_cache is None:
        articles = []
        for name in sorted(os.listdir(KB_DIR)):
            if name.endswith(".md"):
                with open(os.path.join(KB_DIR, name), encoding="utf-8") as f:
                    text = f.read()
                title = text.splitlines()[0].lstrip("# ").strip()
                category = re.search(r"^Category:\s*(\w+)", text, re.MULTILINE)
                articles.append({
                    "id": title.split(":")[0],               # e.g. KB-001
                    "title": title,
                    "category": category.group(1) if category else "",
                    "text": text,
                })
        vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), sublinear_tf=True)
        matrix = vectorizer.fit_transform([a["text"] for a in articles])
        _kb_cache = (articles, vectorizer, matrix)
    return _kb_cache


def _steps(text: str) -> list:
    """Pull the numbered resolution steps out of an article."""
    return [re.sub(r"^\d+\.\s*", "", line).strip()
            for line in text.splitlines() if re.match(r"^\d+\.\s", line)]


def search_knowledge_base(query: str, top_k: int = 2) -> list:
    articles, vectorizer, matrix = _load_kb()
    scores = cosine_similarity(vectorizer.transform([query]), matrix)[0]
    ranked = sorted(zip(articles, scores), key=lambda pair: pair[1], reverse=True)[:top_k]
    return [{
        "id": a["id"],
        "title": a["title"],
        "category": a["category"],
        "relevance": round(float(score), 3),
        "resolution_steps": _steps(a["text"]),
    } for a, score in ranked if score > 0]


def find_similar_tickets(query: str, exclude_id: int = None, top_k: int = 3) -> list:
    rows = db.query_all("SELECT id, title, description, category, status FROM tickets")
    rows = [r for r in rows if r["id"] != exclude_id]
    if not rows:
        return []
    texts = [f"{r['title']}. {r['description']}" for r in rows]
    vectorizer = TfidfVectorizer(stop_words="english")
    try:
        matrix = vectorizer.fit_transform(texts + [query])
    except ValueError:            # only stop words / empty vocabulary
        return []
    scores = cosine_similarity(matrix[-1], matrix[:-1])[0]
    ranked = sorted(zip(rows, scores), key=lambda pair: pair[1], reverse=True)[:top_k]
    return [{"id": r["id"], "title": r["title"], "category": r["category"], "status": r["status"],
             "similarity": round(float(score), 3)} for r, score in ranked if score > 0.1]
