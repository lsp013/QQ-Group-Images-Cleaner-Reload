# -*- coding: utf-8 -*-
"""Offscreen smoke test: build the main window without showing it."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from lib.QQCleanerApp import QQCleanerApp
from lib.core import discover_qq_accounts, get_documents_path, resolve_qq_group_path


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("QQ Group Images Cleaner")
    app.setOrganizationName("steven-jianhao-li")

    window = QQCleanerApp()
    print("window title:", window.windowTitle())
    print("size:", window.size().width(), "x", window.size().height())

    print("documents:", get_documents_path())
    accounts = discover_qq_accounts()
    print("qq accounts found:", accounts)
    for acc in accounts:
        p = resolve_qq_group_path(acc)
        print("  ", acc, "->", p, "exists:", p.is_dir())

    QTimer.singleShot(1500, app.quit)
    app.exec()
    print("SMOKE TEST OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
