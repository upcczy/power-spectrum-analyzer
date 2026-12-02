import csv
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from aps.exports import export_csv, export_figure, load_project, save_project


def example(calibrated=True):
    yy, xx = np.indices((96, 96))
    data = np.exp(-((xx - 37) ** 2 + (yy - 14) ** 2) / 14) * 40
    data += np.exp(-((xx - 60) ** 2 + (yy - 15) ** 2) / 14) * 30
    spectrum = SimpleNamespace(data=data, mrc_path="测试原始谱.mrc", cs_path="测试标定.cs" if calibrated else None,
                               slice_index=0, spacing=0.005 if calibrated else None,
                               calibration_source="CS metadata" if calibrated else "未标定",
                               template_uid="9200264951857131816", metadata={"mrc_sha256": "abc", "cs_sha256": "def"})
    peaks = [SimpleNamespace(label="P1", x=37.0, y=14.0, method="manual"),
             SimpleNamespace(label="P2", x=60.0, y=15.0, method="manual")]
    return spectrum, peaks, (48.0, 48.0)


def test_csv_has_calibration_identity_and_pair(tmp_path):
    spectrum, peaks, center = example()
    target = tmp_path / "中文路径" / "峰测量.csv"
    export_csv(target, spectrum, peaks, center)
    assert target.read_bytes().startswith(b"\xef\xbb\xbf")
    with target.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert [row["record_type"] for row in rows] == ["peak", "peak", "pair"]
    assert rows[0]["template_uid"] == "9200264951857131816"
    assert float(rows[0]["f_x_A_inverse"]) == pytest.approx(-0.055)
    assert float(rows[0]["f_z_A_inverse"]) == pytest.approx(0.17)
    assert float(rows[-1]["pair_angular_separation_degrees"]) > 30


def test_uncalibrated_csv_keeps_frequency_blank(tmp_path):
    spectrum, peaks, center = example(False)
    target = tmp_path / "uncalibrated.csv"
    export_csv(target, spectrum, peaks, center)
    with target.open(encoding="utf-8-sig", newline="") as handle:
        row = next(csv.DictReader(handle))
    for key in ("frequency_spacing_A_inverse_per_pixel", "f_x_A_inverse", "f_z_A_inverse", "f_radial_A_inverse", "d_radial_A"):
        assert row[key] == ""
    assert float(row["angle_from_up_meridian_degrees"]) < 0


def test_display_contrast_does_not_mutate_data_or_csv(tmp_path):
    spectrum, peaks, center = example()
    original = spectrum.data.copy()
    export_csv(tmp_path / "before.csv", spectrum, peaks, center)
    export_figure(tmp_path / "image.png", spectrum, peaks, center,
                  display_options={"low_percentile": 5, "high_percentile": 99.8, "log_scale": True})
    export_csv(tmp_path / "after.csv", spectrum, peaks, center)
    np.testing.assert_array_equal(spectrum.data, original)
    assert (tmp_path / "before.csv").read_bytes() == (tmp_path / "after.csv").read_bytes()
    assert (tmp_path / "image.png").stat().st_size > 5000


def test_svg_text_editable_and_profile_export(tmp_path):
    spectrum, peaks, center = example()
    angles = np.linspace(-30, 30, 121)
    profile = np.exp(-((angles + 15) ** 2) / 6) + np.exp(-((angles - 12) ** 2) / 6)
    result = SimpleNamespace(angles=angles, profile_raw=profile, profile_smoothed=profile, peaks=peaks,
                             method="local_fit", angle_deg=27, details={"config": {"r_min": 30, "r_max": 40, "smoothing_sigma": 0.5, "fit_half_width": 0.4}})
    target = tmp_path / "annotated.svg"
    export_figure(target, spectrum, peaks, center, result=result, title="谱图测试")
    text = target.read_text(encoding="utf-8")
    assert "<text" in text
    assert "P1" in text and "P2" in text


def test_metadata_and_peak_table_do_not_overlap(tmp_path, monkeypatch):
    """Real CS provenance plus fit parameters must remain readable in exports."""
    from matplotlib.figure import Figure

    spectrum, peaks, center = example()
    angles = np.linspace(-30, 30, 121)
    profile = np.exp(-((angles + 15) ** 2) / 6) + np.exp(-((angles - 12) ** 2) / 6)
    result = SimpleNamespace(angles=angles, profile_raw=profile, profile_smoothed=profile, peaks=peaks,
                             method="local_fit", angle_deg=27, details={"config": {"r_min": 30, "r_max": 40, "smoothing_sigma": 0.5, "fit_half_width": 0.4}})
    original_savefig = Figure.savefig
    checked = []

    def inspect_layout(figure, *args, **kwargs):
        figure.canvas.draw()
        renderer = figure.canvas.get_renderer()
        metadata = next(text for axis in figure.axes for text in axis.texts if "Calibration:" in text.get_text())
        table = next(table for axis in figure.axes for table in axis.tables)
        assert metadata.get_window_extent(renderer).y0 > table.get_window_extent(renderer).y1
        checked.append(True)
        return original_savefig(figure, *args, **kwargs)

    monkeypatch.setattr(Figure, "savefig", inspect_layout)
    export_figure(tmp_path / "layout.png", spectrum, peaks, center, result=result)
    assert checked


def test_project_json_round_trip(tmp_path):
    target = tmp_path / "项目.json"
    payload = {"mrc_path": str(tmp_path / "原始.mrc"), "center": np.array([630.0, 630.0]),
               "spacing": np.float32(0.0008), "peaks": [{"label": "峰一", "x": 600, "y": 390}], "config": {"method": "local_fit"}}
    save_project(target, payload)
    loaded = load_project(target)
    assert loaded["schema_version"] == 1
    assert loaded["center"] == [630.0, 630.0]
    assert loaded["peaks"][0]["label"] == "峰一"


@pytest.mark.parametrize("contents", ["[]", '{"schema":"aps-project","schema_version":999}',
                                       '{"schema":"other","schema_version":1}',
                                       '{"schema":"aps-project","schema_version":1,"x":NaN}'])
def test_invalid_project_rejected(tmp_path, contents):
    target = tmp_path / "invalid.json"
    target.write_text(contents, encoding="utf-8")
    with pytest.raises(ValueError):
        load_project(target)


def test_export_cannot_overwrite_source(tmp_path):
    spectrum, peaks, center = example()
    source = tmp_path / "raw.mrc"
    source.write_bytes(b"original")
    spectrum.mrc_path = str(source)
    with pytest.raises(ValueError):
        export_csv(source, spectrum, peaks, center)
    with pytest.raises(ValueError):
        save_project(source, {"mrc_path": str(source)})
    assert source.read_bytes() == b"original"
