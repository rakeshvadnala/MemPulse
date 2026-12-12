# Third-party notices

MemPulse's own code is under the MIT licence in `LICENSE`. The built Windows app also contains the
components below, each under its own licence. The full texts are in the `licenses` folder.

| Component | Licence | Text |
|---|---|---|
| Qt 6.12.1, PySide6 and Shiboken 6.12.1 | LGPL 3.0 | `LGPL-3.0.txt`, `GPL-3.0.txt` |
| Python 3.14 and its bundled libraries | PSF and others | `Python.txt` |
| openpyxl 3.1.5 | MIT | `openpyxl.txt` |
| et_xmlfile 2.0.0 | MIT and PSF | `et_xmlfile.txt`, `et_xmlfile-python.txt` |
| PyInstaller start-up program | GPL 2.0 with an exception for built apps | `PyInstaller.txt` |

Qt and PySide6 are unmodified. They are separate DLL and PYD files in `_internal\PySide6` and
`_internal\shiboken6`, so you can replace them with your own compatible builds. Their source code is
at <https://download.qt.io/official_releases/QtForPython/> and
<https://download.qt.io/official_releases/qt/>.
