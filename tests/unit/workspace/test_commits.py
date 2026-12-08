from app.workspace import commits


def test_a_worker_commit_has_the_ticket_as_subject_and_the_summary_as_body():
    msg = commits.message("TKT-3: Add the login form",
                          "Adds a LoginForm component.\n\n- validates the email\n- shows errors next to the fields",
                          "12 passed", "builder:TKT-3")
    assert msg == ("TKT-3: Add the login form\n\nAdds a LoginForm component.\n\n- validates the email\n"
                   "- shows errors next to the fields\n\nTests: 12 passed\nAgent: builder:TKT-3")


def test_the_subject_is_one_short_line():
    assert commits.subject("  Fix   the\nparser.  ") == "Fix the parser"
    long = commits.subject("x " * 60)
    assert len(long) == commits.SUBJECT_MAX and long.endswith("...")
    assert commits.message("") == "Update"


def test_the_body_is_wrapped_and_capped():
    summary = "## What changed\n" + " ".join(["word"] * 40) + "\n- " + " ".join(["item"] * 30)
    body = commits.message("T1: Setup", summary).split("\n\n", 1)[1].splitlines()
    assert body[0] == "What changed" and all(len(ln) <= commits.WIDTH for ln in body)
    assert body[-1].startswith("  item")  # a wrapped list item keeps its indent
    many = commits.message("T1: Setup", "\n".join(f"line {i}" for i in range(40)))
    assert many.splitlines()[-1] == "[...]" and len(many.splitlines()) == 2 + commits.BODY_MAX_LINES + 1


def test_a_summary_that_only_repeats_the_subject_is_dropped():
    assert commits.message("Fix REQ-2", "Fix REQ-2.\n\nSubtraction used +.") == "Fix REQ-2\n\nSubtraction used +."
    assert commits.message("Fix REQ-2", "fix req-2") == "Fix REQ-2"
