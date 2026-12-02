"""Find math regions, tokenize them, expand macros and extract symbols."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .macros import Macro

# ---------------------------------------------------------------- regions

MATH_ENVS = {
    "equation", "align", "alignat", "gather", "multline", "flalign",
    "eqnarray", "displaymath", "math", "dmath", "dgroup",
}
VERBATIM_ENVS = {"verbatim", "lstlisting", "minted", "comment", "Verbatim"}
BEGIN_RE = re.compile(r"\\begin\s*\{([A-Za-z]+\*?)\}")


@dataclass
class Region:
    start: int        # first character of the math content
    end: int          # one past the last character of the content
    outer_start: int  # including delimiters
    outer_end: int
    display: bool
    env: str | None = None


def _find_unescaped(text: str, needle: str, i: int, hi: int) -> int:
    while True:
        j = text.find(needle, i, hi)
        if j < 0:
            return -1
        k, n = j - 1, 0
        while k >= 0 and text[k] == "\\":
            n += 1
            k -= 1
        if n % 2 == 0:
            return j
        i = j + 1


def find_regions(text: str, lo: int, hi: int) -> list[Region]:
    out: list[Region] = []
    i = lo
    while i < hi:
        c = text[i]
        if c == "\\":
            nxt = text[i + 1:i + 2]
            if nxt in ("(", "["):
                closer = "\\)" if nxt == "(" else "\\]"
                j = text.find(closer, i + 2, hi)
                if j >= 0:
                    out.append(Region(i + 2, j, i, j + 2, nxt == "["))
                    i = j + 2
                    continue
            elif text.startswith("\\begin", i):
                m = BEGIN_RE.match(text, i)
                if m:
                    env = m.group(1)
                    base = env.rstrip("*")
                    if base in MATH_ENVS or base in VERBATIM_ENVS:
                        end_re = re.compile(r"\\end\s*\{" + re.escape(env) + r"\}")
                        me = end_re.search(text, m.end(), hi)
                        if me:
                            if base in MATH_ENVS:
                                out.append(Region(m.end(), me.start(), i, me.end(), True, env))
                            i = me.end()
                            continue
                    i = m.end()
                    continue
            i += 2
            continue
        if c == "$":
            if text.startswith("$$", i):
                j = _find_unescaped(text, "$$", i + 2, hi)
                if j >= 0:
                    out.append(Region(i + 2, j, i, j + 2, True))
                    i = j + 2
                    continue
            else:
                j = _find_unescaped(text, "$", i + 1, hi)
                if j >= 0:
                    out.append(Region(i + 1, j, i, j + 1, False))
                    i = j + 1
                    continue
        i += 1
    return out


# ---------------------------------------------------------------- tokens

TOKEN_RE = re.compile(
    r"\\([A-Za-z@]+)\*?"   # 1 control word
    r"|\\(.)"              # 2 control symbol
    r"|([{}])"             # 3 braces
    r"|([_^])"             # 4 scripts
    r"|(')"                # 5 prime
    r"|(\s+)"              # 6 space
    r"|(.)",               # 7 anything else
    re.S,
)


@dataclass(slots=True)
class Tok:
    kind: str   # cs, sym, open, close, sub, sup, prime, space, char
    val: str
    pos: int
    via: str | None = None  # macro this token came from


def tokenize(s: str, base: int = 0) -> list[Tok]:
    toks: list[Tok] = []
    for m in TOKEN_RE.finditer(s):
        p = base + m.start()
        if m.group(1) is not None:
            toks.append(Tok("cs", m.group(1), p))
        elif m.group(2) is not None:
            toks.append(Tok("sym", m.group(2), p))
        elif m.group(3) is not None:
            toks.append(Tok("open" if m.group(3) == "{" else "close", m.group(3), p))
        elif m.group(4) is not None:
            toks.append(Tok("sub" if m.group(4) == "_" else "sup", m.group(4), p))
        elif m.group(5) is not None:
            toks.append(Tok("prime", "'", p))
        elif m.group(6) is not None:
            toks.append(Tok("space", " ", p))
        else:
            toks.append(Tok("char", m.group(7), p))
    return toks


def _skip_space(toks: list[Tok], i: int) -> int:
    while i < len(toks) and toks[i].kind == "space":
        i += 1
    return i


def read_arg(toks: list[Tok], i: int) -> tuple[list[Tok], int]:
    """Read one TeX argument: a brace group or a single token."""
    i = _skip_space(toks, i)
    if i >= len(toks):
        return [], i
    if toks[i].kind == "open":
        depth = 0
        for k in range(i, len(toks)):
            if toks[k].kind == "open":
                depth += 1
            elif toks[k].kind == "close":
                depth -= 1
                if depth == 0:
                    return toks[i + 1:k], k + 1
        return toks[i + 1:], len(toks)
    if toks[i].kind == "close":
        return [], i
    return [toks[i]], i + 1


def expand(toks: list[Tok], macros: dict[str, Macro], depth: int = 0) -> list[Tok]:
    if not macros or depth > 8:
        return toks
    out: list[Tok] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        mac = macros.get(t.val) if t.kind == "cs" else None
        if mac is None:
            out.append(t)
            i += 1
            continue
        i += 1
        args: list[list[Tok]] = []
        n = mac.nargs
        if mac.default is not None:
            j = _skip_space(toks, i)
            if j < len(toks) and toks[j].kind == "char" and toks[j].val == "[":
                k = j + 1
                while k < len(toks) and not (toks[k].kind == "char" and toks[k].val == "]"):
                    k += 1
                args.append(toks[j + 1:k])
                i = k + 1
            else:
                args.append(tokenize(mac.default, t.pos))
            n -= 1
        for _ in range(max(n, 0)):
            arg, i = read_arg(toks, i)
            args.append(arg)
        body = tokenize(mac.body, 0)
        sub: list[Tok] = []
        k = 0
        while k < len(body):
            b = body[k]
            if (b.kind == "char" and b.val == "#" and k + 1 < len(body)
                    and body[k + 1].kind == "char" and body[k + 1].val.isdigit()):
                idx = int(body[k + 1].val) - 1
                if 0 <= idx < len(args):
                    sub.extend(args[idx])
                k += 2
                continue
            sub.append(Tok(b.kind, b.val, t.pos, t.val))
            k += 1
        out.extend(expand(sub, macros, depth + 1))
    return out


def tok_text(toks: list[Tok]) -> str:
    parts: list[str] = []
    for idx, t in enumerate(toks):
        if t.kind == "cs":
            parts.append("\\" + t.val)
            k = idx + 1
            while k < len(toks) and toks[k].kind == "space":
                k += 1
            nxt = toks[k] if k < len(toks) else None
            if nxt is not None and nxt.kind == "char" and nxt.val.isalpha():
                parts.append(" ")
        elif t.kind == "sym":
            parts.append("\\" + t.val)
        elif t.kind == "space":
            continue
        else:
            parts.append(t.val)
    return "".join(parts)


# ---------------------------------------------------------------- symbols

GREEK = {
    "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta", "eta",
    "theta", "vartheta", "iota", "kappa", "varkappa", "lambda", "mu", "nu", "xi",
    "pi", "varpi", "rho", "varrho", "sigma", "varsigma", "tau", "upsilon", "phi",
    "varphi", "chi", "psi", "omega", "digamma",
    "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma", "Upsilon", "Phi",
    "Psi", "Omega", "varGamma", "varDelta", "varTheta", "varLambda", "varXi",
    "varPi", "varSigma", "varUpsilon", "varPhi", "varPsi", "varOmega",
}
OTHER_SYMBOLS = {"nabla", "partial", "ell", "hbar", "wp", "Box", "aleph", "imath", "jmath"}
FONTS = {
    "mathcal", "mathbb", "mathfrak", "mathscr", "mathbf", "mathsf", "mathit",
    "boldsymbol", "bm", "mathrm", "mathtt", "mathbfit", "pmb",
}
OPERATOR_CS = {"operatorname"}
ACCENTS = {
    "widetilde", "tilde", "hat", "widehat", "bar", "overline", "vec", "check",
    "widecheck", "dot", "ddot", "underline", "breve", "mathring",
    "overrightarrow", "overleftarrow", "acute", "grave",
}
ACCENT_FAMILY = {"tilde": "widetilde", "hat": "widehat", "bar": "overline", "check": "widecheck"}
# Commands whose arguments are not mathematical symbols: name -> number of args.
SKIP_ARGS = {
    "label": 1, "tag": 1, "eqref": 1, "ref": 1, "cref": 1, "Cref": 1, "cite": 1,
    "text": 1, "textrm": 1, "textsf": 1, "textbf": 1, "textit": 1, "texttt": 1,
    "textnormal": 1, "emph": 1, "mbox": 1, "hbox": 1, "intertext": 1,
    "shortintertext": 1, "hspace": 1, "vspace": 1, "phantom": 1, "hphantom": 1,
    "vphantom": 1, "begin": 1, "end": 1, "color": 1, "textcolor": 1,
    "footnote": 1, "url": 1, "href": 2, "texorpdfstring": 2, "ensuremath": 0,
    "stackrel": 1, "overset": 1, "underset": 1,
}
RELATIONS_CS = {
    "in", "to", "subset", "subseteq", "supset", "coloneqq", "mapsto", "cong",
    "simeq", "leq", "geq", "neq", "ne", "colon", "rightarrow", "longrightarrow",
    "equiv", "approx", "le", "ge", "notin", "longmapsto", "hookrightarrow",
}
DEF_CS = {"coloneqq", "eqqcolon", "defeq", "triangleq"}


@dataclass
class Occ:
    key: str            # canonical base, e.g. "\\mathcal{L}", "\\rho", "op:pr"
    display: str        # as written, with sub/superscripts
    kind: str           # "symbol" or "operator"
    pos: int
    via: str | None = None
    family: str = ""    # key with accent spellings normalised (\tilde -> \widetilde)
    before_rel: bool = True
    math_def: bool = False   # left-hand side of :=
    region: int = -1
    attrs: dict = field(default_factory=dict)


def parse_symbols(toks: list[Tok]) -> list[Occ]:
    return parse_region(toks)[0]


def parse_region(toks: list[Tok]) -> tuple[list[Occ], int | None]:
    """Symbols of a region and the offset of its first relation (=, \\in, ...)."""
    out: list[Occ] = []
    p = _Parser(toks, out)
    p.run()
    return out, p.rel_pos


KNOWN_GROUPS = {
    "SL", "GL", "SO", "SU", "Sp", "USp", "Spin", "Pin", "PSL", "PGL", "PSU",
    "PSO", "SpO", "SE", "ISO", "O", "U",
}
EXCEPTIONAL_RE = re.compile(r"^_\{?\w+\(\w+\)\}?$")  # E_{6(6)}, E_{d(d)}


class _Parser:
    def __init__(self, toks: list[Tok], out: list[Occ]):
        self.toks = toks
        self.out = out
        self.seen_rel = False
        self.paren_heads: list[int] = []
        self.last_closed_head: int | None = None
        self.prev_sig: Tok | None = None
        self.rel_pos: int | None = None

    def _rel(self, pos: int) -> None:
        if not self.seen_rel:
            self.seen_rel = True
            self.rel_pos = pos

    def run(self) -> None:
        toks = self.toks
        i = 0
        while i < len(toks):
            t = toks[i]
            k = t.kind
            if k == "space" or k == "open" or k == "close":
                i += 1
                continue
            if k == "cs":
                i = self._cs(i)
            elif k == "char":
                i = self._char(i)
            elif k in ("sub", "sup"):
                _, i = read_arg(toks, i + 1)  # script on a bracket or parenthesis
            else:
                i += 1
            self.prev_sig = t

    # -- helpers
    def _base(self, i: int) -> tuple[str, str, str, str, int] | None:
        """Parse a symbol base at i: (key, display, kind, family, next index)."""
        toks = self.toks
        i = _skip_space(toks, i)
        if i >= len(toks):
            return None
        t = toks[i]
        if t.kind == "char" and t.val.isalpha() and t.val.isascii():
            return t.val, t.val, "symbol", t.val, i + 1
        if t.kind != "cs":
            return None
        name = t.val
        if name in GREEK or name in OTHER_SYMBOLS:
            return "\\" + name, "\\" + name, "symbol", "\\" + name, i + 1
        if name in FONTS or name in OPERATOR_CS:
            arg, j = read_arg(toks, i + 1)
            inner = tok_text(arg)
            letters = inner.replace(" ", "")
            if not any(ch.isalpha() for ch in letters):
                return None  # \\mathbf{10}: a representation label, not a symbol
            if name in OPERATOR_CS or (len(letters) > 1 and letters.isalpha()):
                return "op:" + letters, f"\\{name}{{{inner}}}", "operator", "op:" + letters, j
            key = f"\\{name}{{{inner}}}"
            return key, key, "symbol", key, j
        if name in ACCENTS:
            arg, j = read_arg(toks, i + 1)
            inner_occs = parse_symbols(arg)
            if not inner_occs:
                return None  # \\bar{\\mathbf 3}, \\bar\\otimes
            if len(inner_occs) == 1:  # \\check{V_j}: the accent is on V
                ik, ifam = inner_occs[0].key, inner_occs[0].family
            else:
                ik = ifam = tok_text(arg)
            key = f"\\{name}{{{ik}}}"
            fam = f"\\{ACCENT_FAMILY.get(name, name)}{{{ifam}}}"
            return key, key, "symbol", fam, j
        return None

    def _scripts(self, i: int) -> tuple[str, int]:
        toks = self.toks
        deco = ""
        while True:
            j = _skip_space(toks, i)
            if j >= len(toks):
                return deco, j
            t = toks[j]
            if t.kind in ("sub", "sup"):
                arg, i = read_arg(toks, j + 1)
                txt = tok_text(arg)
                deco += t.val + (txt if len(txt) == 1 else "{" + txt + "}")
            elif t.kind == "prime":
                deco += "'"
                i = j + 1
            else:
                return deco, i

    def _emit(self, i: int) -> int:
        b = self._base(i)
        if b is None:
            return i + 1
        key, disp, kind, fam, j = b
        deco, j = self._scripts(j)
        via = self.toks[i].via
        if key == "C" and deco.replace("{", "").startswith("^\\infty"):
            key = fam = "op:C^\\infty"  # smooth functions
            kind = "operator"
        if key in ("E", "F", "G") and EXCEPTIONAL_RE.match(deco):
            key = fam = "op:" + key + deco
            kind = "operator"
        self.out.append(Occ(key, disp + deco, kind, self.toks[i].pos, via, fam,
                            before_rel=not self.seen_rel))
        return j

    def _mark_def(self) -> None:
        idx = None
        if self.prev_sig is not None and self.prev_sig.kind == "char" and self.prev_sig.val == ")":
            idx = self.last_closed_head
        elif self.out:
            idx = len(self.out) - 1
        if idx is not None and 0 <= idx < len(self.out):
            self.out[idx].math_def = True

    # -- token handlers
    def _cs(self, i: int) -> int:
        t = self.toks[i]
        name = t.val
        if name in SKIP_ARGS:
            j = i + 1
            for _ in range(SKIP_ARGS[name]):
                j = _skip_space(self.toks, j)
                if name == "cite" and j < len(self.toks) and self.toks[j].val == "[":
                    while j < len(self.toks) and self.toks[j].val != "]":
                        j += 1
                    j += 1
                _, j = read_arg(self.toks, j)
            return j
        if name in DEF_CS:
            if name != "eqqcolon":
                self._mark_def()
            self._rel(t.pos)
            return i + 1
        if name in RELATIONS_CS:
            self._rel(t.pos)
            return i + 1
        if name in GREEK or name in OTHER_SYMBOLS or name in FONTS or name in OPERATOR_CS or name in ACCENTS:
            return self._emit(i)
        return i + 1

    def _group_name(self, i: int) -> int | None:
        """SL(5), GL(d+1), O(d,d), Spin(5,5): a Lie group name, not a product of letters."""
        toks = self.toks
        j = i
        while (j < len(toks) and toks[j].kind == "char" and toks[j].val.isalpha()
               and toks[j].val.isascii() and (j == i or toks[j].pos == toks[j - 1].pos + 1)):
            j += 1
        name = "".join(t.val for t in toks[i:j])
        if name not in KNOWN_GROUPS or j >= len(toks) or toks[j].val != "(":
            return None
        if len(name) == 1:  # O(d,d), U(1) but not U(x) for a section U
            k = j + 1
            inside = []
            while k < len(toks) and toks[k].val != ")":
                inside.append(toks[k].val)
                k += 1
            if not ("," in inside or (inside and inside[0].isdigit())):
                return None
        self.out.append(Occ("op:" + name, name, "operator", toks[i].pos, toks[i].via,
                            "op:" + name, before_rel=not self.seen_rel))
        depth = 0  # skip the group's argument: the d in O(d,d) is not a use of d
        for k in range(j, len(toks)):
            if toks[k].val == "(":
                depth += 1
            elif toks[k].val == ")":
                depth -= 1
                if depth == 0:
                    return k + 1
        return j

    def _char(self, i: int) -> int:
        t = self.toks[i]
        v = t.val
        if v.isalpha() and v.isascii():
            g = self._group_name(i)
            if g is not None:
                return g
            return self._emit(i)
        if v == "(":
            self.paren_heads.append(len(self.out) - 1)
        elif v == ")":
            self.last_closed_head = self.paren_heads.pop() if self.paren_heads else None
        elif v == ":":
            j = _skip_space(self.toks, i + 1)
            while j < len(self.toks) and self.toks[j].kind == "close":
                j = _skip_space(self.toks, j + 1)
            if j < len(self.toks) and self.toks[j].kind == "char" and self.toks[j].val == "=":
                self._mark_def()
                self._rel(t.pos)
                return j + 1
            self._rel(t.pos)
        elif v in "=<>":
            self._rel(t.pos)
        return i + 1
