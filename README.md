# Aristarkhos ÷

A notation linter for mathematical LaTeX.

Aristarchus of Samothrace, the chief librarian of Alexandria (2nd c. BC), went
through Homer line by line and put a mark in the margin next to every line he
doubted: the **obelus**, `÷`. His name became a word for a strict critic.

Aristarkhos does the same for the symbols in a paper. It reads your `.tex`
source and puts an obelus next to every place where the notation needs a second
look:

```
$ aristarkhos main.tex --judge claude
Aristarkhos · main.tex · 1844 lines · 989 math regions · 86 symbols

÷ obelos 1  main.tex:254   [spelling-drift]  \dbar is a macro for $\bar{\partial}$ (65×), but $\bar{\partial}$ is also typed out by hand (16×)
÷ obelos 2  main.tex:937   [overload]  $A$ stands for different objects in this paper
      ✎ A is the Beltrami/Kodaira–Spencer field (250, 937, 1121) and also the L_∞ algebra A=Kk⊗L_RW (1430, 1436, 1504).
÷ obelos 3  main.tex:1228  [overload]  $J$ stands for different objects in this paper
      ✎ bare J is the current of eq:Jcurrent at 1228/1246 and also a differential ideal of 𝒜 at 1401–1402.
```

It does **not** check whether your mathematics is right. It checks whether a
reader can tell what each symbol means, and whether you write it the same way
throughout.

## What it checks

Two kinds of obeloi, with different levels of trust.

**Found by the parser alone** (no AI model, always on):

| obelos | meaning |
|---|---|
| `spelling-drift` | one symbol written several ways: a macro and its expansion typed by hand, `\mathrm{pr}` vs `\operatorname{pr}`, `\tilde` vs `\widetilde`, `\phi` vs `\varphi` |
| `glossary-unused` | a symbol in your glossary/notation table never appears in the text |
| `glossary-missing` | symbols you introduce and use often are missing from the glossary |

**Checked against the cited paper** (`--pinpoints`, uses the network, no AI model):

| obelos | meaning |
|---|---|
| `pinpoint` | a citation such as `\cite[Thm~4.1]{key}` or `\cite[eq.~(8.15)]{key}` points at a theorem, equation, section or appendix that does not exist in the cited paper's arXiv version, or at a proposition you called a theorem |

**Found by the parser, confirmed by a judge** (`--judge`, uses a language model):

| obelos | meaning |
|---|---|
| `overload` | the same symbol, written the same way, stands for two different objects (π the number and π a Poisson bivector; ξ worldsheet coordinates and ξ the vector part of a generalized vector) |

The parser also finds *candidates* for `undefined`, `used-before-defined` and
`multiply-defined`. On its own it cannot tell a dummy variable from an
unexplained symbol, so most of these candidates are not real problems. The
judge reads each one in context: it turns the real overloads among them into
`overload` obeloi and drops the rest. What it keeps under the other three names
is less reliable (see below) and is shown only with `--candidates`.

Every obelos points to `file:line`, so you can jump straight to it.

## How well it works

Measured on arXiv papers in differential geometry and mathematical physics
that were never used to tune the tool. The code was frozen (its hash is in
`eval/FROZEN_HASH_v03`) before the papers were chosen; the only change since then is that the less reliable keeps are hidden by default. Each obelos was labelled *real* or
*false* by an independent reviewer (a separate model, following a written rubric
in `eval/RUBRIC.txt`), who read the paper source and did not see the judge's verdicts.

| | real / shown | precision | 95% interval |
|---|---|---|---|
| `spelling-drift`, `glossary-*` | 23 / 23 | 100% | 86–100% |
| `overload` | 17 / 20 | 85% | 64–95% |
| **shown by default** | **40 / 43** | **93%** | **81–98%** |
| judge kept as `undefined` / `used-before-defined` (`--candidates`) | 1 / 5 | 20% | 4–62% |

Held-out set: arXiv 2611.00213, 2609.32553, 2607.15428, 2605.29117 (4 papers).
The judge dropped 216 candidates. In a random sample of 32 of them, 2 were
real problems, so it silently misses about 7 real problems over the four papers.

Read the numbers with care:

- four papers is a small set, and 19 of the 23 spelling drifts come from one of them;
- the labels come from a model, not from the authors. "Real" means "a careful
  reader would want the author to look at this", not "an error";
- earlier versions did worse: the parser alone was right 17% of the time on its
  candidates (v0.1), the first judge 79% overall (v0.2).

## Pinpoint citations

With `--pinpoints`, every citation that names a place in the cited work
(`Thm`, `Lemma`, `Prop.`, `Def.`, `eq.`, `Sec.`, `App.`, `Table`, …) is followed
to arXiv:

1. the bibliography entry (`thebibliography` or `.bib`) gives an arXiv id, or
   its title is searched on arXiv and accepted only if it matches closely;
2. the arXiv HTML rendering of the paper (arxiv.org/html, or ar5iv for older
   papers) is read, and every numbered theorem, equation, section and appendix
   in it is collected;
3. each pinpoint is looked up.

```
÷ obelos 1  main.tex:1483  [pinpoint]  [CoimbraWaldram2014, App. D]: arXiv:1112.3989 has no appendix D
pinpoints: 177 checked, 5 not found; 2 cited works could not be read: …
```

It reads the latest arXiv version unless the entry names one (`arXiv:1112.3989v1`).
A journal version can be numbered differently from the arXiv one, so a missing
number means "check this", not "this is wrong". Works that are not on arXiv,
or have no HTML version, are listed as unchecked. Pages are cached in
`~/.cache/aristarkhos` and arXiv is asked at most once every three seconds.

Checking whether the cited result *says* what you claim is a different
problem; tools such as [bibsleuth](https://github.com/yy/bibsleuth) try that
with a language model. Aristarkhos only checks that the place exists.

## How it works

Aristarkhos is plain Python with no dependencies. The parser uses no AI model. It

1. joins the project into one text, following `\input`, `\include` and `\subfile`
   and removing comments;
2. reads your macros (`\newcommand`, `\DeclareMathOperator`, `\def`) and expands
   them, so `\cL` and `\mathcal L` count as the same symbol;
3. finds every math region (`$…$`, `\(…\)`, `\[…\]`, `equation`, `align`, …) and
   splits it into symbols: a base such as `\mathcal{L}`, `\widetilde{\iota}`,
   `\rho` or `E`, with its sub- and superscripts. Lie group names like `SL(5)`,
   `O(d,d)` and `E_{6(6)}`, representation labels like `\mathbf{10}`, and names like
   "$G$-algebroid" are recognised and kept out of the way;
4. decides where each symbol is *introduced* by reading the surrounding sentence
   the way a mathematician writes it:
   - "Let $X$ be …", "where $X$ is …", "we write $X$ for …", "$X$ denotes …"
   - "a Drinfel'd double $D$", "a diffeomorphism $\phi\colon U\to U'$"
   - `X := …` and `X \coloneqq …`
   - "for $u=U+\omega$" (the summands are introduced) and
     "a decomposition $E=A\oplus Z$"
   - a `definition` environment, and the first column of a glossary table;
5. runs the checks on the resulting symbol table.

The judge (`--judge`) sends each candidate to a language model together with a
few source lines: the flagged line, the places the parser took as
introductions, and uses of the symbol spread over the whole paper. It never
sends the whole paper. The model first asks whether the symbol stands for two
different objects (then the candidate becomes an `overload`), and otherwise
whether the parser's claim holds. Verdicts are cached in
`.aristarkhos-cache.json` next to your main file, so a second run costs nothing.

## Install

```sh
git clone https://github.com/denizerguler/aristarkhos
cd aristarkhos
pip install .            # or: pipx install .
```

or run it without installing: `python3 -m aristarkhos paper.tex`.

Python 3.10 or later.

## Usage

```sh
aristarkhos main.tex                   # parser only: spelling drift and glossary
aristarkhos main.tex --judge claude    # + overloads, judged with Claude Code's `claude` command
aristarkhos main.tex --judge anthropic # the same through the Anthropic API (pip install anthropic, ANTHROPIC_API_KEY)
aristarkhos main.tex --judge claude --candidates    # also the judge's less reliable keeps
aristarkhos main.tex --judge claude --show-dropped  # also everything the judge dropped, with its reason
aristarkhos main.tex --candidates      # all parser candidates, unreviewed
aristarkhos main.tex --pinpoints       # + check cited theorem/equation numbers on arXiv
aristarkhos main.tex --html report.html  # + a report page with every symbol and its uses
aristarkhos main.tex --gcc             # file:line:col: warning: … lines for editors and CI
aristarkhos main.tex -v                # show the related places for every obelos
aristarkhos main.tex --only spelling-drift
aristarkhos main.tex --json            # for editors, scripts and CI
aristarkhos main.tex --glossary md     # a notation table of your paper
aristarkhos main.tex --glossary tex    # the same as a LaTeX longtable to start a glossary from
```

The judge uses `claude-opus-5-5` by default (`--judge-model` to change it).
With `--judge claude` it runs on your Claude Code subscription; a paper of
about 2000 lines takes a few minutes and a few dozen candidate reviews, sent in
batches of 8.

The exit code is 1 when there is at least one warning, so it can run in CI.

### In your editor

`--gcc` prints `file:line:col: warning: …`, the format editors already understand. In VS Code, put this in
`.vscode/tasks.json` and run the task: every obelos appears in the Problems
panel and as a squiggle at its line.

```json
{
  "version": "2.0.0",
  "tasks": [{
    "label": "aristarkhos",
    "type": "shell",
    "command": "aristarkhos main.tex --gcc",
    "problemMatcher": {
      "owner": "aristarkhos",
      "fileLocation": "absolute",
      "pattern": {
        "regexp": "^(.*):(\\d+):(\\d+): (warning|info): (.*)$",
        "file": 1, "line": 2, "column": 3, "severity": 4, "message": 5
      }
    }
  }]
}
```

In Vim, `:set makeprg=aristarkhos\ %\ --gcc` and `:make` fill the quickfix
list; in Emacs, `M-x compile` with the same command.

### Settings

Put a `.aristarkhos.toml` next to your main file:

```toml
[aristarkhos]
ignore = ["\\mathbb{R}", "M", "\\nabla"]  # symbols that need no introduction
min_uses = 3            # uses before an undefined symbol is reported
near_lines = 20         # "used before introduced" ignores smaller gaps
redefine_lines = 40     # introductions closer than this count as one
glossary_min_uses = 15
check_lowercase = false # single lowercase letters (indices, generic elements) are skipped by default
```

Standard notation (`T`, `\Lambda`, `\Gamma`, `\Omega`, `\partial`,
`\mathbb R`, `\mathbb C`, …) is ignored by default.

## Limits

- It reads LaTeX, it does not run it. Unusual macros (with delimited arguments,
  or defined in a `.sty`) are not expanded.
- "Introduced" is decided from the wording of the sentence. The parser alone
  cannot tell a real gap from a dummy variable; that is what the judge is for.
- The judge is a language model: it can be wrong, and it sees only a few lines
  of the paper. Its reason (`✎`) cites line numbers so you can check it.
- With `--judge`, short source excerpts of your paper are sent to the model
  provider. Do not use it on text you may not share.

## Roadmap

- `% aristarkhos: ignore` comments in the source.
- A pre-commit hook.
- More held-out papers, and labels from authors instead of a model.

## License

MIT, see [LICENSE](LICENSE).
