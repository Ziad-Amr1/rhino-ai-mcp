"""Deterministic seeded multi-objective Pareto optimization engine (NSGA-II).

Separates hard feasibility constraints from competing design objectives and uses
the authoritative Python geometry/sightline evaluators directly (no ML surrogates).
"""

from dataclasses import dataclass
import random
from types import MappingProxyType
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from sightline.curved_layout import CurvedLayoutConfig, build_curved_seating_scene
from sightline.formulas import solve_isocidomal_profile
from sightline.geometry_models import SightlineScenePlan
from sightline.models import SightlineParameters
from sightline.ray_models import RayCastConfig, SceneVisibilityReport
from sightline.visibility import evaluate_scene_visibility_3d


@dataclass(frozen=True)
class DesignVariable:
    """Continuous or discrete parameter range explored by the deterministic optimizer."""

    name: str
    low: float
    high: float
    step: Optional[float] = None


@dataclass(frozen=True)
class OptimizationObjective:
    """Named optimization objective ('min' or 'max')."""

    name: str
    sense: str = "max"

    def __post_init__(self) -> None:
        if self.sense not in ("min", "max"):
            raise ValueError(f"Objective sense must be 'min' or 'max', got '{self.sense}'.")


@dataclass(frozen=True)
class CandidateEvaluation:
    """Deterministic evaluated candidate point in design & objective space."""

    candidate_id: str
    variables: Mapping[str, float]
    objectives: Mapping[str, float]
    feasible: bool
    constraint_violations: Tuple[str, ...]
    rank: int = 0
    crowding_distance: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "variables", MappingProxyType(dict(self.variables)))
        object.__setattr__(self, "objectives", MappingProxyType(dict(self.objectives)))
        object.__setattr__(self, "constraint_violations", tuple(self.constraint_violations))


@dataclass(frozen=True)
class ParetoResult:
    """Completed deterministic multi-objective optimization run."""

    seed: int
    generations: int
    population_size: int
    total_evaluations: int
    pareto_front: Tuple[CandidateEvaluation, ...]
    all_candidates: Tuple[CandidateEvaluation, ...]


def _dominates(a: CandidateEvaluation, b: CandidateEvaluation, objectives: Sequence[OptimizationObjective]) -> bool:
    """Constrained NSGA-II dominance: feasible dominates infeasible; smaller violation dominates."""
    if a.feasible and not b.feasible:
        return True
    if not a.feasible and b.feasible:
        return False
    if not a.feasible and not b.feasible:
        return len(a.constraint_violations) < len(b.constraint_violations)

    better_or_eq = True
    strictly_better = False
    for obj in objectives:
        va = a.objectives[obj.name]
        vb = b.objectives[obj.name]
        if obj.sense == "max":
            if va < vb - 1e-12:
                better_or_eq = False
                break
            if va > vb + 1e-12:
                strictly_better = True
        else:
            if va > vb + 1e-12:
                better_or_eq = False
                break
            if va < vb - 1e-12:
                strictly_better = True
    return better_or_eq and strictly_better


def _fast_non_dominated_sort(
    pop: List[CandidateEvaluation],
    objectives: Sequence[OptimizationObjective],
) -> List[List[int]]:
    n = len(pop)
    dom_set: List[List[int]] = [[] for _ in range(n)]
    dom_count = [0] * n
    fronts: List[List[int]] = [[]]

    for p in range(n):
        for q in range(n):
            if p == q:
                continue
            if _dominates(pop[p], pop[q], objectives):
                dom_set[p].append(q)
            elif _dominates(pop[q], pop[p], objectives):
                dom_count[p] += 1
        if dom_count[p] == 0:
            fronts[0].append(p)

    i = 0
    while i < len(fronts) and fronts[i]:
        next_front: List[int] = []
        for p in fronts[i]:
            for q in dom_set[p]:
                dom_count[q] -= 1
                if dom_count[q] == 0:
                    next_front.append(q)
        i += 1
        if next_front:
            fronts.append(next_front)
    return fronts


def _assign_crowding(
    pop: List[CandidateEvaluation],
    front: List[int],
    objectives: Sequence[OptimizationObjective],
) -> Dict[int, float]:
    dist = {idx: 0.0 for idx in front}
    if len(front) <= 2:
        for idx in front:
            dist[idx] = float("inf")
        return dist
    for obj in objectives:
        ordered = sorted(front, key=lambda idx: pop[idx].objectives[obj.name])
        dist[ordered[0]] = float("inf")
        dist[ordered[-1]] = float("inf")
        v_min = pop[ordered[0]].objectives[obj.name]
        v_max = pop[ordered[-1]].objectives[obj.name]
        span = v_max - v_min
        if span <= 1e-12:
            continue
        for k in range(1, len(ordered) - 1):
            prev_v = pop[ordered[k - 1]].objectives[obj.name]
            next_v = pop[ordered[k + 1]].objectives[obj.name]
            dist[ordered[k]] += (next_v - prev_v) / span
    return dist


def _snap_var(val: float, var: DesignVariable) -> float:
    clamped = max(var.low, min(var.high, val))
    if var.step is not None and var.step > 0.0:
        steps = round((clamped - var.low) / var.step)
        clamped = max(var.low, min(var.high, var.low + steps * var.step))
    return round(clamped, 6)


def optimize_arena_design(
    evaluator_fn: Callable[[Mapping[str, float]], Tuple[Mapping[str, float], Tuple[str, ...]]],
    variables: Sequence[DesignVariable],
    objectives: Sequence[OptimizationObjective],
    population_size: int = 12,
    generations: int = 4,
    seed: int = 42,
) -> ParetoResult:
    """Run deterministic seeded NSGA-II optimization over DesignVariable specs."""
    if population_size < 4 or generations < 1:
        raise ValueError("Require population_size >= 4 and generations >= 1.")
    rng = random.Random(seed)
    eval_counter = 0

    def _eval(vec: Dict[str, float]) -> CandidateEvaluation:
        nonlocal eval_counter
        eval_counter += 1
        objs, violations = evaluator_fn(vec)
        return CandidateEvaluation(
            candidate_id=f"CAND_{eval_counter:04d}",
            variables=vec,
            objectives=objs,
            feasible=(len(violations) == 0),
            constraint_violations=violations,
        )

    pop: List[CandidateEvaluation] = []
    for _ in range(population_size):
        vec = {v.name: _snap_var(rng.uniform(v.low, v.high), v) for v in variables}
        pop.append(_eval(vec))

    for _gen in range(generations):
        children: List[CandidateEvaluation] = []
        while len(children) < population_size:
            p1 = rng.choice(pop)
            p2 = rng.choice(pop)
            pa = p1 if _dominates(p1, p2, objectives) else p2
            pb = rng.choice(pop)
            child_vec: Dict[str, float] = {}
            for v in variables:
                alpha = rng.uniform(-0.1, 1.1)
                val = pa.variables[v.name] + alpha * (pb.variables[v.name] - pa.variables[v.name])
                if rng.random() < 0.25:
                    val += rng.gauss(0.0, 0.15 * (v.high - v.low))
                child_vec[v.name] = _snap_var(val, v)
            children.append(_eval(child_vec))

        combined = pop + children
        fronts = _fast_non_dominated_sort(combined, objectives)
        next_pop: List[CandidateEvaluation] = []
        for rank_idx, fr in enumerate(fronts):
            cd_map = _assign_crowding(combined, fr, objectives)
            ranked = [
                CandidateEvaluation(
                    candidate_id=combined[idx].candidate_id,
                    variables=combined[idx].variables,
                    objectives=combined[idx].objectives,
                    feasible=combined[idx].feasible,
                    constraint_violations=combined[idx].constraint_violations,
                    rank=rank_idx,
                    crowding_distance=cd_map[idx],
                )
                for idx in fr
            ]
            if len(next_pop) + len(ranked) <= population_size:
                next_pop.extend(ranked)
            else:
                ranked.sort(key=lambda c: c.crowding_distance, reverse=True)
                needed = population_size - len(next_pop)
                next_pop.extend(ranked[:needed])
                break
        pop = next_pop

    final_fronts = _fast_non_dominated_sort(pop, objectives)
    pareto_indices = final_fronts[0] if final_fronts else []
    pareto = tuple(pop[i] for i in pareto_indices)
    return ParetoResult(
        seed=seed,
        generations=generations,
        population_size=population_size,
        total_evaluations=eval_counter,
        pareto_front=pareto,
        all_candidates=tuple(pop),
    )


def optimize_curved_arena_profile(
    num_rows: int = 6,
    first_row_distance_m: float = 8.0,
    arc_sweep_deg: float = 80.0,
    num_aisles: int = 2,
    staggered: bool = False,
    population_size: int = 12,
    generations: int = 4,
    seed: int = 42,
) -> ParetoResult:
    """Optimize curved bowl parameters balancing 3D clear %, capacity, and rake steepness."""
    variables = (
        DesignVariable("target_c_value_m", 0.080, 0.160, step=0.010),
        DesignVariable("row_tread_m", 0.80, 1.00, step=0.05),
        DesignVariable("first_row_eye_above_aps_m", 0.65, 1.05, step=0.05),
    )
    objectives = (
        OptimizationObjective("clear_primary_pct", "max"),
        OptimizationObjective("built_seats", "max"),
        OptimizationObjective("max_abs_rake_deg", "min"),
    )

    def _evaluate(vec: Mapping[str, float]) -> Tuple[Mapping[str, float], Tuple[str, ...]]:
        violations: List[str] = []
        params = SightlineParameters(
            num_rows=num_rows,
            first_row_distance_m=first_row_distance_m,
            row_tread_m=float(vec["row_tread_m"]),
            stage_height_m=1.00,
            aps_height_above_stage_m=0.10,
            first_row_eye_above_aps_m=float(vec["first_row_eye_above_aps_m"]),
            eye_height_m=1.12,
            head_top_offset_m=0.10,
            target_c_value_m=float(vec["target_c_value_m"]),
            staggered=staggered,
            seat_width_m=0.50,
            max_rake_angle_deg=34.0,
        )
        study = solve_isocidomal_profile(params)
        if not study.all_aisle_steps_feasible:
            violations.append("INFEASIBLE_AISLE_STEPS")
        if study.max_abs_rake_angle_deg > 34.0:
            violations.append(f"RAKE_EXCEEDS_34_DEG({study.max_abs_rake_angle_deg:.2f})")

        if violations:
            return (
                {
                    "clear_primary_pct": 0.0,
                    "built_seats": 0.0,
                    "max_abs_rake_deg": float(study.max_abs_rake_angle_deg),
                },
                tuple(violations),
            )

        cfg = CurvedLayoutConfig(
            arc_sweep_deg=arc_sweep_deg,
            num_aisles=num_aisles,
            aisle_width_m=1.20,
        )
        scene = build_curved_seating_scene(study, config=cfg, plan_id="opt_cand")
        if not scene.is_geometry_valid:
            violations.append("INVALID_GEOMETRY")
        vis = evaluate_scene_visibility_3d(scene, config=RayCastConfig(include_torsos=False))
        clear_pct = 100.0 * (vis.clear_primary_count / max(1, vis.total_evaluated_seats))
        return (
            {
                "clear_primary_pct": round(clear_pct, 4),
                "built_seats": float(scene.capacity_summary.built_seats),
                "max_abs_rake_deg": round(study.max_abs_rake_angle_deg, 4),
            },
            tuple(violations),
        )

    return optimize_arena_design(
        evaluator_fn=_evaluate,
        variables=variables,
        objectives=objectives,
        population_size=population_size,
        generations=generations,
        seed=seed,
    )


def build_scene_from_optimized_candidate(
    candidate: CandidateEvaluation,
    num_rows: int = 6,
    first_row_distance_m: float = 8.0,
    arc_sweep_deg: float = 80.0,
    num_aisles: int = 2,
    staggered: bool = False,
    plan_id: str = "optimized_curved_arena",
) -> Tuple[SightlineScenePlan, SceneVisibilityReport]:
    """Instantiate a full verified SightlineScenePlan & 3D visibility report from a Pareto candidate."""
    if not candidate.feasible:
        raise ValueError(
            f"Candidate '{candidate.candidate_id}' is infeasible: {candidate.constraint_violations}"
        )
    params = SightlineParameters(
        num_rows=num_rows,
        first_row_distance_m=first_row_distance_m,
        row_tread_m=float(candidate.variables["row_tread_m"]),
        stage_height_m=1.00,
        aps_height_above_stage_m=0.10,
        first_row_eye_above_aps_m=float(candidate.variables["first_row_eye_above_aps_m"]),
        eye_height_m=1.12,
        head_top_offset_m=0.10,
        target_c_value_m=float(candidate.variables["target_c_value_m"]),
        staggered=staggered,
        seat_width_m=0.50,
        max_rake_angle_deg=34.0,
    )
    study = solve_isocidomal_profile(params)
    cfg = CurvedLayoutConfig(
        arc_sweep_deg=arc_sweep_deg,
        num_aisles=num_aisles,
        aisle_width_m=1.20,
    )
    scene = build_curved_seating_scene(study, config=cfg, plan_id=plan_id)
    vis = evaluate_scene_visibility_3d(scene, config=RayCastConfig(include_torsos=False))
    return scene, vis
