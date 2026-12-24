"""Tests for devtools/verify_network_fs.py (including negative overlap-oracle probe)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from devtools import verify_network_fs  # noqa: E402


def test_count_overlaps_distinguishes_clean_handoff_from_violation():
    assert verify_network_fs.count_overlaps([]) == 0
    # Strict handoff between workers 0 and 1 (boundary equality is not overlap).
    assert verify_network_fs.count_overlaps([[(1.0, 2.0), (3.0, 4.0)], [(2.0, 3.0)]]) == 0
    # Genuine overlap between distinct workers.
    assert verify_network_fs.count_overlaps([[(1.0, 2.5)], [(2.0, 3.0)]]) == 1
    # Overlapping timestamps recorded by the same worker id do not count as cross-worker overlap.
    assert verify_network_fs.count_overlaps([[(1.0, 2.5), (2.0, 3.0)]]) == 0


def test_overlap_oracle_passes_real_lock_and_catches_broken_lock(tmp_path: Path):
    good = verify_network_fs.run_overlap_oracle(
        [tmp_path],
        processes=3,
        holds=8,
        hold_seconds=0.002,
        gap_max_seconds=0.002,
    )
    assert good.error is None
    assert good.overlaps == 0
    assert good.completed_holds == 24

    # Known-failure negative probe: a broken no-op lock MUST produce overlaps.
    bad = verify_network_fs.run_overlap_oracle(
        [tmp_path],
        processes=4,
        holds=12,
        hold_seconds=0.01,
        gap_max_seconds=0.0,
        broken_lock=True,
    )
    assert bad.overlaps > 0
    assert bad.completed_holds == 48


def test_overlap_oracle_reports_blocked_workers(tmp_path: Path):
    result = verify_network_fs.run_overlap_oracle(
        [tmp_path], processes=2, holds=1000, hold_seconds=0.05, time_limit=1.0
    )
    assert result.error == "workers did not finish within 1 s"
    assert result.completed_holds < result.expected_holds


def test_verify_network_fs_cli_negative_probe_and_json_summary(tmp_path: Path):
    assert verify_network_fs.main(["--self-test-broken-lock", str(tmp_path)]) == 0

    summary_path = tmp_path / "summary.json"
    exit_code = verify_network_fs.main(
        [
            str(tmp_path),
            "--processes",
            "2",
            "--holds",
            "5",
            "--sigkill-seconds",
            "0",
            "--json-out",
            str(summary_path),
        ]
    )
    assert exit_code == 0
    data = json.loads(summary_path.read_text(encoding="utf-8"))
    assert data["passed"] is True
    assert data["overlap_oracle"]["overlaps"] == 0
    assert data["invariants"]["foreign_sibling_retired"] is True
    assert data["invariants"]["operator_release_ok"] is True
    # On local APFS / ext4 / tmpfs / NTFS test runners, tmp_path should classify as local.
    if sys.platform in ("darwin", "win32"):
        assert data["invariants"]["is_verified_local_fs"] is True


@pytest.mark.skipif(os.name == "nt", reason="SIGKILL stress requires POSIX")
def test_sigkill_stress_recovers_cleanly_with_zero_overlaps(tmp_path: Path):
    result = verify_network_fs.run_sigkill_stress(
        [tmp_path],
        workers=3,
        duration_seconds=1.5,
        kill_interval_min=0.1,
        kill_interval_max=0.2,
    )
    assert result.error is None
    assert result.overlaps == 0
    assert result.completed_holds > 0
    assert result.kills > 0
