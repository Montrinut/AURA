import pytest

from tools.devboard.devboard import DEFAULT_ROOT, STATUSES, build_status


def test_repository_preserves_the_completed_baseline():
    status = build_status(DEFAULT_ROOT)

    assert status["warnings"] == []
    assert status["scopes"]["baseline"]["total"] == 58
    assert status["scopes"]["baseline"]["counts"]["done"] == 58
    assert status["scopes"]["upgrade"]["total"] >= 13
    for name in (*STATUSES, "unknown"):
        assert status["totals"][name] == sum(
            scope["counts"][name] for scope in status["scopes"].values()
        )


@pytest.mark.parametrize("phase_number", [7, 8, 13])
def test_task_counts_follow_the_phase_boundary(tmp_path, phase_number):
    (tmp_path / "TASKS.md").write_text(
        f"## Phase {phase_number} — Fixture\n"
        f"### P{phase_number}-01 Sample task\n"
        "- status: blocked\n"
        "- owner: codex\n"
        "- depends_on: -\n"
        "- goal: Verify scope counters.\n"
        "- acceptance:\n"
        "  - Count the task under its phase.\n"
        "- verify: Example check.\n",
        encoding="utf-8",
    )

    status = build_status(tmp_path)

    scope = "baseline" if phase_number == 7 else "upgrade"
    assert status["scopes"][scope]["counts"]["blocked"] == 1
    assert status["scopes"][scope]["total"] == status["task_count"] == 1
