"""Data contracts shared by the numerical core and the desktop interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass
class SpectrumData:
    data: np.ndarray
    mrc_path: str
    cs_path: str | None = None
    slice_index: int = 0
    spacing: float | None = None
    calibration_source: str = "未标定"
    template_uid: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def shape(self) -> tuple[int, int]:
        return tuple(self.data.shape)


@dataclass
class Peak:
    label: str
    x: float
    y: float
    method: str = "manual"
    intensity: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class AnalysisConfig:
    center_x: float
    center_y: float
    r_min: float = 235.0
    r_max: float = 248.0
    bg_inner_min: float = 225.0
    bg_inner_max: float = 232.0
    bg_outer_min: float = 252.0
    bg_outer_max: float = 259.0
    left_min: float = -21.0
    left_max: float = -6.0
    right_min: float = 6.0
    right_max: float = 21.0
    radial_step: float = 0.25
    angle_step: float = 0.1
    smoothing_sigma: float = 0.5
    fit_half_width: float = 0.4
    method: str = "local_fit"
    axis_angle: float = 0.0


@dataclass
class AnalysisResult:
    angles: np.ndarray
    profile_raw: np.ndarray
    profile_smoothed: np.ndarray
    peaks: list[Peak]
    angle_deg: float
    method: str
    details: dict[str, Any] = field(default_factory=dict)
