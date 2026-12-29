"""Deterministic answer verification for money/data answers.

Tough-b/c finding: free-model arithmetic is not trustworthy where a
direct calculation exists (business profit claimed 76,000 vs true
-1,000; break-even 18 vs 42; data total 9,550.50 vs 16,150.50;
quote 4,950+891 called 5,854.50). So for finance / business /
shopping / quote / plain-arithmetic questions whose numbers are all
in the question, JARVIS computes the figures itself (Decimal, no
model) and checks the model's answer against them. A mismatch (or a
missing key figure) replaces the model text with the computed
figures; the model's numbers are never presented unverified.

Also subtask isolation (tough-c): combined prompts contaminate each
other (a Rs 25,000 travel budget leaked into a phone comparison).
Subtasks are split, each is answered with only its own constraints
re-injected, and a budget figure in an answer that the subtask never
stated is treated as a leak and removed.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Sequence, Tuple

# Indian (1,20,000) and western (120,000) grouping, decimals, sign.
_NUM = r"-?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|-?\d+(?:\.\d+)?"
_AMOUNT_RE = re.compile(
    r"(?P<num>" + _NUM + r")\s*(?P<mult>k|lakh|lac|crore)?\b",
    re.IGNORECASE)
logger = logging.getLogger(__name__)

_MULT = {"k": Decimal(1000), "lakh": Decimal(100000),
         "lac": Decimal(100000), "crore": Decimal(10000000)}


def parse_number(raw: str) -> Optional[Decimal]:
    if not isinstance(raw, str) or len(raw) > 40:
        # Huge digit strings are a Decimal DoS / int-string
        # conversion crash, not a money figure.
        return None
    try:
        value = Decimal(raw.replace(",", ""))
    except (InvalidOperation, AttributeError, ValueError):
        return None
    if not value.is_finite():
        return None
    # 1e999 / 1e-999 are finite Decimals whose formatting
    # expands to a thousand-digit string: bound magnitude.
    if value and not -6 <= value.adjusted() <= 18:
        return None
    return value


def _amounts(text: str) -> List[Tuple[Decimal, int, int]]:
    out = []
    if not isinstance(text, str):
        return out
    for m in _AMOUNT_RE.finditer(text[:50000]):
        if len(out) >= 500:
            break
        value = parse_number(m.group("num"))
        if value is None:
            continue
        mult = _MULT.get((m.group("mult") or "").lower())
        if mult:
            value *= mult
        if value and not -6 <= value.adjusted() <= 18:
            continue  # multiplier must not mint an absurd fact
        out.append((value, m.start(), m.end()))
    return out


def numbers_in(text: str) -> List[Decimal]:
    return [v for v, _, _ in _amounts(text)]


def _fmt(value: Decimal) -> str:
    if not isinstance(value, Decimal) or not value.is_finite() \
            or (value and abs(value.adjusted()) > 18):
        return "0"
    if value == value.to_integral_value():
        return f"{int(value):,}"
    return f"{value:,.2f}"


def _labelled(text: str, labels: Sequence[str],
              window: int = 48) -> Optional[Decimal]:
    """First amount near a label: 'profit: 76,000' / '76,000 profit'."""
    low = (text or "").lower()
    best: Optional[Tuple[int, Decimal]] = None
    for label in labels:
        pattern = (re.escape(label) if not label[0].isalnum()
                   else r"\b" + re.escape(label) + r"\b")
        for m in re.finditer(pattern, low):
            for value, start, end in _amounts(text):
                if m.end() <= start <= m.end() + window:
                    dist = start - m.end()
                elif m.start() - window <= end <= m.start():
                    # Prefer a following amount: 'at price 3,500
                    # profit 19,000' claims 19,000, not 3,500.
                    dist = window + (m.start() - end)
                else:
                    continue
                if best is None or dist < best[0]:
                    best = (dist, value)
    return best[1] if best else None


def _labelled_all(text: str, labels: Sequence[str],
                  window: int = 48) -> List[Decimal]:
    """Every distinct labelled claim, not only the nearest:
    'total 1,100. Actually total 9,999' contains a wrong
    claim the first-match check used to wave through."""
    low = (text or "").lower()
    amounts = _amounts(text)
    claimed: List[Decimal] = []
    seen_spans = set()
    for label in labels:
        if not isinstance(label, str) or not label:
            continue
        pattern = (re.escape(label) if not label[0].isalnum()
                   else r"\b" + re.escape(label) + r"\b")
        for m in re.finditer(pattern, low):
            best = None
            for value, start, end in amounts:
                if m.end() <= start <= m.end() + window:
                    dist = start - m.end()
                elif m.start() - window <= end <= m.start():
                    dist = window + (m.start() - end)
                else:
                    continue
                if best is None or dist < best[0]:
                    best = (dist, value, start, end)
            if best is not None \
                    and (best[2], best[3]) not in seen_spans:
                seen_spans.add((best[2], best[3]))
                claimed.append(best[1])
    return claimed


@dataclass
class Solution:
    kind: str
    facts: Dict[str, Decimal]
    key_facts: List[str]
    rendered: str
    # fact -> labels a model might use for it in prose
    labels: Dict[str, Tuple[str, ...]] = field(default_factory=dict)

    def __post_init__(self):
        self.kind = self.kind[:64] if isinstance(self.kind, str) else ""
        facts = {}
        if isinstance(self.facts, dict):
            for k, v in list(self.facts.items())[:64]:
                if isinstance(k, str) and isinstance(v, Decimal) \
                        and v.is_finite() and (not v or -6 <= v.adjusted() <= 18):
                    facts[k[:64]] = v
        self.facts = facts
        self.key_facts = list(dict.fromkeys(
            k for k in self.key_facts[:64]
            if isinstance(k, str) and k in facts)) \
            if isinstance(self.key_facts, (list, tuple)) else []
        self.rendered = self.rendered[:20000] \
            if isinstance(self.rendered, str) else ""
        labels = {}
        if isinstance(self.labels, dict):
            for k, v in list(self.labels.items())[:64]:
                if isinstance(k, str) and isinstance(v, (list, tuple)):
                    labels[k[:64]] = tuple(
                        x[:64] for x in v[:8] if isinstance(x, str) and x)
        self.labels = labels


@dataclass
class Verification:
    text: str
    checked: bool = False
    verified: bool = False
    corrected: bool = False
    kind: str = ""
    facts: Dict[str, Decimal] = field(default_factory=dict)
    mismatches: List[str] = field(default_factory=list)

    def __post_init__(self):
        truncated = isinstance(self.text, str) \
            and len(self.text) > 100000
        self.text = self.text[:100000] if isinstance(self.text, str) else ""
        # Only a real True is verified/checked/corrected. A
        # truncated text is not verified whole, and verified
        # + corrected is contradictory (corrected wins).
        self.checked = self.checked is True
        self.corrected = self.corrected is True
        self.verified = self.verified is True and self.checked \
            and not self.corrected and not truncated
        self.kind = self.kind[:64] if isinstance(self.kind, str) else ""
        self.facts = {k[:64]: v for k, v in list(self.facts.items())[:64]
                      if isinstance(k, str) and isinstance(v, Decimal)
                      and v.is_finite()
                      and (not v or -6 <= v.adjusted() <= 18)} \
            if isinstance(self.facts, dict) else {}
        from friday.secrets_text import redact as _redact
        self.kind = _redact(self.kind[:20000])[:64]
        self.mismatches = list(dict.fromkeys(
            _redact(m[:20000])[:300] for m in self.mismatches[:32]
            if isinstance(m, str))) \
            if isinstance(self.mismatches, (list, tuple)) else []

    def __repr__(self) -> str:
        return (f"Verification(checked={self.checked is True!r}, "
                f"verified={self.verified is True!r}, "
                f"corrected={self.corrected is True!r}, "
                f"text_len={len(self.text) if isinstance(self.text, str) else 0}, "
                f"mismatches="
                f"{len(self.mismatches) if isinstance(self.mismatches, (list, tuple)) else 0})")


# ---------------------------------------------------------------- solvers
def solve_finance(text: str) -> Optional[Solution]:
    low = text.lower()
    if not re.search(r"\b(income|salary|take-home|earn)", low):
        return None
    income = _labelled(text, ("income", "salary", "take-home",
                              "earn", "earns"))
    if income is None or income <= 0:
        return None
    pct_match = re.search(
        r"(\d+(?:\.\d+)?)\s*(?:%|percent)[^.]{0,40}?\b(?:save|"
        r"saving|savings)\b|\b(?:save|saving|savings)\b[^.]{0,40}?"
        r"(\d+(?:\.\d+)?)\s*(?:%|percent)", low)
    save_pct = None
    if pct_match:
        save_pct = parse_number(pct_match.group(1)
                                or pct_match.group(2))
    expenses: List[Tuple[str, Decimal]] = []
    for clause in re.split(r"[,;\n]|\.(?=\s|$)", text):
        clause_low = clause.lower()
        if re.search(r"\b(income|salary|save|saving|savings|"
                     r"budget|left|buffer|percent)\b", clause_low) \
                or "%" in clause:
            continue
        amounts = _amounts(clause)
        if not amounts:
            continue
        value = amounts[-1][0]
        if value == income or value <= 0:
            continue
        label = re.sub(r"[^a-z ]", " ", clause_low[:amounts[-1][1]])
        words = [w for w in label.split() if w not in (
            "expense", "expenses", "spending", "cost", "costs",
            "monthly", "my", "are", "is", "the")]
        label = " ".join(words[-3:]) or "expense"
        expenses.append((label, value))
    if len(expenses) < 2:
        return None
    total_expenses = sum((v for _, v in expenses), Decimal(0))
    left = income - total_expenses
    facts = {"income": income, "total_expenses": total_expenses,
             "left": left}
    lines = [f"- Income: {_fmt(income)}",
             "- Expenses: " + " + ".join(
                 f"{label} {_fmt(v)}" for label, v in expenses)
             + f" = {_fmt(total_expenses)}",
             f"- Left after expenses: {_fmt(left)}"]
    keys = ["total_expenses", "left"]
    if save_pct is not None and not 0 <= save_pct <= 100:
        save_pct = None  # >100% of income is a misparse, not a target
    if save_pct is not None:
        savings = (income * save_pct / Decimal(100)).quantize(
            Decimal("0.01"))
        buffer = left - savings
        facts["savings"] = savings
        facts["buffer"] = buffer
        lines.append(f"- Savings target ({_fmt(save_pct)}% of "
                     f"income): {_fmt(savings)}")
        lines.append(f"- Buffer after savings: {_fmt(buffer)}")
        keys += ["savings", "buffer"]
    return Solution(
        "finance", facts, keys,
        "Computed figures (direct calculation, not model "
        "arithmetic):\n" + "\n".join(lines),
        labels={"total_expenses": ("total expenses", "expenses total",
                                   "total spending"),
                "left": ("left", "remaining", "leftover"),
                "savings": ("savings", "save"),
                "buffer": ("buffer",)})


def solve_business(text: str) -> Optional[Solution]:
    low = text.lower()
    if "break-even" not in low and "breakeven" not in low \
            and not ("profit" in low and "fixed" in low):
        return None
    price_hits = [m for m in re.finditer(
        r"\bprice\b[^0-9]{0,24}(" + _NUM + r")", low)]
    if not price_hits:
        return None
    price = parse_number(price_hits[0].group(1))
    alt_price = None
    if len(price_hits) > 1:
        alt_price = parse_number(price_hits[1].group(1))
    units_match = re.search(
        r"(\d[\d,]*)\s*(?:customers|units|clients|orders|"
        r"subscribers)\b", low)
    variable = _labelled(text, ("variable cost", "cost per customer",
                                "cost per unit", "variable"))
    fixed = _labelled(text, ("fixed costs", "fixed cost", "fixed"))
    if None in (price, variable, fixed) or not units_match:
        return None
    units = parse_number(units_match.group(1))
    if not units or units <= 0 or price <= 0:
        return None
    if variable < 0 or fixed < 0:
        # Negative costs are a misparse, not economics: they
        # produced break-even of -6 customers presented as
        # computed truth. Decline to solve instead.
        return None
    revenue = price * units
    variable_total = variable * units
    contribution = price - variable
    profit = revenue - variable_total - fixed
    facts = {"revenue": revenue, "variable_total": variable_total,
             "contribution_per_customer": contribution,
             "fixed_costs": fixed, "profit": profit}
    lines = [f"- Revenue: {_fmt(price)} x {_fmt(units)} = "
             f"{_fmt(revenue)}",
             f"- Variable costs: {_fmt(variable)} x {_fmt(units)} "
             f"= {_fmt(variable_total)}",
             f"- Fixed costs: {_fmt(fixed)}",
             f"- Contribution per customer: {_fmt(price)} - "
             f"{_fmt(variable)} = {_fmt(contribution)}",
             f"- Profit: {_fmt(revenue)} - {_fmt(variable_total)} "
             f"- {_fmt(fixed)} = {_fmt(profit)} per month"]
    keys = ["revenue", "profit"]
    if contribution > 0:
        exact = fixed / contribution
        ceil_units = Decimal(math.ceil(exact))
        facts["break_even_exact"] = exact.quantize(Decimal("0.01"))
        facts["break_even_customers"] = ceil_units
        lines.append(f"- Break-even: {_fmt(fixed)} / "
                     f"{_fmt(contribution)} = "
                     f"{_fmt(facts['break_even_exact'])} -> "
                     f"{_fmt(ceil_units)} customers")
        keys.append("break_even_customers")
    else:
        lines.append("- Break-even: impossible, contribution per "
                     "customer is not positive")
    if alt_price is not None and alt_price > 0 \
            and alt_price != price:
        alt_profit = (alt_price - variable) * units - fixed
        facts["alt_price_profit"] = alt_profit
        lines.append(f"- At price {_fmt(alt_price)}: profit = "
                     f"{_fmt(alt_profit)} per month")
        keys.append("alt_price_profit")
    return Solution(
        "business", facts, keys,
        "Computed figures (direct calculation, not model "
        "arithmetic):\n" + "\n".join(lines),
        labels={"revenue": ("revenue",),
                "profit": ("profit",),
                "break_even_customers": ("break-even", "breakeven",
                                         "break even"),
                "contribution_per_customer": ("contribution",)})


def solve_shopping(text: str) -> Optional[Solution]:
    low = text.lower()
    if not re.search(r"\b(compare|phone|shopping|buy|option)\b", low):
        return None
    # Global add-ons (case/charger/...), each label counted once.
    addons: Dict[str, Decimal] = {}
    for m in re.finditer(
            r"\b(case|charger|cover|adapter|warranty|accessor\w*)\b"
            r"[^0-9]{0,20}(" + _NUM + r")", low):
        addons.setdefault(m.group(1), parse_number(m.group(2)))
    addon_total = sum((v for v in addons.values() if v), Decimal(0))
    options: Dict[str, dict] = {}
    label_hits = list(re.finditer(
        r"(?i)(?:option|phone|model)?\s*\b([A-C])\b\s*[:\-)]\s*",
        text))
    for i, m in enumerate(label_hits):
        label = m.group(1).upper()
        if label in options:
            continue
        end = label_hits[i + 1].start() if i + 1 < len(label_hits) \
            else len(text)
        segment = text[m.end():end]
        seg_low = segment.lower()
        price = None
        for value, start, amt_end in _amounts(segment):
            tail = seg_low[amt_end:amt_end + 8]
            head = seg_low[max(0, start - 24):start]
            if re.match(r"\s*(mah|gb|tb|mp|hz|inch|w\b)", tail):
                continue
            if re.search(r"(case|charger|cover|adapter|battery|"
                         r"storage|ram)\D*$", head):
                continue
            price = value
            break
        if price is None or price < 100:
            continue
        battery = re.search(r"(\d[\d,]*)\s*mah", seg_low)
        storage = re.search(r"(\d[\d,]*)\s*gb", seg_low)
        options[label] = {
            "price": price,
            "battery": parse_number(battery.group(1))
            if battery else None,
            "storage": parse_number(storage.group(1))
            if storage else None}
    if len(options) < 2:
        return None
    facts: Dict[str, Decimal] = {}
    lines = []
    if addon_total:
        lines.append("- Add-ons included for every option: "
                     + " + ".join(f"{k} {_fmt(v)}"
                                  for k, v in addons.items())
                     + f" = {_fmt(addon_total)}")
    totals = {}
    for label in sorted(options):
        total = options[label]["price"] + addon_total
        totals[label] = total
        facts[f"total_{label}"] = total
        spec = ""
        if options[label]["battery"] or options[label]["storage"]:
            spec = (f" (battery {_fmt(options[label]['battery'])}"
                    f" mAh, storage "
                    f"{_fmt(options[label]['storage'])} GB)")
        lines.append(f"- {label}: {_fmt(options[label]['price'])}"
                     + (f" + {_fmt(addon_total)}" if addon_total
                        else "")
                     + f" = {_fmt(total)} total{spec}")
    cheapest = min(totals, key=lambda k: totals[k])
    lines.append(f"- Cheapest total: {cheapest} at "
                 f"{_fmt(totals[cheapest])}")
    # Objective spec ranking only when it is unambiguous (one option
    # is at least as good on both battery and storage as the next).
    specced = [l for l in sorted(options)
               if options[l]["battery"] and options[l]["storage"]]
    if len(specced) == len(options) and len(specced) >= 2:
        ranked = sorted(specced, key=lambda l: (
            -options[l]["battery"], -options[l]["storage"]))
        monotonic = all(
            options[ranked[i]]["storage"]
            >= options[ranked[i + 1]]["storage"]
            for i in range(len(ranked) - 1))
        if monotonic:
            lines.append("- Battery+storage ranking: "
                         + " > ".join(ranked))
    return Solution(
        "shopping", facts, [f"total_{l}" for l in sorted(options)],
        "Computed figures (direct calculation, not model "
        "arithmetic):\n" + "\n".join(lines),
        labels={f"total_{l}": (f"{l} total", f"total {l}",
                               f"option {l}")
                for l in options})


def solve_quote(text: str) -> Optional[Solution]:
    low = text.lower()
    if not re.search(r"\b(quote|invoice|bill|subtotal)\b", low):
        return None
    if re.search(r"\b(tax|gst|vat)\b[^\d]{0,12}\d+(?:\.\d+)?"
                 r"\s*(?:%|percent\b)", low):
        return None  # percent tax is not a currency amount
    subtotal = _labelled(text, ("subtotal", "sub-total"))
    tax = _labelled(text, ("tax", "gst", "vat"))
    if subtotal is None or tax is None or subtotal < 0 or tax < 0:
        return None  # negative tax / tax percent is not a currency tax
    correct = subtotal + tax
    claimed = _labelled(text, ("total",))
    lines = [f"- Subtotal {_fmt(subtotal)} + tax {_fmt(tax)} = "
             f"{_fmt(correct)}"]
    if claimed is not None and claimed != correct:
        lines.append(f"- The stated total {_fmt(claimed)} is wrong "
                     f"by {_fmt(abs(claimed - correct))}; correct "
                     f"total is {_fmt(correct)}")
    return Solution(
        "quote", {"correct_total": correct}, ["correct_total"],
        "Computed figures (direct calculation, not model "
        "arithmetic):\n" + "\n".join(lines),
        labels={"correct_total": ("correct total", "total")})


def solve_arithmetic(text: str) -> Optional[Solution]:
    if not isinstance(text, str) or len(text) > 20000:
        return None
    low = text.lower()
    # A labelled expiry/birth date ("card expiry 12/28") is a
    # date, not a division: deterministic arithmetic must not
    # swallow dictated personal content as a fraction.
    if re.search(r"\b(expiry|expires|valid thru|date of birth|"
                 r"dob|born|janamdin)\b", low) and re.search(
            r"\d{1,2}\s*/\s*\d{2,4}", text):
        return None
    if not re.search(r"\b(calculate|what is|how much is|compute|"
                     r"percent of|minus|plus)\b", low) \
            and not re.search(r"\d\s*[+\-*/x]\s*\d", text):
        return None
    # Chained percent folds right-to-left; fraction-of multiplies.
    _chain = re.findall(
        r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+", low)
    _tail = re.search(r"(?:%|percent)\s+of\s+(" + _NUM + r")\s*$",
                      low.strip(" ?"))
    if len(_chain) >= 2 and _tail:
        result = parse_number(_tail.group(1))
        if result is None or any(
                parse_number(p) is None for p in _chain):
            return None
        for pct_s in reversed(_chain):
            result = parse_number(pct_s) * result / Decimal(100)
        rendered = " of ".join(
            [f"{p}%" for p in _chain]
            + [_fmt(parse_number(_tail.group(1)))])
        return Solution("arithmetic", {"result": result}, ["result"],
                        f"Computed: {rendered} = {_fmt(result)}",
                        labels={"result": ("result", "equals", "=")})
    _frac = re.search(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)"
                      r"\s+of\s+(" + _NUM + r")", low)
    if _frac and parse_number(_frac.group(2)) \
            and parse_number(_frac.group(1)) is not None \
            and parse_number(_frac.group(3)) is not None:
        result = (parse_number(_frac.group(1))
                  / parse_number(_frac.group(2))
                  * parse_number(_frac.group(3)))
        return Solution(
            "arithmetic", {"result": result}, ["result"],
            f"Computed: {_frac.group(1)}/{_frac.group(2)} of "
            f"{_fmt(parse_number(_frac.group(3)))} = {_fmt(result)}",
            labels={"result": ("result", "equals", "=")})
    pct = re.search(r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+("
                    + _NUM + r")", low)
    if pct:
        _pct_value = parse_number(pct.group(1))
        _base_value = parse_number(pct.group(2))
        if _pct_value is None or _base_value is None:
            return None
        result = (_pct_value * _base_value / Decimal(100))
        rendered = (f"{pct.group(1)}% of "
                    f"{_fmt(_base_value)} = "
                    f"{_fmt(result)}")
        return Solution("arithmetic", {"result": result}, ["result"],
                        "Computed: " + rendered,
                        labels={"result": ("result", "equals", "=")})
    if re.search(r"\b0[xXbBoO][0-9a-fA-F]+|\d[eE][+-]?\d", text):
        return None  # hex/binary/scientific literals are not decimal
    expr = re.sub(r"(?i)\bminus\b", "-", text)
    expr = re.sub(r"(?i)\bplus\b", "+", expr)
    expr = re.sub(r"(?i)\btimes\b", "*", expr)
    expr = re.sub(r"(?i)\bdivided by\b", "/", expr)
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?(?:\s*[+\-*/x]\s*"
                  r"-?\d[\d,]*(?:\.\d+)?)+", expr)
    if not m:
        return None
    # Parentheses/exponents change the value; evaluating the
    # inner fragment as the whole expression fabricates truth.
    _before = expr[:m.start()].rstrip()
    _after = expr[m.end():].lstrip()
    if _before.endswith(("(", "^", "%", "!", "*", "/")) \
            or _after.startswith((")", "^", "**", "%", "!")):
        return None
    # A fragment glued to a larger literal (1e3 + 2, 0x10 + 2)
    # is not the whole expression either.
    if m.start() > 0 and (expr[m.start() - 1].isalnum()
                          or expr[m.start() - 1] in "._"):
        return None
    tokens = re.findall(r"-?\d[\d,]*(?:\.\d+)?|[+\-*/x]", m.group(0))
    # A leading '-' belongs to the first number only.
    values: List[Decimal] = []
    ops: List[str] = []
    for tok in tokens:
        if tok in "+-*/x" and values and len(ops) < len(values):
            ops.append("*" if tok == "x" else tok)
        else:
            values.append(parse_number(tok))
    if len(values) < 2 or len(ops) != len(values) - 1 \
            or any(v is None for v in values):
        return None
    # * and / before + and - (Decimal throughout).
    stack, pending = [values[0]], []
    for op, value in zip(ops, values[1:]):
        if op == "*":
            stack[-1] *= value
        elif op == "/":
            if value == 0:
                return None
            stack[-1] /= value
        else:
            pending.append(op)
            stack.append(value)
    result = stack[0]
    for op, value in zip(pending, stack[1:]):
        result = result + value if op == "+" else result - value
    return Solution(
        "arithmetic", {"result": result}, ["result"],
        f"Computed: {m.group(0).strip()} = {_fmt(result)}",
        labels={"result": ("result", "equals", "=")})


def solve(question: str) -> Optional[Solution]:
    if not isinstance(question, str) or len(question) > 20000:
        return None
    for solver in (solve_business, solve_finance, solve_shopping,
                   solve_quote, solve_arithmetic):
        try:
            solution = solver(question or "")
        except Exception as exc:  # noqa: BLE001 - try next solver
            logger.warning("answer solver %s failed: %s",
                           solver.__name__, type(exc).__name__)
            solution = None
        if solution is not None:
            return solution
    return None


# ---------------------------------------------------------------- verify
def _close(a: Decimal, b: Decimal) -> bool:
    return abs(a - b) <= max(Decimal("0.51"), abs(b) * Decimal("0.001"))


def _budget_leaks(question: str, answer: str) -> List[Decimal]:
    """Budget figures in the answer the question never stated."""
    stated = numbers_in(question)
    leaks = []
    import unicodedata as _ud
    answer = "".join(
        ch for ch in _ud.normalize("NFKC", answer or "")
        if _ud.category(ch) != "Cf")
    hits = list(re.finditer(
        r"(?i)\bbudget\b[^0-9]{0,24}(" + _NUM + r")"
        r"\s*(k|lakh|lac|crore)?\b", answer))
    hits += list(re.finditer(
        r"(?i)(" + _NUM + r")\s*(k|lakh|lac|crore)?\s*"
        r"(?:rupees?|rs\.?)?\s*budget\b", answer))
    for m in hits:
        value = parse_number(m.group(1))
        mult = _MULT.get((m.group(2) or "").lower())
        if value is not None and mult:
            value *= mult
        if value is not None and not any(
                _close(value, s) for s in stated) \
                and not any(_close(value, leak)
                            for leak in leaks):
            leaks.append(value)
    return leaks


def verify_answer(question: str, answer: str) -> Verification:
    """Check a model answer; replace it when its figures are wrong,
    incomplete, or carry a leaked budget from another subtask."""
    if not isinstance(answer, str):
        answer = ""
    truncated = len(answer) > 100000
    answer = answer[:100000]
    if not isinstance(question, str):
        question = ""
    truncated = truncated or len(question) > 20000
    question = question[:20000]
    solution = solve(question)
    leaks = _budget_leaks(question, answer)
    if solution is None:
        if not leaks:
            return Verification(text=answer)
        kept = [s for s in re.split(r"(?<=[.!?])\s+", answer)
                if not any(_fmt(leak) in s or str(int(leak)) in s
                           for leak in leaks)]
        text = " ".join(kept).strip()
        text += ("\n\nNote: no budget was stated for this task, so "
                 "I removed a budget figure that appears to have "
                 "leaked in from another task.")
        return Verification(text=text, checked=True, corrected=True,
                            kind="budget_leak",
                            mismatches=[f"leaked budget {_fmt(leak)}"
                                        for leak in leaks])
    mismatches: List[str] = []
    if truncated:
        mismatches.append("input truncated; figures not verified whole")
    # Each answer number is evidence for one fact: one
    # mention of 25,000 cannot verify two distinct facts
    # that happen to share the value.
    remaining = list(numbers_in(answer))
    for key in solution.key_facts:
        fact = solution.facts[key]
        present = False
        for index, number in enumerate(remaining):
            if _close(number, fact) or (
                    fact < 0 and "loss" in answer.lower()
                    and _close(number, -fact)):
                remaining.pop(index)
                present = True
                break
        if not present:
            mismatches.append(f"{key}={_fmt(fact)} missing/wrong")
    for key, labels in solution.labels.items():
        if key not in solution.facts:
            continue
        for claimed in _labelled_all(answer, labels):
            fact = solution.facts[key]
            # 'loss of 1,000' is profit -1,000, not a mismatch.
            if key == "profit" and fact < 0 \
                    and _close(claimed, -fact) \
                    and "loss" in answer.lower():
                continue
            if key == "profit" \
                    and "alt_price_profit" in solution.facts \
                    and _close(claimed,
                               solution.facts["alt_price_profit"]):
                continue    # claim is about the alternate price
            if key == "break_even_customers" and _close(
                    claimed, solution.facts.get(
                        "break_even_exact", fact)):
                continue
            if not _close(claimed, fact):
                mismatches.append(
                    f"{key}: model said {_fmt(claimed)}, "
                    f"computed {_fmt(fact)}")
    for leak in leaks:
        mismatches.append(f"leaked budget {_fmt(leak)}")
    if not mismatches:
        return Verification(
            text=answer.rstrip()
            + "\n\n(Figures verified by direct calculation.)",
            checked=True, verified=True, kind=solution.kind,
            facts=solution.facts)
    return Verification(
        text=solution.rendered
        + "\n\n(Note: the model's figures did not match a direct "
          "calculation, so I replaced them with the computed "
          "figures above.)",
        checked=True, corrected=True, kind=solution.kind,
        facts=solution.facts, mismatches=mismatches)


# ---------------------------------------------------------- subtask split
_DOMAINS = {
    "travel": r"\b(trip|travel|itinerary|goa|flight|train|hotel|"
              r"vacation|holiday)\b",
    "shopping": r"\b(phone|shopping|compare|charger|buy|purchase|"
                r"laptop|headphones)\b",
    "finance": r"\b(budget|salary|income|expenses|emi|savings|"
               r"finance)\b",
    "business": r"\b(business|break-even|customers|startup|"
                r"revenue)\b",
    "creative": r"\b(film|story|script|poem|song|screenplay)\b",
    "health": r"\b(workout|exercise|routine|diet|fitness|yoga)\b",
    "research": r"\b(research|compare sources|explain|summary of)\b",
}
_ACTION = re.compile(
    r"(?i)\b(remind|send|delete|book now|pay now|order now|"
    r"message|email|call)\b")


def _domain(text: str) -> Optional[str]:
    low = text.lower()
    hits = [(name, len(re.findall(pat, low)))
            for name, pat in _DOMAINS.items()]
    hits = [(n, c) for n, c in hits if c]
    if not hits:
        return None
    return max(hits, key=lambda kv: kv[1])[0]


@dataclass
class Subtask:
    text: str
    domain: Optional[str] = None

    def __post_init__(self):
        self.text = self.text[:20000] if isinstance(self.text, str) else ""
        self.domain = self.domain[:64] \
            if isinstance(self.domain, str) and self.domain else None

    def __repr__(self) -> str:
        return (f"Subtask(domain={self.domain[:64] if isinstance(self.domain, str) and self.domain.isalpha() else None!r}, "
                f"text_len={len(self.text) if isinstance(self.text, str) else 0})")


def split_subtasks(text: str) -> List[Subtask]:
    """Split an explicitly multi-task prompt into isolated subtasks.

    Conservative: explicit markers, or sentence groups whose domains
    clearly differ. Action instructions (remind/send/book) are never
    split away from their task by this layer."""
    if not isinstance(text, str):
        return [Subtask("", None)]
    if not text or len(text) < 80 or len(text) > 20000 \
            or _ACTION.search(text):
        return [Subtask(text, _domain(text or ""))]
    parts = re.split(
        r"(?i)(?=\b(?:also|separately|second task|another task|"
        r"task\s*2|part\s*2)\b)", text)
    # Short parts merge into a neighbour, never drop: dropped
    # text is a subtask nobody answers.
    merged_parts: List[str] = []
    for part in parts:
        part = part.strip(" ,;")
        if not part:
            continue
        if len(part) < 25 and merged_parts:
            merged_parts[-1] = merged_parts[-1] + " " + part
        elif len(part) < 25 and len(parts) > 1:
            merged_parts.append(part)
        else:
            merged_parts.append(part)
    if len(merged_parts) >= 2 and len(merged_parts[0]) < 25:
        merged_parts[1] = merged_parts[0] + " " + merged_parts[1]
        merged_parts = merged_parts[1:]
    parts = merged_parts
    if len(parts) >= 2:
        domains = [_domain(p) for p in parts]
        if len({d for d in domains if d}) >= 2:
            # Bounded provider calls: each subtask is a model
            # call, so an unbounded split burns quota. Excess
            # parts merge into the last subtask, not dropped.
            if len(parts) > 6:
                parts = parts[:5] + [" ".join(parts[5:])]
                domains = domains[:5] + [_domain(parts[-1])]
            return [Subtask(p, d) for p, d in zip(parts, domains)]
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text)
                 if s.strip()]
    groups: List[Tuple[Optional[str], List[str]]] = []
    for sentence in sentences:
        domain = _domain(sentence)
        if groups and (domain is None or domain == groups[-1][0]):
            groups[-1][1].append(sentence)
        else:
            groups.append((domain, [sentence]))
    real = [(d, " ".join(s)) for d, s in groups
            if d and len(" ".join(s)) >= 25]
    # Splitting must account for every sentence: a dropped
    # domainless/short group is text nobody answers, so the
    # conservative outcome is one subtask.
    if len(real) != len(groups):
        return [Subtask(text, _domain(text))]
    if len(real) >= 2 and len({d for d, _ in real}) >= 2:
        if len(real) > 6:
            real = real[:5] + [(real[5][0],
                                " ".join(t for _d, t in real[5:]))]
        return [Subtask(t, d) for d, t in real]
    return [Subtask(text, _domain(text))]


def isolated_prompt(subtask: Subtask) -> str:
    if not isinstance(subtask, Subtask):
        subtask = Subtask("")
    else:
        subtask.__post_init__()
    return (
        "Answer ONLY the subtask below. The constraints stated in "
        "it are the only constraints: do not import budgets, "
        "amounts, dates or preferences from any other task, and if "
        "no budget is stated here, do not invent one.\n\n"
        + subtask.text)
