"""Geometry and synthetic signal-recovery checks."""

from dataclasses import replace

import numpy as np
import pytest

from aps.core import analyze_arcs, angle_between, peak_metrics, snap_peak
from aps.models import AnalysisConfig, Peak


def synthetic_arcs(center=(128.25, 127.75), axis_angle=0.0):
    yy, xx = np.indices((260, 260))
    dx, dz = xx - center[0], center[1] - yy
    radius = np.hypot(dx, dz)
    theta = (np.degrees(np.arctan2(dx, dz)) - axis_angle + 180) % 360 - 180
    data = np.full(radius.shape, 8.0)
    for angle, height in [(-17.0, 120.0), (12.0, 95.0)]:
        data += height * np.exp(-0.5 * ((radius - 70.0) / 1.5) ** 2 - 0.5 * ((theta - angle) / 1.1) ** 2)
    config = AnalysisConfig(
        *center, r_min=65, r_max=75, bg_inner_min=55, bg_inner_max=60,
        bg_outer_min=80, bg_outer_max=85, left_min=-23, left_max=-10,
        right_min=5, right_max=19, axis_angle=axis_angle,
    )
    return data, config


def test_calibrated_frequency_uses_both_components_and_upward_y():
    metrics = peak_metrics(Peak("test", 564, 395), (630, 630), 0.000851556658744812)
    assert metrics["dx"] == -66
    assert metrics["dz"] == 235
    assert metrics["f_radial"] == pytest.approx(0.20785833459310368)
    assert metrics["d"] == pytest.approx(4.810968980183381)
    assert metrics["angle"] == pytest.approx(-15.6874537853)
    assert metrics["d_axial"] == pytest.approx(4.9971063055)


def test_uncalibrated_coordinates_do_not_invent_frequencies():
    metrics = peak_metrics(Peak("a", 3, 4), (0, 0), None)
    assert metrics["f_radial"] is None and metrics["d"] is None
    zero = peak_metrics(Peak("zero", 0, 0), (0, 0), 0.1)
    assert zero["f_radial"] == 0 and zero["d"] is None
    with pytest.raises(ValueError):
        peak_metrics(Peak("a", 1, 2), (0, 0), -0.1)


def test_pair_angle_and_zero_vectors():
    center = (50, 60)
    assert angle_between(Peak("up", 50, 50), Peak("right", 60, 60), center) == pytest.approx(90)
    assert angle_between(Peak("up", 50, 50), Peak("down", 50, 70), center) == pytest.approx(180)
    with pytest.raises(ValueError, match="零频中心"):
        angle_between(Peak("zero", 50, 60), Peak("right", 60, 60), center)


@pytest.mark.parametrize("axis", [0.0, 36.5, -80.0])
@pytest.mark.parametrize("method", ["local_fit", "centroid", "pixel_max"])
def test_recovers_known_angles_after_axis_rotation_and_fractional_center(axis, method):
    data, config = synthetic_arcs(axis_angle=axis)
    result = analyze_arcs(data, replace(config, method=method))
    tolerance = 1.2 if method == "pixel_max" else 0.15
    assert result.angle_deg == pytest.approx(29.0, abs=tolerance)
    for peak in result.peaks:
        radius = np.hypot(peak.x - config.center_x, peak.y - config.center_y)
        assert radius == pytest.approx(70, abs=1.0)
    assert result.method == method
    assert not result.details["confidence_interval_available"]


def test_input_is_not_modified_by_analysis():
    data, config = synthetic_arcs()
    before = data.copy()
    data.setflags(write=False)
    analyze_arcs(data, config)
    np.testing.assert_array_equal(data, before)


def test_core_rejects_invalid_regions_and_flat_signals():
    data, config = synthetic_arcs()
    with pytest.raises(ValueError, match="依次"):
        analyze_arcs(data, replace(config, bg_inner_max=68))
    with pytest.raises(ValueError, match="超出图像范围"):
        analyze_arcs(data, replace(config, center_x=10))
    with pytest.raises(ValueError, match="没有可识别"):
        analyze_arcs(np.ones_like(data), config)
    with pytest.raises(ValueError):
        analyze_arcs(data, replace(config, angle_step=0))


def test_snap_is_bounded_and_rejects_outside():
    image = np.zeros((12, 12))
    image[1, 0] = 5
    assert snap_peak(image, 0.2, 0.1, radius=3) == (0, 1)
    with pytest.raises(ValueError):
        snap_peak(image, -1, 2)
