from dataclasses import replace
from math import inf, nan

import pytest

from app.routing.router import (
    HostHeadroom,
    RankingInputs,
    ResourceDemand,
    RouteRequest,
    WorkerCandidate,
    route,
)
from app.security.policy import PolicyDecision
from app.workers.base import WorkerHealth

HOST = HostHeadroom(cpu_fraction=0.8, ram_mib=8192, vram_mib=4096)
DEMAND = ResourceDemand(cpu_fraction=0.4, ram_mib=4096, vram_mib=1024)
NO_DEMAND = ResourceDemand(cpu_fraction=0, ram_mib=0, vram_mib=0)
RANKING = RankingInputs(capability=0.8, speed=0.6, reliability=0.9, quota_headroom=None)
REQUEST = RouteRequest(
    capability="review",
    local_only=False,
    network_online=True,
    headroom=HOST,
)
LOCAL = WorkerCandidate(
    worker_id="local",
    capabilities=frozenset({"review"}),
    is_cloud=False,
    health=WorkerHealth.AVAILABLE,
    policy=PolicyDecision.ALLOW,
    demand=DEMAND,
    free_slots=1,
    ranking=RANKING,
)
CLOUD = replace(
    LOCAL,
    worker_id="cloud",
    is_cloud=True,
    provider_allowed=True,
    authenticated=True,
    account_group="provider-account-a",
    policy=PolicyDecision.REQUIRE_APPROVAL,
    approval_verified=True,
)


@pytest.mark.parametrize(
    ("route_request", "candidate", "reason"),
    [
        (
            REQUEST,
            replace(LOCAL, capabilities=frozenset({"chat"})),
            "Worker does not support the required capability.",
        ),
        (
            REQUEST,
            replace(LOCAL, health=WorkerHealth.UNAVAILABLE),
            "Worker is unavailable.",
        ),
        (
            REQUEST,
            replace(LOCAL, health=WorkerHealth.UNKNOWN),
            "Worker readiness is unknown.",
        ),
        (REQUEST, replace(CLOUD, health=WorkerHealth.DISABLED), "Worker is disabled."),
        (
            REQUEST,
            replace(CLOUD, health=WorkerHealth.AUTH_REQUIRED),
            "Worker requires sign-in.",
        ),
        (
            REQUEST,
            replace(CLOUD, health=WorkerHealth.RATE_LIMITED),
            "Worker is rate-limited.",
        ),
        (
            REQUEST,
            replace(CLOUD, policy=PolicyDecision.DENY),
            "Policy denies the requested action.",
        ),
        (
            REQUEST,
            replace(CLOUD, approval_verified=False),
            "An approved scope is required by policy.",
        ),
        (
            REQUEST,
            replace(CLOUD, policy=PolicyDecision.ALLOW, approval_verified=False),
            "An approved scope is required by policy.",
        ),
        (replace(REQUEST, local_only=True), CLOUD, "Task data is local-only."),
        (replace(REQUEST, network_online=False), CLOUD, "Network is offline."),
        (
            replace(REQUEST, network_online=None),
            CLOUD,
            "Network connectivity is unknown.",
        ),
        (
            REQUEST,
            replace(CLOUD, provider_allowed=False),
            "Provider has not authorized this adapter.",
        ),
        (REQUEST, replace(CLOUD, authenticated=False), "Cloud sign-in is unverified."),
        (
            REQUEST,
            replace(CLOUD, account_group=None),
            "Cloud account group is unknown.",
        ),
        (
            REQUEST,
            replace(CLOUD, ranking=replace(RANKING, quota_headroom=0)),
            "Worker quota is exhausted.",
        ),
        (
            REQUEST,
            replace(LOCAL, free_slots=None),
            "Worker concurrency headroom is unknown.",
        ),
        (
            REQUEST,
            replace(LOCAL, free_slots=0),
            "Worker has no free concurrency slots.",
        ),
        (
            replace(REQUEST, headroom=replace(HOST, cpu_fraction=0.39)),
            LOCAL,
            "Insufficient CPU headroom.",
        ),
        (
            replace(REQUEST, headroom=replace(HOST, ram_mib=4095)),
            LOCAL,
            "Insufficient RAM headroom.",
        ),
        (
            replace(REQUEST, headroom=replace(HOST, vram_mib=1023)),
            LOCAL,
            "Insufficient VRAM headroom.",
        ),
        (
            replace(REQUEST, headroom=replace(HOST, cpu_fraction=None)),
            LOCAL,
            "Available CPU is unknown.",
        ),
        (
            replace(REQUEST, headroom=replace(HOST, ram_mib=None)),
            LOCAL,
            "Available RAM is unknown.",
        ),
        (
            replace(REQUEST, headroom=replace(HOST, vram_mib=None)),
            LOCAL,
            "Available VRAM is unknown.",
        ),
    ],
)
def test_hard_constraints_exclude_before_scoring(route_request, candidate, reason):
    decision = route(route_request, (candidate,))
    assert decision.selected_worker is None
    assert decision.assessments[0].score is None
    assert reason in decision.assessments[0].reasons


@pytest.mark.parametrize(
    "limited",
    [
        replace(CLOUD, health=WorkerHealth.RATE_LIMITED),
        replace(CLOUD, ranking=replace(RANKING, quota_headroom=0)),
    ],
)
def test_rate_limit_or_exhaustion_blocks_account_aliases(limited):
    alias = replace(CLOUD, worker_id="alias")
    alternative = replace(CLOUD, worker_id="other", account_group="provider-account-b")
    decision = route(REQUEST, (limited, alias, alternative))
    assert decision.selected_worker == "other"
    assert decision.assessments[0].worker_id == "alias"
    assert decision.assessments[0].score is None
    assert (
        "Cloud account is rate-limited or out of quota."
        in decision.assessments[0].reasons
    )


def test_explicit_choice_must_qualify_and_does_not_fall_back():
    better = replace(
        CLOUD,
        ranking=RankingInputs(capability=1, speed=1, reliability=1, quota_headroom=1),
    )
    assert route(REQUEST, (LOCAL, better)).selected_worker == "cloud"

    requested = replace(REQUEST, requested_worker="local")
    chosen = route(requested, (LOCAL, better))
    assert chosen.selected_worker == "local"
    assert chosen.assessments[0].reasons == ("A different worker was requested.",)

    denied = route(requested, (replace(LOCAL, policy=PolicyDecision.DENY), better))
    assert denied.selected_worker is None
    assert "does not meet" in denied.reason
    missing = route(requested, (better,))
    assert missing.selected_worker is None
    assert "not registered" in missing.reason


def test_unknown_quota_is_neutral_and_remains_explicitly_unknown():
    known = replace(
        LOCAL, worker_id="observed", ranking=replace(RANKING, quota_headroom=0.5)
    )
    decision = route(REQUEST, (known, LOCAL))
    unknown, observed = decision.assessments
    # The limiting hardware margin is 0.5 for both CPU and RAM.
    expected = 0.40 * 0.8 + 0.20 * 0.6 + 0.15 * 0.5 + 0.15 * 0.5 + 0.05 * 0.9
    assert unknown.score == pytest.approx(expected)
    assert unknown.score == observed.score
    assert unknown.quota_headroom is None and not unknown.quota_known
    assert (
        "Quota is unknown. Ranking uses a neutral quota contribution."
        in unknown.reasons
    )
    assert observed.quota_headroom == 0.5 and observed.quota_known


def test_resource_threshold_equality_and_deterministic_rank_ties():
    constrained = replace(
        REQUEST, headroom=HostHeadroom(cpu_fraction=0.4, ram_mib=4096, vram_mib=1024)
    )
    first = replace(LOCAL, worker_id="a-worker")
    second = replace(LOCAL, worker_id="z-worker")
    decision = route(constrained, (second, first))
    assert decision.selected_worker == "a-worker"
    assert decision == route(constrained, (first, second))
    assert decision.assessments[0].score == pytest.approx(
        0.40 * 0.8 + 0.20 * 0.6 + 0.15 * 0.5 + 0.05 * 0.9
    )


def test_offline_local_with_no_resource_demand_keeps_unknown_headroom_eligible():
    offline = replace(
        REQUEST,
        local_only=True,
        network_online=False,
        headroom=HostHeadroom(cpu_fraction=None, ram_mib=None, vram_mib=None),
    )
    local = replace(LOCAL, demand=NO_DEMAND)
    assert route(offline, (CLOUD, local)).selected_worker == "local"


def test_empty_candidates_return_a_rejection_with_no_fake_score():
    decision = route(REQUEST, ())
    assert decision.selected_worker is None
    assert decision.assessments == ()
    assert "No worker" in decision.reason


def test_duplicate_worker_ids_are_rejected():
    with pytest.raises(ValueError, match="worker IDs must be unique"):
        route(REQUEST, (LOCAL, LOCAL))


@pytest.mark.parametrize("invalid", [-0.1, 1.1, nan, inf])
def test_invalid_normalized_inputs_are_rejected(invalid):
    with pytest.raises(ValueError, match="quota headroom"):
        replace(RANKING, quota_headroom=invalid)
    with pytest.raises(ValueError, match="available CPU"):
        replace(HOST, cpu_fraction=invalid)
