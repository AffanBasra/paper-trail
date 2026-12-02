import json
from types import SimpleNamespace

import anthropic
import openai
import pytest

from paper_trail import extract
from paper_trail.extract import Reply, extract_document
from paper_trail.schemas import SCHEMAS, Invoice

NULL = {"value": None, "source_text": None, "confidence": 1.0}


def answer_from_truth(truth: dict) -> dict:
    """What a perfect model would return for this document: the schema filled from ground truth."""
    schema = SCHEMAS[truth["doc_type"]]
    f = truth["fields"]

    def read(key):
        if key not in f:
            return NULL
        return {"value": f[key]["value"], "source_text": f[key]["text"], "confidence": 1.0}

    out = {name: read(name) for name in schema.model_fields if name != "lines"}
    line_schema = schema.model_fields["lines"].annotation.__args__[0]
    n_lines = len({k.split("]")[0] for k in f if k.startswith("lines[")})
    out["lines"] = [
        {name: read(f"lines[{n}].{name}") for name in line_schema.model_fields}
        for n in range(1, n_lines + 1)
    ]
    return out


def perfect_model(truth):
    def ask(model, page_text, schema):
        assert page_text  # the model gets the page text, nothing else
        return Reply(schema.model_validate(answer_from_truth(truth)), 1000, 200)

    return ask


@pytest.mark.parametrize("name", ["inv_001", "po_001", "grn_001"])
def test_perfect_answers_give_ground_truth_values_and_boxes(generated, name):
    truth = json.loads((generated / "ground_truth" / f"{name}.json").read_text())
    ex = extract_document(generated / truth["file"], truth["doc_type"], ask=perfect_model(truth))
    for key, f in truth["fields"].items():
        if key not in ex.fields:  # schema keeps only what the warehouse stores
            continue
        assert ex.fields[key]["value"] == f["value"], key
        assert ex.fields[key]["box"] == pytest.approx(f["box"], abs=1.0), key
    assert ex.not_located == []


def test_cost_known_and_unknown_models():
    assert extract.cost("claude-haiku-5-5", 1_000_000, 1_000_000) == pytest.approx(0.60)
    assert extract.cost("llama3.1:8b", 1000, 100) is None


def test_text_the_model_made_up_gets_no_box(generated):
    truth = json.loads((generated / "ground_truth" / "inv_001.json").read_text())
    answer = answer_from_truth(truth)
    answer["total"]["source_text"] = "Rs 99,999,999.00"  # not on the page

    def ask(model, page_text, schema):
        return Reply(schema.model_validate(answer), 1, 1)

    ex = extract_document(generated / truth["file"], "invoice", ask=ask)
    assert ex.not_located == ["total"] and "box" not in ex.fields["total"]


def empty_invoice():
    return Invoice.model_validate({**{k: NULL for k in Invoice.model_fields}, "lines": []})


def test_anthropic_adapter_sends_schema_and_reads_usage(monkeypatch):
    seen = {}

    class Messages:
        def parse(self, **kw):
            seen.update(kw)
            usage = SimpleNamespace(input_tokens=11, output_tokens=7)
            return SimpleNamespace(
                parsed_output=empty_invoice(), stop_reason="end_turn", usage=usage
            )

    monkeypatch.setattr(anthropic, "Anthropic", lambda: SimpleNamespace(messages=Messages()))
    reply = extract.ask_anthropic("claude-haiku-5-5", "page text", Invoice)
    assert seen["output_format"] is Invoice and seen["model"] == "claude-haiku-5-5"
    assert (reply.input_tokens, reply.output_tokens) == (11, 7)


def test_openai_compatible_adapter_validates_json(monkeypatch):
    seen = {}

    class Completions:
        def create(self, **kw):
            seen.update(kw)
            message = SimpleNamespace(content=empty_invoice().model_dump_json())
            usage = SimpleNamespace(prompt_tokens=5, completion_tokens=3)
            return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage)

    client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    monkeypatch.setattr(openai, "OpenAI", lambda: client)
    reply = extract.ask_openai_compatible("llama3.1:8b", "page text", Invoice)
    assert seen["response_format"]["json_schema"]["name"] == "Invoice"
    assert isinstance(reply.parsed, Invoice) and reply.input_tokens == 5
