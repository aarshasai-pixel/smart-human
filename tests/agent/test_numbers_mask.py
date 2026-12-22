"""The shared number finder (T6 check 3, T3 cited inputs, T4 numbers_ok) and masking (P13, W2-01 §3.1)."""
from smart_human.agent.core import numbers
from smart_human.agent.core.mask import Masker, leaks


def vals(t):
    return [(n["kind"], n["value"]) for n in numbers.extract(t)]


def test_amounts_counts_and_skips():
    assert ("amount", 22596.0) in vals("2 payments total ₹22,596")
    assert ("count", 2.0) in vals("2 payments total ₹22,596")
    assert vals("16 days") == [("count", 16.0)]
    # IDs, last-4s, dates, months and vehicle numbers are not numbers to trace
    assert vals("₹8,104 …2953 October 2026 UP32…8511") == [("amount", 8104.0)]


def test_found_with_formats():
    n = numbers.extract("₹8,104")[0]
    assert numbers.found(n, numbers.values("Rs.8104.00"))
    p = numbers.extract("36%")[0]
    assert numbers.found(p, [0.36])
    assert numbers.found(numbers.extract("₹2 lakh")[0], numbers.values("2,00,000"))
    assert numbers.found(numbers.extract("₹1.20L")[0], [120394.0])
    assert not numbers.found(numbers.extract("₹2,970")[0], [1285.0, 400.0])


def test_words_and_twice():
    assert ("count", 3.0) in vals("paid three times")
    assert ("count", 2.0) in vals("charged twice")


def test_masking():
    m = Masker(["Ravi Kumar", "Sunita Devi"])
    t = m.text("Rs.2,000 from Ravi Kumar (9876543210) to A/c 123456789012, mail a@b.in, PAN ABCDE1234F")
    assert "Ravi" not in t and "9876543210" not in t and "123456789012" not in t and "a@b.in" not in t and "ABCDE1234F" not in t
    assert "[person" in t and "[phone]" in t and "…9012" in t
    assert not leaks(t)
    assert m.text("ravi kumar") == m.text("Ravi Kumar")
