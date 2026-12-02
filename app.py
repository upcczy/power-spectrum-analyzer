"""Windows desktop entry point; no server and no network access required."""

from __future__ import annotations

import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys


def configure_logging() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "APSPeakAnalyzer"
    base.mkdir(parents=True, exist_ok=True)
    log_path = base / "app.log"
    handler = RotatingFileHandler(log_path, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)
    return log_path


def main() -> int:
    parser = argparse.ArgumentParser(description="离线平均功率谱反射峰分析器")
    parser.add_argument("files", nargs="*", help="MRC、CS 或项目 JSON 文件")
    parser.add_argument("--mrc")
    parser.add_argument("--cs")
    parser.add_argument("--project")
    parser.add_argument("--self-check", metavar="OUTPUT_DIR", help=argparse.SUPPRESS)
    args = parser.parse_args()
    log_path = configure_logging()
    if args.self_check:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    try:
        from PySide6.QtCore import Qt, QTimer, qVersion
        from PySide6.QtGui import QFont, QGuiApplication, QIcon
        from PySide6.QtWidgets import QApplication, QMessageBox
    except Exception:
        logging.exception("Could not load the Qt runtime")
        raise

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv[:1])
    app.setApplicationName("平均功率谱分析器")
    app.setOrganizationName("APSPeakAnalyzer")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    asset_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    app.setWindowIcon(QIcon(str(asset_root / "assets" / "app.ico")))

    def handle_exception(exc_type, exc_value, traceback):
        logging.critical("Unhandled application error", exc_info=(exc_type, exc_value, traceback))
        QMessageBox.critical(
            None, "发生错误", f"{exc_value}\n\n详细信息已记录到：\n{log_path}"
        )

    sys.excepthook = handle_exception
    from aps.ui import MainWindow

    window = MainWindow()
    if args.self_check:
        from aps.exports import export_figure, export_csv, save_project

        paths = list(args.files) + [p for p in (args.mrc, args.cs) if p]
        window.open_paths(paths)
        if window.spectrum is None:
            raise RuntimeError(window.status.text())
        window.run_analysis()
        if window.result is None:
            raise RuntimeError(window.status.text())
        report_dir = Path(args.self_check).resolve()
        report_dir.mkdir(parents=True, exist_ok=True)
        for extension in ("png", "svg"):
            export_figure(report_dir / ("annotated." + extension), window.spectrum, window.peaks,
                          window.center, pairs=window._pairs(), result=window.result,
                          display_options=window._display_options())
        export_csv(report_dir / "measurements.csv", window.spectrum, window.peaks,
                   window.center, pairs=window._pairs())
        save_project(report_dir / "project.json", window.project_payload())
        report = {"success": True, "frozen": bool(getattr(sys, "frozen", False)),
                  "qt_version": qVersion(), "angle_deg": window.result.angle_deg,
                  "spacing": window.spectrum.spacing,
                  "mrc_path": window.spectrum.mrc_path,
                  "template_uid": window.spectrum.template_uid,
                  "peaks": [vars(p) for p in window.peaks]}
        (report_dir / "check_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        logging.info("Packaged workflow check passed: %s", report_dir)
        window.close()
        return 0
    window.show()
    if args.project:
        QTimer.singleShot(0, lambda: window.load_project_file(args.project))
    else:
        paths = list(args.files)
        if args.mrc:
            paths.append(args.mrc)
        if args.cs:
            paths.append(args.cs)
        if paths:
            QTimer.singleShot(0, lambda: window.open_paths(paths))
    logging.info("Application started; argv=%r", sys.argv)
    return app.exec()


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    if "--self-check" in sys.argv:
        try:
            raise SystemExit(main())
        except Exception:
            logging.exception("Workflow self-check failed")
            raise SystemExit(1)
    raise SystemExit(main())
