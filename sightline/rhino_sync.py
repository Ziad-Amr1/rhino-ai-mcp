"""Live Rhino 9 idempotent synchronization, RhinoCommon MeshRays parity, and safety guards (Stage 6.2)."""

from dataclasses import dataclass, field
import json
import os
import tempfile
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from rhino_client import RhinoClient
from sightline.geometry_models import FocalPointSpec, SightlineScenePlan
from sightline.ray_models import RayCastConfig, SceneVisibilityReport, TriangleMeshSpec
from sightline.rhino_manifest import (
    PROTECTED_REFERENCE_FILENAMES,
    build_scene_render_manifest,
    compute_item_hash,
)
from sightline.visibility import build_scene_obstacle_meshes

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _hash_payload(payload: Mapping[str, Any]) -> str:
    return compute_item_hash(payload)


@dataclass(frozen=True)
class SyncSafetyPolicy:
    """Safety guardrails for synchronizing a scene to a live Rhino document."""

    require_meters: bool = True
    allow_non_empty_unmanaged: bool = False
    dry_run: bool = False
    layer_prefix: str = "ArenaSightline"
    include_head_obstacles: bool = True
    include_torso_obstacles: bool = True
    include_rays: bool = True
    include_custom_meshes: bool = True


@dataclass(frozen=True)
class SyncDiffPlan:
    """Deterministic pre-flight diff against existing managed Rhino objects."""

    plan_id: str
    create_ids: Tuple[str, ...]
    delete_guids: Tuple[str, ...]
    unchanged_ids: Tuple[str, ...]


@dataclass(frozen=True)
class LiveSyncResult:
    """Verified outcome returned by a live Rhino synchronization call."""

    success: bool
    doc_name: str
    doc_path: str
    unit_system: str
    created_count: int
    deleted_count: int
    unchanged_count: int
    unmanaged_count: int
    managed_total_after: int
    saved_to: Optional[str] = None
    error: Optional[str] = None
    rolled_back: bool = False
    raw: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "raw", MappingProxyType(dict(self.raw)) if self.raw else MappingProxyType({}))


@dataclass(frozen=True)
class RayParityReport:
    """Cross-validation between Stage 2.2 pure-Python raycast and live RhinoCommon MeshRays."""

    evaluated_rays: int
    mismatched_status_ids: Tuple[str, ...]
    max_hit_distance_diff_m: float
    tolerance_m: float
    passed: bool


def _require_live_rhino(client: RhinoClient) -> Dict[str, Any]:
    """Verify bridge is connected to an active in-process Rhino session (not mock)."""
    status = client.get_status()
    if status.get("status") != "connected":
        raise ConnectionError(
            f"Rhino bridge is not connected: {status.get('error') or status.get('message') or status}"
        )
    mode = str(status.get("mode", ""))
    if mode.startswith("standalone"):
        raise ConnectionError(
            f"Refusing live Rhino sync on simulated bridge mode '{mode}'. Live Rhino 9 session required."
        )
    return status


def build_sync_manifest(
    scene: SightlineScenePlan,
    visibility_report: Optional[SceneVisibilityReport] = None,
    extra_focal_points: Sequence[FocalPointSpec] = (),
    custom_meshes: Sequence[TriangleMeshSpec] = (),
    policy: Optional[SyncSafetyPolicy] = None,
    save_path: Optional[str] = None,
    inject_failure_after_create_index: Optional[int] = None,
) -> Dict[str, Any]:
    """Build deterministic JSON-serializable geometry manifest with per-element hashes."""
    pol = policy if policy is not None else SyncSafetyPolicy()
    return build_scene_render_manifest(
        scene,
        visibility_report=visibility_report,
        extra_focal_points=extra_focal_points,
        custom_meshes=custom_meshes,
        layer_prefix=pol.layer_prefix,
        include_head_obstacles=pol.include_head_obstacles,
        include_torso_obstacles=pol.include_torso_obstacles,
        include_rays=pol.include_rays,
        include_custom_meshes=pol.include_custom_meshes,
        safety_policy={
            "require_meters": pol.require_meters,
            "allow_non_empty_unmanaged": pol.allow_non_empty_unmanaged,
            "dry_run": pol.dry_run,
        },
        save_path=save_path,
        inject_failure_after_create_index=inject_failure_after_create_index,
    )


def plan_sync_diff(
    manifest: Mapping[str, Any],
    existing_managed: Mapping[str, Sequence[Tuple[str, str]]],
) -> SyncDiffPlan:
    """Compute exact pure-Python sync diff `(create_ids, delete_guids, unchanged_ids)`."""
    desired_by_id = {item["element_id"]: item for item in manifest["items"]}
    delete_guids: List[str] = []
    create_ids: List[str] = []
    unchanged_ids: List[str] = []

    for eid, entries in existing_managed.items():
        desired = desired_by_id.get(eid)
        if desired is None:
            for gid, _ in entries:
                delete_guids.append(gid)
        else:
            kept = False
            for gid, old_hash in entries:
                if (not kept) and old_hash == desired["hash"]:
                    kept = True
                    unchanged_ids.append(eid)
                else:
                    delete_guids.append(gid)
            if not kept:
                create_ids.append(eid)

    for eid in desired_by_id:
        if eid not in existing_managed:
            create_ids.append(eid)

    return SyncDiffPlan(
        plan_id=str(manifest["plan_id"]),
        create_ids=tuple(sorted(create_ids)),
        delete_guids=tuple(sorted(delete_guids)),
        unchanged_ids=tuple(sorted(unchanged_ids)),
    )


def _exec_static_runner(client: RhinoClient, module_file: str, func_name: str, manifest_path: str) -> Dict[str, Any]:
    runner_path = os.path.join(_REPO_ROOT, "sightline", "rhino_runners", module_file)
    code = (
        "import json\n"
        f"runner_path = {repr(runner_path)}\n"
        "try:\n"
        "    import importlib.util\n"
        "    _spec = importlib.util.spec_from_file_location('_arena_runner', runner_path)\n"
        "    _mod = importlib.util.module_from_spec(_spec)\n"
        "    _spec.loader.exec_module(_mod)\n"
        "except Exception:\n"
        "    import imp\n"
        "    _mod = imp.load_source('_arena_runner', runner_path)\n"
        f"result = json.dumps(getattr(_mod, {repr(func_name)})({repr(manifest_path)}))\n"
    )
    resp = client.execute_python(code)
    if not resp.get("success"):
        raise RuntimeError(f"Rhino runner failed: {resp.get('error') or resp}")
    raw_res = resp.get("result")
    if not raw_res:
        raise RuntimeError(f"Rhino runner returned empty result: {resp}")
    return json.loads(raw_res)


def sync_scene_to_live_rhino(
    client: RhinoClient,
    scene: SightlineScenePlan,
    visibility_report: Optional[SceneVisibilityReport] = None,
    extra_focal_points: Sequence[FocalPointSpec] = (),
    custom_meshes: Sequence[TriangleMeshSpec] = (),
    policy: Optional[SyncSafetyPolicy] = None,
    save_path: Optional[str] = None,
    inject_failure_after_create_index: Optional[int] = None,
) -> LiveSyncResult:
    """Synchronize scene geometry idempotently into active live Rhino 9 document."""
    _require_live_rhino(client)
    doc_info = client.get_document_info()
    doc_meta = doc_info.get("document", {})
    doc_path = str(doc_meta.get("path") or "")
    doc_name = str(doc_meta.get("name") or "")
    if os.path.basename(doc_path).lower() in PROTECTED_REFERENCE_FILENAMES or doc_name.lower() in PROTECTED_REFERENCE_FILENAMES:
        raise PermissionError(f"Refusing live sync on protected document '{doc_path or doc_name}'.")

    manifest = build_sync_manifest(
        scene,
        visibility_report=visibility_report,
        extra_focal_points=extra_focal_points,
        custom_meshes=custom_meshes,
        policy=policy,
        save_path=save_path,
        inject_failure_after_create_index=inject_failure_after_create_index,
    )
    with tempfile.NamedTemporaryFile("w", suffix="_arena_manifest.json", delete=False, encoding="utf-8") as tmp:
        json.dump(manifest, tmp)
        manifest_path = tmp.name

    try:
        out = _exec_static_runner(
            client,
            "sync_scene.py",
            "run_sync_from_manifest",
            manifest_path,
        )
    finally:
        if os.path.exists(manifest_path):
            os.remove(manifest_path)

    return LiveSyncResult(
        success=bool(out.get("success", False)),
        doc_name=str(out.get("doc_name", "")),
        doc_path=str(out.get("doc_path", "")),
        unit_system=str(out.get("unit_system", "")),
        created_count=int(out.get("created_count", 0)),
        deleted_count=int(out.get("deleted_count", 0)),
        unchanged_count=int(out.get("unchanged_count", 0)),
        unmanaged_count=int(out.get("unmanaged_count", 0)),
        managed_total_after=int(out.get("managed_total_after", 0)),
        saved_to=out.get("saved_to"),
        error=out.get("error"),
        rolled_back=bool(out.get("rolled_back", False)),
        raw=out,
    )


def verify_rhinocommon_ray_parity(
    client: RhinoClient,
    scene: SightlineScenePlan,
    visibility_report: SceneVisibilityReport,
    extra_meshes: Sequence[TriangleMeshSpec] = (),
    tolerance_m: float = 1e-3,
) -> RayParityReport:
    """Run live RhinoCommon Intersection.MeshRays on identical obstacles and assert parity."""
    _require_live_rhino(client)
    cfg: RayCastConfig = visibility_report.ray_config
    meshes = build_scene_obstacle_meshes(scene, config=cfg, extra_meshes=extra_meshes)

    payload = {
        "t_min_m": cfg.self_exclusion_m,
        "t_max_offset_m": cfg.target_exclusion_m,
        "meshes": [
            {
                "element_id": m.element_id,
                "owner_seat_id": m.owner_seat_id,
                "vertices": [[v.x_m, v.y_m, v.z_m] for v in m.vertices],
                "triangles": [list(t) for t in m.triangles],
            }
            for m in meshes
        ],
        "rays": [
            {
                "element_id": r.element_id,
                "seat_id": r.seat_id,
                "focal_point_id": r.focal_point_id,
                "origin": [r.origin_eye.x_m, r.origin_eye.y_m, r.origin_eye.z_m],
                "target": [r.target_focal.x_m, r.target_focal.y_m, r.target_focal.z_m],
            }
            for r in visibility_report.ray_results
        ],
    }

    with tempfile.NamedTemporaryFile("w", suffix="_arena_rays.json", delete=False, encoding="utf-8") as tmp:
        json.dump(payload, tmp)
        manifest_path = tmp.name

    try:
        out = _exec_static_runner(
            client,
            "mesh_rays_verify.py",
            "run_mesh_rays_from_manifest",
            manifest_path,
        )
    finally:
        if os.path.exists(manifest_path):
            os.remove(manifest_path)

    rc_map = {r["element_id"]: r for r in out.get("results", [])}
    mismatched: List[str] = []
    max_diff = 0.0
    for py_ray in visibility_report.ray_results:
        rc = rc_map.get(py_ray.element_id)
        if rc is None:
            mismatched.append(py_ray.element_id)
            continue
        if bool(rc["is_clear_rc"]) != bool(py_ray.is_clear_3d):
            mismatched.append(py_ray.element_id)
        elif (not py_ray.is_clear_3d) and py_ray.hit_distance_m is not None and rc["hit_distance_m"] is not None:
            diff = abs(float(rc["hit_distance_m"]) - float(py_ray.hit_distance_m))
            if diff > max_diff:
                max_diff = diff
            if diff > tolerance_m:
                mismatched.append(py_ray.element_id)

    return RayParityReport(
        evaluated_rays=len(visibility_report.ray_results),
        mismatched_status_ids=tuple(mismatched),
        max_hit_distance_diff_m=max_diff,
        tolerance_m=tolerance_m,
        passed=(len(mismatched) == 0 and max_diff <= tolerance_m),
    )


def capture_live_rhino_views(
    client: RhinoClient,
    output_dir: str,
    prefix: str = "arena",
    width: int = 1600,
    height: int = 1000,
) -> Dict[str, str]:
    """Capture Perspective, Right (Section), and Top views from live Rhino 9, restoring Perspective."""
    _require_live_rhino(client)
    os.makedirs(output_dir, exist_ok=True)
    views = {
        "perspective": "'_SetView _World _Perspective _Zoom _Extents",
        "section_right": "'_SetView _World _Right _Zoom _Extents",
        "plan_top": "'_SetView _World _Top _Zoom _Extents",
    }
    captured: Dict[str, str] = {}
    for key, cmd in views.items():
        client.run_command(cmd)
        out_file = os.path.abspath(os.path.join(output_dir, f"{prefix}_{key}.png"))
        res = client.capture_viewport(file_path=out_file, width=width, height=height)
        if not res.get("success") or res.get("mode") == "standalone_mock":
            raise RuntimeError(f"Live viewport capture failed for '{key}': {res}")
        captured[key] = str(res["file_path"])
    client.run_command("'_SetView _World _Perspective _Zoom _Extents")
    return captured


def save_live_rhino_document(client: RhinoClient, save_path: str) -> str:
    """Save active live Rhino document to a non-protected .3dm path."""
    _require_live_rhino(client)
    resolved = os.path.abspath(save_path)
    if os.path.basename(resolved).lower() in PROTECTED_REFERENCE_FILENAMES:
        raise PermissionError(f"Refusing to save over protected file '{resolved}'.")
    parent = os.path.dirname(resolved)
    if parent:
        os.makedirs(parent, exist_ok=True)
    code = (
        f"ok = doc.SaveAs({repr(resolved)})\n"
        "result = 'OK' if ok else 'SAVE_FAILED'\n"
    )
    resp = client.execute_python(code)
    if not resp.get("success") or resp.get("result") != "OK":
        raise RuntimeError(f"Failed to save live Rhino document to '{resolved}': {resp}")
    return resolved
