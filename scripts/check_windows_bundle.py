"""Read-only static checks for the Windows bundle; writes only a QA JSON report.

Run with the development environment after build_windows.ps1 completes. This is
not a replacement for launching the frozen executable and running its self-check.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

import pefile


ROOT = Path(__file__).resolve().parents[1]
AMD64 = 0x8664


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def check_bundle(root: Path, bundle: Path, toc: Path) -> dict:
    checks = []

    def record(name: str, passed: bool, **evidence) -> None:
        checks.append({"name": name, "passed": bool(passed), **evidence})

    internal = bundle / "_internal"
    source_qt = root / ".venv" / "Lib" / "site-packages" / "PySide6"
    executable = bundle / "PowerSpectrumAnalyzer.exe"
    record("executable_exists", executable.is_file(), path=str(executable))

    native_files = sorted(path for path in bundle.rglob("*")
                          if path.is_file() and path.suffix.lower() in (".exe", ".dll", ".pyd"))
    wrong_architecture = []
    parse_errors = []
    for path in native_files:
        try:
            binary = pefile.PE(str(path), fast_load=True)
            machine = int(binary.FILE_HEADER.Machine)
            binary.close()
            if machine != AMD64:
                wrong_architecture.append({"path": str(path.relative_to(bundle)), "machine": hex(machine)})
        except (OSError, pefile.PEFormatError) as error:
            parse_errors.append({"path": str(path.relative_to(bundle)), "error": str(error)})
    record("native_files_are_amd64", bool(native_files) and not wrong_architecture and not parse_errors,
           files_checked=len(native_files), wrong_architecture=wrong_architecture, parse_errors=parse_errors)

    for filename in ("QtCore.pyd", "Qt6Core.dll"):
        packaged = internal / "PySide6" / filename
        source = source_qt / filename
        packaged_hash = sha256(packaged) if packaged.is_file() else None
        source_hash = sha256(source) if source.is_file() else None
        record(filename + "_matches_source", bool(packaged_hash and source_hash and packaged_hash == source_hash),
               packaged_path=str(packaged), source_path=str(source),
               packaged_sha256=packaged_hash, source_sha256=source_hash)

    icu_files = sorted(str(path.relative_to(bundle)) for path in bundle.rglob("*")
                       if path.is_file() and (path.name.lower() == "icuuc.dll"
                                              or path.name.lower().startswith("icudt")))
    record("no_bundled_conflicting_icu", not icu_files, conflicting_files=icu_files)

    qt_core = internal / "PySide6" / "Qt6Core.dll"
    system_icu = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "icuuc.dll"
    required = []
    missing = []
    icu_error = None
    try:
        qt_pe = pefile.PE(str(qt_core))
        icu_import = next((item for item in getattr(qt_pe, "DIRECTORY_ENTRY_IMPORT", [])
                           if item.dll.lower() == b"icuuc.dll"), None)
        if icu_import is None:
            raise ValueError("Qt6Core.dll has no icuuc.dll import; review the dependency policy for this Qt build")
        required = [item.name.decode("ascii") for item in icu_import.imports if item.name]
        qt_pe.close()
        icu_pe = pefile.PE(str(system_icu), max_symbol_exports=50000)
        available = {item.name.decode("ascii") for item in icu_pe.DIRECTORY_ENTRY_EXPORT.symbols if item.name}
        icu_pe.close()
        missing = sorted(set(required) - available)
    except (OSError, pefile.PEFormatError, ValueError, AttributeError) as error:
        icu_error = str(error)
    record("system_icu_has_required_entry_points", bool(required) and not missing and icu_error is None,
           system_icu_path=str(system_icu), required_entry_points=required,
           missing_entry_points=missing, error=icu_error)

    toc_error = None
    polluted_lines = []
    try:
        text = toc.read_text(encoding="utf-8")
        polluted_lines = [line.strip() for line in text.splitlines()
                          if any(marker in line.lower() for marker in ("codexprimaryruntime", "perkinelmer"))]
    except (OSError, UnicodeError) as error:
        toc_error = str(error)
    record("analysis_toc_has_no_unrelated_runtime_paths", toc_error is None and not polluted_lines,
           toc_path=str(toc), polluted_lines=polluted_lines, error=toc_error)
    return {
        "schema": "aps-windows-bundle-dependency-check",
        "schema_version": 1,
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "Static PE architecture, source identity and ICU dependency checks on this Windows host",
        "bundle_path": str(bundle),
        "passed": all(item["passed"] for item in checks),
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--toc", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    bundle = (args.bundle or root / "dist" / "PowerSpectrumAnalyzer").resolve()
    toc = (args.toc or root / "build" / "windows" / "Analysis-00.toc").resolve()
    report_path = (args.report or root / "qa_outputs" / "bundle_dependency_check.json").resolve()
    report = check_bundle(root, bundle, toc)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Windows bundle static check:", "PASS" if report["passed"] else "FAIL")
    for item in report["checks"]:
        print(" ", "PASS" if item["passed"] else "FAIL", item["name"])
    print("Report:", report_path)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
