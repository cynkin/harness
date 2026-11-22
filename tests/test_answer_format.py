from cuse import prompts
from cuse.tools.registry import get


def test_finish_asks_for_clean_markdown():
    assert len(prompts.SYSTEM.split()) < 500
    assert "clean markdown" in prompts.OUT_OF_BUDGET
    desc = get("finish").parameters["properties"]["answer"]["description"]
    assert "result line" in desc and "files" in desc
