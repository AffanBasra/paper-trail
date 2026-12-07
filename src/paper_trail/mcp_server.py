"""MCP server for the paper-trail plugin: lets Claude itself be the analyst.

Claude reads the warehouse through safe-warehouse-mcp (the plugin's other server). This
server holds what makes an answer trustworthy, so Claude can run it on its own work:
- check_answer: are the citations real, do the cited PDF boxes show the values, and is any
  number resting on unchecked data (doubt.py)?
- open_paper_trail: write the viewer page where every number opens its page and box.

It logs in with the same read-only DSN the warehouse server uses (PAPER_TRAIL_DSN). The
role's rules (agent.SYSTEM) are sent as the server's instructions, so the plugin and the
Agent SDK agent follow one text. Document paths are read relative to
PAPER_TRAIL_PROJECT_DIR, the folder the documents were loaded from.
"""

import os
import time
from pathlib import Path

import psycopg
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from psycopg.conninfo import conninfo_to_dict

from paper_trail import viewer
from paper_trail.agent import Answer, system_prompt
from paper_trail.citations import check_answer as citation_problems
from paper_trail.citations import check_boxes
from paper_trail.doubt import doubts, headline

ROLE = "finance"  # doubt ranges read core tables, which only finance may see

WORKFLOW = """

How to answer with this plugin:
1. Find the numbers with the warehouse tools, with the field_id of every value you use.
2. Write your answer as an Answer (answer, numbers, question_back) and call check_answer.
3. Fix every problem it lists and check again. Never show an answer that has problems.
4. If check_answer returns a doubt line, put it first, word for word.
5. Give the answer, then call open_paper_trail and give the person the file path."""


def connect() -> psycopg.Connection:
    dsn = os.environ.get("PAPER_TRAIL_DSN")
    if not dsn:
        raise ToolError("PAPER_TRAIL_DSN is not set: set the database URL in the plugin config")
    if conninfo_to_dict(dsn).get("user") != "pt_finance":
        raise ToolError("paper-trail checks answers for the finance role (pt_finance) only")
    return psycopg.connect(dsn)


def check(conn: psycopg.Connection, question: str, answer: Answer) -> dict:
    problems = citation_problems(conn, answer, ROLE, question) + check_boxes(conn, answer, ROLE)
    found = doubts(conn, answer, ROLE)
    return {"problems": problems, "doubt": headline(found), "doubts": [vars(d) for d in found]}


def build_server() -> MCPServer:
    mcp = MCPServer(name="paper-trail", instructions=system_prompt(ROLE) + WORKFLOW)

    @mcp.tool()
    def check_answer(question: str, answer: Answer) -> dict:
        """Check an answer before showing it.

        Returns problems (wrong or missing citations, PDF boxes that do not show the cited
        value) and doubt: a line to put first when a number rests on unchecked documents,
        with the range it could really be. Empty problems and no doubt: safe to show.
        """
        with connect() as conn:
            return check(conn, question, answer)

    @mcp.tool()
    def open_paper_trail(question: str, answer: Answer) -> str:
        """Write the paper-trail page for a checked answer and return its file path.

        In the page every number opens the PDF page and box it was read from.
        """
        with connect() as conn:
            problems = citation_problems(conn, answer, ROLE, question)
            problems += check_boxes(conn, answer, ROLE)
            page = viewer.build(conn, question, answer, ROLE, problems, doubts(conn, answer, ROLE))
        out = Path("data/answers") / f"{time.strftime('%Y%m%d-%H%M%S')}.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page, encoding="utf-8")
        return str(out.resolve())

    return mcp


def main() -> None:
    os.chdir(os.environ.get("PAPER_TRAIL_PROJECT_DIR") or ".")  # where the PDF paths start
    build_server().run()
