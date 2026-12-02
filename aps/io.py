"""Read-only spectrum input and explicit reciprocal-space calibration."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any

import numpy as np

from .models import SpectrumData


_REQUIRED_CS = {
    "power_spectra/path",
    "power_spectra/idx",
    "power_spectra/shape",
    "power_spectra/sample_spacing_inverse_A",
}


def _positive_spacing(value: Any) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("倒空间标定必须是正数，单位为 Å⁻¹/像素。") from exc
    if not math.isfinite(result) or result <= 0:
        raise ValueError("倒空间标定必须是有限正数，单位为 Å⁻¹/像素。")
    return result


def _text(value: Any) -> str:
    if isinstance(value, (bytes, np.bytes_)):
        return bytes(value).rstrip(b"\0").decode("utf-8")
    return str(value)


def _basename(value: str) -> str:
    return value.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_cs(path: str | Path) -> list[dict[str, Any]]:
    """Read CryoSPARC APS metadata, never executing pickle payloads.

    This reads only the supplied local file; it does not connect to CryoSPARC.
    The returned ``index`` is the CS row, while ``slice_index`` is its MRC frame.
    """
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise ValueError(f"找不到标定文件：{source}")
    try:
        loaded = np.load(source, allow_pickle=False)
    except (ValueError, OSError, EOFError) as exc:
        raise ValueError("无法读取 .cs。需要本地 Average Power Spectra 的 NumPy 元数据文件。") from exc
    if not isinstance(loaded, np.ndarray):
        if hasattr(loaded, "close"):
            loaded.close()
        raise ValueError("该文件不是 Average Power Spectra 的结构化 .cs 数组。")
    if loaded.dtype.names is None:
        raise ValueError("该 .cs 没有结构化字段，无法读取倒空间标定。")
    missing = sorted(_REQUIRED_CS.difference(loaded.dtype.names))
    if missing:
        raise ValueError("该 .cs 不是 Average Power Spectra 输出，缺少字段：" + ", ".join(missing))
    if loaded.ndim > 1 or loaded.size == 0:
        raise ValueError(".cs 记录为空或维度不受支持。")
    rows = loaded.reshape(-1)
    result = []
    for index, row in enumerate(rows):
        shape = np.asarray(row["power_spectra/shape"]).reshape(-1)
        if len(shape) != 2 or any(int(v) <= 0 for v in shape):
            raise ValueError(f".cs 第 {index + 1} 条记录的谱图尺寸无效。")
        frame = int(row["power_spectra/idx"])
        if frame < 0:
            raise ValueError(f".cs 第 {index + 1} 条记录的帧号无效。")
        file_ref = _text(row["power_spectra/path"])
        if not _basename(file_ref):
            raise ValueError(f".cs 第 {index + 1} 条记录没有谱图文件名。")
        result.append({
            "index": index,
            "slice_index": frame,
            "spacing": _positive_spacing(row["power_spectra/sample_spacing_inverse_A"]),
            "shape": [int(shape[0]), int(shape[1])],
            "template_uid": str(int(row["power_spectra/template_uid"])) if "power_spectra/template_uid" in rows.dtype.names else None,
            "file_ref": file_ref,
            "uid": str(int(row["uid"])) if "uid" in rows.dtype.names else None,
        })
    return result


def _read_image(path: Path, frame: int) -> tuple[np.ndarray, dict[str, Any]]:
    if path.suffix.lower() in {".mrc", ".mrcs", ".map"}:
        import mrcfile

        try:
            with mrcfile.mmap(path, mode="r", permissive=False) as mrc:
                if mrc.data is None or mrc.data.ndim not in (2, 3):
                    raise ValueError("MRC 必须是二维谱图或二维谱图堆栈。")
                nz = 1 if mrc.data.ndim == 2 else int(mrc.data.shape[0])
                if frame < 0 or frame >= nz:
                    raise ValueError(f"帧号 {frame} 超出 MRC 范围（0–{nz - 1}）。")
                selected = mrc.data if mrc.data.ndim == 2 else mrc.data[frame]
                if np.iscomplexobj(selected):
                    raise ValueError("需要实数功率谱；不支持直接将复数傅里叶变换当作强度谱。")
                data = np.array(selected, dtype=np.float32, copy=True)
                metadata = {
                    "nz": nz,
                    "format": "MRC",
                    "mrc_mode": int(mrc.header.mode),
                    "mrc_voxel_size_header": [float(mrc.voxel_size.x), float(mrc.voxel_size.y), float(mrc.voxel_size.z)],
                    "header_voxel_size_is_not_reciprocal_calibration": True,
                }
        except ValueError:
            raise
        except (OSError, TypeError, IndexError) as exc:
            raise ValueError(f"无法读取 MRC 谱图：{exc}") from exc
        return data, metadata
    if path.suffix.lower() in {".tif", ".tiff", ".png", ".jpg", ".jpeg", ".bmp"}:
        from PIL import Image

        try:
            with Image.open(path) as image:
                nz = int(getattr(image, "n_frames", 1))
                if frame < 0 or frame >= nz:
                    raise ValueError(f"帧号 {frame} 超出图像范围（0–{nz - 1}）。")
                image.seek(frame)
                data = np.array(image.convert("F"), dtype=np.float32, copy=True)
        except (OSError, EOFError) as exc:
            raise ValueError(f"无法读取图像：{exc}") from exc
        return data, {"nz": nz, "format": path.suffix.lower().lstrip("."), "image_intensity_source": "converted_grayscale"}
    raise ValueError("支持 MRC/MRCS/MAP、TIFF、PNG 和 JPEG 文件。")


def load_spectrum(
    mrc_path: str | Path,
    cs_path: str | Path | None = None,
    record_index: int = 0,
    slice_index: int = 0,
    manual_spacing: float | None = None,
) -> SpectrumData:
    """Load one frame, validating the supplied CS identity and reciprocal sampling.

    When CS is supplied, its selected record determines the MRC frame. An explicit
    ``manual_spacing`` overrides a valid CS calibration and records that provenance;
    it does not bypass invalid/mismatched CS validation.
    """
    source = Path(mrc_path).expanduser().resolve()
    if not source.is_file():
        raise ValueError(f"找不到谱图文件：{source}")
    record = None
    cs_source = None
    frame = int(slice_index)
    if cs_path:
        cs_source = Path(cs_path).expanduser().resolve()
        records = read_cs(cs_source)
        if record_index < 0 or record_index >= len(records):
            raise ValueError("选择的 .cs 记录不存在。")
        record = records[int(record_index)]
        if _basename(record["file_ref"]).casefold() != source.name.casefold():
            raise ValueError(
                f".cs 对应 { _basename(record['file_ref']) }，当前打开的是 {source.name}。"
                "请使用配对的谱图和 .cs，或移除 .cs 后手动标定。"
            )
        frame = record["slice_index"]
    data, metadata = _read_image(source, frame)
    if data.ndim != 2 or min(data.shape) < 2:
        raise ValueError("谱图必须至少为 2×2 像素。")
    if not np.all(np.isfinite(data)):
        raise ValueError("谱图包含 NaN/Inf，无法可靠测量。请先检查原始数据。")
    if record and tuple(record["shape"]) != tuple(data.shape):
        raise ValueError(f".cs 尺寸 {record['shape']} 与谱图尺寸 {list(data.shape)} 不一致。")
    spacing = record["spacing"] if record else None
    calibration_source = ".cs 倒空间标定" if record else "未标定"
    if manual_spacing is not None:
        spacing = _positive_spacing(manual_spacing)
        calibration_source = "手动标定（覆盖 .cs）" if record else "手动倒空间标定"
    metadata.update({
        "source_sha256": _sha256(source),
        "source_size": source.stat().st_size,
        "coordinate_convention": "zero-based array x right, y down; meridian points up",
        "frequency_unit": "cycles/angstrom",
        "frequency_spacing_unit": "cycles/angstrom/pixel",
        "cs_record_index": int(record_index) if record else None,
    })
    if record:
        metadata.update({"cs_record": record, "cs_sha256": _sha256(cs_source)})
    data.setflags(write=False)
    return SpectrumData(
        data=data, mrc_path=str(source), cs_path=str(cs_source) if cs_source else None,
        slice_index=frame, spacing=spacing, calibration_source=calibration_source,
        template_uid=record["template_uid"] if record else None, metadata=metadata,
    )
