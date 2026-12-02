"""Pure numerical measurements on unmodified spectrum arrays.

Angles are directions in reciprocal space, never an automatic helical twist or
an assignment of a reflection to a particular nanotube wall.
"""

from __future__ import annotations

from dataclasses import asdict
import math
from typing import Iterable

import numpy as np
from scipy.ndimage import gaussian_filter1d, map_coordinates

from .models import AnalysisConfig, AnalysisResult, Peak


METHOD_LABELS = {"local_fit": "局部峰位拟合", "centroid": "弧段强度重心", "pixel_max": "原始最高像素"}


def _center(center: Iterable[float]) -> tuple[float, float]:
    try:
        cx, cy = map(float, center)
    except (ValueError, TypeError) as exc:
        raise ValueError("中心必须是 (x, y) 坐标。") from exc
    if not math.isfinite(cx) or not math.isfinite(cy):
        raise ValueError("中心坐标必须为有限数值。")
    return cx, cy


def peak_metrics(peak: Peak, center, spacing: float | None) -> dict:
    cx, cy = _center(center)
    x, y = float(peak.x), float(peak.y)
    if not math.isfinite(x) or not math.isfinite(y):
        raise ValueError("峰位置必须为有限坐标。")
    if spacing is not None and (not math.isfinite(float(spacing)) or float(spacing) <= 0):
        raise ValueError("倒空间标定必须为有限正数。")
    dx, dz = x - cx, cy - y
    radius = math.hypot(dx, dz)
    f_x = dx * spacing if spacing is not None else None
    f_z = dz * spacing if spacing is not None else None
    f_radial = radius * spacing if spacing is not None else None
    return {"x": x, "y": y, "dx": dx, "dz": dz,
            "f_x": f_x, "f_z": f_z, "f_radial": f_radial,
            "d": 1.0 / f_radial if f_radial and f_radial > 0 else None,
            "angle": math.degrees(math.atan2(dx, dz)) if radius else 0.0,
            "radius_px": radius,
            "d_axial": 1.0 / abs(f_z) if f_z else None}


def angle_between(p1: Peak, p2: Peak, center) -> float:
    cx, cy = _center(center)
    v1 = np.array([float(p1.x) - cx, cy - float(p1.y)], dtype=float)
    v2 = np.array([float(p2.x) - cx, cy - float(p2.y)], dtype=float)
    if not np.all(np.isfinite(v1)) or not np.all(np.isfinite(v2)):
        raise ValueError("峰坐标必须是有限数值。")
    n1, n2 = np.linalg.norm(v1), np.linalg.norm(v2)
    if n1 < 1e-12 or n2 < 1e-12:
        raise ValueError("峰位于零频中心，无法定义夹角。")
    cosine = float(np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0))
    return math.degrees(math.acos(cosine))


def _array(data) -> np.ndarray:
    array = np.asarray(data)
    if array.ndim != 2 or min(array.shape) < 2 or np.iscomplexobj(array):
        raise ValueError("需要至少 2×2 的实数二维功率谱。")
    if not np.all(np.isfinite(array)):
        raise ValueError("功率谱含有 NaN/Inf。")
    return array


def snap_peak(data, x: float, y: float, radius: int = 5) -> tuple[float, float]:
    array = _array(data)
    if not math.isfinite(float(x)) or not math.isfinite(float(y)):
        raise ValueError("点击位置无效。")
    if radius < 0 or radius > 1000:
        raise ValueError("吸附半径应在 0–1000 像素之间。")
    h, w = array.shape
    if not (0 <= x <= w - 1 and 0 <= y <= h - 1):
        raise ValueError("点击位置超出谱图。")
    ix, iy, r = int(round(x)), int(round(y)), int(radius)
    xmin, xmax = max(0, ix - r), min(w, ix + r + 1)
    ymin, ymax = max(0, iy - r), min(h, iy + r + 1)
    patch = array[ymin:ymax, xmin:xmax]
    py, px = np.unravel_index(np.argmax(patch), patch.shape)
    return float(xmin + px), float(ymin + py)


def _validate(config: AnalysisConfig, shape: tuple[int, int]) -> None:
    for name, value in asdict(config).items():
        if name == "method":
            continue
        if not math.isfinite(float(value)):
            raise ValueError(f"参数 {name} 必须为有限数值。")
    if config.method not in METHOD_LABELS:
        raise ValueError("请选择局部峰位拟合、弧段强度重心或原始最高像素方法。")
    h, w = shape
    if not (0 <= config.center_x <= w - 1 and 0 <= config.center_y <= h - 1):
        raise ValueError("零频中心超出谱图范围。")
    if not (0 <= config.bg_inner_min < config.bg_inner_max <= config.r_min < config.r_max <= config.bg_outer_min < config.bg_outer_max):
        raise ValueError("半径应依次为：内背景带、信号环带、外背景带，且各带宽度必须为正。")
    if not (-180 <= config.left_min < config.left_max <= config.right_min < config.right_max <= 180):
        raise ValueError("左右角窗口应依次排列、不重叠，且位于 −180° 至 180° 内。")
    if config.radial_step <= 0 or config.angle_step <= 0:
        raise ValueError("径向与角向步长必须为正数。")
    if config.smoothing_sigma < 0 or config.fit_half_width <= 0:
        raise ValueError("平滑参数不能为负；拟合半宽必须为正数。")
    if config.fit_half_width < config.angle_step:
        raise ValueError("拟合半宽至少应等于一个角度采样步长。")


def _sample_polar(array: np.ndarray, config: AnalysisConfig):
    lo = min(config.bg_inner_min, config.r_min, config.bg_outer_min)
    hi = max(config.bg_inner_max, config.r_max, config.bg_outer_max)
    # Keep profile margins beyond fit windows; earlier reference calculations
    # used -30..30 degrees, with the numerical bands strictly inside that domain.
    margin = max(4 * config.smoothing_sigma + config.fit_half_width, 1.0)
    amin = min(-30.0, config.left_min - margin)
    amax = max(30.0, config.right_max + margin)
    if (hi - lo) / config.radial_step * (amax - amin) / config.angle_step > 5_000_000:
        raise ValueError("所选采样点过多，请增大径向或角向步长。")
    radii = np.arange(lo, hi + config.radial_step * 0.25, config.radial_step, dtype=float)
    angles = np.arange(amin, amax + config.angle_step * 0.25, config.angle_step, dtype=float)
    if len(radii) < 3 or len(angles) < 5:
        raise ValueError("采样点不足，请减小步长或扩大测量区域。")
    radians = np.deg2rad(angles + config.axis_angle)
    x = config.center_x + radii[:, None] * np.sin(radians)[None, :]
    y = config.center_y - radii[:, None] * np.cos(radians)[None, :]
    if x.min() < -1e-8 or y.min() < -1e-8 or x.max() > array.shape[1] - 1 + 1e-8 or y.max() > array.shape[0] - 1 + 1e-8:
        raise ValueError("所选环带或角度区域超出图像范围。请缩小半径、调整角度或移动零频中心。")
    x = np.clip(x, 0, array.shape[1] - 1)
    y = np.clip(y, 0, array.shape[0] - 1)
    polar = map_coordinates(np.asarray(array, dtype=float), [y, x], order=1, mode="nearest", prefilter=False)
    eps = max(config.radial_step, 1.0) * 1e-7
    def band(start, end):
        mask = (radii >= start - eps) & (radii <= end + eps)
        if not np.any(mask):
            raise ValueError("某个径向带没有采样点，请减小径向步长。")
        return mask
    inner, outer = band(config.bg_inner_min, config.bg_inner_max), band(config.bg_outer_min, config.bg_outer_max)
    signal = band(config.r_min, config.r_max)
    background = (polar[inner].mean(axis=0) + polar[outer].mean(axis=0)) / 2
    positive_signal = np.maximum(polar[signal] - background[None, :], 0.0)
    profile = positive_signal.sum(axis=0)
    numerical_floor = (np.finfo(float).eps * max(1.0, float(np.max(np.abs(array))))
                       * int(np.count_nonzero(signal)) * 64)
    if np.max(profile) <= numerical_floor:
        raise ValueError("背景扣除后没有可识别的正信号，请检查反射环带和背景区域。")
    smooth = gaussian_filter1d(profile, config.smoothing_sigma / config.angle_step, mode="constant", cval=0, truncate=4.0) if config.smoothing_sigma > 0 else profile.copy()
    return radii, angles, polar, signal, background, profile, smooth


def _angular_center(angles, profile, smooth, low, high, config):
    indices = np.flatnonzero((angles >= low - 1e-8) & (angles <= high + 1e-8))
    if len(indices) < 3:
        raise ValueError("角度窗口内至少需要三个采样点。")
    if np.max(profile[indices]) <= 0:
        raise ValueError("角度窗口内没有正反射信号，请调整窗口。")
    if config.method == "centroid":
        weights = profile[indices]
        position = float(np.sum(angles[indices] * weights) / weights.sum())
        spread = float(np.sqrt(np.sum(weights * (angles[indices] - position) ** 2) / weights.sum()))
        return position, {"weighted_feature_spread_deg": spread, "spread_is_not_confidence_interval": True}
    maximum = int(indices[np.argmax(smooth[indices])])
    if maximum in (int(indices[0]), int(indices[-1])):
        raise ValueError("峰顶位于角度窗口边界，请扩大或移动角度窗口后重试。")
    fit_indices = np.flatnonzero((abs(angles - angles[maximum]) <= config.fit_half_width + 1e-8) & (angles >= low - 1e-8) & (angles <= high + 1e-8))
    if len(fit_indices) < 3:
        raise ValueError("峰顶附近的拟合采样点不足，请增大拟合半宽。")
    origin = float(angles[maximum])
    x = angles[fit_indices] - origin
    coefficients = np.polyfit(x, smooth[fit_indices], 2)
    a, b, c = map(float, coefficients)
    if a >= 0 or not np.all(np.isfinite(coefficients)):
        raise ValueError("局部曲线未形成有效峰顶，请调整拟合窗口或检查信号。")
    position = origin - b / (2 * a)
    if position < angles[fit_indices].min() - 1e-8 or position > angles[fit_indices].max() + 1e-8:
        raise ValueError("拟合峰顶落在局部拟合区外，请调整拟合窗口。")
    predicted = np.polyval(coefficients, x)
    return float(position), {
        "fit_model": "local quadratic after Gaussian smoothing; not Gaussian peak fitting",
        "fit_origin_deg": origin,
        "fit_coefficients_centered": [a, b, c],
        "fit_angles": angles[fit_indices].tolist(),
        "fit_values": predicted.tolist(),
        "fit_residual_rms": float(np.sqrt(np.mean((smooth[fit_indices] - predicted) ** 2))),
    }


def _point_on_direction(array, config, angle, label):
    count = max(3, int(math.ceil((config.r_max - config.r_min) / config.radial_step)) + 1)
    radii = np.linspace(config.r_min, config.r_max, count)
    rad = math.radians(angle + config.axis_angle)
    x = config.center_x + radii * math.sin(rad)
    y = config.center_y - radii * math.cos(rad)
    values = map_coordinates(np.asarray(array, dtype=float), [y, x], order=1, mode="nearest", prefilter=False)
    best = int(np.argmax(values))
    radius = float(radii[best])
    return Peak(label, float(x[best]), float(y[best]), config.method, float(values[best]),
                {"angle_relative_axis_deg": float(angle), "radius_px": radius,
                 "radial_position_definition": "maximum sampled intensity along the measured angular direction"})


def _pixel_peak(array, config, low, high, label):
    radius = int(math.ceil(config.r_max)) + 1
    xmin, xmax = max(0, int(math.floor(config.center_x)) - radius), min(array.shape[1], int(math.ceil(config.center_x)) + radius + 1)
    ymin, ymax = max(0, int(math.floor(config.center_y)) - radius), min(array.shape[0], int(math.ceil(config.center_y)) + radius + 1)
    yy, xx = np.mgrid[ymin:ymax, xmin:xmax]
    dx, dz = xx - config.center_x, config.center_y - yy
    rr = np.hypot(dx, dz)
    theta = (np.degrees(np.arctan2(dx, dz)) - config.axis_angle + 180) % 360 - 180
    mask = (rr >= config.r_min) & (rr <= config.r_max) & (theta >= low) & (theta <= high)
    if not np.any(mask):
        raise ValueError("原始像素峰搜索区域内没有像素。")
    local = np.where(mask, array[ymin:ymax, xmin:xmax], -np.inf)
    iy, ix = np.unravel_index(np.argmax(local), local.shape)
    peak = Peak(label, float(xx[iy, ix]), float(yy[iy, ix]), "pixel_max", float(local[iy, ix]),
                {"angle_relative_axis_deg": float(theta[iy, ix]), "radius_px": float(rr[iy, ix])})
    return peak, float(theta[iy, ix])


def analyze_arcs(data, config: AnalysisConfig) -> AnalysisResult:
    """Measure paired angular reflections using explicitly separated definitions."""
    array = _array(data)
    _validate(config, array.shape)
    radii, angles, polar, signal, background, profile, smooth = _sample_polar(array, config)
    peaks, positions, sides = [], [], []
    for label, low, high in [("P1", config.left_min, config.left_max), ("P2", config.right_min, config.right_max)]:
        if config.method == "pixel_max":
            peak, position = _pixel_peak(array, config, low, high, label)
            side = {"selection": "maximum original pixel inside annular sector"}
        else:
            position, side = _angular_center(angles, profile, smooth, low, high, config)
            peak = _point_on_direction(array, config, position, label)
        peaks.append(peak)
        positions.append(float(position))
        sides.append({"label": label, "window_deg": [float(low), float(high)], "angle_relative_axis_deg": float(position), **side})
    separation = angle_between(peaks[0], peaks[1], (config.center_x, config.center_y))
    return AnalysisResult(
        angles=angles, profile_raw=profile, profile_smoothed=smooth, peaks=peaks,
        angle_deg=separation, method=config.method,
        details={
            "algorithm_version": "aps-core-0.1.0",
            "method_label": METHOD_LABELS[config.method],
            "config": asdict(config),
            "left_angle_deg": positions[0], "right_angle_deg": positions[1],
            "angular_separation_definition": "smaller angle between reciprocal-space directions, 0..180 degrees",
            "profile_definition": "sum of positive bilinear-sampled signal minus mean of inner/outer radial-background means",
            "profile_angle_reference": "clockwise from the upward meridian, relative to axis_angle",
            "sides": sides,
            "background_profile": background.tolist(),
            "confidence_interval_available": False,
            "interpretation": "reciprocal-space angular separation; not an automatic helical twist or wall assignment",
        },
    )
