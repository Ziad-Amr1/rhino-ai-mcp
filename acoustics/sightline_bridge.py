"""Duck-typed bridge connecting SightlineScenePlan geometry & seats to 3D Acoustics."""

from typing import Any, List, Mapping, Optional, Tuple

from acoustics.geometry import (
    AcousticReceiverSpec,
    AcousticTriangleMesh,
    Point3D,
    make_box_room_meshes,
    make_obstacle_box_mesh,
)
from acoustics.materials import get_material
from acoustics.models import AcousticMaterial


def extract_receivers_from_sightline_scene(
    scene: Any,
    radius_m: float = 0.50,
    sample_stride: int = 1,
) -> Tuple[AcousticReceiverSpec, ...]:
    """Convert SightlineScenePlan.seats eye positions into 3D AcousticReceiverSpec objects."""
    if sample_stride < 1:
        raise ValueError("sample_stride must be >= 1.")
    receivers: List[AcousticReceiverSpec] = []
    seats = list(getattr(scene, "seats", ()))
    if not seats:
        raise ValueError("Sightline scene contains no seats to convert into receivers.")

    for idx in range(0, len(seats), sample_stride):
        seat = seats[idx]
        eye = seat.eye_point
        seat_id = str(getattr(seat, "seat_id", f"SEAT_{idx + 1}"))
        row_num = int(getattr(seat, "row_number", 0))
        bay_idx = int(getattr(seat, "bay_index", 0))
        receivers.append(
            AcousticReceiverSpec(
                receiver_id=f"REC_{seat_id}",
                name=f"Seat {seat_id} Ear Position",
                position=Point3D(float(eye.x_m), float(eye.y_m), float(eye.z_m)),
                radius_m=radius_m,
                zone=f"Row_{row_num:02d}_Bay_{bay_idx}",
                seat_id=seat_id,
            )
        )
    return tuple(receivers)


def extract_enclosure_and_seating_meshes(
    scene: Any,
    ceiling_height_m: float = 14.0,
    wall_margin_m: float = 2.0,
    materials_map: Optional[Mapping[str, AcousticMaterial]] = None,
) -> Tuple[AcousticTriangleMesh, ...]:
    """Build 3D AcousticTriangleMesh stage, seating decks, and surrounding arena enclosure."""
    mats = dict(materials_map) if materials_map else {}
    stage_mat = mats.get("STAGE", get_material("MAT_WOOD_HEAVY"))
    plat_mat = mats.get("ROW_PLATFORM", get_material("MAT_PRAYER_CARPET"))
    wall_mat = mats.get("WALLS", get_material("MAT_LIMESTONE_MASONRY"))
    ceil_mat = mats.get("CEILING", get_material("MAT_PLASTER_LIME"))
    floor_mat = mats.get("FLOOR", get_material("MAT_MARBLE_POLISHED"))

    meshes: List[AcousticTriangleMesh] = []

    # Collect overall bounds across stage + row platforms + aisles
    all_pts_x: List[float] = []
    all_pts_y: List[float] = []
    min_z = 0.0

    stage = getattr(scene, "stage", None)
    if stage is not None:
        sb = stage.bbox
        s_min = Point3D(float(sb.min_pt.x_m), float(sb.min_pt.y_m), float(sb.min_pt.z_m))
        s_max = Point3D(float(sb.max_pt.x_m), float(sb.max_pt.y_m), float(sb.max_pt.z_m))
        all_pts_x.extend([s_min.x_m, s_max.x_m])
        all_pts_y.extend([s_min.y_m, s_max.y_m])
        min_z = min(min_z, s_min.z_m)
        meshes.append(make_obstacle_box_mesh(str(stage.element_id), s_min, s_max, stage_mat, layer_name="Acoustic::Stage"))

    for plat in getattr(scene, "row_platforms", ()):
        pb = plat.bbox
        p_min = Point3D(float(pb.min_pt.x_m), float(pb.min_pt.y_m), float(pb.min_pt.z_m))
        p_max = Point3D(float(pb.max_pt.x_m), float(pb.max_pt.y_m), float(pb.max_pt.z_m))
        all_pts_x.extend([p_min.x_m, p_max.x_m])
        all_pts_y.extend([p_min.y_m, p_max.y_m])
        min_z = min(min_z, p_min.z_m)
        meshes.append(make_obstacle_box_mesh(str(plat.element_id), p_min, p_max, plat_mat, layer_name="Acoustic::Platforms"))

    if not all_pts_x or not all_pts_y:
        raise ValueError("Sightline scene has neither stage nor row_platforms for 3D enclosure generation.")

    x0 = min(all_pts_x) - wall_margin_m
    x1 = max(all_pts_x) + wall_margin_m
    y0 = min(all_pts_y) - wall_margin_m
    y1 = max(all_pts_y) + wall_margin_m
    z0 = min_z - 0.10
    z1 = max(z0 + ceiling_height_m, 6.0)

    room_walls = make_box_room_meshes(
        length_x_m=x1 - x0,
        width_y_m=y1 - y0,
        height_z_m=z1 - z0,
        materials_by_face={
            "ROOM_FLOOR": floor_mat,
            "ROOM_CEILING": ceil_mat,
            "ROOM_WALL_Y0": wall_mat,
            "ROOM_WALL_Y1": wall_mat,
            "ROOM_WALL_X0": wall_mat,
            "ROOM_WALL_X1": wall_mat,
        },
        origin_min=Point3D(x0, y0, z0),
    )
    meshes.extend(room_walls)
    return tuple(meshes)
