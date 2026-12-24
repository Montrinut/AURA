"""Filter workers on hard constraints before applying the plan §10 score."""

from dataclasses import dataclass
from math import fsum

from app.security.policy import PolicyDecision
from app.workers.base import WorkerHealth


def _check_fraction(name: str, value: float) -> None:
    if not 0 <= value <= 1:
        raise ValueError(f"{name} must be between 0 and 1")


@dataclass(frozen=True, slots=True, kw_only=True)
class HostHeadroom:
    cpu_fraction: float | None
    ram_mib: int | None
    vram_mib: int | None

    def __post_init__(self) -> None:
        if self.cpu_fraction is not None:
            _check_fraction("available CPU fraction", self.cpu_fraction)
        if any(
            value is not None and value < 0 for value in (self.ram_mib, self.vram_mib)
        ):
            raise ValueError("available RAM and VRAM must be nonnegative")


@dataclass(frozen=True, slots=True, kw_only=True)
class ResourceDemand:
    cpu_fraction: float
    ram_mib: int
    vram_mib: int

    def __post_init__(self) -> None:
        _check_fraction("required CPU fraction", self.cpu_fraction)
        if self.ram_mib < 0 or self.vram_mib < 0:
            raise ValueError("required RAM and VRAM must be nonnegative")


@dataclass(frozen=True, slots=True, kw_only=True)
class RankingInputs:
    capability: float
    speed: float
    reliability: float
    quota_headroom: float | None

    def __post_init__(self) -> None:
        _check_fraction("capability", self.capability)
        _check_fraction("speed", self.speed)
        _check_fraction("reliability", self.reliability)
        if self.quota_headroom is not None:
            _check_fraction("quota headroom", self.quota_headroom)


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkerCandidate:
    worker_id: str
    capabilities: frozenset[str]
    is_cloud: bool
    health: WorkerHealth
    policy: PolicyDecision
    demand: ResourceDemand
    free_slots: int | None
    ranking: RankingInputs
    provider_allowed: bool = False
    authenticated: bool = False
    account_group: str | None = None
    approval_verified: bool = False

    def __post_init__(self) -> None:
        if not self.worker_id.strip():
            raise ValueError("worker ID must not be blank")
        if self.free_slots is not None and self.free_slots < 0:
            raise ValueError("free slots must be nonnegative")
        if self.account_group is not None and not self.account_group.strip():
            raise ValueError("account group must not be blank")


@dataclass(frozen=True, slots=True, kw_only=True)
class RouteRequest:
    capability: str
    local_only: bool
    network_online: bool | None
    headroom: HostHeadroom
    requested_worker: str | None = None


@dataclass(frozen=True, slots=True)
class CandidateAssessment:
    worker_id: str
    score: float | None
    reasons: tuple[str, ...]
    quota_headroom: float | None
    quota_known: bool


@dataclass(frozen=True, slots=True)
class RouteDecision:
    selected_worker: str | None
    reason: str
    assessments: tuple[CandidateAssessment, ...]


_HEALTH_REASONS = {
    WorkerHealth.AUTH_REQUIRED: "Worker requires sign-in.",
    WorkerHealth.RATE_LIMITED: "Worker is rate-limited.",
    WorkerHealth.UNAVAILABLE: "Worker is unavailable.",
    WorkerHealth.DISABLED: "Worker is disabled.",
    WorkerHealth.UNKNOWN: "Worker readiness is unknown.",
}

type ResourceCheck = tuple[str, float | None, float]


def _resource_checks(
    headroom: HostHeadroom, demand: ResourceDemand
) -> tuple[ResourceCheck, ...]:
    return (
        ("CPU", headroom.cpu_fraction, demand.cpu_fraction),
        ("RAM", headroom.ram_mib, demand.ram_mib),
        ("VRAM", headroom.vram_mib, demand.vram_mib),
    )


def _exclusions(
    request: RouteRequest,
    candidate: WorkerCandidate,
    resources: tuple[ResourceCheck, ...],
    limited_accounts: frozenset[str],
) -> list[str]:
    if (
        request.requested_worker is not None
        and candidate.worker_id != request.requested_worker
    ):
        return ["A different worker was requested."]

    reasons = []
    if request.capability not in candidate.capabilities:
        reasons.append("Worker does not support the required capability.")
    if candidate.health != WorkerHealth.AVAILABLE:
        reasons.append(
            _HEALTH_REASONS.get(candidate.health, "Worker readiness is unknown.")
        )
    if candidate.policy not in (PolicyDecision.ALLOW, PolicyDecision.REQUIRE_APPROVAL):
        reasons.append("Policy denies the requested action.")
    elif (
        candidate.policy == PolicyDecision.REQUIRE_APPROVAL or candidate.is_cloud
    ) and not candidate.approval_verified:
        reasons.append("An approved scope is required by policy.")

    if candidate.is_cloud:
        if request.local_only:
            reasons.append("Task data is local-only.")
        if request.network_online is False:
            reasons.append("Network is offline.")
        elif request.network_online is None:
            reasons.append("Network connectivity is unknown.")
        if not candidate.provider_allowed:
            reasons.append("Provider has not authorized this adapter.")
        if not candidate.authenticated:
            reasons.append("Cloud sign-in is unverified.")
        if candidate.account_group is None:
            reasons.append("Cloud account group is unknown.")
        elif candidate.account_group in limited_accounts:
            reasons.append("Cloud account is rate-limited or out of quota.")
    if candidate.ranking.quota_headroom == 0:
        reasons.append("Worker quota is exhausted.")

    if candidate.free_slots is None:
        reasons.append("Worker concurrency headroom is unknown.")
    elif candidate.free_slots == 0:
        reasons.append("Worker has no free concurrency slots.")
    for name, available, required in resources:
        if required == 0:
            continue
        if available is None:
            reasons.append(f"Available {name} is unknown.")
        elif available < required:
            reasons.append(f"Insufficient {name} headroom.")
    return reasons


def _hardware_score(resources: tuple[ResourceCheck, ...]) -> float:
    margins = []
    for _, available, required in resources:
        if required > 0:
            assert available is not None and available >= required
            margins.append((available - required) / available)
    return min(margins, default=1.0)


def _assess(
    request: RouteRequest, candidate: WorkerCandidate, limited_accounts: frozenset[str]
) -> CandidateAssessment:
    resources = _resource_checks(request.headroom, candidate.demand)
    reasons = _exclusions(request, candidate, resources, limited_accounts)
    quota = candidate.ranking.quota_headroom
    score = None
    if not reasons:
        ranking = candidate.ranking
        score = fsum(
            (
                0.40 * ranking.capability,
                0.20 * ranking.speed,
                0.15 * (0.5 if quota is None else quota),
                0.15 * _hardware_score(resources),
                0.05 * ranking.reliability,
            )
        )
        reasons.append("Worker satisfies the routing requirements.")
        if quota is None:
            reasons.append(
                "Quota is unknown. Ranking uses a neutral quota contribution."
            )
    return CandidateAssessment(
        candidate.worker_id, score, tuple(reasons), quota, quota is not None
    )


def route(
    request: RouteRequest, candidates: tuple[WorkerCandidate, ...]
) -> RouteDecision:
    """Rank eligible workers from trusted inputs without starting or reserving work."""
    worker_ids = {candidate.worker_id for candidate in candidates}
    if len(worker_ids) != len(candidates):
        raise ValueError("worker IDs must be unique")
    limited_accounts = frozenset(
        candidate.account_group
        for candidate in candidates
        if candidate.is_cloud
        and candidate.account_group is not None
        and (
            candidate.health == WorkerHealth.RATE_LIMITED
            or candidate.ranking.quota_headroom == 0
        )
    )
    assessments = tuple(
        _assess(request, candidate, limited_accounts)
        for candidate in sorted(candidates, key=lambda candidate: candidate.worker_id)
    )
    # Assessments are sorted by ID, so the first candidate at the maximum
    # score wins an exact tie regardless of input order.
    selected: CandidateAssessment | None = None
    best_score = -1.0
    for assessment in assessments:
        if assessment.score is not None and assessment.score > best_score:
            selected = assessment
            best_score = assessment.score
    if selected is not None:
        reason = (
            "The requested worker meets the routing requirements."
            if request.requested_worker is not None
            else f"Highest eligible weighted score ({best_score:.3f})."
        )
        return RouteDecision(selected.worker_id, reason, assessments)
    if request.requested_worker is not None:
        reason = (
            "The requested worker does not meet the routing requirements."
            if request.requested_worker in worker_ids
            else "The requested worker is not registered."
        )
        return RouteDecision(None, reason, assessments)
    return RouteDecision(None, "No worker meets the routing requirements.", assessments)
