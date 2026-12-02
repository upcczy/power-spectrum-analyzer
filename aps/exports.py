"""Deterministic scientific exports and portable JSON project files.

Rendering uses original zero-based array coordinates (x right, y down). Display
contrast is deliberately isolated from measurement calculations.
"""

from __future__ import annotations

import csv
import dataclasses
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__

PROJECT_SCHEMA = "aps-project"
PROJECT_SCHEMA_VERSION = 1


def _json_value(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _json_value(dataclasses.asdict(value))
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.ndarray):
        return _json_value(value.tolist())
    if isinstance(value, np.generic):
        return _json_value(value.item())
    if isinstance(value, dict):
        return {str(key): _json_value(val) for key, val in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(val) for val in value]
    return value


def _output_path(path: str | Path) -> Path:
    destination = Path(path)
    if not destination.parent.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
    return destination


def _check_source_destination(path: Path, spectrum: Any) -> None:
    """Never overwrite an input file even if a caller passes the wrong suffix."""
    candidate = path.resolve()
    for attribute in ("mrc_path", "cs_path"):
        source = getattr(spectrum, attribute, None)
        if source and candidate == Path(source).resolve():
            raise ValueError("导出路径不能覆盖原始 MRC 或 CS 文件。")


def _pair_indices(peaks: list[Any], pairs: Any) -> list[tuple[int, int]]:
    if pairs is None:
        return [(0, 1)] if len(peaks) == 2 else []
    selected: list[tuple[int, int]] = []
    for item in pairs:
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            raise ValueError("角度对必须是两个峰的索引。")
        left, right = int(item[0]), int(item[1])
        if left == right or not (0 <= left < len(peaks) and 0 <= right < len(peaks)):
            raise ValueError("角度对包含无效或重复的峰索引。")
        pair = (left, right)
        if pair not in selected:
            selected.append(pair)
    return selected


def _validated_center(center: Any, shape: tuple[int, ...]) -> tuple[float, float]:
    if len(center) != 2:
        raise ValueError("中心需要两个坐标 (x, y)。")
    x, y = float(center[0]), float(center[1])
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError("中心坐标必须为有限数值。")
    if not (-0.5 <= x <= shape[1] - 0.5 and -0.5 <= y <= shape[0] - 0.5):
        raise ValueError("中心坐标超出图像。")
    return x, y


def _spacing(spectrum: Any) -> float | None:
    value = getattr(spectrum, "spacing", None)
    if value is None:
        return None
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("倒空间标定必须是正的有限数值。")
    return value


def _formatted(value: Any, digits: int = 5) -> str:
    if value is None:
        return "—"
    number = float(value)
    return f"{number:.{digits}g}" if math.isfinite(number) else "—"


def _method_label(method: str) -> str:
    return {
        "manual": "手动选峰",
        "local_fit": "角向剖面局部二次峰位拟合",
        "centroid": "背景扣除后弧段强度重心",
        "pixel_max": "选区内原始最高像素",
        "snap": "局部最高像素吸附",
    }.get(method, str(method))


def _display_array(data: np.ndarray, options: dict[str, Any]) -> tuple[np.ndarray, float, float]:
    image = np.array(data, dtype=float, copy=True)
    if image.ndim != 2 or not np.isfinite(image).any():
        raise ValueError("没有可导出的二维有限数值图像。")
    low = float(options.get("low_percentile", 0.5))
    high = float(options.get("high_percentile", 99.995))
    if not (0 <= low < high <= 100):
        raise ValueError("显示百分位应满足 0 ≤ 下限 < 上限 ≤ 100。")
    if options.get("log_scale", False):
        minimum = np.nanmin(image[np.isfinite(image)])
        image = np.log1p(np.maximum(image - minimum, 0))
    finite = image[np.isfinite(image)]
    vmin, vmax = np.percentile(finite, [low, high])
    if not vmax > vmin:
        vmax = vmin + max(1.0, abs(vmin) * 1e-6)
    image[~np.isfinite(image)] = vmin
    return image, float(vmin), float(vmax)


def _details_config(result: Any) -> dict[str, Any]:
    details = getattr(result, "details", {}) or {}
    config = details.get("config", details.get("parameters", {}))
    return _json_value(config) if config else {}


def export_figure(
    path: str | Path,
    spectrum: Any,
    peaks: list[Any],
    center: tuple[float, float],
    pairs: list[tuple[int, int]] | None = None,
    result: Any = None,
    display_options: dict[str, Any] | None = None,
    title: str = "",
) -> None:
    """Export calibrated annotations as PNG or editable-text SVG, without Qt."""
    from matplotlib import font_manager, rc_context
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.patches import Arc
    from matplotlib.ticker import MaxNLocator

    from .core import angle_between, peak_metrics

    destination = _output_path(path)
    _check_source_destination(destination, spectrum)
    extension = destination.suffix.lower()
    if extension not in {".png", ".svg"}:
        raise ValueError("标注图导出格式应为 PNG 或 SVG。")
    data = np.asarray(spectrum.data)
    if data.ndim != 2:
        raise ValueError("导出仅支持当前二维谱图。")
    cx, cy = _validated_center(center, data.shape)
    spacing = _spacing(spectrum)
    peaks = list(peaks)
    chosen_pairs = _pair_indices(peaks, pairs)
    metrics = [peak_metrics(peak, (cx, cy), spacing) for peak in peaks]
    options = dict(display_options or {})
    image, vmin, vmax = _display_array(data, options)
    height, width = image.shape
    fonts = {item.name for item in font_manager.fontManager.ttflist}
    chinese = next((name for name in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "WenQuanYi Micro Hei") if name in fonts), None)
    families = [chinese, "DejaVu Sans"] if chinese else ["DejaVu Sans"]
    config = _details_config(result)
    axis_angle = float(options.get("axis_angle", config.get("axis_angle", 0)))
    style = {"font.family": families, "font.size": 10, "axes.unicode_minus": False, "svg.fonttype": "none"}
    with rc_context(style):
        fig = Figure(figsize=(13.4, 8.6 if result is not None else 7.6), dpi=150, layout="constrained")
        FigureCanvasAgg(fig)
        grid = fig.add_gridspec(2 if result is not None else 1, 2, width_ratios=(1.6, 1.0), height_ratios=(1.4, 1.0) if result is not None else None)
        image_ax = fig.add_subplot(grid[:, 0])
        image_ax.imshow(image, cmap="gray", origin="upper", vmin=vmin, vmax=vmax,
                        extent=(-0.5, width - 0.5, height - 0.5, -0.5), interpolation="nearest")
        image_ax.set_xlabel("原始 x 像素（从 0 开始）" if chinese else "Original x pixel (zero-based)")
        image_ax.set_ylabel("原始 y 像素（向下为正）" if chinese else "Original y pixel (positive down)")
        image_ax.set_xlim(-0.5, width - 0.5)
        image_ax.set_ylim(height - 0.5, -0.5)
        image_ax.xaxis.set_major_locator(MaxNLocator(6))
        image_ax.yaxis.set_major_locator(MaxNLocator(6))

        line_length = math.hypot(width, height)
        theta_axis = math.radians(axis_angle)
        for theta in (theta_axis, theta_axis + math.pi / 2):
            vx, vy = math.sin(theta), -math.cos(theta)
            image_ax.plot([cx - line_length * vx, cx + line_length * vx],
                          [cy - line_length * vy, cy + line_length * vy],
                          color="#2bc7d3", linewidth=0.9, linestyle=(0, (5, 4)), alpha=0.9, zorder=2)
        image_ax.scatter([cx], [cy], marker="+", color="#2bc7d3", s=55, linewidths=1.4, zorder=6)
        image_ax.annotate("O", (cx, cy), xytext=(6, 7), textcoords="offset points", color="#2bc7d3", weight="bold", fontsize=9)

        palette = ("#ffb000", "#f45475", "#66dc9f", "#8fbfff", "#d6a1ff")
        for number, peak in enumerate(peaks):
            px, py = float(peak.x), float(peak.y)
            image_ax.plot([cx, px], [cy, py], color=palette[number % len(palette)], linewidth=0.9, alpha=0.8, zorder=3)
            image_ax.scatter([px], [py], facecolors="none", edgecolors=palette[number % len(palette)], s=65, linewidth=1.5, zorder=5)
            label = str(getattr(peak, "label", f"P{number + 1}"))
            image_ax.annotate(label, (px, py), xytext=(7, -7 if number % 2 else 9), textcoords="offset points",
                              fontsize=9, color=palette[number % len(palette)], weight="bold",
                              bbox={"boxstyle": "round,pad=0.15", "fc": "#111111", "alpha": 0.65, "ec": "none"}, zorder=7)

        pair_text: list[str] = []
        for number, (left, right) in enumerate(chosen_pairs):
            p1, p2 = peaks[left], peaks[right]
            value = angle_between(p1, p2, (cx, cy))
            l1, l2 = str(p1.label), str(p2.label)
            pair_text.append(f"{l1}–{l2}: {value:.3f}°")
            a1 = math.degrees(math.atan2(float(p1.y) - cy, float(p1.x) - cx))
            a2 = math.degrees(math.atan2(float(p2.y) - cy, float(p2.x) - cx))
            delta = (a2 - a1 + 180) % 360 - 180
            start = a1 if delta >= 0 else a2
            radius = min(width, height) * (0.065 + 0.025 * min(number, 4))
            color = palette[number % len(palette)]
            image_ax.add_patch(Arc((cx, cy), 2 * radius, 2 * radius, theta1=start,
                                   theta2=start + abs(delta), color=color, linewidth=1.6, zorder=6))
            midpoint = math.radians(start + abs(delta) / 2)
            tx, ty = cx + radius * 1.25 * math.cos(midpoint), cy + radius * 1.25 * math.sin(midpoint)
            image_ax.text(tx, ty, f"{value:.2f}°", color=color, ha="center", va="center", weight="bold", fontsize=10,
                          bbox={"boxstyle": "round,pad=0.12", "fc": "#111111", "alpha": 0.65, "ec": "none"}, zorder=8)

        if spacing is not None:
            secondary_x = image_ax.secondary_xaxis("top", functions=(lambda x: (x - cx) * spacing, lambda x: x / spacing + cx))
            secondary_x.set_xlabel(r"$f_x$ (Å$^{-1}$)")
            secondary_x.xaxis.set_major_locator(MaxNLocator(6))
        label = title or Path(str(spectrum.mrc_path)).name
        fig.suptitle(label, fontsize=14, weight="bold")

        source_name = Path(str(spectrum.mrc_path)).name
        source_lines = [
            "测量记录" if chinese else "Measurement record",
            f"MRC: {source_name}",
            f"Slice: {int(getattr(spectrum, 'slice_index', 0))} / zero-based",
            f"Center: ({cx:.3f}, {cy:.3f}) px",
            f"Reference axis: {axis_angle:.3f}° clockwise from up",
            f"Δf: {_formatted(spacing, 10)} Å⁻¹/pixel" if spacing is not None else ("未标定：仅输出像素及角度" if chinese else "Uncalibrated: pixels and angles only"),
            f"Calibration: {getattr(spectrum, 'calibration_source', '')}",
        ]
        if getattr(spectrum, "template_uid", None) is not None:
            source_lines.append(f"Template UID: {spectrum.template_uid}")
        if result is not None:
            source_lines.append(("测量方法: " if chinese else "Method: ") + _method_label(str(result.method)))
            for key, short in (("r_min", "r min"), ("r_max", "r max"), ("smoothing_sigma", "smooth σ°"), ("fit_half_width", "fit ±°")):
                if key in config:
                    source_lines.append(f"{short}: {_formatted(config[key], 6)}")
        source_lines.extend(pair_text)
        # The long source path remains in CSV/JSON, avoiding clipped figure labels.
        source_lines = [line if len(line) <= 69 else line[:66] + "..." for line in source_lines]
        count = min(len(peaks), 12)
        # Give metadata and the peak table separate layout cells. Absolute table
        # positions overlap long provenance/parameter text on real datasets.
        info_grid = grid[0, 1].subgridspec(
            2 if count else 1, 1,
            height_ratios=(max(len(source_lines), 3) * 1.5, max(count + 1, 2) * 1.4) if count else None,
            hspace=0.04,
        )
        info_ax = fig.add_subplot(info_grid[0])
        info_ax.axis("off")
        info_ax.text(0, 1, "\n".join(source_lines), transform=info_ax.transAxes, va="top", fontsize=9.5, linespacing=1.55)
        if count:
            cells = [[str(peaks[i].label), f"{metrics[i]['x']:.2f}, {metrics[i]['y']:.2f}",
                      _formatted(metrics[i].get("f_radial"), 6), _formatted(metrics[i].get("d"), 6)] for i in range(count)]
            table_ax = fig.add_subplot(info_grid[1])
            table_ax.axis("off")
            table = table_ax.table(cellText=cells, colLabels=["Peak", "x, y (px)", "|f| (Å⁻¹)", "d (Å)"],
                                  bbox=[0, 0.15 if len(peaks) > count else 0, 1.0, 0.85 if len(peaks) > count else 1.0],
                                  colWidths=[0.13, 0.36, 0.27, 0.24], cellLoc="center")
            table.auto_set_font_size(False)
            table.set_fontsize(8)
            for (row, _), cell in table.get_celld().items():
                cell.set_edgecolor("#ccd5dc")
                if row == 0:
                    cell.set_facecolor("#e9f1f7")
                    cell.set_text_props(weight="bold")
            if len(peaks) > count:
                table_ax.text(0, 0, f"{len(peaks) - count} more peaks: see CSV", transform=table_ax.transAxes, fontsize=8)
        else:
            info_ax.text(0, 0.3, "尚未添加反射峰" if chinese else "No reflection peaks selected", transform=info_ax.transAxes)

        if result is not None:
            profile_ax = fig.add_subplot(grid[1, 1])
            angles = np.asarray(result.angles)
            raw_profile = np.asarray(result.profile_raw)
            smooth_profile = np.asarray(result.profile_smoothed)
            profile_ax.plot(angles, raw_profile, color="#a5b0bb", linewidth=1, label="背景扣除后" if chinese else "Background-subtracted")
            profile_ax.plot(angles, smooth_profile, color="#197b98", linewidth=1.4, label="平滑剖面" if chinese else "Smoothed profile")
            for number, side in enumerate((getattr(result, "details", {}) or {}).get("sides", [])):
                if side.get("fit_angles") is not None and side.get("fit_values") is not None:
                    profile_ax.plot(side["fit_angles"], side["fit_values"], color=palette[number % len(palette)],
                                    linewidth=2.4, label=("局部二次拟合" if chinese else "Local quadratic fit") if number == 0 else None)
            peak_angles = []
            for key in ("left_angle", "right_angle", "left_angle_deg", "right_angle_deg"):
                value = (getattr(result, "details", {}) or {}).get(key)
                if value is not None:
                    peak_angles.append(float(value))
            if not peak_angles:
                peak_angles = [peak_metrics(peak, (cx, cy), spacing)["angle"] - axis_angle for peak in result.peaks]
            for number, value in enumerate(peak_angles[:2]):
                profile_ax.axvline(value, color=palette[number], linestyle="--", linewidth=1)
            profile_ax.set_xlabel("相对子午线的角度 (°)" if chinese else "Angle from meridian (°)")
            profile_ax.set_ylabel("积分强度 (a.u.)" if chinese else "Integrated intensity (a.u.)")
            profile_ax.legend(fontsize=8, loc="best")
            profile_ax.grid(alpha=0.16)
            profile_ax.set_title(_method_label(str(result.method)), fontsize=10)

        footer = ("角度为所选倒空间方向之间的夹角；d = 1/|f|。对比度仅影响显示，不改变测量。"
                  if chinese else "Angles separate selected reciprocal-space directions; d = 1/|f|. Display contrast does not affect measurements.")
        fig.supxlabel(footer, fontsize=8.5, color="#4e5f6c")
        fig.savefig(destination, format=extension.lstrip("."), dpi=220, facecolor="white")
        fig.clear()


CSV_FIELDS = [
    "record_type", "source_mrc", "source_cs", "template_uid", "template_uid_text", "slice_index_zero_based",
    "calibration_source", "frequency_spacing_A_inverse_per_pixel", "center_x_pixel_zero_based",
    "center_y_pixel_zero_based", "peak_label", "method", "x_pixel_zero_based", "y_pixel_zero_based",
    "dx_pixel_right_positive", "dz_pixel_up_positive", "f_x_A_inverse", "f_z_A_inverse",
    "f_radial_A_inverse", "d_radial_A", "d_axial_component_A", "angle_from_up_meridian_degrees", "pair_peak_1",
    "pair_peak_2", "pair_angular_separation_degrees", "coordinate_convention", "mrc_sha256", "cs_sha256",
]


def export_csv(path: str | Path, spectrum: Any, peaks: list[Any], center: tuple[float, float],
               pairs: list[tuple[int, int]] | None = None) -> None:
    """Write peak measurements and selected pair angles; never invent calibration."""
    from .core import angle_between, peak_metrics

    destination = _output_path(path)
    _check_source_destination(destination, spectrum)
    cx, cy = _validated_center(center, np.asarray(spectrum.data).shape)
    spacing = _spacing(spectrum)
    peaks = list(peaks)
    selected = _pair_indices(peaks, pairs)
    metadata = getattr(spectrum, "metadata", {}) or {}
    base = {
        "source_mrc": str(spectrum.mrc_path),
        "source_cs": str(getattr(spectrum, "cs_path", None) or ""),
        "template_uid": str(getattr(spectrum, "template_uid", None) or ""),
        # Excel otherwise rounds 20-digit IDs when opening CSV by double-click.
        "template_uid_text": "UID " + str(spectrum.template_uid) if getattr(spectrum, "template_uid", None) is not None else "",
        "slice_index_zero_based": int(getattr(spectrum, "slice_index", 0)),
        "calibration_source": str(getattr(spectrum, "calibration_source", "")),
        "frequency_spacing_A_inverse_per_pixel": spacing,
        "center_x_pixel_zero_based": cx,
        "center_y_pixel_zero_based": cy,
        "coordinate_convention": "original array: x right, y down; dz positive up; f in cycles/angstrom; d=1/|f|",
        "mrc_sha256": metadata.get("mrc_sha256", metadata.get("source_mrc_sha256", metadata.get("source_sha256", ""))),
        "cs_sha256": metadata.get("cs_sha256", metadata.get("source_cs_sha256", "")),
    }
    rows: list[dict[str, Any]] = []
    for peak in peaks:
        measured = peak_metrics(peak, (cx, cy), spacing)
        row = dict(base, record_type="peak", peak_label=peak.label, method=getattr(peak, "method", "manual"))
        for source_key, destination_key in {
            "x": "x_pixel_zero_based", "y": "y_pixel_zero_based", "dx": "dx_pixel_right_positive",
            "dz": "dz_pixel_up_positive", "f_x": "f_x_A_inverse", "f_z": "f_z_A_inverse",
            "f_radial": "f_radial_A_inverse", "d": "d_radial_A", "angle": "angle_from_up_meridian_degrees",
        }.items():
            row[destination_key] = measured.get(source_key)
        fz = measured.get("f_z")
        row["d_axial_component_A"] = 1 / abs(float(fz)) if fz is not None and float(fz) != 0 else None
        rows.append(row)
    for left, right in selected:
        p1, p2 = peaks[left], peaks[right]
        methods = list(dict.fromkeys((str(getattr(p1, "method", "manual")), str(getattr(p2, "method", "manual")))))
        rows.append(dict(base, record_type="pair", method=" + ".join(methods), pair_peak_1=p1.label,
                         pair_peak_2=p2.label, pair_angular_separation_degrees=angle_between(p1, p2, (cx, cy))))
    if not rows:
        rows.append(dict(base, record_type="metadata"))
    with destination.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def save_project(path: str | Path, payload: dict[str, Any]) -> None:
    """Atomically write a versioned, human-readable project JSON."""
    if not isinstance(payload, dict):
        raise ValueError("项目内容必须是 JSON 对象。")
    destination = _output_path(path)
    record = dict(payload)
    record.setdefault("schema", PROJECT_SCHEMA)
    record.setdefault("schema_version", PROJECT_SCHEMA_VERSION)
    record.setdefault("app_version", __version__)
    record["saved_at_utc"] = datetime.now(timezone.utc).isoformat()
    if record["schema"] != PROJECT_SCHEMA or type(record["schema_version"]) is not int or record["schema_version"] != PROJECT_SCHEMA_VERSION:
        raise ValueError("项目格式或版本不受支持。")
    for key in ("mrc_path", "cs_path"):
        source = record.get(key)
        if source and destination.resolve() == Path(source).resolve():
            raise ValueError("项目文件不能覆盖原始 MRC 或 CS 文件。")
    try:
        encoded = json.dumps(_json_value(record), ensure_ascii=False, indent=2, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ValueError(f"项目参数无法保存为有效 JSON：{error}") from error
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                         prefix=destination.name + ".", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(encoded + "\n")
        os.replace(temporary, destination)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def load_project(path: str | Path) -> dict[str, Any]:
    """Load data only; opening a project never loads Python objects or executes code."""
    try:
        def reject_constant(value: str) -> None:
            raise ValueError(f"不支持的非有限数值：{value}")

        record = json.loads(Path(path).read_text(encoding="utf-8-sig"), parse_constant=reject_constant)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as error:
        raise ValueError(f"无法读取项目 JSON：{error}") from error
    if not isinstance(record, dict):
        raise ValueError("项目 JSON 顶层必须是对象。")
    if record.get("schema") != PROJECT_SCHEMA:
        raise ValueError("该文件不是本程序的 APS 项目文件。")
    if type(record.get("schema_version")) is not int or record["schema_version"] != PROJECT_SCHEMA_VERSION:
        raise ValueError("项目版本不受支持，请使用兼容版本的软件打开。")
    return record
