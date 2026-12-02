import unittest
from pathlib import Path

from aristarkhos.analyze import analyze
from aristarkhos.checks import Config, run_checks
from aristarkhos.mathscan import expand, parse_symbols, tokenize
from aristarkhos.macros import parse_macros
from aristarkhos.source import load, strip_comment

FIX = Path(__file__).parent / "fixtures" / "sample.tex"


def keys(tex, macros=None):
    toks = expand(tokenize(tex), macros or {})
    return [o.key for o in parse_symbols(toks)]


class Parsing(unittest.TestCase):
    def test_comment(self):
        self.assertEqual(strip_comment(r"50\% off % note"), r"50\% off ")

    def test_fonts_accents_scripts(self):
        self.assertEqual(keys(r"\widetilde{\mathcal L}_\omega V"), [r"\widetilde{\mathcal{L}}", "V"])
        self.assertEqual(keys(r"\mathbb R^+ \oplus T^*M"), [r"\mathbb{R}", "T", "M"])

    def test_scripts_are_not_symbols(self):
        self.assertEqual(keys(r"[\theta,\cdot]_{\rm SN}"), [r"\theta"])

    def test_group_names(self):
        self.assertEqual(keys(r"SL(5)\times O(d,d)\times E_{6(6)}"), ["op:SL", "op:O", "op:E_{6(6)}"])
        self.assertEqual(keys(r"U(x)"), ["U", "x"])  # a section, not the unitary group

    def test_rep_labels(self):
        self.assertEqual(keys(r"\mathbf{10}\oplus\bar{\mathbf 5}"), [])

    def test_macros(self):
        m = parse_macros(r"\newcommand{\cL}{\mathcal L}\newcommand\dd[1]{d#1}\DeclareMathOperator{\pr}{pr}")
        self.assertEqual(keys(r"\cL_X \pr \dd{x}", m), [r"\mathcal{L}", "op:pr", "d", "x"])

    def test_single_symbol_macros(self):
        from aristarkhos.checks import _single_symbol_macro
        m = parse_macros(r"\newcommand{\g}{\mathfrak g}\newcommand{\E}{\textit{\tiny E}}"
                         r"\newcommand{\gp}[2]{\eta(#1,#2)}\newcommand{\gE}{\mathfrak g_E}")
        self.assertEqual({k for k, v in m.items() if _single_symbol_macro(v)}, {"g"})

    def test_coloneqq_marks_lhs(self):
        occs = parse_symbols(tokenize(r"f(x):=x^2,\ H_{A|Z}\coloneqq P"))
        self.assertEqual([o.key for o in occs if o.math_def], ["f", "H"])


class Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = analyze(load(FIX))
        cls.ob = run_checks(cls.a, Config(redefine_lines=1))

    def codes(self, code):
        return {o.key for o in self.ob if o.code == code}

    def test_includes_glossary(self):
        self.assertIsNotNone(self.a.glossary_span)

    def test_undefined(self):
        u = self.codes("undefined")
        self.assertIn(r"\Xi", u)
        self.assertIn(r"\Theta", u)
        self.assertNotIn("G", u)          # $G$-algebroid is a name
        self.assertNotIn(r"\sigma", u)    # component of u = U + sigma_3
        self.assertNotIn(r"\nabla", u)    # "let \nabla be"

    def test_used_before_defined(self):
        self.assertIn(r"\Phi", self.codes("used-before-defined"))

    def test_multiply_defined(self):
        self.assertIn("M", self.codes("multiply-defined"))

    def test_glossary_unused(self):
        self.assertEqual(self.codes("glossary-unused"), {r"\Upsilon"})

    def test_drift(self):
        msgs = " ".join(o.message for o in self.ob if o.code == "spelling-drift")
        self.assertNotIn(r"\varphi", msgs)  # \phi vs \varphi is not reported (measured 0/6)
        self.assertIn(r"\cL is a macro", msgs)
        self.assertIn("operator pr", msgs)


if __name__ == "__main__":
    unittest.main()
