"""Pinpoint check: does "[12, Thm 4.1]" point at something that exists?

For every citation with a pinpoint (\\cite[Thm~4.1]{key}, \\cite[eq.~(8.15)]{key},
\\cite[Sec.~3.2]{key}, ...), the cited work is looked up on arXiv (by an arXiv id
in the bibliography entry, otherwise by its title), the arXiv HTML rendering of
the paper is fetched, and the theorem, equation or section number is looked up
in it. No language model is involved: the check only says whether the number
exists, and whether it is a theorem when you called it a lemma.

It needs the network and is off unless asked for (--pinpoints). Everything
fetched is cached in ~/.cache/aristarkhos, and arXiv is asked at most once
every three seconds.
"""

from __future__ import annotations

import difflib
import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .checks import Obelos
from .source import Source, strip_comment

USER_AGENT = "aristarkhos (+https://github.com/denizerguler/aristarkhos)"
CACHE = Path(os.environ.get("ARISTARKHOS_CACHE", Path.home() / ".cache" / "aristarkhos"))

# ---------------------------------------------------------------- parsing the pinpoint

THEOREM_WORDS = {
    "thm": "theorem", "theorem": "theorem", "theorems": "theorem", "thms": "theorem",
    "lem": "lemma", "lemma": "lemma", "lemmas": "lemma", "lemmata": "lemma",
    "prop": "proposition", "proposition": "proposition", "props": "proposition", "propositions": "proposition",
    "cor": "corollary", "corollary": "corollary", "corollaries": "corollary",
    "def": "definition", "defn": "definition", "definition": "definition", "definitions": "definition",
    "rem": "remark", "remark": "remark", "remarks": "remark",
    "ex": "example", "example": "example", "examples": "example", "exa": "example",
    "conj": "conjecture", "conjecture": "conjecture",
    "claim": "claim", "assumption": "assumption", "hypothesis": "hypothesis",
}
OTHER_WORDS = {
    "eq": "equation", "eqs": "equation", "eqn": "equation", "eqns": "equation",
    "equation": "equation", "equations": "equation",
    "sec": "section", "secs": "section", "section": "section", "sections": "section", "§": "section", "§§": "section",
    "subsec": "section", "subsection": "section", "ch": "section", "chap": "section", "chapter": "section",
    "app": "appendix", "appendix": "appendix", "apps": "appendix", "appendices": "appendix",
    "tab": "table", "table": "table", "tables": "table",
    "fig": "figure", "figure": "figure", "figures": "figure",
    "p": "page", "pp": "page", "page": "page", "pages": "page",
    "footnote": "footnote", "fn": "footnote", "item": "item", "line": "line", "lines": "line",
}
WORDS = {**THEOREM_WORDS, **OTHER_WORDS}
CHECKABLE = set(THEOREM_WORDS.values()) | {"equation", "section", "appendix", "table", "figure"}

WORD_RE = re.compile(r"(§§?|\b[A-Za-z]+)\.?(?=[\s~\\(\dA-Z]|$)")
NUM_RE = re.compile(r"\(?([A-Z]?\d+(?:\.\d+)*[a-z]?|[A-Z](?:\.\d+)*)\)?")
CITE_RE = re.compile(r"\\(?:cite[tp]?|citealp|Cite|parencite|textcite|autocite)\*?"
                     r"((?:\s*\[[^\]]*\])+)\s*\{([^}]*)\}")


@dataclass
class Target:
    kind: str      # theorem, lemma, ..., equation, section, appendix, table, figure
    label: str     # "4.1", "8.15", "B"
    written: str   # how the author wrote it, e.g. "Thm~4.1"


def _clean(s: str) -> str:
    s = s.replace("~", " ").replace("\\,", " ").replace("\\ ", " ")
    s = re.sub(r"\\S\b", "§", s)
    s = re.sub(r"\\(?:text|textup|emph|mathrm)\{([^}]*)\}", r"\1", s)
    s = s.replace("--", "–").replace("---", "–")
    return re.sub(r"\s+", " ", s).strip()


def parse_postnote(note: str) -> list[Target]:
    """'Sec.~3.4, Thm~4.1' -> [section 3.4, theorem 4.1]; ranges give both ends."""
    note = _clean(note)
    out: list[Target] = []
    kind = None
    i = 0
    for m in WORD_RE.finditer(note):
        w = m.group(1).lower()
        if w not in WORDS:
            continue
        # text up to the next kind word belongs to this one
        nxt = None
        for m2 in WORD_RE.finditer(note, m.end()):
            if m2.group(1).lower() in WORDS:
                nxt = m2.start()
                break
        chunk = note[m.end():nxt]
        kind = WORDS[w]
        for n in NUM_RE.finditer(chunk):
            lab = n.group(1)
            if kind not in ("equation",) and n.group(0).startswith("("):
                continue  # "(3.8)" after "Prop. 3.2," without "eq." is ambiguous: skip
            out.append(Target(kind, lab, _clean(note[m.start():m.end()] + " " + n.group(0))))
        i = m.end()
    if not out:
        # a bare "(3.8)" means an equation
        for n in re.finditer(r"\((\d+(?:\.\d+)*[a-z]?)\)", note):
            out.append(Target("equation", n.group(1), n.group(0)))
    return out


# ---------------------------------------------------------------- the bibliography

ARXIV_ID_RE = re.compile(
    r"(?:arxiv[:\s]*|arxiv\.org/(?:abs|pdf)/|eprint\s*=\s*[{\"]\s*)"
    r"((?:\d{4}\.\d{4,5})|(?:[a-z\-]+(?:\.[A-Z]{2})?/\d{7}))(v\d+)?", re.I)


@dataclass
class Ref:
    key: str
    title: str = ""
    authors: str = ""
    arxiv: str | None = None
    version: str | None = None


def _strip_tex(s: str) -> str:
    s = re.sub(r"\\[a-zA-Z]+\*?", " ", s)
    s = re.sub(r"[{}$~\\]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def bibliography(src: Source) -> dict[str, Ref]:
    refs: dict[str, Ref] = {}
    text = src.text
    for m in re.finditer(r"\\bibitem(?:\[[^\]]*\])?\{([^}]*)\}", text):
        end = text.find("\\bibitem", m.end())
        end2 = text.find("\\end{thebibliography}", m.end())
        end = min(x for x in (end, end2, len(text)) if x != -1)
        body = text[m.end():end]
        r = Ref(m.group(1).strip())
        blocks = re.split(r"\\newblock", body)
        r.authors = _strip_tex(blocks[0])
        if len(blocks) > 1:
            r.title = _strip_tex(blocks[1]).rstrip(".")
        else:
            q = re.search(r"``(.+?)''|\\emph\{(.+?)\}|\\textit\{(.+?)\}", body, re.S)
            if q:
                r.title = _strip_tex(next(g for g in q.groups() if g))
        a = ARXIV_ID_RE.search(body)
        if a:
            r.arxiv, r.version = a.group(1), a.group(2)
        refs[r.key] = r
    for m in re.finditer(r"\\(?:bibliography|addbibresource)\{([^}]*)\}", text):
        for name in m.group(1).split(","):
            name = name.strip()
            p = src.root / (name if name.endswith(".bib") else name + ".bib")
            if p.is_file():
                for r in parse_bib(p.read_text(encoding="utf-8", errors="replace")):
                    refs.setdefault(r.key, r)
    return refs


def _bib_field(body: str, name: str) -> str:
    m = re.search(rf"\b{name}\s*=\s*", body, re.I)
    if not m:
        return ""
    i = m.end()
    if i < len(body) and body[i] in "{\"":
        close = "}" if body[i] == "{" else "\""
        depth, j = 0, i
        while j < len(body):
            ch = body[j]
            if close == "}" and ch == "{":
                depth += 1
            elif ch == close and (close == "\"" or depth == 1):
                return body[i + 1:j]
            elif close == "}" and ch == "}":
                depth -= 1
            j += 1
        return body[i + 1:]
    return re.match(r"[^,\n]*", body[i:]).group(0)


def parse_bib(text: str) -> list[Ref]:
    out = []
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", text):
        if m.group(1).lower() in ("string", "preamble", "comment"):
            continue
        end = text.find("\n@", m.end())
        body = text[m.end(): end if end != -1 else len(text)]
        r = Ref(m.group(2), _strip_tex(_bib_field(body, "title")), _strip_tex(_bib_field(body, "author")))
        eprint = _bib_field(body, "eprint") or _bib_field(body, "arxiv")
        a = ARXIV_ID_RE.search("arxiv:" + eprint) if eprint else ARXIV_ID_RE.search(body)
        if a:
            r.arxiv, r.version = a.group(1), a.group(2)
        out.append(r)
    return out


# ---------------------------------------------------------------- arXiv

class Fetcher:
    def __init__(self, offline: bool = False, log=None):
        self.offline = offline
        self.last = 0.0
        self.log = log or (lambda s: None)
        (CACHE / "html").mkdir(parents=True, exist_ok=True)
        self.lookup_path = CACHE / "lookup.json"
        try:
            self.lookups = json.loads(self.lookup_path.read_text())
        except (OSError, json.JSONDecodeError):
            self.lookups = {}
        self.requests = 0

    def _get(self, url: str) -> tuple[int, str]:
        if self.offline:
            return 0, ""
        wait = 3.0 - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.time()
        self.requests += 1
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return r.status, r.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as e:
                if e.code in (429, 503) and attempt < 2:
                    time.sleep(10 * (attempt + 1))
                    continue
                return e.code, ""
            except (urllib.error.URLError, TimeoutError):
                if attempt < 2:
                    time.sleep(5)
                    continue
                return 0, ""
        return 0, ""

    def find(self, ref: Ref) -> tuple[str | None, str]:
        """arXiv id for a reference with no id: search the title, accept a close match."""
        if not ref.title or len(ref.title) < 12:
            return None, "no title"
        k = "t:" + ref.title.lower()
        if k in self.lookups:
            found = self.lookups[k]
            return found, "title search" if found else "not on arXiv (no close title match)"
        words = re.findall(r"[A-Za-z0-9']+", ref.title)
        q = "+AND+".join("ti:" + urllib.parse.quote(w) for w in words if len(w) > 2)[:900]
        code, body = self._get(f"https://export.arxiv.org/api/query?search_query={q}&max_results=5")
        if code != 200:
            return None, f"arXiv search failed ({code})"
        best, score = None, 0.0
        surname = (re.findall(r"[A-Za-z\-]{3,}", ref.authors) or [""])[-1].lower() if ref.authors else ""
        for e in body.split("<entry>")[1:]:
            t = re.search(r"<title>(.*?)</title>", e, re.S)
            i = re.search(r"<id>https?://arxiv\.org/abs/(.+?)(v\d+)?</id>", e)
            if not t or not i:
                continue
            title = html.unescape(" ".join(t.group(1).split()))
            s = difflib.SequenceMatcher(None, _norm(title), _norm(ref.title)).ratio()
            names = " ".join(re.findall(r"<name>(.*?)</name>", e)).lower()
            if ref.authors and not any(n.lower() in names for n in re.findall(r"[A-Za-z\-]{3,}", ref.authors)[:6]):
                s -= 0.2
            if s > score:
                best, score = i.group(1), s
        found = best if score >= 0.9 else None
        self.lookups[k] = found
        self._save()
        return found, "title search" if found else "not on arXiv (no close title match)"

    def html(self, arxiv_id: str, version: str | None) -> tuple[str, str]:
        """(html, source) for the paper; source names what was read."""
        name = arxiv_id.replace("/", "_") + (version or "")
        p = CACHE / "html" / (name + ".html")
        if p.is_file():
            t = p.read_text(encoding="utf-8")
            first, _, rest = t.partition("\n")
            return rest, first
        for url in (f"https://arxiv.org/html/{arxiv_id}{version or ''}",
                    f"https://ar5iv.labs.arxiv.org/html/{arxiv_id}"):
            code, body = self._get(url)
            if code == 200 and "ltx_document" in body:
                label = url.replace("https://", "")
                p.write_text(label + "\n" + body, encoding="utf-8")
                return body, label
        return "", ""

    def _save(self) -> None:
        self.lookup_path.write_text(json.dumps(self.lookups, indent=1))


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


# ---------------------------------------------------------------- what the paper contains

@dataclass
class Index:
    equation: set[str] = field(default_factory=set)
    section: set[str] = field(default_factory=set)
    appendix: set[str] = field(default_factory=set)
    table: set[str] = field(default_factory=set)
    figure: set[str] = field(default_factory=set)
    theorem: dict[str, set[str]] = field(default_factory=dict)  # number -> kinds

    def empty(self) -> bool:
        return not (self.equation or self.section or self.theorem)


TAG_RE = re.compile(r'class="ltx_tag ltx_tag_([a-z]+)[^"]*"[^>]*>(.*?)</span>\s*(?:</span>\s*)*', re.S)


def index(page: str) -> Index:
    ix = Index()
    for kind, inner in TAG_RE.findall(page):
        t = html.unescape(re.sub(r"<[^>]+>", "", inner)).strip().rstrip(".:")
        if kind in ("equation", "equationgroup"):
            for n in re.findall(r"\(([^()]+)\)", t):
                ix.equation.add(n.strip())
        elif kind in ("section", "subsection", "subsubsection", "paragraph", "chapter", "part"):
            n = re.sub(r"^(section|§)\s*", "", t, flags=re.I).strip()
            if n:
                ix.section.add(n)
                if re.match(r"[A-Z](\.|$)", n):
                    ix.appendix.add(n)
        elif kind == "appendix":
            n = re.sub(r"^appendix\s*", "", t, flags=re.I).strip()
            ix.appendix.add(n)
            ix.section.add(n)
        elif kind == "table":
            m = re.search(r"([A-Z]?\d+(?:\.\d+)*)", t)
            if m:
                ix.table.add(m.group(1))
        elif kind == "figure":
            m = re.search(r"([A-Z]?\d+(?:\.\d+)*)", t)
            if m:
                ix.figure.add(m.group(1))
        elif kind in ("theorem", "proposition", "lemma", "corollary", "definition", "remark",
                      "example", "conjecture", "claim", "assumption", "hypothesis", "note", "notation") \
                or re.match(r"[A-Z][a-z]+\s+[A-Z]?\d", t):
            m = re.match(r"([A-Za-z]+)\.?\s+([A-Z]?\d+(?:\.\d+)*[a-z]?)", t)
            if m and m.group(1).lower() in THEOREM_WORDS:
                ix.theorem.setdefault(m.group(2), set()).add(THEOREM_WORDS[m.group(1).lower()])
            elif kind != "note":
                m = re.match(r"([A-Z]?\d+(?:\.\d+)*[a-z]?)$", t)
                if m:
                    ix.theorem.setdefault(m.group(1), set()).add("numbered")
    return ix


# ---------------------------------------------------------------- the check

@dataclass
class PinpointReport:
    obeloi: list[Obelos]
    checked: int
    unchecked: dict[str, str]  # key -> why
    requests: int


def run(src: Source, offline: bool = False, log=None) -> PinpointReport:
    refs = bibliography(src)
    fetch = Fetcher(offline, log)
    obeloi: list[Obelos] = []
    unchecked: dict[str, str] = {}
    checked = 0
    pages: dict[str, tuple[Index, str]] = {}
    text = src.text
    for m in CITE_RE.finditer(text, src.body_start, src.body_end):
        opts = re.findall(r"\[([^\]]*)\]", m.group(1))
        note = opts[-1] if opts else ""
        keys = [k.strip() for k in m.group(2).split(",") if k.strip()]
        targets = [t for t in parse_postnote(note) if t.kind in CHECKABLE]
        if not targets or len(keys) != 1:
            continue
        key = keys[0]
        ref = refs.get(key)
        if ref is None:
            unchecked[key] = "not in the bibliography"
            continue
        arxiv_id, why = (ref.arxiv, "id in bibliography") if ref.arxiv else fetch.find(ref)
        if not arxiv_id:
            unchecked[key] = why
            continue
        pk = arxiv_id + (ref.version or "")
        if pk not in pages:
            page, origin = fetch.html(arxiv_id, ref.version)
            pages[pk] = (index(page) if page else Index(), origin)
        ix, origin = pages[pk]
        if ix.empty():
            unchecked[key] = f"arXiv:{arxiv_id} has no HTML version to read"
            continue
        where = f"arXiv:{arxiv_id}{ref.version or ''}"
        for t in targets:
            checked += 1
            o = _check(t, ix, key, where, m.start())
            if o:
                o.related.append((m.start(), f"read from {origin}"))
                obeloi.append(o)
    return PinpointReport(obeloi, checked, unchecked, fetch.requests)


def _close(label: str, pool: set[str]) -> str:
    near = difflib.get_close_matches(label, sorted(pool), n=3, cutoff=0.6)
    return f" (nearby: {', '.join(near)})" if near else ""


def _check(t: Target, ix: Index, key: str, where: str, pos: int) -> Obelos | None:
    k = f"{key}:{t.written}"
    if t.kind == "equation":
        if t.label in ix.equation:
            return None
        return Obelos("pinpoint", "warn", k, pos,
                      f"[{key}, {t.written}]: {where} has no equation ({t.label}){_close(t.label, ix.equation)}")
    if t.kind in ("section", "appendix", "table", "figure"):
        pool = getattr(ix, t.kind) | (ix.section if t.kind == "appendix" else set())
        if t.label in pool or (t.kind == "section" and t.label in ix.appendix):
            return None
        if t.kind in ("table", "figure") and not pool:
            return None  # the HTML rendering lost its captions: nothing to say
        return Obelos("pinpoint", "warn", k, pos,
                      f"[{key}, {t.written}]: {where} has no {t.kind} {t.label}{_close(t.label, pool)}")
    kinds = ix.theorem.get(t.label)
    if not kinds:
        return Obelos("pinpoint", "warn", k, pos,
                      f"[{key}, {t.written}]: {where} has no {t.kind} {t.label}"
                      f"{_close(t.label, set(ix.theorem))}")
    known = kinds - {"numbered"}
    if known and t.kind not in known:
        kinds = known
        return Obelos("pinpoint", "info", k, pos,
                      f"[{key}, {t.written}]: in {where} number {t.label} is a "
                      f"{' / '.join(sorted(kinds))}, not a {t.kind}")
    return None
