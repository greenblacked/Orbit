"""The attribution gate: footers are scrubbed from descriptions, tool names fail the check.

Every attribution string below is assembled from parts, so this file never carries a
footer of its own and the public-safety scan has nothing to find in it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import textwrap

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
    "line",
    [
        EDITOR_FOOTER,
        "Generated " + "with " + EDITOR.lower(),
        "Co-" + "Authored-By: " + EDITOR + " <cursoragent@cursor.com>",
        "<!-- " + TOOL.lower() + "-code-attribution -->",
        "https://" + TOOL.lower() + ".ai/code/session_1",
    ],
)
def test_credit_is_removed_from_body_and_reported_in_title_and_commit(line):
    body = "Fix.\n\n---\n" + line
    assert gate.scrub(body) == "Fix."
    found = gate.check({"title": line, "body": body}, [{"sha": "1234", "message": line}])
    assert [f.where for f in found] == ["title", "description", "commit 1234"]
    assert all(f.footer for f in found)


def test_scrub_preserves_names_in_human_credits_and_ui_terms():
    credit = "Co-" + "Authored-By: " + TOOL + " Martin <cm@example.org>"
    body = "Fix the text cursor position.\n\n" + credit
    assert gate.scrub(body + "\n" + FOOTER) == body
    assert gate.check({"body": body}, [{"message": credit}]) == []


@pytest.mark.parametrize("marker", ["~~~", "```"])
def test_examples_and_ambiguous_prose_are_preserved_for_review(marker):
    text = "Generated " + "by the importer from " + TOOL + " data."
    example = f"{marker}text\n{FOOTER}\n{marker}\n{text}"
    assert gate.scrub(example + "\n---\n" + ROBOT_FOOTER) == example
    assert gate.check({"body": example}, [])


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


def test_a_session_link_inside_a_sentence_is_reported_but_not_scrubbed():
    for host in (
        "cur" + "sor.com/agents",
        "chat" + "gpt.com/co" + "dex",
        TOOL.lower() + ".ai/code",
    ):
        body = "Implementation session: https://" + host + "/123 for the run.\n"
        (finding,) = gate.check({"title": "", "body": body}, [])
        assert finding.footer and finding.line == 1
        assert gate.scrub(body) == body
    message = "fix: the link\n\nSee https://cur" + "sor.com/agents/9 for the run."
    (finding,) = gate.check({"title": "", "body": ""}, [{"sha": "f" * 40, "message": message}])
    assert finding.line == 3 and finding.footer
    assert gate.check({"title": "", "body": "Move the cursor to the agents panel."}, []) == []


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
    assert "ref: ${{ github.event.pull_request.base.sha }}" in scrub
    assert "github.base_ref == 'dev' || github.base_ref == 'main'" in scrub
    check = WORKFLOW.split("\n  attribution:\n", 1)[1]
    assert "pull-requests: read" in check and "write" not in check
    assert "needs: scrub" in check and "if: always()" in check
    assert "SCRUB_RESULT: ${{ needs.scrub.result }}" in check


@pytest.mark.parametrize("mode", ["clean", "dirty", "edited", "bootstrap", "promotion"])
def test_scrub_job_only_patches_the_current_body(tmp_path, mode):
    """Exercise the actual workflow shell with a local stand-in for the pulls API."""
    body = "Fix.\r\n\r\n" + HUMAN_TRAILER
    source = tmp_path / "dev-tip.py"
    source.write_bytes((REPO / "scripts/check_attribution.py").read_bytes())
    if mode not in ("bootstrap", "promotion"):
        (tmp_path / "scripts").mkdir()
        (tmp_path / "scripts/check_attribution.py").write_bytes(
            (REPO / "scripts/check_attribution.py").read_bytes()
        )
    initial = body if mode == "clean" else body + "\r\n---\r\n" + FOOTER
    latest = initial if mode != "edited" else initial + "\nNew edit"
    for name, value in [("first", initial), ("latest", latest)]:
        (tmp_path / name).write_text(json.dumps({"body": value}))
    stub = """
    gh() {
      case "$*" in
        "api repos/o/r/pulls/7") cat first; cp latest first ;;
        "api --method PATCH repos/o/r/pulls/7 --input "*" --silent") cp "$6" patch ;;
        "api -H Accept: application/vnd.github.raw repos/o/r/contents/scripts/"*"?ref=abc123")
          cat dev-tip.py ;;
        *) exit 9 ;;
      esac
    }
    """
    shell = textwrap.dedent(job("scrub").split("        run: |\n", 1)[1])
    result = subprocess.run(  # noqa: S603 - fixed workflow shell and stub
        ["bash", "-c", stub + shell],  # noqa: S607 - use bash from PATH
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "REPO": "o/r",
            "PR_NUMBER": "7",
            "BASE_REF": "main" if mode == "promotion" else "dev",
            "HEAD_REF": "dev" if mode == "promotion" else "fix/link",
            "HEAD_SHA": "abc123",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    patch = tmp_path / "patch"
    if mode in ("dirty", "promotion"):
        assert json.loads(patch.read_text()) == {"body": body}
    else:
        assert not patch.exists()


def test_the_required_check_is_named_attribution_and_reads_the_live_description():
    check = WORKFLOW.split("\n  attribution:\n", 1)[1]
    assert "    name: attribution\n" in check
    assert 'gh api "repos/${REPO}/pulls/${PR_NUMBER}"' in check
    assert "compare/${BASE_SHA}...${HEAD_SHA}" in check


def test_no_checkout_keeps_a_credential():
    assert WORKFLOW.count("actions/checkout@") == WORKFLOW.count("persist-credentials: false")


# --- the release gate -------------------------------------------------------------------

CUT_RELEASE = (REPO / ".github" / "workflows" / "cut-release.yml").read_text(encoding="utf-8")
RELEASE = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
LOG_FORMAT = "--format=%H%x1f%B%x1e"
GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="git is not installed")


def git(cwd, *args):
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Jane Doe",
        "GIT_AUTHOR_EMAIL": "jane@example.com",
        "GIT_COMMITTER_NAME": "Jane Doe",
        "GIT_COMMITTER_EMAIL": "jane@example.com",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    return subprocess.run(  # noqa: S603 - fixed git arguments in a temporary repository
        [GIT, *args], cwd=cwd, env=env, capture_output=True, text=True, check=True
    ).stdout


@needs_git
def test_parse_log_reads_git_log_records_with_multiline_messages(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "feat: one", "-m", "Body line.")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "fix: two")
    commits = gate.parse_log(git(tmp_path, "log", LOG_FORMAT))
    assert [c["message"].splitlines()[0] for c in commits] == ["fix: two", "feat: one"]
    assert all(re.fullmatch(r"[0-9a-f]{40}", c["sha"]) for c in commits)
    assert "Body line." in commits[1]["message"]


def test_parse_log_of_nothing_is_no_commits():
    assert gate.parse_log("") == []
    assert gate.parse_log("\n") == []


@needs_git
def test_the_release_check_finds_a_trailer_in_a_shipped_commit(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "feat: one")
    git(tmp_path, "tag", "v0.1.0")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "fix: two", "-m", TRAILER)
    (tmp_path / "commits.log").write_text(git(tmp_path, "log", LOG_FORMAT, "v0.1.0..HEAD"))
    (tmp_path / "notes.md").write_text("## What's Changed\n* fix: two by @jane in #2\n")
    result = run(
        "release", "--notes", str(tmp_path / "notes.md"), "--log", str(tmp_path / "commits.log")
    )
    assert result.returncode == 1
    assert "::error title=Tooling attribution::commit " in result.stdout
    assert "an attribution footer or trailer" in result.stdout
    assert "already on main" in result.stderr
    assert "rebase" not in result.stderr


def test_the_release_check_finds_a_tool_name_in_the_notes_without_printing_it(tmp_path):
    (tmp_path / "commits.log").write_text("")
    notes = "## What's Changed\n* ::warning::" + TOOL + " wrote this by @jane in #3\n"
    (tmp_path / "notes.md").write_text(notes)
    result = run(
        "release", "--notes", str(tmp_path / "notes.md"), "--log", str(tmp_path / "commits.log")
    )
    assert result.returncode == 1
    assert result.stdout.startswith("::error title=Tooling attribution::release notes, line 2")
    assert "wrote this" not in result.stdout + result.stderr
    assert "pull request title" in result.stderr


@needs_git
def test_the_release_check_passes_clean_notes_and_commits(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "feat: one", "-m", HUMAN_TRAILER)
    (tmp_path / "commits.log").write_text(git(tmp_path, "log", LOG_FORMAT))
    (tmp_path / "notes.md").write_text(
        "## What's Changed\n* feat: one by @jane in #1\n\n**Full Changelog**: v0.1.0...v0.1.1\n"
    )
    result = run(
        "release", "--notes", str(tmp_path / "notes.md"), "--log", str(tmp_path / "commits.log")
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "release notes and 1 commit(s)" in result.stdout


def _step(workflow: str, name: str) -> str:
    """One step of a workflow: up to the next step or the next job, whichever is first."""
    start = workflow.index(f"      - name: {name}\n")
    end = re.search(r"\n      - |\n  [a-z][\w-]*:\n", workflow[start + 1 :])
    return workflow[start:] if end is None else workflow[start : start + 1 + end.start()]


def test_cut_release_checks_attribution_after_the_green_gate_and_before_tagging():
    gate_at = CUT_RELEASE.index("Require green ci and security")
    check_at = CUT_RELEASE.index("Check the release for tooling attribution")
    assert gate_at < check_at < CUT_RELEASE.index("Create the annotated tag object")
    step = _step(CUT_RELEASE, "Check the release for tooling attribution")
    assert "releases/generate-notes" in step
    assert '-f tag_name="v$VERSION" -f target_commitish="$GITHUB_SHA"' in step
    assert "git log --format='%H%x1f%B%x1e' \"$range\"" in step
    assert 'check_attribution.py" release --notes' in step
    assert "${{" not in step.split("run: |", 1)[1], "values reach the shell through env: only"


def test_release_checks_attribution_and_publishes_the_notes_it_checked():
    step = _step(RELEASE, "Create the GitHub release")
    assert "--generate-notes" not in step
    check_at = step.index('check_attribution.py" release --notes')
    create_at = step.index(
        'gh release create "$TAG" --verify-tag --title "$TAG" --notes-file "$notes"'
    )
    assert step.index("already exists") < check_at < create_at
    assert '-f tag_name="$TAG"' in step
    assert '--exclude "$TAG"' in step
    assert "${{" not in step.split("run: |", 1)[1], "values reach the shell through env: only"


@needs_git
def test_the_release_range_skips_a_tag_that_was_never_released(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "feat: one")
    git(tmp_path, "tag", "v0.1.0")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "fix: two")
    git(tmp_path, "tag", "v0.1.1")  # pushed by hand and refused: no release
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "fix: three")
    git(tmp_path, "tag", "v0.1.2")
    previous = git(
        tmp_path,
        "describe",
        "--tags",
        "--abbrev=0",
        "--match",
        "v0.1.0",
        "--exclude",
        "v0.1.2",
        "HEAD",
    ).strip()
    assert previous == "v0.1.0"


@needs_git
def test_a_separator_byte_in_a_commit_message_refuses_the_release(tmp_path):
    git(tmp_path, "init", "-q")
    message = "fix: ok\n\n\x1e" + FOOTER + "\n"
    (tmp_path / "message").write_text(message)
    git(tmp_path, "commit", "-q", "--allow-empty", "-F", str(tmp_path / "message"))
    (tmp_path / "commits.log").write_text(git(tmp_path, "log", LOG_FORMAT))
    (tmp_path / "notes.md").write_text("")
    with pytest.raises(ValueError):
        gate.parse_log((tmp_path / "commits.log").read_text())
    result = run(
        "release", "--notes", str(tmp_path / "notes.md"), "--log", str(tmp_path / "commits.log")
    )
    assert result.returncode == 1
    assert "cannot read the commit log" in result.stdout
    assert "Generated" not in result.stdout + result.stderr


def test_parse_log_refuses_a_record_without_a_full_sha():
    with pytest.raises(ValueError):
        gate.parse_log("not-a-sha\x1ffix: a\n\x1e")
    with pytest.raises(ValueError):
        gate.parse_log("d" * 40 + "\x1e")


def test_both_release_workflows_start_the_range_at_a_published_release():
    for text in (CUT_RELEASE, RELEASE):
        assert "repos/$GH_REPO/releases?per_page=100" in text
        assert "select(.draft | not) | .tag_name" in text
        assert 'match+=(--match "$released")' in text
        assert "--match 'v[0-9]*" not in text
