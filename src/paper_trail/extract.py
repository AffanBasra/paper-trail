"""Read one document with a language model and turn it into located fields.

The model only ever sees the page text (from pages.read_words) and returns the
Pydantic schema for that document type. Which model does it is a detail: each
provider is one small function with the same shape, so Claude, OpenAI, Gemini or a
local model behind an OpenAI-compatible server all plug in the same way.

After the model answers, every value's source text is searched for on the page
(locate.locate_fields) to get its page and box. The model is never asked for
coordinates.
"""

import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from paper_trail import settings
from paper_trail.locate import locate_fields
from paper_trail.pages import read_words
from paper_trail.schemas import SCHEMAS, to_fields

SYSTEM = """You read Pakistani business documents (sales tax invoices, purchase orders,
goods receipt notes) and return their values in the given JSON schema.

Rules:
- source_text is the exact characters printed for the value, copied from the page text
  as they appear (same commas, currency, dashes). It is used to find the value on the page.
- source_text is only the value, never its label or the words around it. For the line
  "NTN: 4417823-6" the source_text is "4417823-6"; for "Invoice No: SI-5381" it is "SI-5381".
- value is the cleaned value: plain numbers (12345.00), ISO dates (YYYY-MM-DD).
- If a value is not printed, set value and source_text to null. Never guess or compute it.
- confidence is how sure you are that value is right, from 0 to 1. Use a low number when
  the text is unclear (bad scan, overlapping text) or you had to choose between readings.
- One entry in lines per item row, in the order printed."""


@dataclass
class Reply:
    parsed: BaseModel
    input_tokens: int
    output_tokens: int


def ask_anthropic(
    model: str,
    page_text: str,
    schema: type[BaseModel],
    system: str = SYSTEM,
    api_key: str | None = None,  # None: ANTHROPIC_API_KEY from the environment
) -> Reply:
    import anthropic

    response = anthropic.Anthropic(api_key=api_key).messages.parse(
        model=model,
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": page_text}],
        output_format=schema,
    )
    if response.parsed_output is None:
        raise ValueError(f"no parsed output (stop_reason={response.stop_reason})")
    usage = response.usage
    return Reply(response.parsed_output, usage.input_tokens, usage.output_tokens)


def ask_openai_compatible(
    model: str,
    page_text: str,
    schema: type[BaseModel],
    system: str = SYSTEM,
    api_key: str | None = None,
    base_url: str | None = None,
    extra_body: dict | None = None,
) -> Reply:
    """OpenAI, or any server with the same API (OpenRouter, Ollama, vLLM, Gemini's compat
    endpoint). Without api_key and base_url: OPENAI_API_KEY and OPENAI_BASE_URL from the
    environment. extra_body carries server-specific options, such as OpenRouter's fallbacks.
    """
    import openai

    response = openai.OpenAI(api_key=api_key, base_url=base_url).chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": page_text}],
        response_format={
            "type": "json_schema",
            "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()},
        },
        extra_body=extra_body,
    )
    parsed = schema.model_validate_json(response.choices[0].message.content)
    usage = response.usage  # some OpenAI-style servers leave it out
    if usage is None:
        return Reply(parsed, 0, 0)
    return Reply(parsed, usage.prompt_tokens, usage.completion_tokens)


def claude_executable() -> str:
    """Path to the claude program. On Windows npm installs a .cmd shim, which would pass our
    multi-line prompt and JSON schema through cmd.exe and mangle them, so use the real exe.
    Not on PATH: use the copy bundled with the Claude Agent SDK (the analyst agent's own)."""
    found = shutil.which("claude")
    if found is None:
        import claude_agent_sdk

        bundled = Path(claude_agent_sdk.__file__).parent / "_bundled"
        exe = bundled / ("claude.exe" if os.name == "nt" else "claude")
        if not exe.exists():
            raise RuntimeError("the `claude` command is not on PATH or bundled with the SDK")
        return str(exe)
    if found.lower().endswith((".cmd", ".bat")):
        exe = Path(found).parent / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
        if not exe.exists():
            raise RuntimeError(f"found {found} but not the claude.exe it starts")
        return str(exe)
    return found


def ask_claude_cli(
    model: str, page_text: str, schema: type[BaseModel], system: str = SYSTEM
) -> Reply:
    """Claude through the Claude Code command line (`claude -p`), using its own login.

    For local testing on a Claude Pro/Max subscription without an API key: calls use
    the plan's usage limits instead of billing. The flags strip Claude Code's own tools,
    MCP servers, settings and system prompt, so a call carries little more than ours.
    """
    claude = claude_executable()
    command = [
        claude, "-p", "--model", model, "--output-format", "json",
        "--tools", "", "--strict-mcp-config", "--setting-sources", "",
        "--disable-slash-commands", "--no-session-persistence",
        "--system-prompt", system, "--json-schema", json.dumps(schema.model_json_schema()),
    ]  # fmt: skip
    with tempfile.TemporaryDirectory() as empty:  # an empty folder: no CLAUDE.md is read
        done = subprocess.run(
            command, input=page_text, capture_output=True, text=True, encoding="utf-8",
            cwd=empty, timeout=600, check=False,
        )  # fmt: skip
    if done.returncode != 0:
        raise RuntimeError(f"claude exited {done.returncode}: {(done.stderr or done.stdout)[:500]}")
    out = json.loads(done.stdout)
    if out.get("is_error") or out.get("structured_output") is None:
        raise ValueError(
            f"no structured output: {out.get('subtype')}: {str(out.get('result'))[:300]}"
        )
    usage = out["usage"]
    input_tokens = (
        usage["input_tokens"]
        + usage.get("cache_creation_input_tokens", 0)
        + usage.get("cache_read_input_tokens", 0)
    )
    parsed = schema.model_validate(out["structured_output"])
    return Reply(parsed, input_tokens, usage["output_tokens"])


PROVIDERS = {
    "anthropic": ask_anthropic,
    "openai": ask_openai_compatible,
    "claude-cli": ask_claude_cli,
}


@dataclass
class Extraction:
    fields: dict  # key -> {"value", "text", "confidence", "page", "box"}, like ground truth
    not_located: list[str]  # keys whose source text was not found on the page
    page_count: int
    scanned: bool
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float | None  # None when the model's price is unknown
    latency_ms: int


def cost(model: str, input_tokens: int, output_tokens: int) -> float | None:
    if model not in settings.PRICES:
        return None
    price_in, price_out = settings.PRICES[model]
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000


def extract_document(
    pdf_path: Path, doc_type: str, ask=None, model: str | None = None
) -> Extraction:
    ask = ask or PROVIDERS[os.environ.get("EXTRACT_PROVIDER") or settings.EXTRACT_PROVIDER]
    model = model or os.environ.get("EXTRACT_MODEL") or settings.EXTRACT_MODEL

    words = read_words(pdf_path)
    start = time.monotonic()
    reply = ask(model, words.text(), SCHEMAS[doc_type])
    latency_ms = int((time.monotonic() - start) * 1000)

    fields = to_fields(reply.parsed)
    placed = locate_fields(fields, words)
    for key, f in fields.items():
        if key in placed:
            f["page"], f["box"] = placed[key].page, list(placed[key].box)
    return Extraction(
        fields=fields,
        not_located=sorted(set(fields) - set(placed)),
        page_count=words.page_count,
        scanned=words.scanned,
        model=model,
        input_tokens=reply.input_tokens,
        output_tokens=reply.output_tokens,
        cost_usd=cost(model, reply.input_tokens, reply.output_tokens),
        latency_ms=latency_ms,
    )
