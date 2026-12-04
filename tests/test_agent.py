"""The analyst agent's setup (no model calls) and the citation checks."""

import claude_agent_sdk
import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, ToolUseBlock

from paper_trail import agent
from paper_trail.agent import Answer, Number, agent_options
from paper_trail.citations import check_answer, uncited_numbers
from paper_trail.load import load_truth


@pytest.fixture
def urls(monkeypatch):
    monkeypatch.setenv("WAREHOUSE_FINANCE_URL", "postgresql://pt_finance:x@localhost/db")
    monkeypatch.setenv("WAREHOUSE_PROCUREMENT_URL", "postgresql://pt_procurement:x@localhost/db")


def test_agent_can_only_use_the_warehouse(urls):
    options = agent_options("procurement", "claude-sonnet-5-5", ".")
    assert options.tools == [] and options.strict_mcp_config and options.setting_sources == []
    assert set(options.mcp_servers) == {"warehouse"}
    assert all(t.startswith("mcp__warehouse__") for t in options.allowed_tools)
    server = options.mcp_servers["warehouse"]
    assert server["env"]["WAREHOUSE_ALLOWED_SCHEMAS"] == "procurement"
    assert "procurement" in options.system_prompt and "core, trail" not in options.system_prompt


def test_ask_returns_the_structured_answer_and_the_sql_it_ran(urls, monkeypatch):
    cited = {"text": "Rs 10.00", "value": 10, "kind": "value", "field_ids": [7]}
    final = {"answer": "Total Rs 10.00.", "numbers": [cited], "question_back": None}

    async def fake_query(prompt, options):
        yield AssistantMessage(
            content=[ToolUseBlock("t1", "mcp__warehouse__run_query", {"query": "SELECT 1"})],
            model="m",
        )
        yield ResultMessage("success", 5, 5, False, 2, "s", total_cost_usd=0.01,
                            usage={"input_tokens": 100, "output_tokens": 20},
                            structured_output=final)  # fmt: skip

    monkeypatch.setattr(claude_agent_sdk, "query", fake_query)
    run = agent.ask("What was the total?", "finance")
    assert run.answer.numbers[0].field_ids == [7]
    assert run.queries == ["SELECT 1"] and run.cost_usd == 0.01 and run.input_tokens == 100


def number(text, value, kind, ids):
    return Number(text=text, value=value, kind=kind, field_ids=ids)


def test_numbers_left_uncited_are_found():
    answer = Answer(
        answer="Invoice SI-8873 (PO-2026-0013, 16/09/2026) in 2026 totals Rs 868,330.14 "
        "across 2 lines and 18% tax.",
        numbers=[number("Rs 868,330.14", 868330.14, "value", [1])],
        question_back=None,
    )
    assert uncited_numbers(answer) == ["2", "18"]


def provenance(conn, column, limit):
    return conn.execute(
        "SELECT field_id, extracted_value::numeric FROM trail.field_provenance"
        " WHERE target_table = 'core.invoices' AND target_column = %s"
        " ORDER BY field_id LIMIT %s",
        [column, limit],
    ).fetchall()


def test_check_answer(conn, generated):
    load_truth(conn, generated)
    totals = provenance(conn, "total", 3)
    (tax_id, tax), *_ = provenance(conn, "sales_tax", 1)
    one, total = totals[0][0], float(sum(v for _, v in totals))

    def answer(*numbers):
        return Answer(answer=" ".join(n.text for n in numbers), numbers=list(numbers),
                      question_back=None)  # fmt: skip

    good = answer(
        number(f"{totals[0][1]:,}", float(totals[0][1]), "value", [one]),
        number(f"Rs {total:,.2f}", total, "sum", [i for i, _ in totals]),
        number("3 invoices", 3, "count", [i for i, _ in totals]),
    )
    assert check_answer(conn, good, "finance") == []

    wrong = answer(number("Rs 5.00", 5, "value", [one]))
    assert "cited fields give" in check_answer(conn, wrong, "finance")[0]
    assert "no field ids" in check_answer(conn, answer(number("7", 7, "other", [])), "finance")[0]

    # A procurement answer cannot rest on a tax field, even if the number is right.
    taxed = answer(number(f"{tax:,}", float(tax), "value", [tax_id]))
    assert check_answer(conn, taxed, "finance") == []
    assert "not in the paper trail for this role" in check_answer(conn, taxed, "procurement")[0]


def test_dates_and_numbers_from_the_question_need_no_citation():
    answer = Answer(
        answer="Invoices from 4 Jul 2026 to Nov 8, 2026 priced more than 2% over the PO: 3.",
        numbers=[number("2%", 2, "value", [])],
        question_back=None,
    )
    question = "Which invoices are priced more than 2% over the PO?"
    assert uncited_numbers(answer, question=question) == ["3"]


def test_one_value_may_be_cited_from_several_documents(conn, generated):
    load_truth(conn, generated)
    price, ids = conn.execute(
        "SELECT extracted_value, array_agg(field_id) FROM trail.field_provenance"
        " WHERE target_column = 'unit_price' GROUP BY 1 HAVING count(*) > 1 LIMIT 1"
    ).fetchone()
    same = Answer(answer=f"Rs {price}", numbers=[number(f"Rs {price}", float(price), "value",
                  ids)], question_back=None)  # fmt: skip
    assert check_answer(conn, same, "finance") == []
