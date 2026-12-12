"""The attribution gate: footers are scrubbed from descriptions, tool names fail the check.

Every attribution string below is assembled from parts, so this file never carries a
footer of its own and the public-safety scan has nothing to find in it.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys

import pytest
from helpers import REPO, load_script

gate = load_script("check_attribution")
WORKFLOW = (REPO / ".github" / "workflows" / "attribution.yml").read_text(encoding="utf-8")

TOOL = "Cl" + "aude"
FOOTER = "_Generated " + "by [" + TOOL + " Code](https://" + TOOL.lower() + ".ai/code)_"
ROBOT_FOOTER = "\N{ROBOT FACE} Generated " + "with [" + TOOL + " Code](https://example.com/x)"
TRAILER = "Co-" + "Authored-By: " + TOOL + " <noreply@example.com>"
HUMAN_TRAILER = "Co-" + "Authored-By: Jane Doe <jane@example.com>"
SESSION = TOOL + "-Session: https://example.com/session_1"
EDITOR = "Cur" + "sor"
EDITOR_FOOTER = "Generated " + "with " + EDITOR
EDITOR_TRAILER = "Co-" + "Authored-By: " + EDITOR + " <agent@example.com>"


@pytest.mark.parametrize(
    "line", [FOOTER, ROBOT_FOOTER, TRAILER, SESSION, EDITOR_FOOTER, EDITOR_TRAILER]
)
def test_a_footer_line_is_a_footer(line):
    assert gate.is_footer(line)


@pytest.mark.parametrize(
    "line",
    [
        HUMAN_TRAILER,
        "Generated with the snapshot script.",
        "See https://example.com/notes for the release notes.",
        "Update CLAUDE.md to import the agent rules.",
        "We considered asking " + TOOL + " but did not.",
    ],
)
def test_an_ordinary_line_is_not_a_footer(line):
    assert not gate.is_footer(line)


def test_scrub_removes_the_footer_and_its_rule_and_keeps_the_rest():
    body = "## What\n\nFix the link.\n\n" + HUMAN_TRAILER + "\n\n---\n" + FOOTER + "\n"
    assert gate.scrub(body) == "## What\n\nFix the link.\n\n" + HUMAN_TRAILER


def test_scrub_keeps_windows_line_endings():
    body = "Fix.\r\n\r\n" + ROBOT_FOOTER + "\r\n"
    assert gate.scrub(body) == "Fix."


def test_scrub_leaves_a_clean_description_byte_for_byte():
    body = "## What\n\nFix the link.\n\n---\n\nNotes.\n"
    assert gate.scrub(body) == body


def test_scrub_leaves_a_mention_in_prose_for_the_check():
    body = "Reviewed the idea with " + TOOL + ".\n"
    assert gate.scrub(body) == body
    assert gate.check({"title": "", "body": body}, [])


@pytest.mark.parametrize(
    "word",
    [
        TOOL,
        "AN" + "THROPIC",
        "Chat" + "GPT",
        "Open" + "AI",
        "Co" + "pilot",
        "Co" + "dex",
        "Gem" + "ini",
        "GPT" + "-5",
        "gpt" + "4o",
    ],
)
def test_every_tool_name_is_found_in_a_commit(word):
    found = gate.check({"title": "fix: a", "body": ""}, [{"sha": "a" * 40, "message": word}])
    assert [f.where for f in found] == ["commit aaaaaaaaaaaa"]


@pytest.mark.parametrize(
    "text",
    [
        "docs: update CLAUDE.md",
        "Update ./CLAUDE.md and AGENTS.md",
        "fix: recode the parser",
        "chore: bump encodex-like names",
        "feat: show the gemstone colours",
    ],
)
def test_words_that_only_contain_a_name_pass(text):
    assert gate.check({"title": text, "body": text}, [{"sha": "b" * 40, "message": text}]) == []


def test_a_trailer_in_a_commit_is_reported_as_a_footer():
    message = "fix: the link\n\nBody.\n\n" + TRAILER + "\n"
    (finding,) = gate.check({"title": "", "body": ""}, [{"sha": "c" * 40, "message": message}])
    assert finding.footer and finding.line == 5


def test_an_editor_tool_counts_on_a_footer_line_but_not_as_an_everyday_word():
    commits = [{"sha": "e" * 40, "message": "fix: keep the cursor visible\n\n" + EDITOR_TRAILER}]
    (finding,) = gate.check({"title": "fix: hide the cursor", "body": EDITOR_FOOTER}, [])
    assert finding.where == "description" and finding.footer
    (finding,) = gate.check({"title": "", "body": ""}, commits)
    assert finding.line == 3 and finding.footer
    assert gate.scrub("Fix the cursor.\n\n" + EDITOR_FOOTER + "\n") == "Fix the cursor."


def test_skip_body_leaves_the_description_out_but_not_the_title():
    pr = {"title": "Bump x", "body": "Thanks to @" + TOOL.lower() + "-bot"}
    assert gate.check(pr, [], skip_body=True) == []
    assert gate.check({"title": TOOL, "body": ""}, [], skip_body=True)


def test_a_malformed_sha_is_not_echoed():
    found = gate.check({}, [{"sha": "::set-output::x", "message": TOOL}])
    assert found[0].where == "commit unknown"


def run(*args, stdin=""):
    return subprocess.run(  # noqa: S603 - this interpreter, fixed arguments
        [sys.executable, str(REPO / "scripts" / "check_attribution.py"), *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_check_never_prints_the_offending_line(tmp_path):
    hostile = "::warning::" + TOOL + " says hello"
    (tmp_path / "pr.json").write_text(json.dumps({"title": "x", "body": hostile}))
    (tmp_path / "commits.json").write_text("[]")
    result = run(
        "check", "--pr", str(tmp_path / "pr.json"), "--commits", str(tmp_path / "commits.json")
    )
    assert result.returncode == 1
    assert "says hello" not in result.stdout + result.stderr
    assert result.stdout.startswith("::error title=Tooling attribution::description, line 1")


def test_the_check_passes_a_clean_pull_request(tmp_path):
    (tmp_path / "pr.json").write_text(json.dumps({"title": "fix: a", "body": "Fix."}))
    (tmp_path / "commits.json").write_text(json.dumps([{"sha": "d" * 40, "message": "fix: a"}]))
    result = run(
        "check", "--pr", str(tmp_path / "pr.json"), "--commits", str(tmp_path / "commits.json")
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_scrub_on_the_command_line():
    result = run("scrub", stdin="Fix.\n\n---\n" + FOOTER + "\n")
    assert result.returncode == 0 and result.stdout == "Fix."


# --- the workflow -----------------------------------------------------------------


def job(name: str) -> str:
    return WORKFLOW.split(f"\n  {name}:\n", 1)[1].split("\n  attribution:\n", 1)[0]


def test_the_workflow_reruns_on_every_edit_and_never_uses_pull_request_target():
    trigger = WORKFLOW.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert "types: [opened, edited, synchronize, reopened]" in trigger
    assert "merge_group:" in trigger
    assert "pull_request_target:" not in trigger
    assert re.search(r"^permissions: \{\}$", WORKFLOW, flags=re.MULTILINE)


def test_only_the_scrub_can_write_and_only_on_a_pull_request_from_this_repository():
    scrub = job("scrub")
    assert "pull-requests: write" in scrub
    assert "github.event.pull_request.head.repo.full_name == github.repository" in scrub
    assert "github.event.pull_request.user.login != 'dependabot[bot]'" in scrub
    check = WORKFLOW.split("\n  attribution:\n", 1)[1]
    assert "pull-requests: read" in check and "write" not in check
    assert "needs: scrub" in check and "if: always()" in check


def test_the_required_check_is_named_attribution_and_reads_the_live_description():
    check = WORKFLOW.split("\n  attribution:\n", 1)[1]
    assert "    name: attribution\n" in check
    assert 'gh api "repos/${REPO}/pulls/${PR_NUMBER}"' in check
    assert "compare/${BASE_SHA}...${HEAD_SHA}" in check


def test_no_checkout_keeps_a_credential():
    assert WORKFLOW.count("actions/checkout@") == WORKFLOW.count("persist-credentials: false")
