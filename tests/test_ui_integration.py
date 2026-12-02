"""Native Qt workflow checks; no clicks, downloads or writes to source data."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import mrcfile
import numpy as np
import pytest
from PySide6 import QtWidgets

from aps.exports import save_project
from aps.ui import MainWindow


@pytest.fixture(scope="module")
def qt_app():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app


@pytest.fixture
def window(qt_app):
    instance = MainWindow()
    yield instance
    instance.close()
    instance.deleteLater()
    qt_app.processEvents()


def test_manual_calibration_and_project_roundtrip_restore_coordinates_selection_and_display(window, qt_app, tmp_path):
    source = tmp_path / "未标定 空格.mrc"
    with mrcfile.new(source, overwrite=True) as handle:
        handle.set_data(np.arange(1280, dtype=np.float32).reshape(32, 40))
        handle.voxel_size = 0.932
    window.open_paths([str(source)])
    assert window.spectrum.spacing is None  # The MRC voxel size is not reciprocal calibration.
    window.spacing_spin.setValue(0.0025)
    window.apply_manual_calibration()
    window.set_center(19.25, 15.75)
    window.snap_check.setChecked(False)
    window.add_peak_at(16.5, 6.5)
    window.add_peak_at(24.25, 7.25)
    window.config_spins["axis_angle"].setValue(4.5)
    window.high_percentile.setValue(97.25)
    window.log_check.setChecked(True)
    expected_angle = window.angle_label.text()
    payload = window.project_payload()
    path = tmp_path / "测量项目.json"
    save_project(path, payload)

    restored = MainWindow()
    try:
        restored.load_project_file(str(path))
        assert restored.spectrum is not None, restored.status.text()
        assert restored.spectrum.spacing == pytest.approx(0.0025)
        assert restored.spectrum.calibration_source.startswith("手动")
        assert restored.center == (19.25, 15.75)
        assert [(p.x, p.y) for p in restored.peaks] == [(16.5, 6.5), (24.25, 7.25)]
        assert restored._pairs() == [(0, 1)]
        assert restored.angle_label.text() == expected_angle
        assert restored.config_spins["axis_angle"].value() == 4.5
        assert restored.high_percentile.value() == 97.25
        assert restored.log_check.isChecked()
        assert restored.result is None  # Recalculate the profile explicitly after reloading.
        assert restored.file_list.count() == 1
    finally:
        restored.close()
        restored.deleteLater()
        qt_app.processEvents()
