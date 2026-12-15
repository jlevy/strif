import doctest
import io
import re
import textwrap
from pathlib import Path
from typing import Any

import pytest

from strif import hash_string

REPO_ROOT = Path(__file__).resolve().parent.parent
README_PATH = REPO_ROOT / "README.md"
MAKEFILE_PATH = REPO_ROOT / "Makefile"
CI_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
PUBLISH_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "publish.yml"

EXPECTED_TAG_PUSH_GUARD = "github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')"

_WRITE_PERMISSION_RE = re.compile(
    r"^\s+(?:id-token|contents):\s*write(?:\s*(?:#.*))?$",
    re.MULTILINE,
)
_FENCE_OPEN_RE = re.compile(r"^(?P<indent>[ \t]*)(?P<fence>`{3,})python(?:\s.*)?$")


def _extract_readme_python_blocks(markdown: str) -> list[tuple[int, str]]:
    """Extract all fenced ```python blocks (including list-indented ones) as (line_no, code)."""
    blocks: list[tuple[int, str]] = []
    lines = markdown.splitlines()
    i = 0
    while i < len(lines):
        match = _FENCE_OPEN_RE.match(lines[i])
        if not match:
            i += 1
            continue
        indent = match.group("indent")
        fence = match.group("fence")
        close_re = re.compile(rf"^{re.escape(indent)}{re.escape(fence)}[ \t]*$")
        start_line = i + 2  # 1-based line number of first code line
        i += 1
        body: list[str] = []
        while i < len(lines) and not close_re.match(lines[i]):
            body.append(lines[i])
            i += 1
        assert i < len(lines), f"Unclosed ```python fence starting near README.md:{start_line}"
        blocks.append((start_line, textwrap.dedent("\n".join(body))))
        i += 1
    return blocks


def _split_workflow_top_level_sections(yaml_text: str) -> dict[str, str]:
    """Split a GitHub Actions workflow file into top-level key -> indented block text."""
    sections: dict[str, list[str]] = {}
    current_key: str | None = None
    for line in yaml_text.splitlines():
        if line and not line[0].isspace() and not line.startswith("#"):
            key_match = re.match(r"^([A-Za-z0-9_-]+):", line)
            if key_match:
                key = key_match.group(1)
                current_key = key
                sections[key] = [line]
                continue
        if current_key is not None:
            sections[current_key].append(line)
    return {key: "\n".join(lines) for key, lines in sections.items()}


def _parse_workflow_jobs(yaml_text: str) -> dict[str, str]:
    """Parse the `jobs:` section of a GitHub Actions workflow into {job_id: job_block}."""
    sections = _split_workflow_top_level_sections(yaml_text)
    jobs_section = sections.get("jobs")
    assert jobs_section is not None, "Workflow is missing top-level `jobs:` section"

    jobs: dict[str, list[str]] = {}
    current_job: str | None = None
    for line in jobs_section.splitlines()[1:]:
        job_match = re.match(r"^  ([A-Za-z0-9_-]+):\s*(?:#.*)?$", line)
        if job_match:
            job_id = job_match.group(1)
            current_job = job_id
            jobs[job_id] = [line]
            continue
        if current_job is not None:
            jobs[current_job].append(line)
    return {job_id: "\n".join(lines) for job_id, lines in jobs.items()}


def _extract_job_if_condition(job_block: str) -> str | None:
    match = re.search(r"^    if:\s*(.+?)(?:\s+#.*)?$", job_block, re.MULTILINE)
    return match.group(1).strip() if match else None


def test_publish_workflow_guards_every_privileged_job_and_checks_master_ancestry():
    text = PUBLISH_WORKFLOW_PATH.read_text(encoding="utf-8")
    sections = _split_workflow_top_level_sections(text)

    # Top-level permissions must remain read-only.
    top_permissions = sections.get("permissions", "")
    assert not _WRITE_PERMISSION_RE.search(top_permissions), (
        "publish.yml top-level permissions must not grant write access"
    )

    jobs = _parse_workflow_jobs(text)
    assert {"build-and-verify", "publish-pypi", "github-release"} <= set(jobs)

    privileged_jobs: list[str] = []
    for job_id, block in jobs.items():
        if _WRITE_PERMISSION_RE.search(block):
            privileged_jobs.append(job_id)
            assert _extract_job_if_condition(block) == EXPECTED_TAG_PUSH_GUARD, (
                f"Job {job_id!r} requests write permissions without exact tag-push guard"
            )

    assert privileged_jobs, "Expected at least one privileged publish job in publish.yml"
    assert set(privileged_jobs) == {"publish-pypi", "github-release"}

    build_job = jobs["build-and-verify"]
    assert not _WRITE_PERMISSION_RE.search(build_job)
    assert "git merge-base --is-ancestor" in build_job
    assert EXPECTED_TAG_PUSH_GUARD in build_job


def test_workflows_and_makefile_keep_uv_toml_single_source_of_truth_and_aligned_build():
    for workflow_path in (CI_WORKFLOW_PATH, PUBLISH_WORKFLOW_PATH):
        text = workflow_path.read_text(encoding="utf-8")
        assert "UV_EXCLUDE_NEWER" not in text, (
            f"{workflow_path.name} should rely on uv.toml instead of setting UV_EXCLUDE_NEWER"
        )
        assert "UV_CONFIG_FILE: ${{ github.workspace }}/uv.toml" in text
        assert "uv build --no-build-isolation --python" in text

    makefile_text = MAKEFILE_PATH.read_text(encoding="utf-8")
    assert re.search(r"^unexport UV_EXCLUDE_NEWER\s*$", makefile_text, re.MULTILINE)
    assert not re.search(r"^export UV_EXCLUDE_NEWER\b", makefile_text, re.MULTILINE)
    assert "--locked --no-sync" not in makefile_text
    assert "--no-sync --locked" not in makefile_text


def test_readme_python_blocks_execute_cleanly_in_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    readme_text = README_PATH.read_text(encoding="utf-8")
    blocks = _extract_readme_python_blocks(readme_text)
    assert len(blocks) >= 8, f"Expected at least 8 ```python blocks in README.md, got {len(blocks)}"

    script_blocks: list[tuple[int, str]] = []
    doctest_blocks: list[tuple[int, str]] = []
    for line_no, code in blocks:
        if any(line.startswith(">>> ") for line in code.splitlines()):
            doctest_blocks.append((line_no, code))
        else:
            script_blocks.append((line_no, code))

    assert script_blocks, "Expected runnable script blocks in README.md"
    assert doctest_blocks, "Expected at least one doctest block in README.md"

    recipe_namespace: dict[str, Any] | None = None
    for idx, (line_no, code) in enumerate(script_blocks):
        block_dir = tmp_path / f"readme_block_{idx}"
        block_dir.mkdir()
        monkeypatch.chdir(block_dir)
        namespace: dict[str, Any] = {}
        exec(compile(code, f"README.md:{line_no}", "exec"), namespace)
        if "legacy_clean_alphanum_hash" in namespace:
            recipe_namespace = namespace

    # Verify the v3.1.0 migration recipe actually runs and reproduces pre-3.2.0 formatting.
    assert recipe_namespace is not None, "Expected legacy hash migration recipe in README.md"
    legacy_clean_alphanum_hash = recipe_namespace["legacy_clean_alphanum_hash"]
    legacy_file_mtime_hash = recipe_namespace["legacy_file_mtime_hash"]

    assert legacy_clean_alphanum_hash("foo") == f"foo_{hash_string('foo', 'sha1').base36}"
    long_input = "a" * 50
    long_legacy = legacy_clean_alphanum_hash(long_input, max_length=64)
    assert len(long_legacy) == 65  # v3.1.0 did not subtract 1 for the "_" separator.

    sample_file = tmp_path / "sample-data.txt"
    sample_file.write_text("hello", encoding="utf-8")
    st = sample_file.stat()
    expected_legacy_mtime = legacy_clean_alphanum_hash(
        f"{sample_file.name}-{st.st_size}-{st.st_mtime_ns}"
    )
    assert legacy_file_mtime_hash(sample_file) == expected_legacy_mtime

    # Verify every doctest block in a fresh empty namespace.
    parser = doctest.DocTestParser()
    total_attempted = 0
    for line_no, code in doctest_blocks:
        test = parser.get_doctest(code, {}, f"README.md:{line_no}", str(README_PATH), line_no)
        runner = doctest.DocTestRunner()
        output = io.StringIO()
        result = runner.run(test, out=output.write)
        assert result.attempted > 0
        assert result.failed == 0, f"Doctest failed at README.md:{line_no}:\n{output.getvalue()}"
        total_attempted += result.attempted
    assert total_attempted >= 5
