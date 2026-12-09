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


def say(text, *numbers, question_back=None):
    return Answer(answer=text, numbers=list(numbers), question_back=question_back)


def test_citing_a_small_number_does_not_cover_a_bigger_one():
    three = number("3", 3, "count", [1, 2, 3])
    assert uncited_numbers(say("3 invoices total Rs 3,000", three)) == ["3,000"]


def test_amounts_that_look_like_years_or_dates_are_still_checked():
    assert uncited_numbers(say("We received 2000 cartons and paid Rs 1950")) == ["2000", "1950"]
    assert uncited_numbers(say("12 Marketing items")) == ["12"]
    assert uncited_numbers(say("Invoices in 2026, from November 2026 to 4 Jul 2026")) == []


def test_lakh_style_amounts_are_checked():
    assert uncited_numbers(say("Total Rs 8,68,330.14 across lines")) == ["8,68,330.14"]


def test_numbers_in_a_question_back_must_be_cited_too():
    back = say("Which period?", question_back="Do you mean the last 30 days?")
    assert uncited_numbers(back) == ["30"]


def test_a_made_up_number_is_not_excused_by_a_digit_inside_the_question(conn):
    made_up = say("3 tax lines.", number("3", 3, "count", []))
    problems = check_answer(conn, made_up, "finance", "How much tax was on invoice SI-8873?")
    assert problems == ["3: no field ids"]


def test_a_visitor_key_goes_to_the_agent_and_nothing_else_does(monkeypatch):
    from paper_trail.agent import agent_options

    monkeypatch.setenv("WAREHOUSE_FINANCE_URL", "postgresql://pt_finance:x@localhost/db")
    assert agent_options("finance", "m", ".", "sk-ant-k").env == {"ANTHROPIC_API_KEY": "sk-ant-k"}
    assert agent_options("finance", "m", ".").env == {}


def test_an_openrouter_key_sends_every_model_call_to_openrouter():
    from paper_trail.agent import model_env

    env = model_env("google/gemma:free", "sk-or-k", "https://openrouter.ai/api")
    assert env["ANTHROPIC_BASE_URL"] == "https://openrouter.ai/api"
    assert env["ANTHROPIC_AUTH_TOKEN"] == "sk-or-k" and env["ANTHROPIC_API_KEY"] == ""
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "google/gemma:free"
