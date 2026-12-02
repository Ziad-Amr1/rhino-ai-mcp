"""Electroacoustic loudspeaker directivity & Haas delay-ring alignment (Phase A3)."""

import math
from typing import Tuple

from acoustics.geometry import AcousticSourceSpec, Point3D, Vector3D
from acoustics.models import require_finite_float, require_positive_float


def compute_haas_delay_ms(
    source_pos: Point3D,
    reference_pos: Point3D,
    speed_of_sound_m_s: float = 343.2,
    haas_offset_ms: float = 7.0,
) -> float:
    """Compute Haas precedence delay (ms): t = 1000 * dist / c + haas_offset_ms.

    [REUSED / GENERALIZED] Ported from project-archive/improved_sound_system_designer.py (line 158).
    """
    c = require_positive_float(speed_of_sound_m_s, "speed_of_sound_m_s")
    offset = require_finite_float(haas_offset_ms, "haas_offset_ms")
    dist = math.sqrt(
        (source_pos.x_m - reference_pos.x_m) ** 2
        + (source_pos.y_m - reference_pos.y_m) ** 2
        + (source_pos.z_m - reference_pos.z_m) ** 2
    )
    return (dist / c) * 1000.0 + offset


def compute_directional_attenuation_db(
    source_pos: Point3D,
    aim_direction: Vector3D,
    target_pos: Point3D,
    vertical_dispersion_deg: float = 360.0,
    horizontal_dispersion_deg: float = 360.0,
    max_attenuation_db: float = 28.0,
) -> float:
    """Compute off-axis vertical/horizontal beam attenuation (dB >= 0).

    [REUSED / GENERALIZED] Generalized from vertical beam formula in
    project-archive/pachyderm_multisource_simulation.py (lines 254-260) and
    project-archive/improved_sound_system_designer.py (lines 186-190).
    """
    if vertical_dispersion_deg >= 359.0 and horizontal_dispersion_deg >= 359.0:
        return 0.0
    dx = target_pos.x_m - source_pos.x_m
    dy = target_pos.y_m - source_pos.y_m
    dz = target_pos.z_m - source_pos.z_m
    dist = math.sqrt(dx * dx + dy * dy + dz * dz)
    if dist <= 1e-9:
        return 0.0

    aim = aim_direction.normalized()
    vx, vy, vz = dx / dist, dy / dist, dz / dist

    # Local horizontal & vertical components relative to aim vector
    dot_aim = max(-1.0, min(1.0, aim.dx_m * vx + aim.dy_m * vy + aim.dz_m * vz))
    off_axis_angle = math.acos(dot_aim)

    # Vertical angle offset vs vertical dispersion
    aim_el = math.atan2(aim.dz_m, math.hypot(aim.dx_m, aim.dy_m))
    tgt_el = math.atan2(vz, math.hypot(vx, vy))
    theta_v = abs(tgt_el - aim_el)
    v_half = math.radians(max(1.0, vertical_dispersion_deg) / 2.0)
    v_atten = ((theta_v / v_half) ** 2) * 3.0 if vertical_dispersion_deg < 359.0 else 0.0

    # Horizontal azimuth offset
    aim_az = math.atan2(aim.dy_m, aim.dx_m)
    tgt_az = math.atan2(vy, vx)
    d_az = abs(math.atan2(math.sin(tgt_az - aim_az), math.cos(tgt_az - aim_az)))
    h_half = math.radians(max(1.0, horizontal_dispersion_deg) / 2.0)
    h_atten = ((d_az / h_half) ** 2) * 3.0 if horizontal_dispersion_deg < 359.0 else 0.0

    total = max(v_atten, 0.5 * (v_atten + h_atten)) if off_axis_angle > 1e-6 else 0.0
    return min(max_attenuation_db, max(0.0, total))


def align_loudspeaker_delays(
    sources: Tuple[AcousticSourceSpec, ...],
    reference_source_pos: Point3D,
    speed_of_sound_m_s: float = 343.2,
    haas_offset_ms: float = 7.0,
) -> Tuple[AcousticSourceSpec, ...]:
    """Return copies of sources with Haas propagation delays aligned to reference_source_pos."""
    aligned = []
    for src in sources:
        d_ms = compute_haas_delay_ms(
            src.position,
            reference_source_pos,
            speed_of_sound_m_s=speed_of_sound_m_s,
            haas_offset_ms=haas_offset_ms,
        )
        aligned.append(
            AcousticSourceSpec(
                source_id=src.source_id,
                name=src.name,
                position=src.position,
                aim_direction=src.aim_direction,
                sound_power_db_octaves=src.sound_power_db_octaves,
                directivity_q=src.directivity_q,
                vertical_dispersion_deg=src.vertical_dispersion_deg,
                horizontal_dispersion_deg=src.horizontal_dispersion_deg,
                delay_ms=d_ms,
            )
        )
    return tuple(aligned)
