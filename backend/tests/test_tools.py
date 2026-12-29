import pytest

from workbench.tools import MAX_ROWS, ToolFailure, calculate


def test_select_works(tools):
    out = tools["run_sql"].fn(query="SELECT country, COUNT(*) AS n FROM orders GROUP BY country ORDER BY country")
    assert out.splitlines() == ["country | n", "France | 1", "United Kingdom | 2"]


@pytest.mark.parametrize("query", [
    "DELETE FROM orders",
    "UPDATE orders SET country = 'X'",
    "DROP TABLE orders",
    "INSERT INTO products VALUES ('9', 'X')",
    "SELECT 1; DELETE FROM orders",
    "/* select */ DELETE FROM orders",
    "ATTACH DATABASE ':memory:' AS other",
    "PRAGMA writable_schema = 1",
])
def test_writes_and_tricks_are_blocked(tools, query):
    with pytest.raises(ToolFailure):
        tools["run_sql"].fn(query=query)
    assert "United Kingdom | 2" in tools["run_sql"].fn(query="SELECT country, COUNT(*) FROM orders GROUP BY 1")


def test_rows_are_capped(tools):
    out = tools["run_sql"].fn(query="WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 500) SELECT i FROM n")
    assert len(out.splitlines()) == MAX_ROWS + 2 and "only the first" in out


def test_slow_query_is_stopped(tools):
    with pytest.raises(ToolFailure, match="longer than"):
        tools["run_sql"].fn(query="WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT COUNT(*) FROM n")


def test_bad_sql_gives_a_useful_message(tools):
    with pytest.raises(ToolFailure, match="no such column"):
        tools["run_sql"].fn(query="SELECT revenue FROM orders")


def test_search_finds_the_definition(tools):
    out = tools["search_docs"].fn(query="cancellation rate", k=1)
    assert out.startswith("[metrics / Cancellation rate]")


@pytest.mark.parametrize("expr, want", [("(1200 - 950) / 950 * 100", "26.3158"), ("2 ** 10", "1024"),
                                        ("1,234 + 1", "1235"), ("-3 * 4", "-12")])
def test_calculate(expr, want):
    assert calculate(expr) == want


@pytest.mark.parametrize("expr", ["__import__('os').system('ls')", "open('x')", "1 / 0", "9 ** 999", "a + 1"])
def test_calculate_refuses_anything_else(expr):
    with pytest.raises(ToolFailure):
        calculate(expr)
