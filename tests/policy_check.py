"""The content-filter policy (model + thresholds) must survive a restart.

The filter used to live in a dialog; it now lives in the main window's filter
view, so this drives ``FilterModeView`` directly.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QWidget, QApplication  # noqa: E402

from lib import nsfw  # noqa: E402
from lib.FilterView import FilterModeView  # noqa: E402

failures = []


def check(name, condition, detail=""):
    detail = str(detail)
    print(("  PASS  " if condition else "  FAIL  ") + name + ((" " + detail) if detail else ""))
    if not condition:
        failures.append(name)


class FakeSettings:
    def __init__(self, initial=None):
        self.data = dict(initial or {})

    def value(self, key, default=None):
        return self.data.get(key, default)

    def setValue(self, key, value):
        self.data[key] = value


class FakeApp:
    def __init__(self, settings, lang="zh"):
        from lib.i18n import I18N_STRINGS

        self.settings = settings
        self.lang = lang
        self.strings = I18N_STRINGS[lang]

    def i18n(self, key, *args, **kwargs):
        text = self.strings.get(key, key)
        if not args and not kwargs:
            return text
        try:
            return text.format(*args, **kwargs)
        except (KeyError, IndexError, ValueError):
            return text

    def open_path(self, path):
        pass

    def open_folder(self, path):
        pass

    def delete_single_image(self, path):
        pass

    def delete_image_paths(self, paths, on_finished=None):
        pass

    def apply_filter_hits(self, records, hits, policy):
        pass


app = QApplication.instance() or QApplication(sys.argv[:1])
parent = QWidget()
parent.resize(1180, 760)


def make_view(fake):
    view = FilterModeView(fake, parent)
    view.setMinimumSize(600, 400)
    return view


# 1. defaults on a fresh install
settings = FakeSettings()
view = make_view(FakeApp(settings))
check("default model", view.model_combo.currentData() == nsfw.MODEL_BOTH,
      view.model_combo.currentData())
check("default threshold",
      abs(view.threshold_spin.value() - nsfw.DEFAULT_NSFW_THRESHOLD) < 1e-9,
      view.threshold_spin.value())
check("default review threshold",
      abs(view.review_spin.value() - nsfw.DEFAULT_REVIEW_THRESHOLD) < 1e-9,
      view.review_spin.value())

# 2. changes are written back
index = view.model_combo.findData(nsfw.MODEL_ANIME)
view.model_combo.setCurrentIndex(index)
view.threshold_spin.setValue(0.7)
view.review_spin.setValue(0.4)
check("model saved", settings.data.get("nsfw_model") == nsfw.MODEL_ANIME,
      settings.data.get("nsfw_model"))
check("threshold saved", abs(settings.data.get("nsfw_threshold", 0) - 0.7) < 1e-9,
      settings.data.get("nsfw_threshold"))
check("review saved", abs(settings.data.get("nsfw_review_threshold", 0) - 0.4) < 1e-9,
      settings.data.get("nsfw_review_threshold"))
view.deleteLater()

# 3. a new view restores them
view2 = make_view(FakeApp(settings))
check("model restored", view2.model_combo.currentData() == nsfw.MODEL_ANIME,
      view2.model_combo.currentData())
check("threshold restored", abs(view2.threshold_spin.value() - 0.7) < 1e-9,
      view2.threshold_spin.value())
check("review restored", abs(view2.review_spin.value() - 0.4) < 1e-9,
      view2.review_spin.value())
view2.deleteLater()

# 4. nonsense stored values must not break the view
bad = FakeSettings({"nsfw_model": "not-a-model", "nsfw_threshold": 5.0,
                    "nsfw_review_threshold": 9.0})
view3 = make_view(FakeApp(bad))
check("bad model falls back", view3.model_combo.currentData() == nsfw.MODEL_BOTH,
      view3.model_combo.currentData())
check("threshold clamped high",
      abs(view3.threshold_spin.value() - view3.threshold_spin.maximum()) < 1e-9,
      view3.threshold_spin.value())
check("review clamped", view3.review_spin.value() <= view3.threshold_spin.value(),
      f"{view3.review_spin.value()} <= {view3.threshold_spin.value()}")
view3.deleteLater()

# 5. review above nsfw gets pulled down, not left inverted
inverted = FakeSettings({"nsfw_threshold": 0.2, "nsfw_review_threshold": 0.9})
view4 = make_view(FakeApp(inverted))
check("inverted pair repaired",
      view4.review_spin.value() <= view4.threshold_spin.value(),
      f"{view4.review_spin.value()} <= {view4.threshold_spin.value()}")
view4.deleteLater()


# 6. an app without settings must not crash
class Bare:
    lang = "zh"

    def i18n(self, key, *args, **kwargs):
        return key

    def open_path(self, path):
        pass

    def open_folder(self, path):
        pass

    def delete_single_image(self, path):
        pass


try:
    view5 = FilterModeView(Bare(), parent)
    check("no settings object tolerated", True)
    view5.deleteLater()
except Exception as exc:  # noqa: BLE001
    check("no settings object tolerated", False, f"{type(exc).__name__}: {exc}")

print()
if failures:
    print("POLICY CHECK FAILED: " + "; ".join(failures))
    raise SystemExit(1)
print("POLICY CHECK OK")
