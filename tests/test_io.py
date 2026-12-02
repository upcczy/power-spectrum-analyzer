"""Input-identity, calibration and stack-index checks on temporary data only."""

from pathlib import Path

import mrcfile
import numpy as np
import pytest

from aps.io import load_spectrum, read_cs


def write_mrc(path: Path, data):
    with mrcfile.new(path, overwrite=True) as mrc:
        mrc.set_data(np.asarray(data, dtype=np.float32))
        # This is intentionally a real-space sampling-looking header. The reader
        # must never reinterpret 0.932 as a reciprocal-space frequency increment.
        mrc.voxel_size = 0.932


def write_cs(path: Path, target="spectrum.mrc", shape=(24, 30), frame=0, spacing=0.002):
    dtype = [
        ("uid", "<u8"), ("power_spectra/path", "S200"),
        ("power_spectra/idx", "<u4"), ("power_spectra/shape", "<u4", (2,)),
        ("power_spectra/sample_spacing_inverse_A", "<f4"),
        ("power_spectra/template_uid", "<u8"),
    ]
    data = np.zeros(1, dtype=dtype)
    data["uid"] = 18439335259082315438
    data["power_spectra/path"] = target.encode("utf-8")
    data["power_spectra/idx"] = frame
    data["power_spectra/shape"] = shape
    data["power_spectra/sample_spacing_inverse_A"] = spacing
    data["power_spectra/template_uid"] = 9200264951857131816
    with path.open("wb") as stream:
        np.save(stream, data)


def test_mrc_without_cs_stays_uncalibrated_and_readonly(tmp_path):
    path = tmp_path / "中文 空格谱图.mrc"
    data = np.arange(720).reshape(24, 30)
    write_mrc(path, data)
    spectrum = load_spectrum(path)
    assert spectrum.spacing is None
    assert spectrum.calibration_source == "未标定"
    assert spectrum.metadata["nz"] == 1
    assert not spectrum.data.flags.writeable
    np.testing.assert_array_equal(spectrum.data, data)
    with pytest.raises(ValueError):
        spectrum.data[0, 0] = -2


def test_cs_calibration_and_identity(tmp_path):
    path, cs = tmp_path / "spectrum.mrc", tmp_path / "spectrum.cs"
    write_mrc(path, np.ones((24, 30)))
    write_cs(cs, target="job/spectrum.mrc")
    records = read_cs(cs)
    assert records[0]["template_uid"] == "9200264951857131816"
    assert records[0]["uid"] == "18439335259082315438"
    spectrum = load_spectrum(path, cs)
    assert spectrum.spacing == pytest.approx(0.002)
    assert spectrum.metadata["cs_record_index"] == 0
    assert len(spectrum.metadata["source_sha256"]) == 64
    assert load_spectrum(path, cs, manual_spacing=0.003).spacing == 0.003


def test_mismatched_cs_never_silently_calibrates_another_spectrum(tmp_path):
    path, cs = tmp_path / "spectrum.mrc", tmp_path / "wrong.cs"
    write_mrc(path, np.ones((24, 30)))
    write_cs(cs, target="other_class.mrc")
    with pytest.raises(ValueError, match="配对"):
        load_spectrum(path, cs)
    with pytest.raises(ValueError, match="配对"):
        load_spectrum(path, cs, manual_spacing=0.1)
    write_cs(cs, shape=(30, 24))
    with pytest.raises(ValueError, match="尺寸"):
        load_spectrum(path, cs)


def test_cs_record_controls_stack_frame(tmp_path):
    path, cs = tmp_path / "spectrum.mrc", tmp_path / "stack.cs"
    data = np.stack([np.ones((24, 30)), np.full((24, 30), 7)])
    write_mrc(path, data)
    write_cs(cs, frame=1)
    spectrum = load_spectrum(path, cs)
    assert spectrum.slice_index == 1 and spectrum.metadata["nz"] == 2
    np.testing.assert_array_equal(spectrum.data, data[1])
    write_cs(cs, frame=4)
    with pytest.raises(ValueError, match="帧号"):
        load_spectrum(path, cs)


def test_invalid_calibration_schema_and_pickle_are_rejected(tmp_path):
    path, cs = tmp_path / "spectrum.mrc", tmp_path / "bad.cs"
    write_mrc(path, np.ones((24, 30)))
    write_cs(cs, spacing=0)
    with pytest.raises(ValueError, match="正数"):
        load_spectrum(path, cs)
    with cs.open("wb") as stream:
        np.save(stream, np.zeros(1, dtype=[("blob/path", "S20")]))
    with pytest.raises(ValueError, match="缺少字段"):
        read_cs(cs)
    with cs.open("wb") as stream:
        np.save(stream, np.array([{"execute": "never"}], dtype=object))
    with pytest.raises(ValueError):
        read_cs(cs)
    with pytest.raises(ValueError):
        load_spectrum(path, manual_spacing=float("nan"))
