"""The plugin's MCP server: what it tells Claude, who may use it, and what a check returns."""

import asyncio

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from test_doubt import field_id, loaded, truth  # noqa: F401 (loaded is a fixture)

from paper_trail import mcp_server
from paper_trail.agent import SYSTEM, Answer, Number


def test_server_sends_the_agent_rules_and_offers_two_tools():
    server = mcp_server.build_server()
    tools = {t.name for t in asyncio.run(server.list_tools())}
    assert tools == {"check_answer", "open_paper_trail"}
    rules = SYSTEM.split("Rules:")[1][:200]
    assert rules.strip()[:100] in server.instructions and "check_answer" in server.instructions


def test_only_the_finance_login_is_accepted(monkeypatch):
    monkeypatch.setenv("PAPER_TRAIL_DSN", "postgresql://pt_procurement:x@localhost:5434/db")
    with pytest.raises(ToolError, match="finance"):
        mcp_server.connect()
    monkeypatch.delenv("PAPER_TRAIL_DSN")
    with pytest.raises(ToolError, match="not set"):
        mcp_server.connect()


def test_check_reports_bad_citations_and_leads_with_doubt(loaded, generated):  # noqa: F811
    t = truth(generated, "wrong_total")
    number, total = t["fields"]["invoice_number"]["value"], t["fields"]["total"]["value"]
    good = Number(text=total, value=float(total), kind="value",
                  field_ids=[field_id(loaded, number, "total")])  # fmt: skip
    result = mcp_server.check(loaded, "q", Answer(answer=f"{number} total is Rs {total}",
                                                  numbers=[good], question_back=None))  # fmt: skip
    assert result["doubt"] and number in result["doubt"]
    wrong = good.model_copy(update={"value": float(total) + 1})
    result = mcp_server.check(loaded, "q", Answer(answer="Rs 1", numbers=[wrong],
                                                  question_back=None))  # fmt: skip
    assert result["problems"]
