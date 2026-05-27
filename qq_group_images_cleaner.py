#!/usr/bin/env python
# -*- coding: utf-8 -*-

import sys

from PySide6.QtWidgets import QApplication

from lib.QQCleanerApp import QQCleanerApp


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("QQ Group Images Cleaner")
    app.setOrganizationName("steven-jianhao-li")

    window = QQCleanerApp()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
