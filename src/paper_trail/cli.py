"""Command line entry point: `paper-trail <command>`."""

import argparse
import os
from pathlib import Path

from paper_trail import db


def load_dotenv(path: Path = Path(".env")) -> None:
    """Read KEY=VALUE lines from .env into the environment (real env vars win)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def cmd_db_migrate(args: argparse.Namespace) -> None:
    with db.connect() as conn:
        applied = db.migrate(conn)
    print(f"Applied {len(applied)} migration(s): {', '.join(applied) or 'none'}")


def cmd_db_reset(args: argparse.Namespace) -> None:
    with db.connect() as conn:
        applied = db.reset(conn)
    print(f"Reset database. Applied: {', '.join(applied)}")


def cmd_generate(args: argparse.Namespace) -> None:
    from paper_trail.synth.generate import generate, seed_master_data

    out = Path(args.out or f"data/generated/seed_{args.seed}")
    sc = generate(out, args.seed)
    n_docs = len(sc.purchase_orders) + len(sc.grns) + len(sc.invoices)
    print(f"Wrote {n_docs} documents and their ground truth to {out}")
    if not args.no_db:
        with db.connect() as conn:
            db.reset(conn)
            seed_master_data(conn, sc)
        print(f"Reset the database and loaded {len(sc.suppliers)} suppliers, master data only")


def cmd_load_truth(args: argparse.Namespace) -> None:
    from collections import Counter

    from paper_trail.load import load_truth
    from paper_trail.match import three_way_match
    from paper_trail.pipeline import route_match

    with db.connect() as conn:
        counts = load_truth(conn, Path(args.folder))
        print(f"Loaded new documents: {counts} (already loaded files are skipped)")
        results = three_way_match(conn)
        route_match(conn, results)
    found = Counter(issue.code for issues in results.values() for issue in issues)
    print(f"Three-way match on {len(results)} invoices: {dict(found) or 'no problems'}")


def cmd_extract(args: argparse.Namespace) -> None:
    from collections import Counter

    from paper_trail import settings
    from paper_trail.match import three_way_match
    from paper_trail.pipeline import estimate_cost, pick, route_match, run_document

    paths = pick(sorted(Path(args.folder).rglob("*.pdf")), args.sample)
    model = os.environ.get("EXTRACT_MODEL") or settings.EXTRACT_MODEL
    estimate = estimate_cost(paths, model)
    shown = f"about ${estimate:.4f}" if estimate is not None else "unknown (no price for model)"
    print(f"{len(paths)} documents with {model}: estimated cost {shown}")
    if not args.yes and input("Continue? [y/N] ").strip().lower() != "y":
        return

    outcomes = Counter()
    with db.connect() as conn:
        for path in paths:
            outcome = run_document(conn, path)
            outcomes[outcome] += 1
            print(f"  {path.name}: {outcome}")
        added = route_match(conn, three_way_match(conn))
        spent = conn.execute(
            "SELECT coalesce(sum(cost_usd), 0) FROM trail.runs WHERE kind = 'extraction'"
        ).fetchone()[0]
    print(f"Done: {dict(outcomes)}; three-way match added {added} review items")
    print(f"Total extraction spend logged so far: ${spent:.4f}")


def cmd_eval_extraction(args: argparse.Namespace) -> None:
    import json

    from paper_trail import eval_extraction as ev
    from paper_trail.pipeline import estimate_cost

    folder = Path(args.folder)
    truths = ev.load_truths(folder, args.sample)
    # Answers on real documents hold real data: keep them under data/real (gitignored).
    runs = folder / "eval_runs" if "real" in folder.parts else Path("evals/extraction/runs")
    out = runs / args.run
    todo = [t for t in truths if not (out / f"{t['doc_name']}.json").exists()]

    ask_for, model = None, None
    if args.model == "truth":
        ask_for = ev.truth_model
    else:
        model = args.model
        estimate = estimate_cost([folder / t["file"] for t in todo], model)
        shown = f"about ${estimate:.4f}" if estimate is not None else "unknown"
        print(f"{len(todo)} of {len(truths)} documents to extract with {model}: cost {shown}")
        if todo and not args.yes and input("Continue? [y/N] ").strip().lower() != "y":
            return
    ev.run(folder, out, todo, ask_for, model)

    url = os.environ.get("EVAL_DATABASE_URL") or os.environ.get("TEST_DATABASE_URL")
    if url:
        with db.connect(url) as conn:
            summary = ev.score(folder, out, truths, conn)
    else:
        print("No EVAL_DATABASE_URL or TEST_DATABASE_URL: skipping three-way match scoring")
        summary = ev.score(folder, out, truths)
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(ev.report(summary))
    print(f"Saved to {out / 'summary.json'}")


def log_agent_run(conn, model, run=None, error=None) -> None:
    conn.execute(
        "INSERT INTO trail.runs (kind, model, input_tokens, output_tokens, cost_usd, latency_ms,"
        " error) VALUES ('agent', %s, %s, %s, %s, %s, %s)",
        [model, run and run.input_tokens, run and run.output_tokens, run and run.cost_usd,
         run and run.latency_ms, error],
    )  # fmt: skip
    conn.commit()


def cmd_ask(args: argparse.Namespace) -> None:
    import time
    import webbrowser

    from paper_trail import settings, viewer
    from paper_trail.agent import ask
    from paper_trail.citations import check_answer, check_boxes
    from paper_trail.doubt import doubts, headline

    model = args.model or settings.AGENT_MODEL
    with db.connect() as conn:
        try:
            run = ask(args.question, args.role, model)
        except Exception as e:
            log_agent_run(conn, model, error=f"{type(e).__name__}: {e}")
            raise
        log_agent_run(conn, model, run)
        answer = run.answer
        problems = check_answer(conn, answer, args.role, args.question) + check_boxes(
            conn, answer, args.role
        )
        found = doubts(conn, answer, args.role)
        page = viewer.build(conn, args.question, answer, args.role, problems, found)
    out = Path("data/answers") / f"{time.strftime('%Y%m%d-%H%M%S')}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")

    if unsure := headline(found):
        print(unsure, end="\n\n")
    print(answer.answer)
    if answer.question_back:
        print(f"\nQuestion back: {answer.question_back}")
    print(f"\n{len(answer.numbers)} cited number(s); citation problems: {problems or 'none'}")
    print(f"{len(run.queries)} queries, {run.latency_ms / 1000:.0f}s, ${run.cost_usd or 0:.4f}")
    print(f"Paper trail: {out}")
    if not args.no_open:
        webbrowser.open(out.resolve().as_uri())


def cmd_eval_agent(args: argparse.Namespace) -> None:
    import json

    from paper_trail import eval_agent as ev
    from paper_trail.judge import judge

    cases = ev.load_cases(Path(args.cases))
    cases = cases[: args.sample] if args.sample else cases
    base = Path("evals/agent/runs") / args.run
    # One folder per repeat: the same questions asked again show how much answers vary.
    outs = [base] if args.repeat == 1 else [base / f"r{k}" for k in range(1, args.repeat + 1)]
    todo = sum(not ev.answered(out, c) for out in outs for c in cases)
    print(
        f"{todo} of {len(cases) * len(outs)} answers to get from the agent: roughly "
        "$0.01-0.12 each at API prices on Sonnet (no charge on the claude-cli login)"
    )
    if todo and not args.yes and input("Continue? [y/N] ").strip().lower() != "y":
        return
    runs = []
    for out in outs:
        ev.run([c for c in cases if not ev.answered(out, c)], out, model=args.model)
        with db.connect() as conn:
            rows = ev.score(conn, cases, out, judge if args.judge else None)
        (out / "summary.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
        print(ev.report(rows))
        runs.append(rows)
    if len(runs) > 1:
        print(ev.report_repeats(runs))


def cmd_eval_spread(args: argparse.Namespace) -> None:
    import json

    from paper_trail import error_spread as es
    from paper_trail import eval_agent as ev
    from paper_trail.warehouse import ROLES

    cases = ev.load_cases(Path(args.cases))
    cases = cases[: args.sample] if args.sample else cases
    rates = [float(r) for r in args.rates.split(",")]
    base = Path("evals/agent/runs") / args.run
    print(f"{len(cases)} questions x {len(rates)} error rates = {len(cases) * len(rates)} agent "
          "answers: roughly $0.01-0.12 each at API prices on Sonnet (no charge on the "
          "claude-cli login). Each rate gets its own copy of the dev database.")  # fmt: skip
    if not args.yes and input("Continue? [y/N] ").strip().lower() != "y":
        return
    url, saved_env = db.database_url(), {var: os.environ[var] for _, var, _ in ROLES.values()}
    results = {}
    try:
        for rate in rates:
            label = f"{rate:g}%"
            name = f"{Path(url).name}_err{label[:-1].replace('.', '_')}"
            out = base / f"err-{label[:-1]}"
            es.make_copy(url, name)
            with db.connect(es.copy_url(url, name)) as conn:
                done = es.inject(conn, rate / 100, args.seed)
            es.save(done, out / "injected.json")
            for var, role_url in saved_env.items():  # the agent reads the copy
                os.environ[var] = es.copy_url(role_url, name)
            ev.run([c for c in cases if not ev.answered(out, c)], out, model=args.model)
            with db.connect(es.copy_url(url, name)) as conn:
                results[label] = {**es.score_rate(conn, cases, out), "injected": len(done)}
            print(f"{label}: {results[label]['counts']}", flush=True)
    finally:
        os.environ.update(saved_env)
    (base / "summary.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    es.chart(results, base / "error_spread.png")
    print(es.report(results))
    print(f"Saved to {base}")


def cmd_judge_check(args: argparse.Namespace) -> None:
    import json

    from paper_trail import eval_agent as ev
    from paper_trail.agent import Answer
    from paper_trail.judge import agreement, judge

    cases = {c["id"]: c for c in ev.load_cases(Path(args.cases))}
    graded = ev.load_cases(Path(args.graded))
    print(f"Judging {len(graded)} hand-graded answers again (one cheap call each)")
    verdicts = []
    for g in graded:
        saved = Path("evals/agent/runs") / g["run"] / f"{g['id']}.json"
        answer = Answer.model_validate(json.loads(saved.read_text(encoding="utf-8"))["answer"])
        v = judge(cases[g["id"]], answer)
        verdicts.append(v.passed)
        mark = "agree" if v.passed == g["passed"] else "DISAGREE"
        print(f"  {g['id']}: person {g['passed']}, judge {v.passed} ({mark}): {v.reason}")
    print(f"Agreement: {agreement(graded, verdicts):.0%} on {len(graded)} cases")


def cmd_make_cases(args: argparse.Namespace) -> None:
    from paper_trail.make_cases import make, write

    cases = make(Path(args.folder))
    write(cases, Path(args.out))
    print(f"Wrote {len(cases)} cases to {args.out}")


def main(argv: list[str] | None = None) -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="paper-trail")
    commands = parser.add_subparsers(required=True)

    db_parser = commands.add_parser("db", help="database commands")
    db_commands = db_parser.add_subparsers(required=True)
    db_commands.add_parser("migrate", help="apply new migrations").set_defaults(func=cmd_db_migrate)
    db_commands.add_parser("reset", help="drop everything and migrate again").set_defaults(
        func=cmd_db_reset
    )

    gen = commands.add_parser("generate", help="make the synthetic documents and seed the DB")
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--out", help="output folder (default data/generated/seed_<seed>)")
    gen.add_argument("--no-db", action="store_true", help="write files only, do not touch the DB")
    gen.set_defaults(func=cmd_generate)

    truth = commands.add_parser(
        "load-truth", help="load ground truth into the DB as if extraction were perfect"
    )
    truth.add_argument("--folder", default="data/generated/seed_42")
    truth.set_defaults(func=cmd_load_truth)

    ext = commands.add_parser("extract", help="read PDFs with a model and load them (costs money)")
    ext.add_argument("--folder", default="data/generated/seed_42/docs")
    ext.add_argument("--sample", type=int, default=20, help="how many documents; 0 = all")
    ext.add_argument("--yes", action="store_true", help="do not ask before spending")
    ext.set_defaults(func=cmd_extract)

    ev = commands.add_parser("eval-extraction", help="score extraction against ground truth")
    ev.add_argument("--folder", default="data/generated/seed_42")
    ev.add_argument("--sample", type=int, default=20, help="how many documents; 0 = all")
    ev.add_argument("--model", default="claude-haiku-5-5", help="'truth' = free self-check")
    ev.add_argument("--run", required=True, help="run name, e.g. baseline-haiku")
    ev.add_argument("--yes", action="store_true", help="do not ask before spending")
    ev.set_defaults(func=cmd_eval_extraction)

    ask = commands.add_parser("ask", help="ask the analyst agent; opens the paper trail")
    ask.add_argument("question")
    ask.add_argument("--role", choices=["finance", "procurement"], default="finance")
    ask.add_argument("--model", help="default: settings.AGENT_MODEL")
    ask.add_argument("--no-open", action="store_true", help="do not open the page in a browser")
    ask.set_defaults(func=cmd_ask)

    eva = commands.add_parser("eval-agent", help="run and score the agent on a question file")
    eva.add_argument("--cases", default="evals/agent/handpicked.jsonl")
    eva.add_argument("--run", required=True, help="run name, e.g. handpicked-sonnet")
    eva.add_argument("--sample", type=int, default=3, help="how many questions; 0 = all")
    eva.add_argument("--model", help="default: settings.AGENT_MODEL")
    eva.add_argument("--repeat", type=int, default=1, help="ask every question this many times")
    eva.add_argument(
        "--judge", action="store_true", help="LLM judge for question-backs and refusals"
    )
    eva.add_argument("--yes", action="store_true", help="do not ask before running")
    eva.set_defaults(func=cmd_eval_agent)

    spr = commands.add_parser("eval-spread", help="inject extraction errors, re-run the agent eval")
    spr.add_argument("--cases", default="evals/agent/cases.jsonl")
    spr.add_argument("--run", required=True, help="run name, e.g. spread-sonnet")
    spr.add_argument("--rates", default="0,1,5,10", help="percent of numeric fields to corrupt")
    spr.add_argument("--sample", type=int, default=5, help="how many questions; 0 = all")
    spr.add_argument("--seed", type=int, default=1)
    spr.add_argument("--model", help="default: settings.AGENT_MODEL")
    spr.add_argument("--yes", action="store_true", help="do not ask before running")
    spr.set_defaults(func=cmd_eval_spread)

    jc = commands.add_parser("judge-check", help="how often the judge agrees with hand grades")
    jc.add_argument("--cases", default="evals/agent/cases.jsonl")
    jc.add_argument("--graded", default="evals/agent/judge_graded.jsonl")
    jc.set_defaults(func=cmd_judge_check)

    mk = commands.add_parser("make-cases", help="write agent eval questions from ground truth")
    mk.add_argument("--folder", default="data/generated/seed_42")
    mk.add_argument("--out", default="evals/agent/cases.jsonl")
    mk.set_defaults(func=cmd_make_cases)

    args = parser.parse_args(argv)
    args.func(args)
