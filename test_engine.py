import random
import pytest
from engine import calculate_split

N = 100  # kobo per naira


def rule(id, kind, value, priority=1):
    return {"id": id, "rule_type": kind, "value": value, "priority": priority}


EXAMPLE = [rule(1, "percent", 10, 1), rule(2, "fixed", 100_000 * N, 2),
           rule(3, "fixed", 50_000 * N, 3), rule(4, "fixed", 200_000 * N, 4)]


def test_worked_example():
    result = calculate_split(600_000 * N, EXAMPLE)
    assert result["status"] == "successful"
    assert [i["allocated_kobo"] for i in result["items"]] == [
        60_000 * N, 100_000 * N, 50_000 * N, 200_000 * N]
    assert result["remaining_kobo"] == 190_000 * N


def test_shortfall_skips_whole_rules():
    result = calculate_split(150_000 * N, EXAMPLE)
    assert result["status"] == "partially_completed"
    assert [i["status"] for i in result["items"]] == [
        "allocated", "allocated", "skipped", "skipped"]
    assert result["items"][2]["reason"] == "insufficient_funds"
    assert result["items"][2]["available_kobo"] == 35_000 * N
    assert result["remaining_kobo"] == 35_000 * N


def test_percent_uses_original_salary():
    rules = [rule(1, "fixed", 50_000 * N, 1), rule(2, "percent", 10, 2)]
    result = calculate_split(100_000 * N, rules)
    assert result["items"][1]["allocated_kobo"] == 10_000 * N


def test_equal_priority_earlier_rule_first():
    rules = [rule(2, "fixed", 80_000 * N, 1), rule(1, "fixed", 80_000 * N, 1)]
    result = calculate_split(100_000 * N, rules)
    by_id = {i["rule_id"]: i["status"] for i in result["items"]}
    assert by_id == {1: "allocated", 2: "skipped"}


def test_rounding_rounds_down():
    result = calculate_split(10001, [rule(1, "percent", 33)])
    assert result["items"][0]["allocated_kobo"] == 3300


def test_total_never_exceeds_salary():
    rng = random.Random(1)
    for _ in range(500):
        salary = rng.randint(1, 10_000_000)
        rules = [rule(i, rng.choice(["percent", "fixed"]), 0, rng.randint(1, 5))
                 for i in range(1, rng.randint(2, 8))]
        for r in rules:
            r["value"] = (rng.randint(1, 100) if r["rule_type"] == "percent"
                          else rng.randint(1, 5_000_000))
        result = calculate_split(salary, rules)
        assert result["allocated_kobo"] + result["remaining_kobo"] == salary
        assert result["remaining_kobo"] >= 0


def test_no_rules():
    result = calculate_split(1000, [])
    assert result["status"] == "no_rules"
    assert result["remaining_kobo"] == 1000


def test_rejects_bad_input():
    with pytest.raises(ValueError):
        calculate_split(1000.5, [])
    with pytest.raises(ValueError):
        calculate_split(1000, [rule(1, "percent", 101)])