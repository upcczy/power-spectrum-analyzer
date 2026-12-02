# -*- mode: python ; coding: utf-8 -*-
"""Windows x64 build. Qt uses the Windows system ICU API, not PATH's ICU."""
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

project_root = Path(SPECPATH)
datas = [(str(project_root / 'assets' / 'app.ico'), 'assets')]
datas += collect_data_files('pyqtgraph')
datas += collect_data_files('mrcfile')
a = Analysis(
    [str(project_root / 'app.py')], pathex=[str(project_root)], binaries=[], datas=datas,
    hiddenimports=['matplotlib.backends.backend_svg'], hookspath=[], hooksconfig={'matplotlib': {'backends': ['Agg']}},
    runtime_hooks=[], excludes=['pyqtgraph.opengl'], noarchive=False, optimize=0,
)
# Some unrelated packages place version-suffixed ICU builds on PATH. Qt's
# Windows binaries import unversioned ICU entry points from System32. Including
# e.g. Poppler's icuuc.dll causes ERROR_PROC_NOT_FOUND before QApplication starts.
a.binaries = [item for item in a.binaries
              if Path(item[0]).name.lower() != 'icuuc.dll'
              and not Path(item[0]).name.lower().startswith('icudt')]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='PowerSpectrumAnalyzer',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=True,
          console=False, disable_windowed_traceback=False,
          icon=[str(project_root / 'assets' / 'app.ico')])
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=True,
               name='PowerSpectrumAnalyzer')
