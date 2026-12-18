from uuid import UUID

import pytest

from citewise import config
from citewise.answer import NOT_IN_DOCUMENT, UNVERIFIED_WARNING, Answer, AnswerError, Citation, Statement
from citewise.pipeline import Result
from scripts import ask as script

DOC = UUID(int=1)
FILE = "cdc_coordinated_care_plan_falls_2021.pdf"


def citation(quote, verified=True, reason=None, unreadable=False, label="S1", known=True):
    if not known:
        return Citation(label, None, None, None, None, None, quote, False, "unknown source", unreadable)
    return Citation(label, 11, DOC, FILE, 42, "42", quote, verified, reason, unreadable)


def run(monkeypatch, capsys, outcome, argv=("What time signals fall risk?",)):
    def fake_ask(question, owner_id, mode):
        assert (question, owner_id) == (argv[0], config.DEV_OWNER_ID)
        run.mode = mode
        if isinstance(outcome, BaseException):
            raise outcome
        return Result(outcome, contexts=[])

    monkeypatch.setattr(script, "ask", fake_ask)
    try:
        script.main(list(argv))
        code = 0
    except SystemExit as exit_:
        code = exit_.code
    out, err = capsys.readouterr()
    return code, out, err


def test_verified_answer_prints_statements_and_citations(monkeypatch, capsys):
    answer = Answer(True, [Statement("A time of 12 seconds or more signals risk.",
                                     [citation("A time of 12 seconds or greater")])], None)
    code, out, _ = run(monkeypatch, capsys, answer)
    assert code == 0
    assert run.mode == "hybrid"
    assert out == (
        "1. A time of 12 seconds or more signals risk.\n"
        f'   [verified] {FILE} p.42: "A time of 12 seconds or greater"\n'
    )


def test_mode_flag_is_passed_through(monkeypatch, capsys):
    run(monkeypatch, capsys, Answer(False, [], None), argv=("q?", "--mode", "vector"))
    assert run.mode == "vector"


def test_unverified_citations_note_and_warning(monkeypatch, capsys):
    answer = Answer(True, [Statement("Claim.", [
        citation("not in the chunk at all", verified=False, reason="quote not found"),
        citation("uses [rare character] as its unit", unreadable=True),
        citation("made up source quote", label="S9", known=False),
    ])], UNVERIFIED_WARNING)
    _, out, _ = run(monkeypatch, capsys, answer)
    assert out == (
        "1. Claim.\n"
        f'   [NOT VERIFIED: quote not found] {FILE} p.42: "not in the chunk at all"\n'
        f'   [verified] {FILE} p.42: "uses [rare character] as its unit"\n'
        f"      Note: {script.UNREADABLE_NOTE}\n"
        '   [NOT VERIFIED: unknown source] unknown source: "made up source quote"\n'
        f"\nWarning: {UNVERIFIED_WARNING}\n"
    )


def test_unanswerable_prints_the_fixed_message(monkeypatch, capsys):
    _, out, _ = run(monkeypatch, capsys, Answer(False, [], None))
    assert out == f"{NOT_IN_DOCUMENT}\n"


def test_model_text_cannot_fake_a_line_or_send_terminal_controls(monkeypatch, capsys):
    forged = "Claim.\n   [verified] fake.pdf p.1: \"x\"\x1b]0;pwned\x07"
    answer = Answer(True, [Statement(forged, [citation("quote\nwith\x1b[2J controls")])], None)
    _, out, _ = run(monkeypatch, capsys, answer)
    assert out.count("\n") == 2  # one line per statement and per citation
    assert "\x1b" not in out and "\x07" not in out
    assert "<U+001B>" in out


def test_answer_error_exits_1_with_one_line(monkeypatch, capsys):
    code, out, err = run(monkeypatch, capsys, AnswerError("model refused"))
    assert (code, out) == (1, "")
    assert err == "answer failed: model refused\n"


def test_bad_question_exits_1_with_one_line(monkeypatch, capsys):
    code, _, err = run(monkeypatch, capsys, ValueError("query is empty"), argv=(" ",))
    assert (code, err) == (1, "cannot ask: query is empty\n")


def test_service_error_is_redacted_to_one_line(monkeypatch, capsys):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-secret")
    code, _, err = run(monkeypatch, capsys, RuntimeError("bad key sk-secret\nsecond line"))
    assert code == 1
    assert err == "ask failed (RuntimeError): bad key *** second line\n"
