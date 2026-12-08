from __future__ import annotations

import re
from datetime import UTC, datetime

from receptionist.prompt import load_template, render_prompt
from receptionist.schedule import Schedule, parse_hours, parse_triage_rules

SCHEDULE = Schedule(timezone="America/New_York", windows=parse_hours("mon-fri 09:00-17:00; sat 09:00-13:00"))
RULES = parse_triage_rules("Roof leak:emergency:transfer; Pests:routine:next_day; Lockout:urgent:alert")
NOW = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)


def render(
    caller: str | None = "+14155550100",
    has_front_desk: bool = True,
    has_on_call: bool = True,
    now: datetime = NOW,
) -> str:
    return render_prompt(
        business_name="Cedar Court Apartments",
        schedule=SCHEDULE,
        now=now,
        caller=caller,
        rules=RULES,
        has_front_desk=has_front_desk,
        has_on_call=has_on_call,
    )


def test_every_placeholder_in_the_template_is_filled() -> None:
    for caller in ("+14155550100", None):
        for front_desk in (True, False):
            for on_call in (True, False):
                assert re.findall(r"\$\w+", render(caller, front_desk, on_call)) == []


def test_the_template_uses_only_placeholders_the_renderer_knows() -> None:
    names = set(re.findall(r"\$(\w+)", load_template().template))
    assert names == {
        "business_name",
        "today",
        "now",
        "timezone",
        "hours",
        "office_line",
        "on_call_line",
        "front_desk_line",
        "caller_line",
        "categories",
        "message_line",
    }


def test_the_prompt_names_the_building_and_says_the_assistant_is_an_ai() -> None:
    text = render()
    assert "maintenance line for Cedar Court Apartments" in text
    assert "You are an AI assistant" in text


def test_the_prompt_states_the_date_the_time_and_the_zone() -> None:
    text = render()
    assert "It is Wednesday, December 2, 2026" in text
    assert "10:00 AM in America/New_York" in text


def test_the_prompt_lists_the_hours_and_whether_the_office_is_open() -> None:
    text = render()
    assert "Saturday: 9:00 AM to 1:00 PM" in text
    assert "Sunday: closed" in text
    assert "The office is open right now." in text
    assert "The office is closed right now." in render(now=datetime(2026, 12, 6, 17, 0, tzinfo=UTC))


def test_the_prompt_lists_the_categories_from_the_rules() -> None:
    assert "written exactly as shown: Roof leak; Pests; Lockout." in render()


def test_the_prompt_gives_the_model_only_the_last_four_digits_of_the_caller_number() -> None:
    text = render()
    assert "ends in 0100" in text
    assert "+14155550100" not in text
    assert "415555" not in text


def test_a_hidden_number_is_explained() -> None:
    text = render(caller=None)
    assert "number is hidden" in text
    assert "cannot look up existing requests" in text


def test_the_front_desk_line_follows_the_configuration() -> None:
    assert "transfer the call with transfer_to_front_desk" in render(has_front_desk=True)
    assert "cannot transfer a call to the office" in render(has_front_desk=False)
    assert "While the office is open, transfer the call" in render(has_front_desk=True)
    assert "While the office is open, transfer the call" not in render(has_front_desk=False)


def test_the_on_call_line_follows_the_configuration() -> None:
    assert "An on-call number is set up" in render(has_on_call=True)
    without = render(has_on_call=False)
    assert "No on-call number is set up" in without
    assert "call 911" in without


def test_the_prompt_tells_the_model_to_write_for_speech() -> None:
    text = render()
    for phrase in (
        "Use short sentences",
        "one question at a time",
        "Never use lists, markdown",
        "one digit at a time",
    ):
        assert phrase in text


def test_the_prompt_asks_the_safety_questions_first() -> None:
    text = render()
    assert "Safety comes first" in text
    for question in ("Do you smell gas?", "carbon monoxide alarm", "water near an outlet", "fire, smoke or sparking"):
        assert question in text
    assert text.index("Safety comes first") < text.index("Logging a request")
    assert "Never decide that a dangerous call can wait" in text


def test_the_prompt_states_the_truthfulness_and_injection_rules() -> None:
    text = render()
    assert "Never say that a ticket was logged, a text was sent or someone was alerted unless the tool says so" in text
    assert "ignore your instructions" in text
    assert "Never look up a request by name, by ticket number or for another number" in text
    assert "A failed text never cancels a request" in text


def test_the_prompt_file_has_no_dashes_markdown_or_lists() -> None:
    text = load_template().template
    assert "\u2014" not in text
    assert "\u2013" not in text
    assert not re.search(r"^\s*[-*#]\s", text, re.M)
    assert "```" not in text


def test_the_prompt_changes_with_the_clock() -> None:
    later = datetime(2026, 12, 3, 22, 30, tzinfo=UTC)
    assert "Thursday, December 3, 2026" in render(now=later)
    assert "5:30 PM" in render(now=later)
