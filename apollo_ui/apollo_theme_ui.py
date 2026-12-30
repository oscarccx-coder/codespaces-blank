"""Apollo-wide Qt style controller and Appearance settings."""
from dataclasses import replace
from weakref import WeakSet

from PySide6.QtCore import QObject, QEvent, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QColorDialog, QComboBox, QHBoxLayout, QLabel, QPushButton,
    QVBoxLayout, QWidget, QCheckBox, QFileDialog, QMessageBox,
)

from apollo_theme import PRESETS, Theme
from apollo_startup_audio import (
    startup_sound_folder, custom_sound_path, available_custom_sound,
    install_custom_sound, reset_custom_sound,
)


class ThemeController(QObject):
    """Recolour Apollo's original QSS, including module-local styles.

    Keep original and last-rendered styles separate so repeated changes are
    reversible. Newly created and dynamically restyled widgets are picked up
    after Qt completes its polish/style event.
    """
    def __init__(self, parent, theme):
        super().__init__(parent)
        self.theme = theme
        self._pending = WeakSet()
        self._app = QApplication.instance()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._flush)
        self._app.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Polish, QEvent.StyleChange, QEvent.Show) and isinstance(obj, QWidget):
            self._pending.add(obj)
            if not self._timer.isActive():
                self._timer.start(0)
        return False

    def _flush(self):
        pending = list(self._pending)
        self._pending.clear()
        for widget in pending:
            self._apply_widget(widget)

    def _apply_widget(self, widget):
        try:
            current = widget.styleSheet()
            original = widget.property("_apollo_theme_original")
            previous = widget.property("_apollo_theme_rendered")
            if original is None or current != previous:
                original = current
            styled = self.theme.stylesheet(original)
            if original or current:
                if widget.property("_apollo_theme_original") != original:
                    widget.setProperty("_apollo_theme_original", original)
                if previous != styled:
                    widget.setProperty("_apollo_theme_rendered", styled)
            if styled != current:
                widget.setStyleSheet(styled)
            update_theme = getattr(widget, "set_apollo_theme", None)
            if callable(update_theme):
                update_theme(self.theme)
        except RuntimeError:
            # Qt may have deleted a widget while its deferred polish was queued.
            pass

    def refresh(self, theme=None):
        if theme is not None:
            self.theme = theme
        for widget in self._app.allWidgets():
            self._apply_widget(widget)


class AppearancePage(QWidget):
    def __init__(self, theme, apply, *, startup_state=None, startup_change=None, startup_preview=None):
        super().__init__()
        self.theme = theme
        self.apply = apply
        layout = QVBoxLayout(self)
        heading = QLabel("Appearance")
        heading.setStyleSheet("font-size:20px;font-weight:700;")
        layout.addWidget(heading)
        note = QLabel("Change Apollo's interface colours, including the animated core. Changes apply immediately and are saved locally.")
        note.setWordWrap(True)
        layout.addWidget(note)
        row = QHBoxLayout()
        row.addWidget(QLabel("Colour theme"))
        self.presets = QComboBox()
        for name, value in PRESETS.items():
            self.presets.addItem(name, value)
        self.presets.addItem("Custom")
        self.presets.currentIndexChanged.connect(self._preset)
        row.addWidget(self.presets, 1)
        custom = QPushButton("Choose colour…")
        custom.clicked.connect(lambda: self._choose("accent"))
        row.addWidget(custom)
        layout.addLayout(row)
        self.buttons = {}
        self.values = {}
        for key, title in (("text", "Text"), ("glow", "Core backlight"), ("wave", "Speech waveform")):
            row = QHBoxLayout()
            row.addWidget(QLabel(title))
            value = QLabel()
            self.values[key] = value
            row.addWidget(value, 1)
            choose = QPushButton("Choose colour…")
            choose.clicked.connect(lambda checked=False, role=key: self._choose(role))
            row.addWidget(choose)
            reset = QPushButton("Follow theme")
            reset.clicked.connect(lambda checked=False, role=key: self._change(role, None))
            row.addWidget(reset)
            self.buttons[key] = reset
            layout.addLayout(row)
        restore = QPushButton("Restore original Apollo colours")
        restore.clicked.connect(lambda: self._set_theme(Theme()))
        layout.addWidget(restore)
        if startup_state is not None and startup_change is not None:
            heading = QLabel("Startup")
            heading.setStyleSheet("font-size:16px;font-weight:600;")
            layout.addWidget(heading)
            self.startup_animation = QCheckBox("Play startup animation")
            self.startup_animation.setChecked(startup_state[0])
            self.startup_animation.toggled.connect(lambda value: startup_change("startup_animation", value))
            layout.addWidget(self.startup_animation)
            self.startup_sound = QCheckBox("Play startup sound effect")
            self.startup_sound.setChecked(startup_state[1])
            self.startup_sound.toggled.connect(lambda value: startup_change("startup_sound", value))
            layout.addWidget(self.startup_sound)
            note = QLabel("The animation follows your colours, respects Reduce motion and skips sound when voice is muted.")
            note.setWordWrap(True)
            layout.addWidget(note)
            self.sound_source = QLabel()
            self.sound_source.setWordWrap(True)
            layout.addWidget(self.sound_source)
            self._refresh_sound_source()
            choose_sound = QPushButton("Import custom WAV…")
            choose_sound.clicked.connect(self._import_startup_sound)
            layout.addWidget(choose_sound)
            open_folder = QPushButton("Open startup sounds folder")
            open_folder.clicked.connect(self._open_startup_sound_folder)
            layout.addWidget(open_folder)
            default_sound = QPushButton("Use original startup sound")
            default_sound.clicked.connect(self._reset_startup_sound)
            layout.addWidget(default_sound)
            note = QLabel("Use a short PCM WAV (about 4 seconds). Sound stops when the animation ends or is skipped.")
            note.setWordWrap(True)
            layout.addWidget(note)
            if startup_preview is not None:
                preview = QPushButton("Preview startup animation")
                preview.clicked.connect(startup_preview)
                layout.addWidget(preview)
        layout.addStretch()
        self._sync()

    def _refresh_sound_source(self):
        if available_custom_sound() is not None:
            text = "Sound source: custom startup.wav"
        elif custom_sound_path().exists():
            text = "Sound source: original (custom WAV is invalid or unreadable)"
        else:
            text = "Sound source: original Apollo chime"
        self.sound_source.setText(text)

    def _import_startup_sound(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Choose startup sound", "", "WAV audio (*.wav)")
        if not filename:
            return
        try:
            install_custom_sound(filename)
            self._refresh_sound_source()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Startup sound", str(exc))

    def _open_startup_sound_folder(self):
        try:
            folder = startup_sound_folder()
            folder.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                raise OSError("Could not open the folder: " + str(folder))
        except OSError as exc:
            QMessageBox.warning(self, "Startup sound", str(exc))

    def _reset_startup_sound(self):
        if not custom_sound_path().exists():
            self._refresh_sound_source()
            return
        if QMessageBox.question(self, "Restore original sound",
                "Remove the local startup.wav and use Apollo's original chime?") != QMessageBox.Yes:
            return
        try:
            reset_custom_sound()
            self._refresh_sound_source()
        except OSError as exc:
            QMessageBox.warning(self, "Startup sound", str(exc))

    def _sync(self):
        blocked = self.presets.blockSignals(True)
        index = next((i for i, value in enumerate(PRESETS.values()) if value == self.theme.accent), len(PRESETS))
        self.presets.setCurrentIndex(index)
        self.presets.blockSignals(blocked)
        for key, value in self.values.items():
            colour = getattr(self.theme, key)
            value.setText(colour or "Follows theme")
            self.buttons[key].setEnabled(colour is not None)

    def _preset(self, index):
        if 0 <= index < len(PRESETS):
            self._change("accent", list(PRESETS.values())[index])
        else:
            self._choose("accent")
            self._sync()

    def _choose(self, role):
        initial = getattr(self.theme, role) or self.theme.accent or "#65ff9c"
        colour = QColorDialog.getColor(QColor(initial), self, "Choose Apollo colour")
        if colour.isValid():
            self._change(role, colour.name())

    def _change(self, role, value):
        self._set_theme(replace(self.theme, **{role: value}))

    def _set_theme(self, theme):
        if theme != self.theme:
            self.theme = theme
            self.apply(theme)
        self._sync()

