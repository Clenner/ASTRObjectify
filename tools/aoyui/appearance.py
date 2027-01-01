"""The Appearance window: colours, planet and background picture."""
from dataclasses import replace
from pathlib import Path

import loading
import theme

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QImageReader
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QGridLayout,
                               QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QSlider, QVBoxLayout)

NO_PLANET = "No planet"
OWN = "My own colours"
APP_COLORS = (("Highlight", "accent"), ("Window", "background"),
              ("Buttons", "button"), ("Text", "text"))
SKY_COLORS = (("Sky top", "sky_top"), ("Sky middle", "sky_middle"),
              ("Sky bottom", "sky_bottom"))


class AppearanceDialog(QDialog):
    """Shows every change in the app at once; Cancel undoes them all."""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Appearance")
        self._settings = settings
        self._before = theme.current()
        self._filling = False
        self._swatches: dict[str, QPushButton] = {}

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        self.preview = theme.SpaceBackdrop()
        self.preview.setFixedHeight(190)
        layout.addWidget(self.preview)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        layout.addLayout(grid)

        self.preset = QComboBox()
        self.preset.addItems([*theme.PRESETS, OWN])
        self.preset.activated.connect(
            lambda _index: self.use_preset(self.preset.currentText()))
        self.mode = QComboBox()
        self.mode.addItems(["Dark", "Light"])
        self.mode.activated.connect(lambda index: self.use_mode(index == 1))
        self._row(grid, 0, "Colours", self.preset, self.mode)
        self._row(grid, 1, "App", *self._color_buttons(APP_COLORS))
        self._row(grid, 2, "Home screen", *self._color_buttons(SKY_COLORS))

        self.planet = QComboBox()
        self.planet.addItems([*theme.PLANETS, theme.PLATFORM, NO_PLANET])
        self.planet.currentTextChanged.connect(
            lambda name: self._change(planet="" if name == NO_PLANET else name))
        self.stars = QCheckBox("Stars")
        self.stars.toggled.connect(lambda on: self._change(stars=on))
        self.orbiting = QComboBox()
        self.orbiting.addItems(list(theme.PLANETS))
        self.orbiting.currentTextChanged.connect(
            lambda name: self._change(orbiting=name))
        self.around = QLabel("orbiting")
        self._row(grid, 3, "Planet", self.planet, self.around, self.orbiting,
                  self.stars)
        self.spin = self._slider("spin")
        self._row(grid, 4, "Turning speed", self.spin)

        choose = QPushButton("Choose Picture...")
        choose.clicked.connect(self._choose_picture)
        self.remove = QPushButton("Remove")
        self.remove.clicked.connect(lambda: self._change(picture=""))
        self.picture_name = QLabel()
        self.picture_name.setObjectName("detailHint")
        self._row(grid, 5, "Picture", choose, self.remove, self.picture_name)
        self.dim = self._slider("dim")
        self._row(grid, 6, "Darken picture", self.dim)

        self.loader = QComboBox()
        for name, title in theme.LOADERS.items():
            self.loader.addItem(title, name)
        self.loader.currentIndexChanged.connect(
            lambda _index: self._change(loader=self.loader.currentData()))
        self._loader_row = QHBoxLayout()
        self._loader_row.addWidget(self.loader)
        self._loader_row.addStretch(1)
        self._mark = None
        grid.addWidget(QLabel("While loading"), 7, 0)
        grid.addLayout(self._loader_row, 7, 1)
        layout.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.Save
                                   | QDialogButtonBox.Cancel)
        reset = buttons.addButton("Reset All", QDialogButtonBox.ResetRole)
        reset.clicked.connect(lambda: self._show(theme.Look()))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setMinimumWidth(620)
        self._show(self._before)

    # ---- building ----------------------------------------------------
    @staticmethod
    def _row(grid, row, label, *widgets) -> None:
        line = QHBoxLayout()
        line.setSpacing(8)
        for widget in widgets:
            line.addWidget(widget)
        if not isinstance(widgets[0], QSlider):
            line.addStretch(1)
        grid.addWidget(QLabel(label), row, 0)
        grid.addLayout(line, row, 1)

    def _color_buttons(self, colors):
        for label, name in colors:
            button = QPushButton(label)
            button.clicked.connect(
                lambda _checked=False, n=name, t=label: self._pick(n, t))
            self._swatches[name] = button
            yield button

    def _slider(self, name) -> QSlider:
        slider = QSlider(Qt.Horizontal)
        slider.setRange(0, 100)
        slider.valueChanged.connect(lambda value: self._change(**{name: value}))
        return slider

    # ---- changing ----------------------------------------------------
    def _change(self, **changes) -> None:
        if not self._filling:
            self._show(replace(theme.current(), **changes))

    def _show(self, look) -> None:
        """Apply a look and make every control match it."""
        theme.apply(look)
        self._filling = True
        colors = {name: getattr(look, name) for name in theme.COLORS}
        light = theme.is_light(look)
        self.mode.setCurrentIndex(int(light))
        self.preset.setCurrentText(next(
            (title for title, preset in theme.PRESETS.items()
             if all(getattr(theme.in_mode(preset, light), n) == c
                    for n, c in colors.items())), OWN))
        for name, button in self._swatches.items():
            color = colors[name]
            button.setStyleSheet(
                f"background:{color}; color:{theme.readable(color, color, 9)};"
                f" border:1px solid {theme.tone('line')};")
        self.planet.setCurrentText(look.planet or NO_PLANET)
        self.orbiting.setCurrentText(look.orbiting)
        for widget in (self.around, self.orbiting):
            widget.setVisible(look.planet == theme.PLATFORM)
        self.stars.setChecked(look.stars)
        self.spin.setValue(look.spin)
        self.spin.setEnabled(bool(look.planet))
        self.dim.setValue(look.dim)
        self.loader.setCurrentIndex(self.loader.findData(look.loader))
        if self._mark is None or self._mark[0] != look.loader:
            if self._mark is not None:
                self._mark[1].deleteLater()
            self._mark = look.loader, loading.indicator(self, 84)
            self._mark[1].setFixedHeight(84 if look.loader != "bar" else 14)
            self._loader_row.addWidget(self._mark[1])
        has_picture = not theme.picture(look).isNull()
        self.dim.setEnabled(has_picture)
        self.remove.setEnabled(bool(look.picture))
        name = Path(look.picture).name
        self.picture_name.setText(
            "None" if not name else name if has_picture
            else f"{name} can't be opened")
        for sky in (sky for _label, sky in SKY_COLORS):
            self._swatches[sky].setEnabled(not has_picture)
        self._filling = False

    def set_color(self, name: str, color: str) -> None:
        self._change(**{name: QColor(color).name()})

    def use_preset(self, title: str) -> None:
        preset = theme.PRESETS.get(title)
        if preset is not None:
            preset = theme.in_mode(preset, theme.is_light(theme.current()))
            self._change(**{n: getattr(preset, n) for n in theme.COLORS})

    def use_mode(self, light: bool) -> None:
        self._show(theme.in_mode(theme.current(), light))

    def _pick(self, name: str, label: str) -> None:
        before = theme.current()
        picker = QColorDialog(QColor(getattr(before, name)), self)
        picker.setWindowTitle(f"{label} colour")
        # Restyling the whole app for every mouse move would feel slow.
        later = QTimer(picker)
        later.setSingleShot(True)
        later.setInterval(60)
        later.timeout.connect(
            lambda: self.set_color(name, picker.currentColor().name()))
        picker.currentColorChanged.connect(lambda _color: later.start())
        chosen = picker.exec() == QDialog.Accepted
        later.stop()
        if chosen:
            self.set_color(name, picker.currentColor().name())
        else:
            self._show(before)
        picker.deleteLater()

    def _choose_picture(self) -> None:
        kinds = " ".join(sorted(f"*.{bytes(kind).decode()}" for kind in
                                QImageReader.supportedImageFormats()))
        path, _kind = QFileDialog.getOpenFileName(
            self, "Choose a Background Picture", "", f"Pictures ({kinds})")
        if not path:
            return
        if theme.picture(replace(theme.current(), picture=path)).isNull():
            QMessageBox.warning(self, "Can't Open Picture",
                                "That file couldn't be read as a picture.")
            return
        self._change(picture=path)

    # ---- closing -----------------------------------------------------
    def accept(self) -> None:
        self._settings.setValue(theme.SETTING, theme.current().dump())
        super().accept()

    def reject(self) -> None:
        theme.apply(self._before)
        super().reject()
