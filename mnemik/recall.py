"""Local concept matching, prioritization, related projects and context accounting."""

import json
import math
import re
from collections import Counter
from datetime import UTC, datetime

from .textnorm import _STOPWORDS, fold_tr, stem_token

# Small, transparent offline vocabulary. Users can extend it with concepts.json.
GROUPS = [
    "yedek yedekle yedekleme backup snapshot kopya",
    "sil silme kaldir kaldirma uninstall delete removal",
    "hafiza bellek memory hatirla recall",
    "veritabani database db sqlite",
    "gizlilik privacy mahremiyet",
    "esitle esitleme sync synchronization senkronizasyon",
    "konusma sohbet chat conversation transcript",
    "arsiv archive gecmis history",
    "kurulum install installation setup",
    "hata bug error failure",
    "gorsel resim fotograf image photo",
    "muzik music melodi melody",
    "ses audio sound",
    "film video sinema movie",
    "satis sales pazarlama marketing",
    "kazanc revenue gelir income",
    "musteri customer client",
    "otomasyon automation",
    "maliyet cost ucret price fiyat",
    "token kota quota butce budget",
    "arama search sorgu query",
    "cizim drawing illustration",
    "sifre parola password",
    "tasarim design",
]


def terms(text):
    return {
        stem_token(t) for t in re.findall(r"[a-z0-9_]+", fold_tr(text)) if len(t) >= 3 and t not in _STOPWORDS
    }


def concepts(home):
    groups = GROUPS.copy()
    extra = home / "concepts.json"
    if extra.is_file():
        groups.extend(json.loads(extra.read_text(encoding="utf-8-sig")))
    return [terms(line) for line in groups]


def expand(query, home):
    words = terms(query)
    similar = set()
    for group in concepts(home):
        if group & words:
            similar.update(group - words)
    return " ".join(sorted(similar)[:16])


def age(stamp):
    try:
        then = datetime.fromisoformat(stamp).astimezone(UTC)
        return max(0, (datetime.now(UTC) - then).days)
    except (ValueError, TypeError, OverflowError):
        return 10000


def importance(item):
    tags = set(item["tags"])
    if "pinned" in tags:
        return 100
    base = {"rule": 85, "decision": 70, "fix": 65, "project": 55}.get(item["kind"], 30)
    return round(base + 15 * 2 ** (-age(item["updated_at"]) / 90))


def layer(item):
    if "cold" in item["tags"] or item["status"] != "active":
        return "cold"
    if "passive" in item["tags"]:
        return "passive"
    if "pinned" in item["tags"] or item["kind"] == "rule":
        return "active"
    if age(item["updated_at"]) > 180 or item["kind"] == "note":
        return "passive"
    return "active"


def rank(item, query):
    words = terms(query)
    title = terms(item["title"] + " " + item["project"] + " " + " ".join(item["tags"]))
    body = terms(item["body"])
    return (len(words & (title | body)), len(words & title), importance(item), item["updated_at"])


def gate(store, items, query, *, z=1.0, min_coverage=0.35, min_terms=2, limit=3):
    """Statistical relevance gate for automatic (hook) recall.

    Each memory gets an IDF-weighted term score (title/project/tags count double).
    A candidate is injected only if it
      1. covers >= min_coverage of the query's IDF mass and >= min_terms distinct
         concepts (single-concept queries need a title/project/tag hit), AND
      2. scores >= mean + z * stddev of the whole live memory pool (a real outlier,
         not a coincidental one-word overlap).
    Flat/noisy score distributions therefore inject nothing.
    """
    alias = {w: min(g) for g in concepts(store.db_path.parent) for w in g}

    def norm(text):
        return {alias.get(w, w) for w in terms(text)}

    qwords = norm(query)
    if not qwords or not items:
        return []
    pool = [r for r in store.list_memories(limit=1000) if layer(r) != "cold"]
    pool_terms = [norm(" ".join([r["title"], r["project"], *r["tags"], r["body"]])) for r in pool]
    df = Counter(w for t in pool_terms for w in t)
    n = max(1, len(pool))
    idf = {w: 1 + math.log((n + 1) / (df[w] + 1)) for w in qwords}
    total = sum(idf.values())

    def has(word, bag):
        # exact stem match, or a shared >=4-char prefix (covers Turkish suffix variants: limit/limiti)
        return word in bag or (
            len(word) >= 4 and any(len(t) >= 4 and (t.startswith(word) or word.startswith(t)) for t in bag)
        )

    def score(rec):
        head = norm(" ".join([rec["title"], rec["project"], *rec["tags"]]))
        every = head | norm(rec["body"])
        hit = {w for w in qwords if has(w, every)}
        in_head = {w for w in hit if has(w, head)}
        raw = sum(idf[w] * (2 if w in in_head else 1) for w in hit)
        return raw, sum(idf[w] for w in hit) / total, len(hit), bool(in_head)

    pool_scores = [score(r)[0] for r in pool]
    mean = sum(pool_scores) / len(pool_scores) if pool_scores else 0.0
    sd = math.sqrt(sum((s - mean) ** 2 for s in pool_scores) / len(pool_scores)) if pool_scores else 0.0
    need_terms = min(min_terms, len(qwords))

    kept = []
    for rec in items:
        raw, coverage, hits, in_head = score(rec)
        if hits < need_terms or coverage < min_coverage:
            continue
        if len(qwords) == 1 and not in_head:
            continue
        if len(pool_scores) >= 3 and sd > 0 and raw < mean + z * sd:
            continue
        kept.append((raw, rec))
    kept.sort(key=lambda pair: -pair[0])
    return [rec for _, rec in kept[:limit]]


def related(store, record_id):
    """Compare local concept vectors with inverse document frequency weights."""
    seed = store.get_memory(record_id)
    if not seed or layer(seed) == "cold":
        return []
    groups = concepts(store.db_path.parent)
    aliases = {word: min(group) for group in groups for word in group}

    def vector(rec):
        words = terms(" ".join([rec["title"], *rec["tags"], rec["body"][:4000]]))
        return {aliases.get(w, w) for w in words}

    pool = [(r, vector(r)) for r in store.list_memories(limit=1000) if layer(r) != "cold"]
    df = Counter(w for _, v in pool for w in v)
    a = vector(seed)
    weights = {w: (1 + math.log((len(pool) + 1) / (df[w] + 1))) ** 2 for w in set(df) | a}

    def mass(v):
        return sum(weights[w] for w in v)

    hits = []
    for rec, b in pool:
        if rec["project"] == seed["project"] or not a & b:
            continue
        score = mass(a & b) / math.sqrt(mass(a) * mass(b))
        hits.append(
            {
                "id": rec["id"],
                "project": rec["project"],
                "title": rec["title"][:90],
                "score": round(score, 3),
                "concepts": sorted(a & b)[:5],
            }
        )
    return sorted(hits, key=lambda h: -h["score"])[:5]


def conflicts(store, title, body, project, kind):
    if kind not in ("rule", "decision"):
        return []
    words = terms(title)
    return [
        r["id"]
        for r in store.list_memories(kind=kind, project=project, limit=1000)
        if r["project"] == project
        and r["body"].strip() != body.strip()
        and (
            fold_tr(r["title"]) == fold_tr(title)
            or len(words & terms(r["title"])) / max(1, len(words | terms(r["title"]))) >= 0.65
        )
    ][:5]


def meter(store, channel, size):
    with store._connect() as con:
        con.execute(
            """INSERT INTO usage_daily VALUES(date('now'), ?, 1, ?)
            ON CONFLICT(day, channel) DO UPDATE SET calls=calls+1, chars=chars+excluded.chars""",
            (channel, size),
        )


def usage(store):
    with store._connect() as con:
        rows = con.execute("""SELECT day, channel, calls, chars, (chars+3)/4 AS rough_tokens
            FROM usage_daily ORDER BY day DESC, channel LIMIT 210""")
        return [dict(r) for r in rows]


def compact(rows, detail=False, budget=1800):
    """Bound the actual JSON with metadata included, even for a single huge match."""
    result = {"count": 0, "results": []}
    for row in rows:
        item = {
            k: str(row[k])[:120]
            for k in ("id", "title", "project", "kind", "layer", "source_client", "updated_at")
            if row.get(k)
        }
        body = row.get("body", row.get("snippet", ""))
        key = "body" if "body" in row else "snippet"
        cap = 2400 if detail else 180
        item[key] = body[-cap:] if row.get("tail") else body[:cap]
        if detail and row.get("full_path"):
            item["full_path"] = row["full_path"][:400]
        result["results"].append(item)
        result["count"] += 1
        while len(json.dumps(result, ensure_ascii=False)) > budget and len(item[key]) > 40:
            item[key] = item[key][:-40]
        if len(json.dumps(result, ensure_ascii=False)) > budget:
            result["results"].pop()
            result["count"] -= 1
            break
    return result
