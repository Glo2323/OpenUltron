"""App playbooks: only the named app's guide, only for desktop tasks."""

from __future__ import annotations

from ultron.server import app_guides


def test_outlook_guide_for_outlook_tasks():
    text = app_guides.context("open outlook and find my next meeting")
    assert "Outlook playbook" in text
    assert "next meeting" in text
    assert "Desktop navigation method" in text
    assert "Excel playbook" not in text


def test_excel_guide_for_excel_tasks():
    text = app_guides.context("add a sum formula in excel")
    assert "Excel playbook" in text
    assert "=SUM(" in text
    assert "Outlook playbook" not in text


def test_generic_desktop_method_without_a_named_app():
    text = app_guides.context("click the save button")
    assert "Desktop navigation method" in text
    assert "Outlook playbook" not in text
    assert "Excel playbook" not in text


def test_plain_chat_and_app_questions_get_no_guide():
    for text in (
        "how are you",
        "what is excel",
        "tell me a joke",
        "what's the weather in Hyderabad",
    ):
        assert app_guides.context(text) == "", text


def test_short_follow_up_keeps_the_app_context():
    text = app_guides.context("click the first one", recent="open outlook")
    assert "Outlook playbook" in text


def test_guide_respects_the_budget():
    text = app_guides.context("find my next meeting in outlook", max_chars=300)
    assert len(text) < 460
    assert "Desktop navigation method" in text
    assert text.endswith("\n")
    assert app_guides.available()
