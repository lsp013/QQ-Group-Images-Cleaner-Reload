"""Prove the threshold inputs are readable: render them and count glyph ink."""

import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import numpy as np
from PIL import Image
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from lib.widgets import FloatSpin

ROOT = os.path.dirname(REPO)
app = QApplication(sys.argv)

host = QWidget()
host.resize(560, 120)
layout = QVBoxLayout(host)

row = QHBoxLayout()
row.addWidget(QLabel("阈值"))
threshold = FloatSpin(host, decimals=2, step=0.05, width=92)
threshold.setRange(0.05, 0.99)
threshold.setValue(0.50)
row.addWidget(threshold)
row.addSpacing(16)
row.addWidget(QLabel("待复核"))
review = FloatSpin(host, decimals=2, step=0.05, width=92)
review.setRange(0.01, 0.99)
review.setValue(0.30)
row.addWidget(review)
row.addStretch(1)
layout.addLayout(row)
layout.addStretch(1)

host.show()
for _ in range(10):
    app.processEvents()

print("host visible:", host.isVisible())

for name, widget in (("threshold", threshold), ("review", review)):
    edit = widget.lineEdit()
    print(
        f"{name}: box={widget.width()}x{widget.height()} "
        f"edit={edit.x()},{edit.y()},{edit.width()}x{edit.height()} "
        f"text={edit.text()!r} edit_visible={edit.isVisible()}"
    )

image = host.grab().toImage()
width, height = image.width(), image.height()
array = np.frombuffer(image.constBits(), dtype=np.uint8).reshape((height, width, 4))
gray = array[:, :, :3].mean(axis=2)
scale = width / host.width()
print(f"grabbed {width}x{height} scale={scale:.3f}")

problems = []
for name, widget in (("threshold", threshold), ("review", review)):
    origin = widget.mapTo(host, widget.rect().topLeft())
    x, y = int(round(origin.x() * scale)), int(round(origin.y() * scale))
    w, h = int(round(widget.width() * scale)), int(round(widget.height() * scale))
    crop = gray[y:y + h, x:x + w]
    ink = int((crop < 150).sum())
    print(f"{'OK  ' if ink > 20 else 'FAIL'} ink {name}: {ink} px at {x},{y}")
    if ink <= 20:
        problems.append(name)

out = os.path.join(ROOT, "threshold_row.png")
Image.fromarray(array[:, :, :3][:, :, ::-1].copy()).save(out)
print("saved", out)
print("PROBLEMS:", problems if problems else "none")
sys.exit(1 if problems else 0)
