"""Document structure.

Three sources, best first:
  1. the PDF's own outline (bookmarks)
  2. the printed "Contents" page of the book, matched to where each entry really starts
  3. headings detected from font size / weight / position
Detected headings are nested under printed-contents entries, so a book gets Part > Chapter > Section.

An entry is a dict: {"level": 1.., "title": str, "page": 0-based, "x": float, "y": float}
(x, y in the same unrotated page space as words/annotations).
"""
import json
import os
import re
import time
from collections import Counter, defaultdict

import pymupdf

from . import storage

CACHE_VERSION = 5

NUMBERED = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){0,4})[\.\):]?\s+(?=\S)")
KEYWORD = re.compile(r"^(part|book|volume|section|chapter|unit|lecture|lesson|module|appendix|week|topic)"
                     r"(\s+([0-9]+|[ivxlcdm]+|[a-z]|one|two|three|four|five|six|seven|eight|nine|ten))?\b[\s\.:\-–—]*",
                     re.I)
PART = re.compile(r"^(part|book|volume)\b", re.I)
CHAPTER = re.compile(r"^(chapter|lecture|lesson|unit|module|week)\b", re.I)
CAPTION = re.compile(r"^(figure|fig\.|table|chart|exhibit|listing|plate|image|photo|graph|diagram|source|note)s?\s*"
                     r"[\dA-Z]+[\.\-:]?", re.I)
FRONT_BACK = re.compile(r"^(preface|foreword|introduction|prologue|epilogue|conclusions?|afterword|"
                        r"acknowledg(e)?ments?|notes|index|bibliography|references|glossary|appendix|"
                        r"about the authors?|contents|"
                        r"copyright|dedication|further reading|summary|abstract)\b", re.I)
TOC_TITLES = {"contents", "table of contents", "brief contents", "contents at a glance", "detailed contents",
              "contents in brief", "toc", "المحتويات", "فهرس المحتويات", "الفهرس", "فهرس", "inhalt",
              "inhaltsverzeichnis", "sommaire", "table des matières", "índice", "turinys"}
CONT = re.compile(r"\s*[\(\[]?\b(cont(?:inued|'d|\.)?|ctd)\b[\)\]\.]?\s*$", re.I)
LEADER = re.compile(r"[\s\.·•…_\-–—\ufffd\ue000-\uf8ff]{2,}$|[\ufffd\ue000-\uf8ff]+")
TRAIL_NUM = re.compile(r"^(.*?\S)[\s\.·•…_\-–—]*\b(\d{1,4}|[ivxlcdm]{1,7})\s*$", re.I)


def norm(t):
    t = CONT.sub("", t or "")
    t = t.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    t = re.sub(r"[^\w\s']", " ", t)
    return " ".join(t.split())


ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
WORDNUM = {w: k + 1 for k, w in enumerate("one two three four five six seven eight nine ten".split())}


def _to_int(tok):
    tok = tok.lower()
    if tok.isdigit():
        return int(tok)
    if tok in WORDNUM:
        return WORDNUM[tok]
    if tok and all(c in ROMAN for c in tok):
        total, prev = 0, 0
        for c in reversed(tok):
            v = ROMAN[c]
            total = total - v if v < prev else total + v
            prev = max(prev, v)
        return total
    if len(tok) == 1 and tok.isalpha():
        return tok
    return None


def kwkey(t):
    """'Part II. Heuristics' -> 'part 2', 'Chapter 3: Foo' -> 'chapter 3' (or None)."""
    m = KEYWORD.match((t or "").strip())
    if not m or not m.group(3):
        return None
    n = _to_int(m.group(3))
    return f"{m.group(1).lower()} {n}" if n is not None else None


def core(t):
    """Title without 'Chapter 3', '1.2', 'Part II' prefixes - used for matching."""
    t = (t or "").strip()
    for _ in range(2):
        t2 = KEYWORD.sub("", t, count=1)
        t2 = NUMBERED.sub("", t2, count=1)
        if t2 == t:
            break
        t = t2
    return norm(t)


# ===================================================================== embedded outline
def embedded(doc):
    out = []
    try:
        toc = doc.get_toc(simple=False)
    except Exception:
        return out
    for e in toc:
        lvl, title, page = e[0], (e[1] or "").strip(), e[2] - 1
        if page < 0 or not title:
            continue
        x = y = 0.0
        dest = e[3] if len(e) > 3 and isinstance(e[3], dict) else {}
        to = dest.get("to")
        if to is not None:
            try:
                p = pymupdf.Point(float(to[0]), float(to[1])) * doc[page].derotation_matrix
                x, y = p.x, p.y
            except Exception:
                x = y = 0.0
        out.append({"level": max(1, lvl), "title": " ".join(title.split()), "page": page, "x": x, "y": y})
    return out


# ===================================================================== cache
def _cache_path(path, n):
    d = os.path.join(storage.DATA_DIR, "outlines")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"{storage.path_key(path)}-{n}.json")


def load_cached(path, n):
    try:
        with open(_cache_path(path, n), encoding="utf-8") as f:
            data = json.load(f)
        if data.get("v") == CACHE_VERSION:
            return data["entries"], data.get("source", "headings")
    except (OSError, ValueError, KeyError):
        pass
    return None


def save_cached(path, n, entries, source):
    try:
        with open(_cache_path(path, n), "w", encoding="utf-8") as f:
            json.dump({"v": CACHE_VERSION, "entries": entries, "source": source}, f)
    except OSError:
        pass


# ===================================================================== detector
class HeadingDetector:
    """Scans pages a few at a time (call step() from a timer), then build() returns the outline."""

    FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP

    def __init__(self, pdfdoc):
        self.pd = pdfdoc
        self.n = pdfdoc.page_count
        self.next = 0
        self.sizes = Counter()        # rounded size -> characters
        self.lines = []               # short lines (all pages)
        self.page_first = {}          # page -> y of first real text line
        self.page_nlines = Counter()
        self.source = "headings"
        self.toc_end = -1

    @property
    def progress(self):
        return self.next / max(1, self.n)

    def step(self, budget=0.025):
        t0 = time.time()
        while self.next < self.n and time.time() - t0 < budget:
            self._scan(self.next)
            self.next += 1
        return self.next >= self.n

    def run(self):
        while not self.step(1.0):
            pass
        return self.build()

    # ------------------------------------------------------------------ scanning
    def _scan(self, i):
        try:
            page = self.pd.doc[i]
            data = page.get_text("dict", flags=self.FLAGS)
        except Exception:
            return
        ph = data.get("height") or page.rect.height
        raw = []
        for bn, b in enumerate(data.get("blocks", [])):
            if b.get("type") != 0:
                continue
            blines = b.get("lines", [])
            for ln in blines:
                spans = [s for s in ln.get("spans", []) if s.get("text", "").strip()]
                if not spans:
                    continue
                text = " ".join("".join(ch for ch in "".join(s["text"] for s in spans)
                                        if ch.isprintable() or ch == " ").split())
                if not text:
                    continue
                chars = sum(len(s["text"].strip()) for s in spans)
                dom = max(spans, key=lambda s: len(s["text"].strip()))
                size = round(dom["size"] * 2) / 2
                self.sizes[size] += chars
                bold = all(_isbold(s) for s in spans)
                x0, y0, x1, y1 = ln["bbox"]
                raw.append({"page": i, "block": bn, "nlines": len(blines), "text": text, "size": size,
                            "bold": bold, "x": x0, "x1": x1, "y": y0, "y1": y1,
                            "band": y1 < ph * 0.075 or y0 > ph * 0.925, "margin": False})
        # merge pieces of one visual line (justified text often comes out word by word)
        raw.sort(key=lambda r: (round(r["y"]), r["x"]))
        merged = []
        for r in raw:
            p = merged[-1] if merged else None
            if p and abs(r["y"] - p["y"]) < 2 and r["size"] == p["size"] and -2 <= r["x"] - p["x1"] < 40:
                p["text"] += " " + r["text"]
                p["x1"] = r["x1"]
                p["bold"] = p["bold"] and r["bold"]
                p["nlines"] = max(p["nlines"], r["nlines"])
            else:
                merged.append(dict(r))
        self.page_nlines[i] = len(merged)
        long_seen = False
        for r in sorted(merged, key=lambda r: r["y"]):
            if len(r["text"]) <= 160:
                self.lines.append(r)
            elif not long_seen:  # only needed to know which line opens the page
                long_seen = True
                self.lines.append(dict(r, _long=True))

    # ------------------------------------------------------------------ building
    def build(self):
        if not self.sizes:
            return []
        self.body = self.sizes.most_common(1)[0][0]
        self._mark_margins()
        heads = self._headings()
        toc = self._printed_toc()
        if toc:
            self.source = "contents"
            return self._merge(toc, heads)
        self.source = "headings"
        return heads

    def _mark_margins(self):
        """Running headers/footers: text in the top/bottom band that repeats on several pages."""
        def key(t):
            return re.sub(r"\d+", "#", norm(t))
        cnt = defaultdict(set)
        for L in self.lines:
            if L["band"]:
                cnt[key(L["text"])].add(L["page"])
        for L in self.lines:
            if L["band"]:
                t = L["text"]
                L["margin"] = len(cnt[key(t)]) >= 3 or sum(c.isalpha() for c in t) < 2 or \
                    (L["size"] < self.body * 0.9 and len(t) < 60)
        self.page_first = {}
        for L in sorted(self.lines, key=lambda r: (r["page"], r["y"])):
            if L["margin"] or sum(c.isalpha() for c in L["text"]) < 2:
                continue
            self.page_first.setdefault(L["page"], L["y"])
        self.lines = [L for L in self.lines if not L.get("_long")]

    # ............................................................ printed contents page
    def _printed_toc(self):
        limit = min(self.n, max(12, int(self.n * 0.2)), 60)
        by_page = defaultdict(list)
        for L in self.lines:
            if L["page"] < limit + 15:
                by_page[L["page"]].append(L)
        start = title = None
        for pg in range(limit):
            for L in sorted(by_page.get(pg, []), key=lambda r: r["y"]):
                if norm(L["text"]) in TOC_TITLES:
                    start, title = pg, L
                    break
            if start is not None:
                break
        if start is None:
            return None
        lines = [L for L in by_page[start] if L["y"] > title["y"] + 1 and not L["margin"]]
        if len(lines) < 3:
            return None
        style = Counter((L["size"], L["bold"]) for L in lines).most_common(1)[0][0]
        end = start
        for pg in range(start + 1, min(self.n, start + 25)):
            allp = by_page.get(pg, [])
            pl = [L for L in allp if not L["margin"]]
            if not pl:
                break
            if any(L["band"] and "contents" in norm(L["text"]) for L in allp):  # running header
                lines += pl
                end = pg
                continue
            if self.page_nlines[pg] > len(allp) + 4 or self._prose(pl):
                break  # paragraphs -> the real text starts here
            if any(norm(L["text"]) in TOC_TITLES for L in pl):
                lines += [L for L in pl if norm(L["text"]) not in TOC_TITLES]
                end = pg
                continue
            nums = sum(bool(TRAIL_NUM.match(L["text"])) for L in pl)
            same = sum((L["size"], L["bold"]) == style for L in pl)
            if nums >= len(pl) * 0.4 or same >= len(pl) * 0.6:
                lines += pl
                end = pg
            else:
                break
        lines.sort(key=lambda r: (r["page"], r["y"], r["x"]))
        # page numbers printed as separate pieces on the right: attach them to their entry
        nums = [L for L in lines if re.fullmatch(r"\d{1,4}|[ivxlcdm]{1,7}", L["text"].strip(), re.I)]
        texts = [L for L in lines if L not in nums]
        for nmb in nums:
            row = [L for L in texts if L["page"] == nmb["page"] and L["x1"] <= nmb["x"] + 1
                   and abs((L["y"] + L["y1"]) / 2 - (nmb["y"] + nmb["y1"]) / 2) < max(3, L["size"] * 0.6)]
            if row:
                L = max(row, key=lambda r: r["x1"])
                if "pnum" not in L:
                    L["pnum"] = nmb["text"].strip()
        for L in texts:
            if "pnum" not in L:
                m = TRAIL_NUM.match(L["text"])
                if m and not KEYWORD.fullmatch(L["text"].strip()) and len(m.group(1)) > 1 and \
                        (re.search(r"[\.·…_\ufffd\ue000-\uf8ff]{2,}|\s{2,}", L["text"]) or m.group(2).isdigit()):
                    L["text_wo"], L["pnum"] = m.group(1), m.group(2)
        numbered_toc = sum("pnum" in L for L in texts) >= len(texts) * 0.45

        items = []
        last_in_col = {}
        for L in texts:
            t = L["text"].strip()
            if sum(c.isalpha() for c in t) < 2:
                continue
            printed = None
            if numbered_toc and "pnum" in L:
                t = L.get("text_wo", t)
                printed = int(L["pnum"]) if L["pnum"].isdigit() else None
            t = LEADER.sub("", t).strip()
            if sum(c.isalpha() for c in t) < 2:
                continue
            col = (L["page"], round(L["x"] / 30))
            prev = last_in_col.get(col)
            # wrapped entry: previous line in this column had no page number yet
            if numbered_toc and prev is not None and not prev["done"] \
                    and 0 <= L["y"] - prev["y1"] < L["size"] * 1.3 and L["size"] == prev["size"] \
                    and not NUMBERED.match(t) and not KEYWORD.match(t):
                prev["title"] += " " + t
                prev["printed"] = printed
                prev["done"] = "pnum" in L
                prev["y1"] = L["y1"]
                continue
            if len(t) > 150:
                continue
            it = {"title": t, "printed": printed, "x": L["x"], "size": L["size"], "bold": L["bold"],
                  "page_toc": L["page"], "y1": L["y1"], "done": ("pnum" in L) or not numbered_toc}
            items.append(it)
            last_in_col[col] = it
        if len(items) < 4:
            return None
        self.toc_end = end
        self._toc_levels(items)
        located = self._locate(items, end)
        tops = [it for it in items if it["level"] == min(i["level"] for i in items)]
        tops_found = sum(it["page"] is not None for it in tops)
        if len(located) < 4 or (len(located) < len(items) * 0.5 and tops_found < len(tops) * 0.7):
            return None
        if self.n > 60:  # a real contents spreads over the whole book
            span = (max(e["page"] for e in located) - min(e["page"] for e in located)) / self.n
            if span < 0.4:
                return None
        return located

    @staticmethod
    def _prose(lines):
        """Does this page read like running text rather than a list of titles?"""
        if len(lines) < 6:
            return False
        lens = [len(L["text"]) for L in lines]
        punct = sum(bool(re.search(r"[a-z\)][\.,;:]$", L["text"].rstrip())) for L in lines)
        return sum(lens) / len(lens) > 62 or punct > len(lines) * 0.3

    def _toc_levels(self, items):
        counts = Counter(round(it["x"] / 12) for it in items)
        xs = sorted(x for x in counts if counts[x] >= 3) or sorted(counts)

        def indent(it):
            r = round(it["x"] / 12)
            return min(range(len(xs)), key=lambda k: abs(xs[k] - r))
        n_indent = len(xs)
        has_part = any(PART.match(it["title"]) for it in items)
        hinted = sum(bool(PART.match(it["title"]) or CHAPTER.match(it["title"]) or NUMBERED.match(it["title"]))
                     for it in items)
        # font sizes used by several entries (a lone odd size is ignored)
        sc = Counter(it["size"] for it in items)
        common = sorted((s for s, c in sc.items() if c >= 3), reverse=True)
        tiers = []
        for s in common:
            if not tiers or s < tiers[-1] * 0.92:
                tiers.append(s)

        def size_rank(sz):
            return min(range(len(tiers)), key=lambda k: abs(tiers[k] - sz))
        for it in items:
            t = it["title"]
            m = NUMBERED.match(t)
            if len(tiers) >= 2 and hinted < len(items) * 0.4:
                lvl = size_rank(it["size"]) + 1
                if PART.match(t):
                    lvl = 1
            elif hinted >= len(items) * 0.3 or n_indent <= 1 or n_indent > 5:
                if PART.match(t):
                    lvl = 1
                elif CHAPTER.match(t):
                    lvl = 2 if has_part else 1
                elif m:
                    lvl = m.group(1).count(".") + (2 if has_part else 1)
                elif FRONT_BACK.match(t):
                    lvl = 1
                elif 1 < n_indent <= 5:
                    lvl = indent(it) + 1
                else:
                    lvl = 2 if has_part else 1
            else:
                lvl = indent(it) + 1
            it["level"] = max(1, min(4, lvl))
        # entries numbered the same way are siblings, whatever their indentation ("1." vs "10.")
        groups = defaultdict(list)
        for it in items:
            m = NUMBERED.match(it["title"])
            if PART.match(it["title"]):
                groups["part"].append(it)
            elif CHAPTER.match(it["title"]):
                groups["chapter"].append(it)
            elif m:
                groups[m.group(1).count(".")].append(it)
        for g in groups.values():
            if len(g) >= 3:
                lv = min(Counter(it["level"] for it in g).most_common(2), key=lambda kv: kv[0])[0]
                for it in g:
                    it["level"] = lv

    def _locate(self, items, toc_end):
        """Find the page/position where each contents entry starts in the body."""
        index = defaultdict(list)    # key -> [(page, y, x)]
        prefix = []
        for L in self.lines:
            if L["page"] <= toc_end or L["margin"]:
                continue
            if L["size"] < self.body * 0.95 and not L["bold"]:
                continue
            kk = kwkey(L["text"])
            if kk:
                index["#" + kk].append((L["page"], L["y"], L["x"]))
            c = core(L["text"])
            if len(c) < 2:
                continue
            index[c].append((L["page"], L["y"], L["x"]))
            index[norm(L["text"])].append((L["page"], L["y"], L["x"]))
            prefix.append((L["page"], L["y"], L["x"], c))
        prefix.sort()

        def find(it, lo, hi):
            keys = [k for k in (core(it["title"]), norm(it["title"])) if k]
            kk = kwkey(it["title"])
            out = [c for c in index.get("#" + kk, []) if lo <= c[0] <= hi] if kk else []
            for k in keys:
                out += [c for c in index.get(k, []) if lo <= c[0] <= hi]
            if not out and keys and len(keys[0]) >= 8:
                k = keys[0]
                out = [(p, y, x) for p, y, x, c in prefix
                       if lo <= p <= hi and (c.startswith(k[:40]) or (len(c) >= 8 and k.startswith(c)))]
            return out

        lo_all, hi_all = toc_end + 1, self.n - 1
        numbered = [it for it in items if it.get("printed") is not None]
        off = None
        if len(numbered) >= max(3, len(items) * 0.4):
            votes = Counter()
            for it in numbered:
                for d in {c[0] - (it["printed"] - 1) for c in find(it, lo_all, hi_all)}:
                    votes[d] += 1
            if votes:
                d, cnt = votes.most_common(1)[0]
                if cnt >= 3:
                    off = d
        for it in items:
            it["page"] = None
        if off is not None:
            for it in numbered:
                exp = it["printed"] - 1 + off
                if not lo_all - 1 <= exp <= hi_all:
                    continue
                near = find(it, exp - 1, exp + 2)
                if near:
                    p, y, x = min(near, key=lambda c: (abs(c[0] - exp), c[1]))
                    it["page"], it["y"], it["xpos"] = p, y, x
                else:
                    it["page"], it["y"], it["xpos"] = max(0, exp), 0.0, 0.0
        # entries without (usable) page numbers: search between their located neighbours, in order
        located = [k for k, it in enumerate(items) if it["page"] is not None]
        last = lo_all
        for k, it in enumerate(items):
            if it["page"] is not None:
                last = it["page"]
                continue
            nxt = next((items[j]["page"] for j in located if j > k), hi_all)
            cand = find(it, last, nxt)
            if cand:
                p, y, x = min(cand)
                it["page"], it["y"], it["xpos"] = p, y, x
                last = p
        out = []
        for it in items:
            if it["page"] is None:
                continue
            out.append({"level": it["level"], "title": " ".join(it["title"].split()), "page": it["page"],
                        "x": it.get("xpos", 0.0), "y": it.get("y", 0.0)})
        out.sort(key=lambda e: (e["page"], e["y"]))
        if out:
            m = min(e["level"] for e in out)
            for e in out:
                e["level"] -= m - 1
        return out

    def _merge(self, toc, heads):
        """Nest detected headings under the printed-contents entries."""
        if max(e["level"] for e in toc) >= 3 or len(toc) > self.n * 0.4:
            return toc  # the printed contents is already detailed
        toc_keys = {core(e["title"]) for e in toc} | {norm(e["title"]) for e in toc}
        toc_keys |= {"#" + k for k in (kwkey(e["title"]) for e in toc) if k}
        first = (toc[0]["page"], toc[0]["y"])
        deepest = max(e["level"] for e in toc)
        extra = []
        for h in heads:
            if (h["page"], h["y"]) <= first:
                continue
            if core(h["title"]) in toc_keys or norm(h["title"]) in toc_keys or \
                    ("#" + (kwkey(h["title"]) or "")) in toc_keys:
                continue
            e = dict(h)
            e["sub"] = True
            extra.append(e)
        if not extra:
            return toc
        lv = sorted({e["level"] for e in extra})
        for e in extra:
            e["level"] = min(deepest + 1 + lv.index(e["level"]), deepest + 2)
        allx = toc + extra
        allx.sort(key=lambda e: (e["page"], e["y"], e.get("sub", False)))
        for e in allx:
            e.pop("sub", None)
        return allx

    # ............................................................ font based headings
    def _headings(self):
        body = self.body
        cands = []
        for L in self.lines:
            t = L["text"].strip()
            letters = sum(c.isalpha() for c in t)
            if letters < 2 or letters < len(t) * 0.4 or L["margin"]:
                continue
            if CAPTION.match(t) or norm(t) in TOC_TITLES:
                continue
            big = L["size"] >= body * 1.12 + 0.25
            numbered = bool(NUMBERED.match(t)) or bool(KEYWORD.match(t))
            alone = L["nlines"] <= 3
            bold_head = (L["bold"] and L["size"] >= body * 0.95 and alone and len(t) <= 90
                         and not t.endswith((",", ";")) and not (t.endswith(".") and len(t.split()) > 4))
            if not (big or bold_head or (numbered and L["bold"] and alone and len(t) <= 90)):
                continue
            if L["size"] < body * 0.9 or L["page"] <= self.toc_end:
                continue
            c = dict(L)
            c["big"] = big
            c["numbered"] = numbered
            pf = self.page_first.get(L["page"])
            c["first"] = pf is not None and abs(L["y"] - pf) < 2
            cands.append(c)
        if not cands:
            return []

        # running headers/footers and generic repeated headings
        pages_of = defaultdict(set)
        for c in cands:
            pages_of[norm(c["text"])].add(c["page"])
        rep = {k for k, v in pages_of.items() if len(v) >= max(6, self.n * 0.3)}
        for k, v in pages_of.items():
            ps = sorted(v)
            spread = sum(1 for a, b in zip(ps, ps[1:]) if b - a > 3)
            if len(ps) >= 4 and spread >= 3:     # "How it works...", "Summary", "Exercises" ...
                rep.add(k)
        two = Counter(" ".join(norm(c["text"]).split()[:2]) for c in cands if not c["numbered"])
        generic2 = {k for k, v in two.items() if v >= 6 and len(k.split()) == 2}
        cands = [c for c in cands if norm(c["text"]) not in rep
                 and (c["numbered"] or " ".join(norm(c["text"]).split()[:2]) not in generic2)]

        # multi-line headings
        cands.sort(key=lambda c: (c["page"], c["y"]))
        merged = []
        for c in cands:
            p = merged[-1] if merged else None
            if (p and p["page"] == c["page"] and p["size"] == c["size"] and p["bold"] == c["bold"]
                    and 0 <= c["y"] - p["y1"] < c["size"] * 0.9 and len(p["text"]) + len(c["text"]) < 170):
                p["text"] += " " + c["text"]
                p["y1"] = c["y1"]
                p["numbered"] = p["numbered"] or c["numbered"]
            else:
                merged.append(dict(c))
        cands = [c for c in merged if c["big"] or c["numbered"] or len(c["text"]) <= 70]
        big_c = [c for c in cands if c["big"]]
        bold_only = [c for c in cands if not c["big"]]
        if len(bold_only) > max(40, self.n * 3) or (big_c and len(bold_only) > len(big_c) * 6):
            cands = big_c + [c for c in bold_only if c["numbered"]]
            cands.sort(key=lambda c: (c["page"], c["y"]))
        if not cands:
            return []

        # ---- levels
        numbered_share = sum(bool(NUMBERED.match(c["text"])) for c in cands) / len(cands)
        styles = sorted({(c["size"], c["bold"]) for c in cands}, key=lambda s: (-s[0], not s[1]))
        level_of, lvl, top = {}, 0, None
        for st in styles:  # sizes within ~12% share a level; at the same size, bold ranks above regular
            if top is None or st[0] < top[0] * 0.88 or (top[1] and not st[1]):
                lvl, top = lvl + 1, st
            level_of[st] = lvl
        n_levels = lvl
        entries = []
        for c in cands:
            t = c["text"]
            l_ = level_of[(c["size"], c["bold"])]
            m = NUMBERED.match(t)
            if numbered_share >= 0.4 and m:
                l_ = m.group(1).count(".") + 1
            elif PART.match(t):
                l_ = 1
            entries.append({"level": l_, "title": t, "page": c["page"], "x": c["x"], "y": c["y"],
                            "first": c["first"]})
        # a single heading style: the headings that open a page are the chapters
        if n_levels == 1 and numbered_share < 0.4:
            firsts = sum(e["first"] for e in entries)
            if firsts >= 2 and 0.05 * len(entries) <= firsts <= 0.7 * len(entries):
                for e in entries:
                    e["level"] = 1 if e["first"] else 2

        # collapse repeats (slides with the same title, "...(cont.)")
        out = []
        for e in entries:
            e.pop("first", None)
            if out and norm(out[-1]["title"]) == norm(e["title"]) and e["page"] - out[-1]["page"] <= 12:
                out[-1]["level"] = min(out[-1]["level"], e["level"])
                continue
            out.append(e)
        while len(out) > max(80, self.n * 1.2):
            deepest = max(e["level"] for e in out)
            if deepest == min(e["level"] for e in out):
                break
            out = [e for e in out if e["level"] < deepest]
        if out:
            m = min(e["level"] for e in out)
            for e in out:
                e["level"] = min(4, e["level"] - (m - 1))
        return out


def _isbold(s):
    f = s["font"].lower()
    return bool(s["flags"] & 16) or any(k in f for k in ("bold", "black", "heavy", "semibold", "demi"))
