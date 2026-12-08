import pytest

from app.chat import questions


def test_text_lines_with_their_input_kind():
    card = questions.parse("1. Floats or integers? [one: Integers only | Floats too]\n"
                           "- Which other operations? [many: Multiply; Divide; Power]\n\n"
                           "What should it be called?")
    assert [(q["id"], q["kind"]) for q in card] == [("q1", "one"), ("q2", "many"), ("q3", "text")]
    assert card[0]["text"] == "Floats or integers?" and card[0]["options"] == ["Integers only", "Floats too"]
    assert card[1]["options"] == ["Multiply", "Divide", "Power"] and card[2]["options"] == []


def test_json_and_lists_work_too_with_aliases():
    card = questions.parse('[{"question": "Platform?", "type": "radio", "options": ["Web", "CLI"]},'
                           ' {"text": "Notes", "kind": "input"}]')
    assert [q["kind"] for q in card] == ["one", "text"]
    assert questions.parse([{"question": "Pick", "type": "checkbox", "options": "a | b"}])[0]["kind"] == "many"
    assert questions.parse({"questions": ["Why? [text]"]})[0]["text"] == "Why?"


@pytest.mark.parametrize("raw, error", [
    ("", "no questions"),
    ("Pick [one: only]", "fewer than 2 options"),
    ("Pick [dropdown: a | b]", "unknown input kind"),
    ("\n".join(f"Q{i}?" for i in range(10)), "at most"),
])
def test_unusable_cards_are_refused(raw, error):
    with pytest.raises(ValueError, match=error):
        questions.parse(raw)


def test_answers_become_the_users_message():
    card = questions.parse("Floats? [one: Yes | No]\nOps? [many: mul | div]\nName? [text]")
    given = questions.answers(card, {"q1": "Yes", "q2": ["mul", "div"], "q3": "  "})
    assert given == {"q1": "Yes", "q2": "mul, div", "q3": ""}
    text = questions.message(card, given)
    assert text.startswith("My answers:") and "2. Ops?\n   → mul, div" in text and "3. Name?\n   → (no answer)" in text
    assert "rather not answer" in questions.message(card, None)
    with pytest.raises(ValueError, match="at least one"):
        questions.answers(card, {"q2": []})
