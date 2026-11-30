"""Offline Chinese character-bigram TF-IDF retrieval for wheat scouting."""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import json
from math import log, sqrt
from pathlib import Path
import re


@dataclass(frozen=True)
class Passage:
    ids: tuple
    disease: str
    text: str
    urls: tuple
    image: str | None


def terms(text):
    tokens = []
    for word in re.findall(r'[\u4e00-\u9fff]+|[a-zA-Z]+', text.lower()):
        tokens.extend(word[i:i + 2] for i in range(len(word) - 1))
    return Counter(tokens)


@lru_cache(maxsize=2)
def index(strategy):
    facts = json.loads((Path(__file__).with_name('knowledge') / 'wheat_facts.json').read_text(encoding='utf8'))
    if strategy not in ('fact', 'disease'):
        raise ValueError(strategy)
    groups = {}
    for fact in facts:
        groups.setdefault(fact['id'] if strategy == 'fact' else fact['disease'], []).append(fact)
    passages = []
    for group in groups.values():
        passages.append(Passage(tuple(f['id'] for f in group), group[0]['disease'],
                                ' '.join(f['body'] for f in group),
                                tuple(dict.fromkeys(f['url'] for f in group)), group[0]['image']))
    counts = [terms(p.text) for p in passages]
    vocab = set().union(*counts)
    idf = {term: 1 + log((1 + len(counts)) / (1 + sum(term in c for c in counts))) for term in vocab}
    vectors = [{t: n * idf[t] for t, n in c.items()} for c in counts]
    return passages, vectors, idf


def search(query, strategy='fact', k=2, threshold=0.09, *, split_long_query=True):
    passages, vectors, idf = index(strategy)
    parts = [query]
    if split_long_query and len(query) > 64:
        parts.extend(s for s in re.split(r'[，,。；;！？!?]', query) if len(s.strip()) >= 6)
    scores = [0.0] * len(passages)
    for part in parts:
        counts = terms(part)
        q = {t: n * idf.get(t, 1 + log(1 + len(passages))) for t, n in counts.items()}
        norm = sqrt(sum(w * w for w in q.values()))
        if not norm:
            continue
        for i, vec in enumerate(vectors):
            dot = sum(q.get(t, 0) * w for t, w in vec.items())
            score = dot / (norm * sqrt(sum(w * w for w in vec.values())))
            scores[i] = max(scores[i], score)
    hits = [(score, p) for p, score in zip(passages, scores) if score >= threshold]
    return sorted(hits, key=lambda entry: -entry[0])[:k]
