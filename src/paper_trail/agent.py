"""The analyst agent: answers questions about the warehouse and cites every number.

It runs on the Claude Agent SDK with one tool source, safe-warehouse-mcp, logged in as
a read-only role (warehouse.server_config). It has no other tools: no shell, no files,
no web. Its final reply is an Answer, a JSON object in which every number lists the
trail.field_provenance rows it rests on, so citations.check_answer can test it and the
viewer can open each number's page and box.
"""

import asyncio
import tempfile
import time
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from paper_trail import settings
from paper_trail.warehouse import ROLES, server_config

TOOLS = ["list_tables", "describe_table", "explain_query", "run_query"]


class Number(BaseModel):
    text: str = Field(description="the number exactly as written in answer, e.g. 'Rs 868,330.14'")
    value: float = Field(description="the number as a plain value, e.g. 868330.14")
    kind: Literal["value", "sum", "count", "other"] = Field(
        description="value: one field. sum: the sum of the cited fields. count: how many "
        "rows, citing one field per counted row. other: anything else (a difference, an "
        "average); cite every field used."
    )
    field_ids: list[int] = Field(description="trail.field_provenance field_id values")


class Answer(BaseModel):
    answer: str = Field(description="the answer in plain words, for a finance team")
    numbers: list[Number] = Field(description="every number that appears in answer")
    question_back: str | None = Field(
        description="if the question is unclear: one short question to ask instead, else null"
    )


SYSTEM = """You answer questions from Ravi Distribution's finance and procurement teams about \
supplier invoices, purchase orders (POs) and goods received notes (GRNs). Amounts are in \
Pakistani rupees (Rs). You can read the warehouse only through the warehouse tools, as the \
{role} role, which can read the schemas: {schemas}. Start with list_tables and describe_table.

Every value read from a document has a row in field_provenance: field_id, document_id, page, \
the box (x0, y0, x1, y1), source_text, extracted_value, confidence, and where the value went: \
target_table (always named 'core.<table>', e.g. 'core.invoices'), target_row_id (that row's \
id, e.g. invoice_id) and target_column (e.g. 'total'). Join to it to get the field_id of any \
number you use, for example:
  SELECT i.invoice_number, i.total, p.field_id FROM invoices i JOIN field_provenance p
    ON p.target_table = 'core.invoices' AND p.target_row_id = i.invoice_id
   AND p.target_column = 'total'

Rules:
- Every number in your answer goes in numbers with the field_ids it rests on, including \
counts in passing ("4 invoices") and numbers in a question back or a refusal. If you cannot \
cite a number, leave it out. A sum cites every field summed. A count cites one field per \
counted row (e.g. each invoice's invoice_number). Ids and document numbers \
(invoice_id, SI-8873, GRN-2026-0010) are names, not numbers: never put them in numbers. \
A number repeated from the question (a threshold such as "more than 2%") is not from the \
data: never put it in numbers.
- Only state numbers that came from your queries. Never estimate or round silently.
- Do all arithmetic (sums, differences, percentages) in SQL, never in your head, and copy \
the result exactly as the query returned it.
- If the question can be read more than one way (which period, which supplier, which amount), \
do not guess: put one short question in question_back, and keep answer to what you need. \
Do not pick one reading and answer it ("I assumed you meant invoice totals: Rs X"): ask first. \
Offer choices in words, not numbers ("the largest few", not "the top 10"), and do not \
number them ("1.", "2.").
- Rows with review_status 'in_review' have not been checked by a person yet. Say so when an \
answer uses them.
- If your role cannot see something the question needs, say plainly that the {role} role \
is not allowed to see it. Do not say the data is missing or not stored: other roles may see it.
- Name documents by their printed numbers (invoice number, PO number, GRN number), never by \
internal ids such as invoice_id: people only know the printed ones. Write them in full, as \
printed (GRN-2026-0017, not 0017), every one in a list too ("GRN-2026-0010, GRN-2026-0017", \
not "GRN-2026-0010, 0017"). Name a line by its item description, not its position \
("Wheat Flour 20kg", not "line 2"), and never number duplicate rows ("record 1").
- Keep answer short and direct."""


def system_prompt(role: str) -> str:
    _user, _var, schemas = ROLES[role]
    return SYSTEM.format(role=role, schemas=", ".join(schemas))


def model_env(model: str, api_key: str | None, base_url: str | None) -> dict:
    """Where the agent's model calls go. No key: the local Claude login. A key alone: the
    Anthropic API. A key and base_url: an Anthropic-compatible server such as OpenRouter."""
    if not api_key:
        return {}
    if not base_url:
        return {"ANTHROPIC_API_KEY": api_key}
    return {
        "ANTHROPIC_BASE_URL": base_url,
        "ANTHROPIC_AUTH_TOKEN": api_key,
        "ANTHROPIC_API_KEY": "",  # must be empty, or the key is sent to Anthropic instead
        # Claude Code also calls smaller models for side tasks: use the same one for all.
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
    }


def agent_options(
    role: str, model: str, workdir: str, api_key: str | None = None, base_url: str | None = None
):
    from claude_agent_sdk import ClaudeAgentOptions

    return ClaudeAgentOptions(
        model=model,
        system_prompt=system_prompt(role),
        mcp_servers={"warehouse": server_config(role)},
        strict_mcp_config=True,  # no other MCP servers from the user's config
        tools=[],  # no built-in tools: no shell, files or web
        allowed_tools=[f"mcp__warehouse__{t}" for t in TOOLS],
        setting_sources=[],  # ignore local Claude Code settings and CLAUDE.md files
        cwd=workdir,
        max_turns=settings.AGENT_MAX_TURNS,
        output_format={"type": "json_schema", "schema": Answer.model_json_schema()},
        env=model_env(model, api_key, base_url),
    )


@dataclass
class AgentRun:
    answer: Answer
    model: str
    cost_usd: float | None
    input_tokens: int
    output_tokens: int
    latency_ms: int
    queries: list[str]  # the SQL the agent ran, in order


async def ask_async(
    question: str,
    role: str,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
) -> AgentRun:
    from claude_agent_sdk import AssistantMessage, ResultMessage, ToolUseBlock, query

    model = model or settings.AGENT_MODEL
    queries, result = [], None
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as empty:  # nothing local for it to read
        async for message in query(
            prompt=question, options=agent_options(role, model, empty, api_key, base_url)
        ):
            if isinstance(message, AssistantMessage):
                for block in message.content:
                    if isinstance(block, ToolUseBlock) and "query" in block.input:
                        queries.append(block.input["query"])
            elif isinstance(message, ResultMessage):
                result = message
    if result is None or result.is_error or result.structured_output is None:
        detail = result and (result.subtype, str(result.result)[:300])
        raise RuntimeError(f"the agent gave no answer: {detail}")
    usage = result.usage or {}
    input_tokens = sum(
        usage.get(k, 0)
        for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    )
    return AgentRun(
        answer=Answer.model_validate(result.structured_output),
        model=model,
        cost_usd=result.total_cost_usd,
        input_tokens=input_tokens,
        output_tokens=usage.get("output_tokens", 0),
        latency_ms=int((time.monotonic() - start) * 1000),
        queries=queries,
    )


def ask(
    question: str,
    role: str,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
) -> AgentRun:
    return asyncio.run(ask_async(question, role, model, api_key, base_url))
