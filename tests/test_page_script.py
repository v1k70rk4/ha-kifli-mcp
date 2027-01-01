"""The sign-in page's script, run in Node.js against a fake page: when the page reloads itself.

The script follows the sign-in by asking /status and reloading the page when the state changed. A
reload drops what is on the page and not saved yet, so these cases must not reload. Of the CodeRabbit
findings on #26, this file catches that a change made while the answer of /status was on its way was
dropped, and that a click anywhere in the tools card, or the cleared box of a tool that cannot be
changed, stopped the page from following the sign-in.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from kifli_auth import PAGE_SCRIPT

NODE = shutil.which("node")
HARNESS = Path(__file__).with_name("page_harness.js")


def _poll(before: tuple[str, ...] = (), during: tuple[str, ...] = (), key: str = "changed") -> dict:
    """One poll of /status: what the user did before it and while it was answered → what the page did."""
    if NODE is None:
        if os.environ.get("CI"):
            pytest.fail("Node.js is needed to test the page's script")
        pytest.skip("Node.js is not installed")
    script = PAGE_SCRIPT.removeprefix("<script>").removesuffix("</script>")
    scenario = json.dumps({"before": before, "during": during, "key": key})
    run = subprocess.run(
        [NODE, str(HARNESS), scenario], input=script, capture_output=True, encoding="utf-8", timeout=60, check=False
    )
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_an_untouched_page_follows_the_sign_in():
    assert _poll() == {"fetched": 1, "reloaded": True}
    assert _poll(key="shown") == {"fetched": 1, "reloaded": False}  # nothing changed: nothing to show


@pytest.mark.parametrize("edit", [("untick",), ("all_on",), ("type",), ("hide",)])
def test_nothing_is_asked_while_a_reload_would_take_something_away(edit):
    assert _poll(before=edit) == {"fetched": 0, "reloaded": False}


@pytest.mark.parametrize("edit", [("untick",), ("all_on",), ("type",), ("hide",)])
def test_a_change_made_while_status_is_answered_is_kept(edit):
    assert _poll(during=edit) == {"fetched": 1, "reloaded": False}


def test_only_an_unsaved_change_of_the_tools_holds_the_page():
    # the boxes are as saved again: the page may reload (a click that changes nothing never counted)
    assert _poll(before=("untick", "tick_back")) == {"fetched": 1, "reloaded": True}
    assert _poll(during=("untick", "tick_back")) == {"fetched": 1, "reloaded": True}
    # the box of a tool Kifli no longer offers is not sent on save: nothing would be lost
    assert _poll(before=("clear_missing",)) == {"fetched": 1, "reloaded": True}
    assert _poll(during=("clear_missing",)) == {"fetched": 1, "reloaded": True}
