"""Indian-system number formatting for read-backs: 420000 -> "4,20,000", "four lakh twenty
thousand rupees"."""

from __future__ import annotations

_ONES = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_TENS = ["_", "_", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def _below_hundred(n: int) -> str:
    if n < 20:
        return _ONES[n]
    tens, ones = divmod(n, 10)
    return _TENS[tens] + (f"-{_ONES[ones]}" if ones else "")


def _below_thousand(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    parts = []
    if hundreds:
        parts.append(f"{_ONES[hundreds]} hundred")
    if rest:
        parts.append(_below_hundred(rest))
    return " ".join(parts)


def number_in_words(n: int) -> str:
    if n < 0:
        raise ValueError("negative amounts are not read back")
    if n == 0:
        return "zero"
    parts = []
    for size, label in ((10**7, "crore"), (10**5, "lakh"), (10**3, "thousand")):
        count, n = divmod(n, size)
        if count:
            parts.append(
                f"{number_in_words(count) if count >= 1000 else _below_thousand(count)} {label}"
            )
    if n:
        parts.append(_below_thousand(n))
    return " ".join(parts)


def rupees_in_words(n: int) -> str:
    return f"{number_in_words(n)} {'rupee' if n == 1 else 'rupees'}"


def format_inr(n: int) -> str:
    """Indian digit grouping: 12345678 -> 1,23,45,678."""
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups + [tail])
