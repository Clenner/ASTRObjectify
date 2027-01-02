try:
    import sys
    import json
    import shutil
    import tempfile
    import threading
    from pathlib import Path

    import core
    # The secondary UI modules live under tools/aoyui so the project root only
    # keeps core.py and interface.py.
    _ui_path = str(Path(__file__).resolve().parent / "tools" / "aoyui")
    if _ui_path not in sys.path:
        sys.path.insert(0, _ui_path)
    import appearance
    import effects
    import gamerules
    import slotdesigner
    import catalog
    import itembuilder
    import loading
    import theme
    from modelview import game_icon
    from PySide6.QtCore import (QEvent, QMimeData, QRectF, QSettings,
                            Qt, QTimer, QUrl)
    from PySide6.QtGui import (QColor, QDesktopServices, QDrag,
                            QFont, QFontMetrics, QIcon,
                            QPainter, QPen, QPixmap, QResizeEvent)
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QDoubleSpinBox,
        QFileDialog,
        QFormLayout,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QHeaderView,
        QInputDialog,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMainWindow,
        QMenu,
        QMessageBox,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QSpinBox,
        QStackedWidget,
        QStyle,
        QTableWidget,
        QTableWidgetItem,
        QVBoxLayout,
        QWidget)
except ImportError as exc:
    print(f"AOY could not start: {exc}")
    print("Run the installer in the Installers folder, then try again. "
          "The README has the steps.")
    raise SystemExit(1)


def clear_layout(target) -> None:
    """Remove every widget and nested layout from a layout."""
    while target.count():
        item = target.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.deleteLater()
            continue
        sub = item.layout()
        if sub is not None:
            clear_layout(sub)
            sub.deleteLater()


ACTIONS = ("Create New Mod", "Edit Existing Mod", "Import Mod", "About", "Exit")

# The in-game printer shows a vertical carousel of rows and a horizontal
# carousel of columns; the editor mirrors that with a pair of dot bars.
MARKER_COLUMNS = 10
TILE_SIZE = 170
TILE_GAP = 12

# Compatibility dots: who needs the mod (or one part of it) installed.
SYNC_INFO = {
    "client": ("Client", "#22c55e", "Only players who want it need the mod."),
    "common": ("Common", "#ef4444", "The host and every player need the mod."),
    "server": ("Server", "#3b82f6", "Only the host needs the mod."),
    "none": ("None", "#8b93a3", "Nobody needs it; it changes nothing in game."),
}

# Game icons shown on the workspace tiles, below /Game/UI/Textures/Icons/.
TILE_ICONS = {
    "trade": "Actions/ui_action_trade",
    "printers": "Menu/Tab/ui_icon_fabricator_T2",
    "generators": "Modules-Components/ui_icon_comp_generator",
    "gamerules": "Megatech/ui_icon_save_SettingsEditing",
    "plants": "Items/ui_icon_comp_tapper",
    "canisters": "Canisters/ui_icon_canister_hydrogen",
    "missions": "Items/ui_icon_missionlog",
    "items": "Actions/ui_action_build",
    "research": "Items/ui_icon_item_research",
    "catalog": "Actions/ui_action_research1",
    "power": "Modules-Components/ui_icon_comp_solar_panel",
    "smelter": "Modules-Components/ui_icon_comp_smelter",
    "chemistry": "Actions/ui_action_refine",
    "centrifuge": "Actions/ui_action_process_filter",
    "condenser": "Actions/ui_action_condense",
    "files": "Modules-Components/ui_icon_comp_package",
    "notes": "Items/ui_icon_item_data",
    "slottype": "Actions/ui_action_build",
}


# Shared item registry assets edited when a custom item is created. They are
# internal bookkeeping, so keep them out of the generic Files list.
REGISTRY_ASSET_STEMS = {"MasterItemList", "BaseGameInitialKnownItemList"}

class ModDependencyPicker(QWidget):
    """Tick which of the installed mods this mod needs."""

    def __init__(self, installed: list, chosen: dict | None = None,
                 parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setMaximumHeight(150)
        layout.addWidget(self.list)
        chosen = dict(chosen or {})
        seen = set()
        for mod in installed or []:
            mod_id = str(mod.get("mod_id") or "")
            version = str(mod.get("version") or "")
            if not mod_id or mod_id in seen:
                continue
            seen.add(mod_id)
            item = QListWidgetItem(f"{mod_id} ({version})")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if mod_id in chosen
                               else Qt.Unchecked)
            item.setData(Qt.UserRole, mod_id)
            item.setData(Qt.UserRole + 1, version)
            self.list.addItem(item)
        # A needed mod that isn't installed any more stays listed so it can
        # be seen or unticked.
        for mod_id, version in chosen.items():
            if mod_id in seen:
                continue
            item = QListWidgetItem(
                f"{mod_id} ({version or 'any version'}) - not installed")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            item.setData(Qt.UserRole, mod_id)
            item.setData(Qt.UserRole + 1, str(version or ""))
            self.list.addItem(item)

    def _row_for(self, mod_id: str):
        for row in range(self.list.count()):
            item = self.list.item(row)
            if str(item.data(Qt.UserRole) or "") == mod_id:
                return item
        return None

    def set_checked(self, mod_id: str, on: bool) -> None:
        item = self._row_for(mod_id)
        if item is not None:
            item.setCheckState(Qt.Checked if on else Qt.Unchecked)

    def dependencies(self) -> dict[str, str]:
        result: dict[str, str] = {}
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.checkState() == Qt.Checked:
                mod_id = str(item.data(Qt.UserRole) or "")
                if mod_id:
                    result[mod_id] = str(item.data(Qt.UserRole + 1) or "")
        return result


class CondenserPlanetEditor(QWidget):
    """Pick a place and say how much of each gas the condenser makes there."""
    PLANET_ORDER = ("Sylva", "Desolo", "Calidor", "Vesania", "Novus",
                    "Glacio", "Atrox", "Orbital Platform", "Aeoluz",
                    "Sun Room", "Unidentified Satellite")
    FIRST_AMOUNT = 50  # PPU a gas starts with when "No gas" is turned off

    def __init__(self, planets: list, parent=None):
        super().__init__(parent)
        self._gases: dict[str, list[str]] = {}
        self._initial: dict[str, dict[str, int]] = {}
        self._values: dict[str, dict[str, int]] = {}
        for planet in planets or []:
            if not isinstance(planet, dict):
                continue
            name = str(planet.get("name") or "")
            if not name:
                continue
            gas_names: list[str] = []
            amounts: dict[str, int] = {}
            for gas in planet.get("gases") or []:
                if not isinstance(gas, dict):
                    continue
                gas_name = str(gas.get("name") or "")
                if not gas_name:
                    continue
                gas_names.append(gas_name)
                amounts[gas_name] = int(gas.get("ppu") or 0)
            self._gases[name] = gas_names
            self._initial[name] = dict(amounts)
            self._values[name] = dict(amounts)
        self._spins: dict[str, QSpinBox] = {}
        self._switches: dict[str, QCheckBox] = {}
        self._before: dict[tuple[str, str], int] = {}
        self._row_gases: list[str] = []
        self._row_planet = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(QLabel("Place:"))
        self.planet_combo = QComboBox()
        self.planet_combo.setMinimumWidth(180)
        self.planet_combo.addItems(self.PLANET_ORDER)
        top.addWidget(self.planet_combo)
        self.hint_label = QLabel()
        top.addWidget(self.hint_label)
        top.addStretch(1)
        layout.addLayout(top)
        self.note_label = QLabel(
            "AOY couldn't read the gases for this place.")
        self.note_label.setWordWrap(True)
        self.note_label.setObjectName("detailHint")
        self.note_label.hide()
        layout.addWidget(self.note_label)
        self.amount_table = QTableWidget(0, 3)
        self.amount_table.setHorizontalHeaderLabels(["Gas", "Amount", ""])
        self.amount_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch)
        self.amount_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.Fixed)
        self.amount_table.setColumnWidth(1, 180)
        self.amount_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.Fixed)
        self.amount_table.setColumnWidth(2, 120)
        self.amount_table.verticalHeader().setVisible(False)
        layout.addWidget(self.amount_table, 1)
        self.planet_combo.currentTextChanged.connect(self._show_planet)
        self._show_planet(self.planet_combo.currentText())

    def _show_planet(self, name: str) -> None:
        self._spins = {}
        self._row_planet = name
        self._row_gases = []
        self._switches = {}
        place = name in core.CONDENSER_PLACE_NAMES
        self.hint_label.setText(
            "Untick No gas to make that gas here. A bigger PPU is faster."
            if place else
            "A bigger PPU is faster. 0 means it doesn't make that gas there.")
        names = list(self._gases.get(name, []))
        self.note_label.setVisible(not names)
        self.amount_table.setVisible(bool(names))
        self.amount_table.setColumnHidden(2, not place)
        values = self._values.get(name) or {}
        table = self.amount_table
        # Rows are made once and reused: swapping cell widgets in and out
        # while the window is open can crash Qt.
        while table.rowCount() < len(names):
            row = table.rowCount()
            table.insertRow(row)
            cell = QTableWidgetItem("")
            cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
            table.setItem(row, 0, cell)
            spin = QSpinBox()
            spin.setRange(0, core.CONDENSER_PPU_MAX)
            spin.setSuffix(" PPU")
            spin.setSpecialValueText("Doesn't produce")
            spin.valueChanged.connect(
                lambda value, row=row: self._row_changed(row, value))
            table.setCellWidget(row, 1, spin)
            switch = QCheckBox("No gas")
            switch.toggled.connect(
                lambda off, row=row: self._no_gas_changed(row, off))
            table.setCellWidget(row, 2, switch)
        for row in range(table.rowCount()):
            if row >= len(names):
                table.setRowHidden(row, True)
                continue
            table.setRowHidden(row, False)
            gas_name = names[row]
            table.item(row, 0).setText(core.pretty_item_name(gas_name))
            spin = table.cellWidget(row, 1)
            spin.blockSignals(True)
            amount = int(values.get(gas_name, 0))
            # On a place, "no gas" is the switch's job.
            spin.setMinimum(1 if place and amount else 0)
            spin.setValue(amount)
            spin.blockSignals(False)
            spin.setEnabled(bool(amount) or not place)
            self._spins[gas_name] = spin
            switch = table.cellWidget(row, 2)
            switch.blockSignals(True)
            switch.setChecked(not amount)
            switch.blockSignals(False)
            # Hiding the column alone leaves the switches on the screen.
            switch.setVisible(place)
            self._switches[gas_name] = switch
        self._row_gases = names

    def _row_changed(self, row: int, value: int) -> None:
        if 0 <= row < len(self._row_gases):
            planet = self._row_planet
            self._values.setdefault(planet, {})[self._row_gases[row]] = int(value)

    def _no_gas_changed(self, row: int, off: bool) -> None:
        if not 0 <= row < len(self._row_gases):
            return
        key = (self._row_planet, self._row_gases[row])
        spin = self.amount_table.cellWidget(row, 1)
        if off:
            self._before[key] = spin.value()
            spin.setMinimum(0)
            spin.setValue(0)
        else:
            spin.setValue(self._before.get(key) or self.FIRST_AMOUNT)
            spin.setMinimum(1)
        spin.setEnabled(not off)

    def no_gas_switches(self) -> dict:
        return dict(self._switches)

    def set_planet(self, name: str) -> None:
        self.planet_combo.setCurrentText(name)

    def amount_spins(self) -> dict:
        return dict(self._spins)

    def dirty_planets(self) -> dict:
        return {name: dict(values)
                for name, values in self._values.items()
                if values != self._initial.get(name)}


class CompatTile(QPushButton):
    """Module tile: icon, name and a compatibility dot."""

    def __init__(self, heading: str, subtitle: str, sync: str,
                 icon: QPixmap | None = None, parent=None):
        super().__init__(parent)
        self.heading, self.subtitle, self.sync = heading, subtitle, sync
        self._icon = icon or QPixmap()
        self._tint = self._tinted = None
        self._glow = 0.0
        self._appear = 1.0
        self.setAccessibleName(heading)
        self.setObjectName("module")
        self.setFixedSize(TILE_SIZE, TILE_SIZE)
        self.setCursor(Qt.PointingHandCursor)

    def appear(self, delay: int) -> None:
        """Fade in after ``delay`` milliseconds."""
        self._appear = 0.0
        QTimer.singleShot(delay, self, lambda: effects.animate(
            self, self._set_appear, 220))

    def _set_appear(self, value) -> None:
        self._appear = value
        self.update()

    def _set_glow(self, value) -> None:
        self._glow = value
        self.update()

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        effects.animate(self, self._set_glow, 140, self._glow, 1.0)

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        effects.animate(self, self._set_glow, 220, self._glow, 0.0)

    def _dot_rect(self) -> QRectF:
        label = SYNC_INFO[self.sync][0]
        width = QFontMetrics(self._small_font()).horizontalAdvance(label) + 28
        return QRectF(self.width() - width - 10, 10, width, 20)

    def _small_font(self) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(12)
        return font

    def _tinted_icon(self) -> QPixmap:
        """The game's icons are white, so match them to the text colour."""
        color = theme.tone("on_button")
        if self._tint != color:
            icon = QPixmap(self._icon)
            painter = QPainter(icon)
            painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
            painter.fillRect(icon.rect(), QColor(color))
            painter.end()
            self._tint, self._tinted = color, icon
        return self._tinted

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing
                               | QPainter.SmoothPixmapTransform)
        lift = 3.0 * self._glow
        if self._glow > 0.01:
            color = QColor(theme.tone("accent"))
            color.setAlphaF(min(1.0, self._glow))
            painter.setPen(QPen(color, 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -2),
                                    15, 15)
        if not self._icon.isNull():
            icon = self._tinted_icon()
            painter.drawPixmap(QRectF(16, 34 - lift, 52, 52), icon,
                               QRectF(icon.rect()))
        font = QFont(self.font())
        font.setPixelSize(16)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(theme.tone("on_button")))
        painter.drawText(QRectF(16, 96, self.width() - 28, 24),
                         Qt.AlignLeft | Qt.AlignVCenter,
                         painter.fontMetrics().elidedText(
                             self.heading, Qt.ElideRight, self.width() - 28))
        painter.setFont(self._small_font())
        painter.setPen(QColor(theme.tone("button_soft")))
        painter.drawText(QRectF(16, 121, self.width() - 28, 36),
                         Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                         self.subtitle)
        label, color, _meaning = SYNC_INFO[self.sync]
        pill = self._dot_rect()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(8, 12, 22, 170))
        painter.drawRoundedRect(pill, 10, 10)
        painter.setBrush(QColor(color))
        painter.drawEllipse(QRectF(pill.x() + 6, pill.y() + 5, 10, 10))
        painter.setPen(QColor("#dbe4f5"))
        painter.drawText(pill.adjusted(20, 0, 0, 0),
                         Qt.AlignLeft | Qt.AlignVCenter, label)
        if self._appear < 1.0:
            cover = QColor(theme.tone("bg"))
            cover.setAlphaF(1.0 - self._appear)
            painter.fillRect(self.rect(), cover)
        painter.end()


ABOUT_BODY = """
<h2>ASTRObjectify</h2>
<p>A user-friendly editor for <b>Astroneer</b> mods. Open a mod, change trade
values, recipes, generators, plants, items and missions, then export a
ready-to-play package.</p>

<h3>Main menu</h3>
<ul>
  <li><b>Create New Mod</b> &mdash; make a fresh workspace and start modmaking.</li>
  <li><b>Edit Existing Mod</b> &mdash; reopen a workspace you already made, or point
      AOY at a folder's select marker.</li>
  <li><b>Import Mod</b> &mdash; pull a <b>.pak</b> back into the workspace editor,
      if you lost your workspace or want to edit someone else's mod.</li>
  <li><b>About</b> &mdash; this window: what each button does, plus the credits.</li>
  <li><b>Exit</b> &mdash; close ASTRObjectify.</li>
</ul>
"""

CREDITS = (
    "OpenCode",
    "Clenner0",
    "Lynk",
)

DISCORD_HANDLE = "jamee6232"
# Discord only supports direct profile links for numeric user IDs. Until one is
# configured, the Report an Issue button copies the handle and opens Discord so
# people can add it from Friends > Add Friend.
DISCORD_USER_ID = ""
DISCORD_PROFILE_URL = (f"https://discord.com/users/{DISCORD_USER_ID}"
                       if DISCORD_USER_ID else "")
SUPPORT_EMAIL = "clennersupport@gmail.com"
# Marks a printer save that changed only integrator additions in metadata.json.
PRINTER_METADATA_MARKER = "__printer_metadata__"

HELP_BODY = """
<h2>ASTRObjectify Editor Guide</h2>
<p><b>New here?</b> Start with the quick start below. You do not need to know
anything about Unreal files &mdash; the editor handles the technical part.</p>

<h3>Quick start (about one minute)</h3>
<ol>
  <li><b>Open a mod.</b> Use <b>Edit Existing Mod</b> on the home screen, or
      make a new one.</li>
  <li><b>Pick what to change.</b> Use the <b>Registry</b> menu, or click a
      workspace tile: <b>Recipes</b> (Trade Platform, Printers, crafting
      stations), <b>Power Generation</b> (Generators), <b>Resources</b>
      (Tapper, Canisters), <b>Research</b> (Research Chamber,
      Research Catalog), <b>Missions</b> and <b>Advanced</b> (Add Item,
      Edit Item). The menu works even before you have saved
      anything.</li>
  <li><b>Make your change.</b> Use the + and - buttons, type new values, or
      drag the dots/buttons to move things around.</li>
  <li><b>Save.</b> Click <b>Save</b> at the bottom of the editor. Nothing is
      added to the mod until you save.</li>
  <li><b>Export.</b> Choose <b>File &rarr; Export...</b>, then click
      <b>Install to Game</b> if you want AOY to copy the finished pak into your
      mods folder for you.</li>
</ol>
<p><b>Tip:</b> A tile only appears after that editor has saved something. If
the workspace is empty, the mod is still clean &mdash; there is nothing to
undo.</p>

<h3>The workspace tiles</h3>
<p>An editor's tile appears after it has saved something. Click a tile to keep
editing; right-click it for its options.</p>
<ul>
  <li><b>Trade Platform</b> &mdash; saved trade values.</li>
  <li><b>Printers</b> &mdash; saved printer recipes or order changes.</li>
  <li><b>Generators</b> &mdash; saved power output and fuel lists.</li>
  <li><b>Power</b> &mdash; saved solar, wind, RTG and battery values.</li>
  <li><b>Tapper</b> &mdash; saved plant growth, production and drops.</li>
  
  <li><b>Canisters</b> &mdash; saved resource canister capacities.</li>
  <li><b>Research</b> &mdash; saved research byte values and times.</li>
  <li><b>Catalog</b> &mdash; saved catalog unlock costs.</li>
  <li><b>Smelting Furnace</b>, <b>Chemistry Lab</b>, <b>Soil Centrifuge</b>
      and <b>Atmospheric Condenser</b> &mdash; each station you changed has its
      own tile.</li>
  <li><b>Missions</b> &mdash; the custom mission asset and its objectives.</li>
  <li><b>Edit Item</b> &mdash; a category grid of the items this mod has edited,
      plus every item to browse.</li>
  <li>Each custom item gets its own tile.</li>
  <li><b>Item Files</b>, <b>Blueprints</b> and <b>Files</b> &mdash; extra game
      files the mod ships. These are for looking around.</li>
</ul>

<h3>Compatibility dots</h3>
<p>The dot on each tile shows who needs that part of the mod, and the dot next
to the mod's name shows it for the whole mod: <b>green = Client</b>,
<b>red = Common</b> (the host and every player), <b>blue = Server</b> (host
only) and <b>gray = None</b>. AOY works this out from what the mod changes, so
there is nothing to set. The mod's value is written into the mod when you
export.</p>

<h3>The Registry menu</h3>
<ul>
  <li><b>Registry &rarr; Recipes &rarr; Trade Platform</b> &mdash; edit what the
      Trade Platform gives for each item. <b>+ Add Trade</b> also lists the
      items you made.</li>
  <li><b>Registry &rarr; Recipes &rarr; Printers</b> &mdash; edit printer
      recipes, ingredients and order. <b>+ Add Item</b> also lists the items
      you made, so any printer can make them.</li>
  <li><b>Registry &rarr; Recipes &rarr; Smelting Furnace</b> (also Chemistry
      Lab, Soil Centrifuge and Atmospheric Condenser) &mdash; add or remove
      what each crafting station produces, and edit its recipes.</li>
  <li><b>Registry &rarr; Power Generation &rarr; Generators</b> &mdash; edit
      generator power and fuel.</li>
  <li><b>Registry &rarr; Power Generation &rarr; Solar, Wind, RTG &amp;
      Batteries</b> &mdash; edit power output and battery capacity.</li>
  <li><b>Registry &rarr; Resources &rarr; Tapper</b> &mdash; edit how
      plants grow and what they drop.</li>
  
  <li><b>Registry &rarr; Resources &rarr; Canisters</b> &mdash; edit how much
      each resource, gas and soil canister holds.</li>
  <li><b>Registry &rarr; Missions</b> &mdash; build custom missions, tasks,
      rewards and chains.</li>
  <li><b>Registry &rarr; Research &rarr; Research Chamber</b> &mdash; edit how
      many bytes each item gives when researched.</li>
  <li><b>Registry &rarr; Research &rarr; Research Catalog</b> &mdash; move
      items between the rows and pages of the catalog, and set how many bytes
      each one costs to unlock.</li>
  <li><b>Advanced &rarr; Add Item...</b> &mdash; build a new item in the
      Astroneer ModdingKit, with its own name, icon, model and catalog entry.</li>
  <li><b>Advanced &rarr; Edit Item...</b> &mdash; rename existing items and
      change their description, menu icon and catalog entry.</li>
</ul>

<h3>Trade Platform, step by step</h3>
<ol>
  <li>Pick a category from the buttons along the top.</li>
  <li>Pick a trade from the dots underneath. The selected trade appears in the
      middle.</li>
  <li>Change <b>Input</b> and <b>Gets</b> to set the value. The preview updates
      as you type.</li>
  <li>Use <b>+ Add Trade</b> to add one item, or <b>+ Add All Resources</b> to
      fill the category with every resource.</li>
  <li>Use <b>- Delete Trade</b> for the selected trade, or
      <b>- Delete Category</b> to remove the whole category.</li>
  <li>Use <b>+ New Category</b> to make an empty category, then add trades to
      it. Click <b>Save</b> when you are done.</li>
</ol>
<p><b>Moving things:</b> drag a category button onto another category to move
it. Drag a trade dot onto another dot to reorder it. Drop a dot on a left page
dot to move it to that page.</p>

<h3>Printers, step by step</h3>
<ol>
  <li>Pick a printer from the buttons along the top.</li>
  <li>Pick a category from the dots on the left, then pick a recipe from the
      dots underneath.</li>
  <li>Use <b>Edit Recipe</b> to change ingredient counts, add an ingredient, or
      remove one.</li>
  <li>Use <b>+ Add Item</b> to put one more craftable item in this printer, or
      <b>+ New Category</b> to make an empty category. Select that empty
      category and use <b>+ Add Item</b> to fill it. If you add an item while
      another category is selected, it joins its own game category
      automatically.</li>
  <li>Use <b>Remove Item</b> for one recipe, or <b>Delete Category</b> to
      remove every recipe in the selected category.</li>
  <li>Click <b>Save</b> when you are done.</li>
</ol>
<p><b>Moving things:</b> pick a recipe, then use <b>Move Left</b> and
<b>Move Right</b> to reorder it inside its category. <b>Move Up</b> and
<b>Move Down</b> put it at the end of the category above or below. An item has
one category in the whole game, so it moves in every printer that makes it.
Drag a category dot up or down to reorder categories. They come from the
game's item catalog, so they only move within their own catalog group. Items
under <b>Other</b> have no category in the game: only your own items can move
out of it.</p>

<h3>Crafting stations, step by step</h3>
<ol>
  <li>Open <b>Registry &rarr; Recipes</b> and pick the station. Each one has
      its own window.</li>
  <li>For the <b>Smelting Furnace</b> and <b>Chemistry Lab</b>, the top row is
      the list of items the station can produce.
      <ul>
        <li><b>+ Add Output</b> puts another item in the station's list. The
            station will use that item's existing ConstructionRecipe.</li>
        <li><b>Remove Output</b> takes the selected item out of the list. The
            item type itself is not deleted.</li>
        <li>Pick an output to see and edit its ingredient list below. Use
            <b>+ Add Ingredient</b> or the <b>✕</b> button to change it.</li>
      </ul>
      An item has only one active ConstructionRecipe. If the item already has
      one used by another printer or station, AOY blocks the add and explains
      why. You can then choose <b>Remove Original Recipe and Replace</b> to
      clear the old ingredients and enter the new recipe here. The recipe is
      shared, so the replacement also applies wherever else the item is
      craftable.</li>
  <li>For the <b>Soil Centrifuge</b>, edit the output list and each
      <b>Ratio</b>. Use <b>+ Add Output</b> or the <b>✕</b> button to add and
      remove outputs.</li>
  <li>For the <b>Atmospheric Condenser</b>, pick a place and
      set each gas's <b>Amount</b> in PPU. A bigger number is faster. On the
      <b>Orbital Platform</b>, <b>Sun Room</b> and <b>Unidentified
      Satellite</b> the game has no gas, so untick <b>No gas</b> next to the
      ones you want there.</li>
  <li>Click <b>Save</b>.</li>
</ol>
<p><b>Note on recipes:</b> an item can hold two recipes. When
<b>bHasAltConstructionRecipe</b> is ticked (for example the Atmospheric
Condenser), the game uses <b>AltConstructionRecipe</b>; otherwise it uses
<b>ConstructionRecipe</b>. AOY reads and edits whichever one the game actually
uses, so a recipe change here always matches the game.</p>

<h3>Generators, step by step</h3>
<ol>
  <li>Pick a generator from the list at the top.</li>
  <li>Change <b>Power output</b> to set how much power it makes.</li>
  <li>Use the fuel list to choose what the generator burns. Pick a different
      item, use <b>+ Add Fuel</b> to add one, or the <b>✕</b> button to remove
      one.</li>
  <li>Click <b>Save</b> when you are done.</li>
</ol>
<p><b>Note:</b> a generator that is already placed in a save keeps the power it
was built with. Craft a new one to see a changed power output; fuel changes
apply to existing generators.</p>

<h3>Tapper, step by step</h3>
<ol>
  <li>Pick a plant from the list at the top.</li>
  <li>Seed plants show a <b>Growth rate</b>. Higher numbers grow faster.</li>
  <li>Resource plants show a <b>Production rate</b> and a drop list.</li>
  <li>Edit a drop's <b>Chance</b>, pick a different item, or use
      <b>+ Add Drop</b> and the <b>✕</b> button to add and remove drops.</li>
  <li>Click <b>Save</b> when you are done.</li>
</ol>
<p>Drops are split by life stage: <b>FullyGrown</b> items drop when the plant is
ready, and <b>Wilting</b> items drop from a used plant. Use <b>Revert
Changes</b> to put the plant files back to the game's values.</p>

<h3>Missions, step by step</h3>
<ol>
  <li>Open <b>Registry &rarr; Missions</b>. Use <b>+ New Mission</b> or pick an
      existing mission from the list.</li>
  <li>Fill in <b>Title</b>, <b>Description</b> and <b>Category</b>.
      <b>Priority</b> controls the order in the mission log (lower shows
      earlier).</li>
  <li>Add a <b>Task</b>, then choose its <b>Type</b> and <b>Target</b>:
      <ul>
        <li><b>Pick up item</b>, <b>Harvest resource</b>, <b>Print item</b> or
            <b>Use item</b> &mdash; pick the item from the searchable list.</li>
        <li><b>Visit planet</b> &mdash; pick Sylva, Desolo, Calidor, Vesania,
            Novus, Glacio or Atrox.</li>
        <li><b>Custom</b> &mdash; a free-form objective that tracks a number.</li>
      </ul>
      Set the task's <b>Value</b> to the amount required.</li>
  <li>Add <b>Rewards</b> with <b>+ Add Reward</b>.</li>
  <li>To make a mission wait for another, use <b>Choose...</b> next to
      <b>Dependencies</b> and tick the missions that must be complete first.
      The new mission only appears after its dependencies are done. This is how
      you build chains like the game's chip-finding missions.</li>
  <li>Click <b>Save</b>. AOY stores the plan and builds the mission asset.</li>
</ol>

<h3>Mission symbols (icons)</h3>
<p>In the <b>Symbol</b> row:</p>
<ul>
  <li><b>Choose...</b> picks an existing game icon.</li>
  <li><b>Upload PNG...</b> imports your own image. AOY cooks it into a game
      texture with Unreal Engine 4.27, so it takes about a minute the first
      time and needs UE 4.27 installed. A small square image such as 128x128
      works best.</li>
  <li>The <b>Converter</b> button in that window opens convert.to.it if you
      need to change a file's format first.</li>
</ul>
<p><b>Note:</b> after changing missions, re-export and re-integrate the mod
with AstroModLoader so the new trailhead is baked in. If a mission still does
not show, it may need a fresh world.</p>

<h3>Editing existing items</h3>
<ol>
  <li>Open <b>Advanced &rarr; Edit Item...</b>. Type in the
      <b>Filter</b> box to find an item, then click it in the list on the
      left.</li>
  <li>Change the <b>Display name</b> or <b>Description</b>. These show in the
      catalog, tooltips and the backpack.</li>
  <li>Use <b>Choose...</b> next to <b>Menu icon</b> to pick the picture shown
      for the item. <b>Clear</b> removes it. <b>Use square icon background</b>
      switches that item's icon tile between the round and square style.</li>
  <li>If the item has a catalog entry, you can also pick a
      <b>Catalog category</b> and set its <b>Category order</b> (where it sits
      in the list) and <b>Variant order</b> (where it sits among related
      items). Use <b>Choose...</b> next to <b>Catalog mesh</b> to pick the 3D
      model shown on the catalog card, or <b>Clear</b> to remove it.</li>
  <li>Click <b>Save</b>. Every item you changed in the window is saved, not
      just the one that is selected.</li>
</ol>
<p>After saving, an <b>Edit Item</b> tile appears in the workspace. Click it
to see a category grid of the items this mod has edited (leftmost column) and
every other item. Double-click an item to open it in the editor again.</p>
<p><b>Note:</b> the editor changes items that already exist in the game.
Items without a catalog entry cannot have a page, place or catalog model,
so those fields are greyed out for them. Stack size and mass are not
editable.</p>
<p><b>Advanced &rarr; Render All Previews</b> gets every game picture and
model ready ahead of time, so the model and icon pickers show their pictures
right away. AOY also gets them ready as you browse, so this is optional.</p>
<p><b>Edit &rarr; Add Note...</b> keeps a note in the
mod for whoever opens it later &mdash; a readme, credits or a few words about
how it works. Notes sit beside the game's files, so they never change how the
mod works in game. The <b>Notes</b> tile lists them: double-click to open one,
or use <b>Add Note...</b> and <b>Remove</b>.</p>

<h3>Creating a new item</h3>
<ol>
  <li>Open <b>Advanced &rarr; Add Item...</b> and type a name. That is all a
      new item needs; everything else is optional.</li>
  <li>Click the <b>Model</b> or <b>Icon</b> card to pick one from the game, or
      to use your own model (<b>.fbx</b> or <b>.obj</b>) or picture
      (<b>.png</b>). The preview on the right follows along. Models with
      slots, like the platforms, bring their slots along, and a <b>Link</b> node
      in the logic that links their power like in the game.</li>
  <li><b>Which slot size does it fit?</b> goes from <b>T1</b> (small) to
      <b>T4</b> (extra large). Pick <b>None</b> to keep the item out of the
      game's own slots. In your own slots it then takes up the whole slot, so
      only one fits. It never changes how big the item looks. If you
      made your own slots, each one has a checkbox: untick it to keep the item
      out of that slot. With <b>None</b> they start unticked, so tick the ones
      it may go in. <b>Edit Slot</b> is next to it, and in the
      <b>Advanced</b> menu. There it can also change the game's own Medium,
      Large and Extra Large slots: pick an item size and click a spot to turn
      it off or on. That changes the slot everywhere in the game, and <b>Back to
      Normal</b> undoes it.
      After changing a slot, use <b>Edit &rarr; Rebuild All</b>. Turn off <b>Can be picked up</b> if nobody should be able
      to grab it with the cursor. The small text under the name in the game is
      yours to write as well.</li>
  <li><b>Copy a Game Item...</b> fills everything in from an item in the game.
      It copies the look and the words, not what the item does.</li>
  <li>Click <b>Paint, Power and Logic...</b> to paint faces, place <b>IO</b> points and
      build the item's <b>Logic</b> graph. Each IO becomes a real power-cable
      socket on the item, and items with any IO get a power component so
      cables connect them to the power network. Click <b>IO</b> then
      <b>Edit IO</b> and click a socket to change its number.
      In <b>Logic</b>, drag from a right-side pin to a left-side pin to
      connect nodes: arrow pins are the order actions happen in, and
      coloured round pins are values. Start from <b>On Use</b> (when the player
      uses the item), <b>On Tick</b> (every frame; its <b>dt</b> pin gives
      seconds since the last frame) or <b>Timer</b> (runs the nodes after it
      every few seconds; type how many seconds in its box). Plug a <b>Text</b>
      into <b>On Use</b> to change the word USE, and a <b>Key</b> to change
      which key or mouse button it waits for. In the Model tab, <b>Edit IO</b>
      chooses what each IO is: a <b>Cable Plug</b> (with its <b>Max Cable
      Distance</b>, normally 12 m), a <b>T1–T4</b> item
      slot, or one of your own slot types made with <b>Advanced &rarr; Add
      Slot...</b> (each gets a number; drag to draw straight or curved lines, right-click a
      dead end to add a slotlet, and the preview shows how it repeats). The
      slot designer grid has no edge: scroll to zoom out and drag with the
      middle mouse button to move around. <b>Paste Shape</b> stamps a
      ready-made slot (Medium, Large, Extra Large or one of your own
      slot types) onto the grid, so you can click twice to put two Extra Large
      shapes side by side for an XXL slot. In the
      slot designer, <b>Choose where (your slot) fits</b> opens a dropdown
      where you pick an item size and click slotlets to say where items of
      that size fit: one slotlet for Small (T1), pairs for Medium (T2),
      groups of four for Large (T3) and groups of eight for Extra Large (T4);
      <b>None - can't fit</b> stops that size fitting. Saving
      an item that uses your slot type turns the drawing into its own slot pad
      in the game. The <b>IO</b> node uses the IO you
      pick: a cable plug can give or take the <b>Amount</b> plugged into it per
      second. Plug a number into
      <b>Mode</b> to pick what it does each time it runs: 1 gives power, 2
      takes power (anything else turns it off). Three number pins tell
      you about the network it is plugged into: <b>Power generated</b>,
      <b>Power consumed</b> and <b>Power stored</b> (the charge in its
      batteries). A storage slot (T1–T4 or a custom slot type) can
      <b>Add Item</b>, <b>Remove Item</b>, <b>Modify Item</b> or <b>Replace
      Item</b> using the Item and Number pins, and gives the List of items on
      it. All cable plugs on one item share the same power, so use one cable
      plug IO node and switch it with Mode — two IO nodes in a row would let
      the last one win. <b>Set Variable</b> saves a value under a name you
      type (pick <b>Number (decimal)</b> or <b>True / False</b>), and
      <b>Get Variable</b> reads it back anywhere in the logic; names are not
      case sensitive. <b>Change Attribute</b> swaps the item's
      <b>Title</b>, <b>Description</b> or <b>Subtitle</b> for the words you
      type while the game is running.
      To remove a wire, right-click it or drag it off its left-side pin.
      Drag on empty space to box select nodes. <b>Ctrl+Z</b> undoes and
      <b>Ctrl+Y</b> redoes.
      <b>If</b> picks one of two things: while its <b>Check</b> is true, it
      passes on what is plugged into <b>True</b>, otherwise what is plugged
      into <b>False</b>. They take values or arrows, and two Texts can
      switch the word on <b>On Use</b> while playing.
      <b>Toggle</b> is a switch: it flips between on and off each time it
      runs, and an <b>If</b> can check it. Its box says how it starts.
      <b>Lock</b> holds the item in place so nobody can pick it up, and lets
      go the next time it runs.
      <b>If</b>, <b>Compare</b>, <b>Math</b>, <b>Logic</b>, <b>Value</b> and
      <b>Destroy Item</b> are the other friendly nodes. The arrow keys move
      around, and the mouse wheel or <b>-</b> and <b>=</b> zoom.</li>
  <li><b>More Options</b> has the catalog page (picked for you by size), the place on that page and the
      internal name, which is made from the name for you.</li>
  <li>Click <b>Create Item</b>. AOY runs the ModdingKit to build, cook and
      stage the item (the first run can take a couple of minutes). The item
      is registered in the game's item lists and gets its own workspace tile
      to edit or delete later.</li>
</ol>
<p><b>Note:</b> a new item is visible in the creative catalog and starts in the
Backpack Printer. To print it somewhere else, use <b>+ Add Item</b> in the
printer editor. To trade for it, use <b>+ Add Trade</b> in the Trade Platform
editor. Its recipe is set in the item itself, and the printer editor's Move
buttons can put it in another category. Astroneer only
consumes vanilla materials for crafting costs, so custom items cannot be used
as recipe <b>ingredients</b> &mdash; the printer and station recipe editors
only offer vanilla items as ingredients. Custom items are added to the game's
item lists by the mod loader's integrator, so re-integrate the mod with
AstroModLoader (or just start the game) before checking the catalog, and check
a fresh world if the item does not show in an old save.</p>
<p><b>Requires the Astroneer ModdingKit.</b> AOY looks for the kit in common
folders (such as <code>Astroneer Modding/ModdingKit-master</code>). If it
can't find it, clicking <b>Add Item...</b> asks you to pick the kit's
<code>Astro.uproject</code> or open the setup guide.</p>

<h3>Changed your mind?</h3>
<ul>
  <li><b>Cancel</b> closes the editor. In the printer editor, unsaved changes
      are discarded.</li>
  <li><b>Edit &rarr; Undo</b> restores the workspace to how it was before the
      most recent editor save. Keep choosing Undo to walk back through every
      save made while the mod is open &mdash; there is no step limit. The
      history is temporary: closing the mod (or the app) erases all of it.</li>
  <li><b>Revert Changes</b> removes the edits that one editor already saved and
      puts the mod back to the game's files. Use it when you want to reset just
      that editor and keep your other work.</li>
  <li><b>- Delete Trade</b>, <b>Remove Item</b> and the other minus buttons
      only remove things from this mod. They do not change the game itself.</li>
</ul>

<h3>Validating and exporting</h3>
<p><b>File &rarr; Validate Mod...</b> checks the whole mod: metadata, priority,
package folder, every asset and its sidecar files, editor records, trade rows,
station outputs and shared recipes, canisters, catalog costs,
research values, item names, icons and catalog entries, and missions. It
automatically fixes safe filesystem clutter
and lists both what it fixed and anything that still needs your attention.</p>
<p><b>File &rarr; Export...</b> builds the mod pak. Export always runs the same
safe cleanup first and shows a list of what it deleted &mdash; temp files,
empty folders, orphaned <b>.uexp</b>/<b>.ubulk</b> files and the old Undo
folder. Your actual mod content is never deleted. When it finishes, click
<b>Install to Game</b> to copy it into the Astroneer mods folder, or close the
window and copy the file yourself. <b>File &rarr; Safe Launch...</b> does it
all for you: it checks, rebuilds and exports your mod, then starts the game with
only this mod on (plus the mods it needs). Your other mods come back when you
close the game. <b>Edit &rarr; Edit Metadata...</b> has the list of installed
mods this mod needs; they are saved in metadata.json, and Validate Mod warns
when one is missing or too old.
Reordering a printer can make the pak a
little larger because the edited item files travel with it.</p>

<h3>Warnings and mod conflicts</h3>
<p>Trade values live in one shared table. Printer order edits touch shared item
files. If two mods change the same table or item files, only one can win. Keep
conflicting mods disabled together, or merge their changes into one mod. AOY
shows a warning in the editor when an action can affect another mod.</p>

<h3>Deleting a mod</h3>
<p><b>File &rarr; Delete Mod...</b> removes the whole workspace, including its
saved edits and exported versions. It asks three times before deleting, so it
is hard to do by accident.</p>

<h3>Still stuck?</h3>
<p>Use <b>Help &rarr; Report an Issue</b>. You can message me on Discord,
open a GitHub issue, or send an email &mdash; whichever is easiest.</p>
"""


class ReorderButton(QPushButton):
    """A button that can be dragged onto a sibling marker to reorder it.

    ``kind`` keeps the different drag sources apart (a printer row drag can
    never be dropped on an item marker and vice versa).
    """

    def __init__(self, index: int, on_move, parent=None, draggable: bool = True,
                 kind: str = "item"):
        super().__init__(parent)
        self._index = index
        self._on_move = on_move
        self._press_pos = None
        self._draggable = draggable
        self._kind = kind
        self.setAcceptDrops(True)

    def _accepts(self, mime) -> bool:
        kind, sep, _value = mime.text().partition("|")
        return not sep or kind == self._kind

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._draggable and self._press_pos is not None \
                and (event.buttons() & Qt.LeftButton):
            moved = (event.position().toPoint() - self._press_pos).manhattanLength()
            if moved > 8:
                drag = QDrag(self)
                mime = QMimeData()
                mime.setText(f"{self._kind}|{self._index}")
                drag.setMimeData(mime)
                self._press_pos = None
                drag.exec(Qt.MoveAction)
                return
        super().mouseMoveEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasText() and self._accepts(event.mimeData()):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasText() and self._accepts(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        kind, sep, value = event.mimeData().text().partition("|")
        if sep and kind != self._kind:
            return
        try:
            source = int(value if sep else kind)
        except (TypeError, ValueError):
            return
        self._on_move(source, self._index)
        event.acceptProposedAction()


class AOYWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ASTRObjectify")
        self.setMinimumSize(620, 440)
        self.resize(900, 600)
        self.active_mod = None
        self._safe_wait = None
        self.settings = QSettings("AOY", "ASTRObjectify")
        self.recent_button: QPushButton | None = None
        app = QApplication.instance()
        theme.apply(theme.Look.load(self.settings.value(theme.SETTING)))
        effects.set_sounds(self._setting_on("soundEffects"))
        effects.set_motion(self._setting_on("animations"))
        theme.explain(self._setting_on("fetusMode"))
        effects.install(app)
        self._prepare_game_files()

        self.screens = QStackedWidget()
        self.setCentralWidget(self.screens)
        self.home_screen = self._make_home_screen()
        self.workspace_screen = QWidget()
        ws_layout = QVBoxLayout(self.workspace_screen)
        ws_layout.setContentsMargins(24, 18, 24, 18)
        ws_layout.setSpacing(14)
        self.tiles: list[CompatTile] = []
        self.tile_columns = 0
        self.tiles_scroll = QScrollArea()
        self.tiles_scroll.setWidgetResizable(True)
        self.tiles_host = QWidget()
        self.tiles_grid = QGridLayout(self.tiles_host)
        self.tiles_grid.setContentsMargins(0, 0, 0, 0)
        self.tiles_grid.setSpacing(TILE_GAP)
        self.tiles_scroll.setWidget(self.tiles_host)
        ws_layout.addWidget(self.tiles_scroll, 1)
        self.empty_state = self._make_empty_state()
        ws_layout.addWidget(self.empty_state, 1)
        self._part_groups: dict = {}
        self.screens.addWidget(self.home_screen)
        self.screens.addWidget(self.workspace_screen)

        style = self.style()

        def add_action(menu, text, slot, icon=None, shortcut=None):
            action = menu.addAction(text)
            if icon is not None:
                action.setIcon(style.standardIcon(icon))
            if shortcut:
                action.setShortcut(shortcut)
            action.triggered.connect(slot)
            return action

        self.file_menu = self.menuBar().addMenu("File")
        add_action(self.file_menu, "Validate Mod...", self.validate_mod,
                   QStyle.SP_DialogApplyButton)
        add_action(self.file_menu, "Export...", self.export_mod,
                   QStyle.SP_DialogSaveButton)
        add_action(self.file_menu, "Safe Launch...", self.safe_launch,
                   QStyle.SP_MediaPlay)
        self.file_menu.addSeparator()
        add_action(self.file_menu, "Locate Game Folder...",
                   self.locate_game_folder, QStyle.SP_DirOpenIcon)
        add_action(self.file_menu, "Locate Unreal Engine...",
                   self.locate_unreal_folder, QStyle.SP_DirOpenIcon)
        self.file_menu.addSeparator()
        add_action(self.file_menu, "Close Mod", self.return_home,
                   QStyle.SP_ArrowBack)
        add_action(self.file_menu, "Delete Mod...", self.delete_mod,
                   QStyle.SP_TrashIcon)

        self.edit_menu = self.menuBar().addMenu("Edit")
        self.undo_action = add_action(self.edit_menu, "Undo", self.undo_last_change,
                                      QStyle.SP_ArrowBack)
        self.edit_menu.addSeparator()
        add_action(self.edit_menu, "Edit Metadata...", self.edit_metadata,
                   QStyle.SP_FileDialogDetailedView)
        add_action(self.edit_menu, "Add Note...", self.add_note,
                   QStyle.SP_FileIcon)
        add_action(self.edit_menu, "Rebuild All", self.rebuild_all,
                   QStyle.SP_BrowserReload)
        add_action(self.edit_menu, "Refresh Workspace", self._refresh_workspace,
                   QStyle.SP_BrowserReload)

        self.registry_menu = self.menuBar().addMenu("Registry")
        add_action(self.registry_menu, "Gamerule Editor", self.edit_gamerules,
                   QStyle.SP_FileDialogDetailedView)
        self.registry_menu.addSeparator()
        recipes_menu = self.registry_menu.addMenu("Recipes")
        add_action(recipes_menu, "Trade Platform", self.edit_trade_platform,
                   QStyle.SP_ArrowRight)
        add_action(recipes_menu, "Printers", self.edit_printer_recipes,
                   QStyle.SP_ComputerIcon)
        for station_name in core.STATION_EDITORS:
            add_action(
                recipes_menu, station_name,
                lambda _checked=False, s=station_name: self.edit_station_recipes(s),
                QStyle.SP_ArrowRight)
        power_menu = self.registry_menu.addMenu("Power Generation")
        add_action(power_menu, "Generators", self.edit_generators,
                   QStyle.SP_ArrowRight)
        add_action(power_menu, "Solar, Wind, RTG & Batteries",
                   self.edit_power_devices, QStyle.SP_ArrowRight)
        resource_menu = self.registry_menu.addMenu("Resources")
        add_action(resource_menu, "Tapper", self.edit_tappable_plants,
                   QStyle.SP_ArrowRight)
        add_action(resource_menu, "Canisters", self.edit_canister_capacities,
                   QStyle.SP_DriveHDIcon)
        add_action(self.registry_menu, "Missions", self.edit_missions,
                   QStyle.SP_MessageBoxInformation)
        research_menu = self.registry_menu.addMenu("Research")
        add_action(research_menu, "Research Chamber", self.edit_research_items,
                   QStyle.SP_FileDialogDetailedView)
        add_action(research_menu, "Research Catalog", self.edit_catalog,
                   QStyle.SP_DialogYesButton)

        self.advanced_menu = self.menuBar().addMenu("Advanced")
        add_action(self.advanced_menu, "Add Item...", self.add_item,
                   QStyle.SP_FileDialogNewFolder)
        add_action(self.advanced_menu, "Edit Item...", self.edit_items,
                   QStyle.SP_FileDialogContentsView)
        add_action(self.advanced_menu, "Add Slot...",
                   self.add_slot_type, QStyle.SP_FileDialogNewFolder)
        self.edit_slot_menu = self.advanced_menu.addMenu("Edit Slot")
        self.edit_slot_menu.setIcon(
            style.standardIcon(QStyle.SP_FileDialogContentsView))
        self.advanced_menu.aboutToShow.connect(self._list_slots_in_menu)
        add_action(self.advanced_menu, "Render All Previews",
                   self.render_all_previews, QStyle.SP_BrowserReload)

        self.view_menu = self.menuBar().addMenu("View")
        self.appearance_action = add_action(
            self.view_menu, "Appearance...", self.edit_appearance)
        self.light_action = self.view_menu.addAction("Light Mode")
        self.light_action.setCheckable(True)
        self.light_action.triggered.connect(self.set_light_mode)
        self._show_mode()
        theme.signals.changed.connect(self._show_mode)
        self.view_menu.addSeparator()
        self.sound_action = self._add_switch(
            "Sound Effects", "soundEffects", effects.set_sounds)
        self.motion_action = self._add_switch(
            "Animations", "animations", effects.set_motion)
        self.fetus_action = self._add_switch(
            "Fetus Mode", "fetusMode", theme.explain)
        self.fetus_action.setToolTip(
            "Shows extra lines that explain things. Turn it off only if you "
            "know your stuff.")
        self.view_menu.setToolTipsVisible(True)

        self.help_menu = self.menuBar().addMenu("Help")
        add_action(self.help_menu, "Editor Guide", self.show_help,
                   QStyle.SP_DialogHelpButton)
        self.help_menu.addSeparator()
        add_action(self.help_menu, "Report an Issue", self.show_report_issue,
                   QStyle.SP_MessageBoxWarning)
        add_action(self.help_menu, "GitHub Repository", self.open_repository,
                   QStyle.SP_ComputerIcon)
        self._make_mod_corner()
        self.menuBar().hide()
        self._make_home_settings()
        self.show_home()

    def _setting_on(self, key: str) -> bool:
        value = self.settings.value(key, True)
        return str(value).strip().lower() not in ("0", "false", "no", "off")

    def _add_switch(self, text: str, key: str, apply):
        action = self.view_menu.addAction(text)
        action.setCheckable(True)
        action.setChecked(self._setting_on(key))

        def changed(enabled: bool) -> None:
            self.settings.setValue(key, enabled)
            apply(enabled)
            effects.play("click")

        action.toggled.connect(changed)
        return action

    def _make_home_screen(self):
        page = theme.SpaceBackdrop()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 24, 32, 20)
        layout.setSpacing(10)
        layout.addStretch(1)

        layout.addWidget(theme.Title(), alignment=Qt.AlignHCenter)
        subtitle = QLabel("Make Astroneer mods without the headache")
        subtitle.setObjectName("subtitle")
        subtitle.setAlignment(Qt.AlignCenter)
        layout.addWidget(subtitle)
        layout.addSpacing(18)

        slots = {"Create New Mod": self.create_new_mod,
                 "Edit Existing Mod": self.edit_existing_mod,
                 "Import Mod": self.import_mod,
                 "About": self.show_about,
                 "Exit": self.exit_app}
        for label in ACTIONS:
            button = QPushButton(label)
            button.setObjectName(
                "homePrimary" if label == "Create New Mod" else "home")
            button.setFixedWidth(300)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(slots[label])
            layout.addWidget(button, alignment=Qt.AlignHCenter)

        layout.addStretch(1)

        footer = QHBoxLayout()
        self.settings_button = QPushButton("Settings")
        self.settings_button.setObjectName("recent")
        self.recent_button = QPushButton()
        self.recent_button.setObjectName("recent")
        self.recent_button.setMaximumWidth(260)
        self.recent_button.clicked.connect(self.open_recent_mod)
        footer.addWidget(self.settings_button)
        footer.addStretch(1)
        footer.addWidget(self.recent_button)
        layout.addLayout(footer)
        return page

    def _make_home_settings(self) -> None:
        """The menu bar is hidden at home, so offer its settings there."""
        menu = QMenu(self)
        menu.addActions([action for action in self.file_menu.actions()
                         if action.text().startswith("Locate")])
        menu.addSeparator()
        menu.addActions([self.appearance_action, self.light_action,
                         self.sound_action,
                         self.motion_action,
                         self.fetus_action])
        self.settings_button.setMenu(menu)

    def _show_mode(self) -> None:
        self.light_action.setChecked(theme.is_light(theme.current()))

    def set_light_mode(self, on: bool) -> None:
        theme.apply(theme.in_mode(theme.current(), on))
        self.settings.setValue(theme.SETTING, theme.current().dump())

    def edit_appearance(self) -> None:
        appearance.AppearanceDialog(self.settings, self).exec()

    def _make_mod_corner(self) -> None:
        """The open mod's name and compatibility, right of the menus."""
        corner = self._mod_corner = QWidget(self.menuBar())
        corner.setStyleSheet("background: transparent;")
        row = QHBoxLayout(corner)
        row.setContentsMargins(8, 0, 8, 0)
        row.setSpacing(10)
        self.page_title = QLabel()
        self.page_title.setObjectName("pageTitle")
        self.compat_summary = QLabel()
        self.compat_summary.setObjectName("sync")
        row.addWidget(self.page_title)
        row.addWidget(self.compat_summary)
        self.menuBar().setCornerWidget(corner, Qt.TopRightCorner)

    def _fit_title(self) -> None:
        """Shorten a long mod name so the menus always keep their room."""
        if self.active_mod is None:
            return
        bar, corner = self.menuBar(), self._mod_corner
        metrics = self.page_title.fontMetrics()
        menus = sum(bar.fontMetrics().horizontalAdvance(action.text()) + 30
                    for action in bar.actions())
        room = (self.width() - menus - 50
                - self.compat_summary.sizeHint().width())
        self.page_title.setText(metrics.elidedText(
            self.active_mod.name, Qt.ElideRight, max(40, room)))
        corner.setFixedSize(
            corner.sizeHint().width(),
            bar.actionGeometry(bar.actions()[0]).height())
        # The menu bar only places its corner when it is resized.
        QApplication.sendEvent(bar, QResizeEvent(bar.size(), bar.size()))

    def _make_empty_state(self):
        """Shown while a mod has no changes yet: where to begin."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addStretch(1)
        title = QLabel("What do you want to change?")
        title.setObjectName("detailTitle")
        title.setAlignment(Qt.AlignCenter)
        hint = theme.Explanation(
            "Pick one to start. Everything else is in the\n"
            "Registry and Advanced menus.")
        hint.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addSpacing(14)
        grid = QGridLayout()
        grid.setSpacing(10)
        starters = (("Trade values", self.edit_trade_platform),
                    ("Printer recipes", self.edit_printer_recipes),
                    ("Generators", self.edit_generators),
                    ("Missions", self.edit_missions),
                    ("Gamerules", self.edit_gamerules),
                    ("Make a new item", self.add_item))
        for index, (label, slot) in enumerate(starters):
            button = QPushButton(label)
            button.setObjectName("home")
            button.setMinimumWidth(190)
            button.clicked.connect(lambda _checked=False, run=slot: run())
            grid.addWidget(button, index // 3, index % 3)
        centered = QHBoxLayout()
        centered.addStretch(1)
        centered.addLayout(grid)
        centered.addStretch(1)
        layout.addLayout(centered)
        layout.addStretch(2)
        return page

    def _prepare_game_files(self) -> None:
        """Extract the game on first launch with a visible progress window."""
        try:
            pending = core.game_extraction_pending()
        except Exception:
            pending = False
        try:
            # Always run the check: it returns immediately when the files are
            # current, and refreshes the stamp otherwise (including recording
            # the game version so the next update is detected on boot).
            if pending:
                loading.run(self, "Getting Astroneer's files ready.\n"
                                  "This can take a minute.",
                            core.ensure_game_extracted)
            else:
                core.ensure_game_extracted()
        except Exception:
            pass

    def _get_recent_mod_path(self) -> Path | None:
        try:
            stored = self.settings.value("recentMod", "", type=str)
        except Exception:
            stored = self.settings.value("recentMod", "")
        if stored:
            path = Path(str(stored)).expanduser()
            if not path.is_symlink() and path.is_dir():
                return path.resolve()
        return None

    def changeEvent(self, event) -> None:
        """Coming back to the app: the last mod may have been deleted."""
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange:
            self._refresh_recent_button()

    def _refresh_recent_button(self) -> None:
        if self.recent_button is None:
            return
        recent = self._get_recent_mod_path()
        if recent is None:
            self.recent_button.hide()
            return
        self.recent_button.setText(recent.name)
        self.recent_button.setToolTip(f"Open most recent mod:\n{recent}")
        self.recent_button.show()

    def open_recent_mod(self):
        recent = self._get_recent_mod_path()
        if recent is None:
            QMessageBox.information(self, "No Recent Mod", "No recently edited mod was found.")
            self._refresh_recent_button()
            return
        self.open_mod_workspace(recent)

    def show_home(self):
        if self.active_mod is not None:
            try:
                core.clear_workspace_undo(self.active_mod)
            except (ValueError, OSError):
                pass
        self.active_mod = None
        self.setWindowTitle("ASTRObjectify")
        effects.crossfade(self.screens)
        self.screens.setCurrentWidget(self.home_screen)
        self.menuBar().hide()
        self._refresh_recent_button()
        self._refresh_undo_action()

    def open_mod_workspace(self, mod_folder):
        mod_folder = Path(mod_folder).expanduser().resolve()
        if self.active_mod is not None and self.active_mod != mod_folder:
            try:
                core.clear_workspace_undo(self.active_mod)
            except (ValueError, OSError):
                pass
        self.active_mod = mod_folder
        try:
            core.ensure_select_marker(mod_folder)
        except Exception:
            pass
        try:
            self.settings.setValue("recentMod", str(mod_folder))
        except Exception:
            pass
        self.setWindowTitle(f"ASTRObjectify - {mod_folder.name}")
        effects.crossfade(self.screens)
        self.screens.setCurrentWidget(self.workspace_screen)
        self.menuBar().show()
        self.page_title.setToolTip(str(mod_folder))
        self._refresh_workspace()
        for index, tile in enumerate(self.tiles):
            tile.appear(index * 35)

    def create_new_mod(self):
        name, accepted = QInputDialog.getText(self, "Create New Mod", "Enter the name of the mod:")
        if not accepted:
            return
        if name is None:
            return
        try:
            mod_folder = core.create_mod_workspace(name)
        except FileExistsError:
            QMessageBox.critical(self, "Mod Already Exists", f"A folder named '{name.strip()}' already exists in Workspaces.")
            return
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Create Mod", str(exc))
            return

        self.open_mod_workspace(mod_folder)

    def edit_existing_mod(self):
        try:
            mod_names = core.list_mod_workspaces()
        except OSError as exc:
            QMessageBox.critical(self, "Could Not Read Workspaces", str(exc))
            return

        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("Edit Existing Mod")
        dialog.setMinimumWidth(420)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Choose a mod to edit:"))
        selection = QComboBox()
        selection.addItems(mod_names)
        selection.setEnabled(bool(mod_names))
        layout.addWidget(selection)
        marker_name = getattr(core, "SELECT_MARKER", "SELECT.HERE")
        layout.addWidget(QLabel(f"Or select a {marker_name} file:"))
        browse_row = QHBoxLayout()
        path_display = QLineEdit()
        path_display.setReadOnly(True)
        path_display.setPlaceholderText(f"No {marker_name} selected")
        browse_button = QPushButton("Browse...")
        browse_row.addWidget(path_display)
        browse_row.addWidget(browse_button)
        layout.addLayout(browse_row)
        buttons = QDialogButtonBox(QDialogButtonBox.Open | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        chosen = {"path": None}

        def on_browse():
            try:
                start_dir = str(core._workspace_path())
            except Exception:
                start_dir = ""
            selected, _ = QFileDialog.getOpenFileName(
                dialog, f"Select Mod ({marker_name})", start_dir,
                f"Mod marker ({marker_name})")
            if not selected:
                return
            if Path(selected).name != marker_name:
                QMessageBox.warning(dialog, "Wrong File",
                                    f"Please select the {marker_name} file inside the mod folder.")
                return
            chosen["path"] = selected
            path_display.setText(selected)
            selection.setEnabled(False)

        browse_button.clicked.connect(on_browse)

        if dialog.exec() != QDialog.Accepted:
            return
        try:
            if chosen["path"]:
                marker_path = Path(chosen["path"])
                if marker_path.name != marker_name or not marker_path.is_file():
                    raise FileNotFoundError(f"Please select the {marker_name} file.")
                mod_folder = marker_path.parent.resolve()
                if not mod_folder.is_dir():
                    raise FileNotFoundError(f"Mod folder not found: {mod_folder}")
            else:
                if not mod_names:
                    QMessageBox.information(self, "No Mods Found", "There are no mod folders in Workspaces yet.")
                    return
                mod_folder = core.get_mod_workspace(selection.currentText())
        except (FileNotFoundError, ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Open Mod", str(exc))
            return
        self.open_mod_workspace(mod_folder)

    def import_mod(self):
        try:
            start_dir = str(self.settings.value("importDir", "", type=str) or "")
        except Exception:
            start_dir = ""
        pak_path, _ = QFileDialog.getOpenFileName(
            self, "Select Mod .pak", start_dir, "Pak files (*.pak)")
        if not pak_path:
            return
        try:
            self.settings.setValue("importDir", str(Path(pak_path).parent))
        except Exception:
            pass
        try:
            mod_folder = loading.run(
                self, "Importing the mod...",
                lambda: core.import_mod_from_pak(pak_path))
            error = None
        except FileExistsError as exc:
            error = ("Mod Already Exists", str(exc))
        except (ValueError, OSError, RuntimeError) as exc:
            error = ("Import Failed", str(exc))
        if error:
            QMessageBox.critical(self, error[0], error[1])
            return
        self.open_mod_workspace(mod_folder)

    def show_help(self, parent=None):
        dialog = QDialog(parent if parent is not None else self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("ASTRObjectify Help")
        dialog.setMinimumSize(640, 560)
        layout = QVBoxLayout(dialog)
        body = QLabel(HELP_BODY)
        body.setWordWrap(True)
        body.setTextFormat(Qt.RichText)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()

    def show_about(self):
        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("About ASTRObjectify")
        dialog.setMinimumSize(540, 480)
        layout = QVBoxLayout(dialog)
        body = QLabel(ABOUT_BODY)
        body.setWordWrap(True)
        body.setTextFormat(Qt.RichText)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        buttons = QDialogButtonBox()
        credits_btn = buttons.addButton("Credits", QDialogButtonBox.ActionRole)
        buttons.addButton(QDialogButtonBox.Ok)
        credits_btn.clicked.connect(lambda: self.show_credits(dialog))
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()

    def show_credits(self, parent=None):
        dialog = QDialog(parent if parent is not None else self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("Credits")
        dialog.setMinimumWidth(400)
        layout = QVBoxLayout(dialog)
        intro = QLabel("ASTRObjectify wouldn't exist without:")
        layout.addWidget(intro)
        for name in CREDITS:
            label = QLabel(f"<b>{name}</b>")
            label.setTextFormat(Qt.RichText)
            label.setWordWrap(True)
            layout.addWidget(label)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()

    def open_repository(self):
        QDesktopServices.openUrl(
            QUrl("https://github.com/Clenner/ASTRObjectify"))

    def open_issue_page(self):
        QDesktopServices.openUrl(
            QUrl("https://github.com/Clenner/ASTRObjectify/issues"))

    def show_report_issue(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Report an Issue")
        dialog.setMinimumWidth(480)
        layout = QVBoxLayout(dialog)

        title = QLabel("Where do you want to report it?")
        title.setObjectName("detailTitle")
        layout.addWidget(title)
        intro = theme.Explanation(
            "Pick whichever is easiest. Bug reports, mod conflicts and "
            "feature ideas are all welcome.")
        layout.addWidget(intro)

        def add_choice(label: str, detail: str, slot) -> None:
            button = QPushButton(f"{label}\n{detail}")
            button.setObjectName("module")
            button.setMinimumHeight(64)
            button.clicked.connect(lambda _checked=False: slot())
            layout.addWidget(button)

        def open_discord() -> None:
            if DISCORD_PROFILE_URL:
                QDesktopServices.openUrl(QUrl(DISCORD_PROFILE_URL))
                return
            QApplication.clipboard().setText(DISCORD_HANDLE)
            QDesktopServices.openUrl(QUrl("https://discord.com/app"))
            QMessageBox.information(
                dialog, "Discord",
                f"Your clipboard now has my Discord username: {DISCORD_HANDLE}\n\n"
                "In Discord, open Friends > Add Friend and paste it.")

        add_choice("Discord", f"Message me: {DISCORD_HANDLE}",
                   open_discord)
        add_choice("GitHub Issues", "Open the ASTRObjectify issue page",
                   self.open_issue_page)
        add_choice("Email", SUPPORT_EMAIL,
                   lambda: QDesktopServices.openUrl(QUrl(
                       f"mailto:{SUPPORT_EMAIL}?subject=ASTRObjectify%20issue")))

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def delete_mod(self):
        if self.active_mod is None:
            return
        target = self.active_mod
        name = target.name
        questions = (
            ("Delete Mod",
             f'Delete "{name}"?\n\nThis removes the workspace and every file inside it.'),
            ("Delete Mod - Are You Sure?",
             "All assets, saved edits, exported versions and backups in this "
             "workspace will be deleted."),
            ("Delete Mod - Last Chance",
             f'This cannot be undone. Click Yes to permanently delete "{name}".'),
        )
        for title, text in questions:
            answer = QMessageBox.warning(
                self, title, text,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        try:
            core.delete_mod_workspace(target)
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Delete Mod", str(exc))
            return
        try:
            recent = self.settings.value("recentMod", "", type=str)
            if recent and Path(recent).expanduser().resolve() == target:
                self.settings.remove("recentMod")
        except (OSError, ValueError):
            pass
        self.show_home()
        QMessageBox.information(self, "Mod Deleted", f'"{name}" was deleted.')

    def edit_metadata(self):
        if self.active_mod is None:
            return
        try:
            metafile = core.read_mod_metafile(self.active_mod)
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Read Metadata", str(exc))
            return
        try:
            existing_author = core.read_mod_metadata(self.active_mod).get("metadata", {}).get("author", "")
        except (ValueError, OSError):
            existing_author = ""
        mod_name_so_far = str(metafile.get("mod_name", ""))
        try:
            installed_mods = core.installed_game_mods(
                exclude=mod_name_so_far)
        except (ValueError, OSError):
            installed_mods = []
        try:
            existing_deps = core.read_mod_dependencies(self.active_mod)
        except (ValueError, OSError):
            existing_deps = {}

        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("Edit Metadata")
        dialog.setMinimumWidth(380)
        layout = QVBoxLayout(dialog)

        layout.addWidget(QLabel("Mod identity:"))
        identity_form = QFormLayout()
        priority_spin = QSpinBox()
        priority_spin.setRange(0, 998)
        try:
            priority_spin.setValue(int(metafile.get("priority", 0)))
        except (TypeError, ValueError):
            priority_spin.setValue(0)
        name_edit = QLineEdit(str(metafile.get("mod_name", "")))
        version_edit = QLineEdit(str(metafile.get("version", "0.1.0")))
        version_edit.setPlaceholderText("1.0.0")
        author_edit = QLineEdit(str(existing_author or ""))
        author_edit.setPlaceholderText("Your name (shown in mod managers)")
        identity_form.addRow("Priority:", priority_spin)
        identity_form.addRow("Mod name / ID:", name_edit)
        identity_form.addRow("Version:", version_edit)
        identity_form.addRow("Author:", author_edit)
        layout.addLayout(identity_form)
        dependency_picker = None
        if installed_mods or existing_deps:
            layout.addWidget(QLabel("Needs these mods:"))
            dependency_picker = ModDependencyPicker(
                installed_mods, existing_deps)
            layout.addWidget(dependency_picker)
        hint = theme.Explanation(
            "Priority, Name and Version rename the package folder, update "
            "metadata.json, and control the export filename. Tick the mods "
            "this one needs; they are written to metadata.json and Safe "
            "Launch keeps them on.")
        layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        if dialog.exec() != QDialog.Accepted:
            return
        try:
            workspace = core.update_mod_metafile(
                self.active_mod,
                priority_spin.value(),
                name_edit.text(),
                version_edit.text(),
                author=author_edit.text(),
            )
        except FileExistsError as exc:
            QMessageBox.critical(self, "Name Already Exists", str(exc))
            return
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Update Metadata", str(exc))
            return
        dependencies = (dependency_picker.dependencies()
                        if dependency_picker is not None else existing_deps)
        try:
            core.set_mod_dependencies(workspace, dependencies)
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Update Metadata", str(exc))
            return
        self.open_mod_workspace(workspace)

    def _refresh_workspace(self) -> None:
        if self.active_mod is None:
            return
        try:
            metafile = core.read_mod_metafile(self.active_mod)
            package_name = metafile.get("package_folder") or ""
        except (ValueError, OSError):
            metafile = {}
            package_name = ""
        self._part_groups = {}
        package = self.active_mod / package_name if package_name else None
        if package is not None and package.is_dir():
            try:
                self._part_groups = core.list_mod_parts(package)
            except OSError:
                self._part_groups = {}

        parts = dict(self._part_groups)
        trade_base = core.TRADE_VALUE_TABLE_LEAF
        try:
            editors = core.read_workspace_editors(self.active_mod)
        except (ValueError, OSError):
            editors = {}
        try:
            notes = core.list_mod_notes(self.active_mod)
        except (ValueError, OSError):
            notes = []
        try:
            slot_types = core.list_slot_types(self.active_mod)
        except (ValueError, OSError):
            slot_types = []
        game_slots = [slot for slot in core.list_game_slots(self.active_mod)
                      if slot["changed"]]
        # A changed game slot has its own tile, so it isn't a loose file too.
        slot_bases = {core.asset_base(Path(rel).stem)
                      for rel in editors.get("slots", [])}
        # The same goes for what was built from this mod's own slots.
        slot_bases |= core.slot_part_names(slot_types, parts)
        printer_owned = {
            core.asset_base(Path(rel).stem)
            for rel in editors.get("printers", [])
            if rel
        }
        printer_bases = [base for base in parts
                         if base == "BackpackRail"
                         or base.startswith("Printer_Breadboards_")
                         or base in printer_owned]
        plant_owned = {
            core.asset_base(Path(rel).stem)
            for rel in editors.get("plants", [])
            if rel
        }
        plant_bases = [base for base in parts if base in plant_owned]
        generator_owned = {
            core.asset_base(Path(rel).stem)
            for rel in editors.get("generators", [])
            if rel
        }
        generator_bases = [base for base in parts if base in generator_owned]
        mission_owned = {
            core.asset_base(Path(rel).stem)
            for rel in editors.get("missions", [])
            if rel
        }
        mission_bases = [base for base in parts if base in mission_owned]
        research_owned = {
            core.asset_base(Path(rel).stem)
            for rel in editors.get("research", [])
            if rel
        }
        research_bases = [base for base in parts if base in research_owned]
        power_owned = {
            core.asset_base(Path(rel).stem)
            for rel in editors.get("power", [])
            if rel
        }
        power_bases = [base for base in parts if base in power_owned]
        stations_owned = {
            core.asset_base(Path(rel).stem)
            for editor in core.STATION_EDITORS.values()
            for rel in editors.get(editor, [])
            if rel
        }
        stations_bases = [base for base in parts if base in stations_owned]
        canister_owned = {
            core.asset_base(Path(rel).stem)
            for rel in editors.get("canisters", [])
            if rel
        }
        canister_bases = [base for base in parts if base in canister_owned]
        catalog_owned = {
            core.asset_base(Path(rel).stem)
            for rel in editors.get("catalog", [])
            if rel
        }
        catalog_bases = [base for base in parts if base in catalog_owned]
        items_owned = {
            core.asset_base(Path(rel).stem)
            for rel in editors.get("items", [])
            if rel
        }
        items_bases = [base for base in parts if base in items_owned]
        gamerule_owned = {
            core.asset_base(Path(rel).stem)
            for rel in editors.get("gamerules", [])
            if rel
        }
        gamerule_bases = [base for base in parts if base in gamerule_owned]
        try:
            item_plan = core.read_item_plan(self.active_mod)
        except (ValueError, OSError):
            item_plan = {"items": []}
        custom_prefixes = [
            str(entry.get("class_name") or entry.get("id") or "")
            for entry in item_plan.get("items") or []
        ]
        custom_prefixes = [prefix for prefix in custom_prefixes if prefix]

        def _is_custom_asset(base: str) -> bool:
            # A custom item's blueprint, item type, mesh, icon and surface
            # assets all start with its class name. They belong to that item's
            # tile, not the generic file buckets.
            return any(base == prefix or base.startswith(prefix)
                       for prefix in custom_prefixes)

        other_bases = [base for base in parts
                       if base != trade_base
                       and not _is_custom_asset(base)
                       and base not in printer_bases
                       and base not in plant_bases
                       and base not in generator_bases
                       and base not in mission_bases
                       and base not in research_bases
                       and base not in power_bases
                       and base not in stations_bases
                       and base not in canister_bases
                       and base not in catalog_bases
                       and base not in items_bases
                       and base not in gamerule_bases
                       and base not in slot_bases
                       and Path(base).stem not in REGISTRY_ASSET_STEMS]

        item_bases = [base for base in other_bases
                      if any(kind == "Item" or "/Items/" in ref
                             for ref, kind in parts.get(base, []))]
        blueprint_bases = [base for base in other_bases
                           if base not in item_bases
                           and any(kind == "Blueprint"
                                   for _ref, kind in parts.get(base, []))]
        file_bases = [base for base in other_bases
                      if base not in item_bases and base not in blueprint_bases]

        modules: list[tuple[str, str, object, str]] = []
        icon_paths: dict[str, str] = {}
        if trade_base in parts:
            modules.append(("Trade Platform", "Trade values",
                            self._open_trade_module, "trade"))
        if printer_bases or editors.get("printers"):
            modules.append(("Printers", "Recipe editor",
                            self.edit_printer_recipes, "printers"))
        if generator_bases or editors.get("generators"):
            modules.append(("Generators", "Fuel and power",
                            self.edit_generators, "generators"))
        if gamerule_bases or editors.get("gamerules"):
            modules.append(("Gamerules", "Change how the game works",
                            self.edit_gamerules, "gamerules"))
        if plant_bases or editors.get("plants"):
            modules.append(("Tapper", "Plant drops and speed",
                            self.edit_tappable_plants, "plants"))
        if canister_bases or editors.get("canisters"):
            modules.append(("Canisters", "Resource capacity",
                            self.edit_canister_capacities, "canisters"))
        if mission_bases or editors.get("missions"):
            modules.append(("Missions", "Mission creator",
                            self.edit_missions, "missions"))
        if items_bases or editors.get("items"):
            modules.append(("Edit Item", "Edited items",
                            self.show_edited_items, "items"))
        for plan_entry in item_plan.get("items") or []:
            label = str(plan_entry.get("display_name")
                        or plan_entry.get("id") or "Custom Item")
            item_id = plan_entry.get("id")
            modules.append((
                label, "Custom item",
                lambda _checked=False, ident=item_id: self.edit_custom_item(ident),
                f"custom:{item_id}"))
            icon_paths[f"custom:{item_id}"] = str(
                plan_entry.get("icon_source") or plan_entry.get("icon") or "")
        if research_bases or editors.get("research"):
            modules.append(("Research", "Byte values",
                            self.edit_research_items, "research"))
        if catalog_bases or editors.get("catalog"):
            modules.append(("Catalog", "Pages, order & unlock costs",
                            self.edit_catalog, "catalog"))
        if power_bases or editors.get("power"):
            modules.append(("Power", "Solar, wind, RTG & batteries",
                            self.edit_power_devices, "power"))
        for station, key in core.STATION_EDITORS.items():
            if editors.get(key):
                modules.append((
                    station, "Gas amounts" if key == "condenser"
                    else "What it makes",
                    lambda _checked=False, name=station:
                        self.edit_station_recipes(name), key))
        for slot in game_slots:
            modules.append((
                slot["name"], "Changed game slot",
                lambda _checked=False, ident=slot["id"]:
                    self.edit_game_slot(ident),
                f"gameslot:{slot['id']}"))
        for slot_type in slot_types:
            slot_id = slot_type["id"]
            modules.append((
                slot_type["name"], "Your own slot",
                lambda _checked=False, ident=slot_id:
                    self.edit_slot_type(ident),
                f"slottype:{slot_id}"))
        if notes:
            modules.append((
                "Notes",
                "1 note" if len(notes) == 1 else f"{len(notes)} notes",
                self.show_notes, "notes"))
        if item_bases:
            modules.append(("Item Files", f"{len(item_bases)} item file(s)",
                            lambda: self.show_part_list("Item Files", item_bases),
                            "files:items"))
        if blueprint_bases:
            modules.append(("Blueprints", f"{len(blueprint_bases)} blueprint file(s)",
                            lambda: self.show_part_list("Blueprints", blueprint_bases),
                            "files:blueprints"))
        if file_bases:
            modules.append(("Files", f"{len(file_bases)} asset(s)",
                            lambda: self.show_part_list("Files", file_bases), "files"))

        for tile in self.tiles:
            self.tiles_grid.removeWidget(tile)
            tile.hide()
            tile.deleteLater()
        self.tiles = []
        slot_icons = {f"slottype:{entry['id']}":
                      slotdesigner.slot_preview_pixmap(entry)
                      for entry in slot_types}
        slot_icons |= {f"gameslot:{slot['id']}":
                       slotdesigner.slot_preview_pixmap(slot)
                       for slot in game_slots}
        plain = {"files": file_bases, "files:items": item_bases,
                 "files:blueprints": blueprint_bases}
        for heading, subtitle, action, key in modules:
            refs = [ref for base in plain.get(key, ())
                    for ref, _kind in parts.get(base, [])]
            source = icon_paths.get(key, "")
            icon = slot_icons.get(key)
            if icon is None or icon.isNull():
                icon = (QPixmap(source) if source and Path(source).is_file()
                        else game_icon(source))
            if icon.isNull():
                name = TILE_ICONS.get(key.partition(":")[0], TILE_ICONS["items"])
                icon = game_icon("/Game/UI/Textures/Icons/" + name)
            tile = CompatTile(heading, subtitle,
                              core.module_sync(self.active_mod, key, refs=refs),
                              icon)
            label, _color, meaning = SYNC_INFO[tile.sync]
            tile.setToolTip(f"{heading}: {subtitle}\n{label}: {meaning}")
            tile.clicked.connect(lambda _checked=False, a=action: a())
            tile.setContextMenuPolicy(Qt.CustomContextMenu)
            tile.customContextMenuRequested.connect(
                lambda pos, t=tile, k=key: self._show_tile_menu(t, pos, k))
            self.tiles.append(tile)
        self._place_tiles(force=True)
        self.empty_state.setVisible(not self.tiles)
        self.tiles_scroll.setVisible(bool(self.tiles))
        label, color, meaning = SYNC_INFO[self.mod_sync()]
        self.compat_summary.setText(
            f"<span style='color:{color}'>\u25cf</span> {label}")
        self.compat_summary.setToolTip(f"Whole mod: {label}. {meaning}")
        self._fit_title()
        self._refresh_undo_action()

    def mod_sync(self) -> str:
        """Who needs the whole mod, worked out from its tiles."""
        return core.combine_sync([tile.sync for tile in self.tiles])

    def _place_tiles(self, force: bool = False) -> None:
        """Fit as many tiles per row as the window allows."""
        room = self.tiles_scroll.viewport().width() + TILE_GAP
        columns = max(1, room // (TILE_SIZE + TILE_GAP))
        if columns == self.tile_columns and not force:
            return
        for column in range(self.tiles_grid.columnCount() + 1):
            self.tiles_grid.setColumnStretch(column, 0)
        for row in range(self.tiles_grid.rowCount() + 1):
            self.tiles_grid.setRowStretch(row, 0)
        for index, tile in enumerate(self.tiles):
            self.tiles_grid.addWidget(tile, index // columns, index % columns)
        self.tiles_grid.setColumnStretch(columns, 1)
        self.tiles_grid.setRowStretch(len(self.tiles) // columns + 1, 1)
        self.tile_columns = columns

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_title()
        # The scroll area gets its new size after this event.
        QTimer.singleShot(0, self, self._place_tiles)

    def _refresh_undo_action(self) -> None:
        """Enable Undo while this mod has in-session history."""
        action = getattr(self, "undo_action", None)
        if action is None:
            return
        info = None
        if self.active_mod is not None:
            try:
                info = core.workspace_undo_info(self.active_mod)
            except (ValueError, OSError):
                info = None
        action.setEnabled(info is not None)
        if info:
            steps = int(info.get("steps") or 1)
            action.setToolTip(
                f"Undo the last save ({info.get('label')}); "
                f"{steps} step{'s' if steps != 1 else ''} available")
        else:
            action.setToolTip("Nothing to undo")

    def _backup_before_save(self, label: str) -> None:
        """Snapshot the workspace so Edit > Undo can restore this save."""
        if self.active_mod is None:
            return
        try:
            core.backup_workspace(self.active_mod, label)
        except (ValueError, OSError):
            return
        self._refresh_undo_action()

    def undo_last_change(self) -> None:
        if self.active_mod is None:
            return
        try:
            info = core.workspace_undo_info(self.active_mod)
        except (ValueError, OSError):
            info = None
        if not info:
            QMessageBox.information(self, "Undo",
                                    "There is nothing to undo.")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            info = core.restore_workspace_undo(self.active_mod)
        except (ValueError, OSError) as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Could Not Undo", str(exc))
            return
        QApplication.restoreOverrideCursor()
        self._refresh_workspace()
        remaining = core.undo_depth(self.active_mod) if self.active_mod else 0
        suffix = (f"\n\n{remaining} earlier step(s) are still available."
                  if remaining else "\n\nNo earlier steps remain.")
        QMessageBox.information(
            self, "Undo",
            f"Restored the workspace to before {info.get('label', 'the last save')}."
            + suffix)

    def _open_trade_module(self) -> None:
        table = self._mod_trade_table()
        if table is not None:
            self.edit_trade_values(table)

    def _compat_key(self, kind: str) -> str:
        name = self.active_mod.name if self.active_mod is not None else ""
        return f"compatibility/{name}/{kind}"

    def _compat_enabled(self, kind: str) -> bool:
        if self.active_mod is None:
            return False
        try:
            value = self.settings.value(self._compat_key(kind), False)
        except Exception:
            return False
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)

    def _set_compat_enabled(self, kind: str, enabled: bool) -> None:
        if self.active_mod is None:
            return
        try:
            self.settings.setValue(self._compat_key(kind), bool(enabled))
            self.settings.sync()
        except Exception:
            pass

    def _explain_compat(self, kind: str) -> None:
        if kind == "printers":
            QMessageBox.information(
                self, "Printer Compatibility Mode",
                "When this is on and a save only adds recipes, AOY writes the "
                "additions to metadata.json instead of overwriting the vanilla "
                "printer asset. That keeps the mod compatible with other mods "
                "that add items to the same printer.\n\n"
                "Removing or reordering printer items still needs the printer "
                "asset and will ask before falling back.")
            return
        QMessageBox.information(
            self, "Trade Compatibility Mode",
            "Trade values live in one shared table, so a trade mod cannot be "
            "fully conflict-free. Compatibility Mode limits saves to value "
            "changes only: adding, deleting, or reordering categories and "
            "trades is disabled while it is on.")

    def _show_tile_menu(self, tile: QPushButton, pos, kind: str) -> None:
        if self.active_mod is None:
            return
        try:
            saved = bool(core.read_workspace_editors(self.active_mod).get(kind))
        except (ValueError, OSError):
            saved = False
        menu = QMenu(self)
        if ":" not in kind and kind not in ("files", "notes", "slottype"):
            revert = menu.addAction("Revert Changes")
            revert.setEnabled(saved)
            revert.triggered.connect(
                lambda _checked=False: self._revert_tile_editor(kind))
        if kind in ("printers", "trade"):
            menu.addSeparator()
            compat = menu.addAction("Compatibility Mode")
            compat.setCheckable(True)
            compat.setChecked(self._compat_enabled(kind))
            compat.setToolTip(
                "Avoid overwriting shared printer assets when possible."
                if kind == "printers"
                else "Limit trade saves to value changes only.")
            compat.toggled.connect(
                lambda checked: self._set_compat_enabled(kind, checked))
            compat.toggled.connect(
                lambda checked: self._explain_compat(kind) if checked else None)
        if menu.actions():
            menu.exec(tile.mapToGlobal(pos))

    def _revert_tile_editor(self, kind: str) -> None:
        if self.active_mod is None:
            return
        label = {"printers": "printer", "trade": "trade",
                 "generators": "generator", "plants": "tapper",
                 "missions": "mission", "research": "research",
                 "canisters": "canister", "catalog": "catalog",
                 "items": "item", "power": "power",
                 **{key: name for name, key in
                    core.STATION_EDITORS.items()}}.get(kind, kind)
        if QMessageBox.question(
                self, f"Revert {label.title()} Changes",
                f"Remove the {label} changes this mod saved and go back to the "
                "game's values?\n\nThis cannot be undone.") != QMessageBox.Yes:
            return
        try:
            removed = core.revert_workspace_editor(self.active_mod, kind)
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, f"Could Not Revert {label.title()} Changes",
                                 str(exc))
            return
        self._refresh_workspace()
        QMessageBox.information(
            self, f"{label.title()} Changes Reverted",
            f"Removed {len(removed)} staged {label} file(s).")

    def show_part_list(self, title: str, bases: list[str]) -> None:
        if not bases:
            return
        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle(title)
        dialog.setMinimumSize(640, 420)
        layout = QVBoxLayout(dialog)
        grid = QGridLayout()
        grid.setSpacing(10)
        columns = 4
        for index, base in enumerate(sorted(
                bases, key=lambda value: core.friendly_asset_name(value).casefold())):
            button = QPushButton(core.friendly_asset_name(base))
            button.setToolTip(base)
            button.setMinimumSize(150, 64)
            button.clicked.connect(
                lambda _checked=False, key=base: (
                    dialog.accept(), self.show_part_detail(key)))
            grid.addWidget(button, index // columns, index % columns)
        layout.addLayout(grid)
        layout.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def show_part_detail(self, base: str) -> None:
        entries = self._part_groups.get(base, [])
        if not entries:
            return
        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle(core.friendly_asset_name(base))
        dialog.setMinimumWidth(480)
        layout = QVBoxLayout(dialog)
        lines = "\n".join(f"{kind}: {ref}" for ref, kind in entries)
        detail = QLabel(lines)
        detail.setWordWrap(True)
        detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(detail)
        row = QHBoxLayout()
        reveal_btn = QPushButton("Show in folder")
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        row.addWidget(reveal_btn)
        if base == core.TRADE_VALUE_TABLE_LEAF and self._mod_trade_table() is not None:
            edit_btn = QPushButton("Edit Trade Values")
            edit_btn.clicked.connect(lambda: (dialog.accept(), self.edit_trade_values(self._mod_trade_table())))
            row.addWidget(edit_btn)
        row.addStretch(1)
        row.addWidget(buttons)
        layout.addLayout(row)

        def on_reveal():
            try:
                metafile = core.read_mod_metafile(self.active_mod)
                package = self.active_mod / (metafile.get("package_folder") or "")
                target = package / (entries[0][0].lstrip("/") + ".uasset")
                folder = target.parent if target.is_file() else package
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
            except (ValueError, OSError):
                pass

        reveal_btn.clicked.connect(on_reveal)
        dialog.exec()

    def _mod_trade_table(self) -> Path | None:
        if self.active_mod is None:
            return None
        try:
            metafile = core.read_mod_metafile(self.active_mod)
            package_name = metafile.get("package_folder") or ""
        except (ValueError, OSError):
            return None
        if not package_name:
            return None
        package = self.active_mod / package_name
        table = package / "Astro" / "Content" / "Globals" / (
            core.TRADE_VALUE_TABLE_LEAF + ".uasset")
        if table.is_file():
            return table
        legacy = package / "Game" / "Globals" / (
            core.TRADE_VALUE_TABLE_LEAF + ".uasset")
        if legacy.is_file():
            try:
                table.parent.mkdir(parents=True, exist_ok=True)
                for sibling in legacy.parent.glob(legacy.stem + ".*"):
                    if sibling.is_file() and not sibling.is_symlink():
                        sibling.rename(table.parent / sibling.name)
                try:
                    legacy.parent.rmdir()
                    legacy.parent.parent.rmdir()
                except OSError:
                    pass
            except OSError:
                return legacy
            return table if table.is_file() else None
        return None

    def edit_trade_platform(self) -> None:
        if self.active_mod is None:
            return
        table = self._mod_trade_table()
        if table is not None:
            self._refresh_workspace()
            self.edit_trade_values(table)
            return
        try:
            extracted = core.get_extracted_game_path()
        except OSError:
            extracted = None
        if extracted is None or not extracted.is_dir():
            QMessageBox.warning(self, "Game Files Missing",
                                "Extracted game files were not found in local/. Run the installer first.")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            game_rel = core.find_trade_value_table()
        except OSError as exc:
            QMessageBox.critical(self, "Could Not Index Game Files", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        if game_rel is None:
            QMessageBox.warning(self, "Trade Platform Not Found",
                                "No Trade Platform recipe table was found in the extracted game files.")
            return
        try:
            game_table = (extracted / Path(game_rel)).resolve()
        except OSError as exc:
            QMessageBox.critical(self, "Could Not Open Recipe Table", str(exc))
            return
        self.edit_trade_values(game_table, stage_into_mod=self.active_mod)

    def edit_trade_values(self, table_path: str | Path,
                          stage_into_mod: str | Path | None = None) -> None:
        source_table = Path(table_path)
        try:
            sections = core.read_trade_sections(source_table)
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Read Trade Values", str(exc))
            return
        if not sections:
            QMessageBox.critical(self, "Could Not Read Trade Values",
                                  "No trade sections found in this file.")
            return

        # Edit a throwaway copy so Cancel leaves the mod untouched. The copy
        # is written into the workspace only when Save succeeds.
        work_dir: Path | None = None
        if self.active_mod is not None:
            try:
                work_dir = Path(tempfile.mkdtemp(prefix="aoy-trade-edit-"))
                for sibling in source_table.parent.glob(source_table.stem + ".*"):
                    if sibling.is_file() and not sibling.is_symlink():
                        shutil.copy2(sibling, work_dir / sibling.name)
            except OSError as exc:
                if work_dir is not None:
                    shutil.rmtree(work_dir, ignore_errors=True)
                QMessageBox.critical(self, "Could Not Open Trade Table", str(exc))
                return
        table = (work_dir / source_table.name if work_dir is not None
                 else source_table)

        custom_items = core.custom_item_outputs(self.active_mod)

        def enrich(secs: list[dict]) -> list[dict]:
            names = core.trade_display_names(table)
            names.update((item["it_ref"], item["display_name"])
                         for item in custom_items)
            for section in secs:
                section["display_label"] = (
                    names.get(section.get("key_path") or "")
                    or section["label"])
                for trade_row in section["rows"]:
                    trade_row["display_name"] = (
                        names.get(trade_row.get("path") or "")
                        or trade_row["display"])
            return secs

        sections = enrich(sections)

        def decompose(value: float) -> tuple[int, int]:
            best = (0, 1)
            best_err = abs(value)
            for ratio_in in range(0, 100):
                for ratio_out in range(1, 100):
                    err = abs(ratio_in / ratio_out - value)
                    if err < best_err - 1e-9 or (
                            abs(err - best_err) <= 1e-9
                            and ratio_in + ratio_out < best[0] + best[1]):
                        best = (ratio_in, ratio_out)
                        best_err = err
            return best

        def frac_text(ratio_in: int, ratio_out: int) -> str:
            return f"{ratio_in / ratio_out:.4f}".rstrip("0").rstrip(".")

        live_sections = list(sections)
        default_section = next(
            (sec for sec in live_sections if sec["label"] == "Fault Finder"),
            live_sections[-1])

        state = {"key": default_section["key_ref"], "index": 0}
        edits: dict[str, float] = {}
        structure_changed = {"value": False}
        compat_mode = bool(self.active_mod is not None
                           and self._compat_enabled("trade"))

        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("Trade Platform Recipe")
        dialog.setMinimumSize(760, 540)
        layout = QVBoxLayout(dialog)
        if work_dir is not None:
            dialog.finished.connect(
                lambda _result=0, path=work_dir:
                shutil.rmtree(path, ignore_errors=True))

        # Top row: one button per section.
        top_scroll = QScrollArea()
        top_scroll.setWidgetResizable(True)
        top_scroll.setFixedHeight(58)
        top_scroll.setFrameShape(QFrame.NoFrame)
        top_host = QWidget()
        top_row = QHBoxLayout(top_host)
        top_row.setContentsMargins(8, 8, 8, 8)
        top_row.setSpacing(8)
        top_scroll.setWidget(top_host)
        layout.addWidget(top_scroll)
        if compat_mode:
            compat_note = QLabel(
                "Compatibility Mode is on: value edits only. Turn it off by "
                "right-clicking the Trade Platform tile to add, delete, or "
                "reorder categories and trades.")
            compat_note.setObjectName("warning")
            compat_note.setWordWrap(True)
            layout.addWidget(compat_note)

        # Game-style carousels: a vertical row picker on the left and a
        # horizontal item picker below, framing the selected trade row.
        screen = QWidget()
        screen_row = QHBoxLayout(screen)
        screen_row.setContentsMargins(0, 0, 0, 0)
        screen_row.setSpacing(6)

        row_scroll = QScrollArea()
        row_scroll.setObjectName("rowbar")
        row_scroll.setWidgetResizable(True)
        row_scroll.setFrameShape(QFrame.NoFrame)
        row_scroll.setFixedWidth(28)
        row_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        row_host = QWidget()
        row_bar = QVBoxLayout(row_host)
        row_bar.setContentsMargins(2, 2, 2, 2)
        row_bar.setSpacing(4)
        row_scroll.setWidget(row_host)
        screen_row.addWidget(row_scroll)

        right = QWidget()
        right_col = QVBoxLayout(right)
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(4)
        detail_host = QWidget()
        detail_col = QVBoxLayout(detail_host)
        detail_col.setContentsMargins(12, 8, 12, 8)
        right_col.addWidget(detail_host, 1)

        col_scroll = QScrollArea()
        col_scroll.setObjectName("colbar")
        col_scroll.setWidgetResizable(True)
        col_scroll.setFrameShape(QFrame.NoFrame)
        col_scroll.setFixedHeight(30)
        col_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        col_host = QWidget()
        col_bar = QHBoxLayout(col_host)
        col_bar.setContentsMargins(2, 2, 2, 2)
        col_bar.setSpacing(6)
        col_scroll.setWidget(col_host)
        right_col.addWidget(col_scroll)

        screen_row.addWidget(right, 1)
        layout.addWidget(screen, 1)

        def clear(layout_) -> None:
            while layout_.count():
                entry = layout_.takeAt(0)
                widget = entry.widget()
                if widget is not None:
                    widget.hide()
                    widget.deleteLater()
                    continue
                sub = entry.layout()
                if sub is not None:
                    clear(sub)
                    sub.deleteLater()

        def current_section() -> dict:
            for sec in live_sections:
                if sec["key_ref"] == state["key"]:
                    return sec
            return live_sections[0]

        def select_section(key_ref: int) -> None:
            state["key"] = key_ref
            state["index"] = 0
            refresh()

        def select_row(index: int) -> None:
            state["index"] = index
            refresh()

        def grouped_rows() -> list[dict]:
            rows = current_section()["rows"]
            groups = []
            for start in range(0, len(rows), MARKER_COLUMNS):
                chunk = rows[start:start + MARKER_COLUMNS]
                groups.append({
                    "key": start // MARKER_COLUMNS,
                    "label": f"Rows {start + 1}\u2013{start + len(chunk)}",
                    "entries": [(start + i, row) for i, row in enumerate(chunk)],
                })
            return groups

        def selected_position(groups: list[dict]) -> tuple[int, int]:
            for gp, group in enumerate(groups):
                for cp, (flat, _row) in enumerate(group["entries"]):
                    if flat == state["index"]:
                        return gp, cp
            return (0, 0) if groups else (-1, -1)

        def select_page(page: int) -> None:
            groups = grouped_rows()
            if not groups:
                return
            page = min(max(page, 0), len(groups) - 1)
            _gp, col = selected_position(groups)
            entries = groups[page]["entries"]
            state["index"] = entries[min(col, len(entries) - 1)][0]
            refresh()

        def move_section(source: int, target: int) -> None:
            if 0 <= source < len(live_sections) and 0 <= target < len(live_sections) \
                    and source != target:
                live_sections.insert(target, live_sections.pop(source))
            refresh()

        def move_row(source: int, target: int) -> None:
            rows = current_section()["rows"]
            if 0 <= source < len(rows) and 0 <= target < len(rows) and source != target:
                rows.insert(target, rows.pop(source))
                state["index"] = target
            refresh()

        def refresh() -> None:
            section = current_section()
            state["key"] = section["key_ref"]
            rows = section["rows"]
            if rows:
                state["index"] = min(max(state["index"], 0), len(rows) - 1)
            else:
                state["index"] = 0

            # Top row: one button per section (drag to reorder).
            clear(top_row)
            for index, sec in enumerate(live_sections):
                button = ReorderButton(index, move_section, draggable=not compat_mode,
                                       kind="section")
                button.setText(sec.get("display_label") or sec["label"])
                button.setCheckable(True)
                button.setObjectName("navbtn")
                button.setChecked(sec["key_ref"] == state["key"])
                button.clicked.connect(
                    lambda _c=False, key=sec["key_ref"]: select_section(key))
                top_row.addWidget(button)
            top_row.addStretch(1)

            # Vertical carousel: one dot per page of trade rows.
            groups = grouped_rows()
            gp, col = selected_position(groups)
            clear(row_bar)
            row_bar.addStretch(1)
            for page, group in enumerate(groups):
                entries = group["entries"]
                target = entries[min(col, len(entries) - 1)][0] if entries else 0
                marker = ReorderButton(target, move_row, draggable=False)
                marker.setCheckable(True)
                marker.setFixedSize(18, 18)
                marker.setObjectName("pip")
                marker.setChecked(page == gp)
                marker.setToolTip(group["label"])
                marker.clicked.connect(lambda _c=False, p=page: select_page(p))
                row_bar.addWidget(marker, 0, Qt.AlignHCenter)
                row_bar.addStretch(1)

            # Horizontal carousel: one dot per trade row in the selected page.
            clear(col_bar)
            col_bar.addStretch(1)
            if groups:
                for flat, row in groups[gp]["entries"]:
                    marker = ReorderButton(flat, move_row, draggable=not compat_mode)
                    marker.setCheckable(True)
                    marker.setFixedSize(18, 18)
                    marker.setObjectName("pip")
                    marker.setToolTip(row.get("display_name")
                                      or row.get("leaf") or row["display"])
                    marker.setChecked(flat == state["index"])
                    marker.clicked.connect(lambda _c=False, i=flat: select_row(i))
                    col_bar.addWidget(marker)
            col_bar.addStretch(1)

            # Main area: the selected trade row.
            clear(detail_col)
            header_text = (f"{section.get('display_label') or section['label']} "
                           f"\u2014 {len(rows)} trade value(s)")
            if groups:
                header_text += f" \u00b7 {groups[gp]['label']}"
            header = QLabel(header_text)
            header.setObjectName("detailHint")
            detail_col.addWidget(header)
            hint = theme.Explanation(
                "Drag the top buttons to move categories; "
                "drag the bottom dots to reorder trades.")
            detail_col.addWidget(hint)
            warning = QLabel("This mod overrides the shared trade table. "
                             "Another trade mod can override it, or vice versa.")
            warning.setObjectName("warning")
            warning.setWordWrap(True)
            detail_col.addWidget(warning)
            if not rows:
                empty = QLabel("No trades in this category yet. Use + Add Trade.")
                empty.setObjectName("detailHint")
                empty.setWordWrap(True)
                detail_col.addWidget(empty)
            if rows:
                row = rows[state["index"]]
                title = QLabel(row.get("display_name") or row["display"])
                title.setObjectName("detailTitle")
                title.setWordWrap(True)
                title.setToolTip(row.get("display_name")
                                 or row.get("leaf") or row["display"])
                detail_col.addWidget(title)
                value = edits.get(row["key"], float(row["value"]))
                start_in, start_out = decompose(value)
                form_row = QHBoxLayout()
                form_row.addWidget(QLabel("Input:"))
                in_spin = QSpinBox()
                in_spin.setRange(0, 99)
                in_spin.setValue(start_in)
                form_row.addWidget(in_spin)
                form_row.addWidget(QLabel("Gets:"))
                out_spin = QSpinBox()
                out_spin.setRange(1, 99)
                out_spin.setValue(start_out)
                form_row.addWidget(out_spin)
                form_row.addWidget(QLabel("Value:"))
                value_label = QLabel(frac_text(start_in, start_out))
                form_row.addWidget(value_label)
                form_row.addStretch(1)
                detail_col.addLayout(form_row)

                def update(_value=None, row=row, in_spin=in_spin,
                           out_spin=out_spin, value_label=value_label) -> None:
                    out_v = out_spin.value()
                    if out_v <= 0:
                        return
                    ratio = in_spin.value() / out_v
                    if abs(ratio - float(row["value"])) <= 1e-9:
                        edits.pop(row["key"], None)
                    else:
                        edits[row["key"]] = ratio
                    value_label.setText(frac_text(in_spin.value(), out_v))

                in_spin.valueChanged.connect(update)
                out_spin.valueChanged.connect(update)

            current_row = rows[state["index"]] if rows else None
            actions = QHBoxLayout()
            add_one = QPushButton("+ Add Trade")
            add_one.setObjectName("rowbtn")
            add_one.setEnabled(not compat_mode)
            add_one.setToolTip("Turn off Compatibility Mode to add a trade.")
            add_one.clicked.connect(
                lambda _c=False, k=section["key_ref"]: add_trade(k))
            actions.addWidget(add_one)
            add_all = QPushButton("+ Add All Resources")
            add_all.setObjectName("rowbtn")
            add_all.setEnabled(not compat_mode)
            add_all.setToolTip("Turn off Compatibility Mode to add resources.")
            add_all.clicked.connect(
                lambda _c=False, k=section["key_ref"]: add_all_resources(k))
            actions.addWidget(add_all)
            del_trade = QPushButton("- Delete Trade")
            del_trade.setObjectName("rowbtn")
            del_trade.setEnabled(current_row is not None and not compat_mode)
            del_trade.clicked.connect(
                lambda _c=False, k=section["key_ref"], r=current_row: delete_trade(k, r))
            actions.addWidget(del_trade)
            actions.addSpacing(12)
            new_cat = QPushButton("+ New Category")
            new_cat.setObjectName("rowbtn")
            new_cat.setEnabled(not compat_mode)
            new_cat.setToolTip("Turn off Compatibility Mode to add a category.")
            new_cat.clicked.connect(add_category)
            actions.addWidget(new_cat)
            del_cat = QPushButton("- Delete Category")
            del_cat.setObjectName("rowbtn")
            del_cat.setEnabled(len(live_sections) > 1 and not compat_mode)
            del_cat.clicked.connect(
                lambda _c=False, k=section["key_ref"]: delete_category(k))
            actions.addWidget(del_cat)
            actions.addSpacing(12)
            help_btn = QPushButton("Help")
            help_btn.setObjectName("rowbtn")
            help_btn.clicked.connect(lambda: self.show_help(dialog))
            actions.addWidget(help_btn)
            actions.addStretch(1)
            detail_col.addLayout(actions)
            detail_col.addStretch(1)

        def reload_sections(select_key: int | None = None,
                            select_index: int = 0) -> None:
            nonlocal live_sections
            try:
                live_sections = enrich(core.read_trade_sections(table))
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Read Trade Values", str(exc))
                return
            keys_now = [s["key_ref"] for s in live_sections]
            pick = select_key if select_key in keys_now else (
                state["key"] if state["key"] in keys_now else keys_now[0])
            state["key"] = pick
            state["index"] = max(0, select_index)
            refresh()

        def stage_target() -> Path:
            return table

        def commit_table() -> str | None:
            if self.active_mod is None:
                return None
            game_rel = core.find_trade_value_table()
            if game_rel is None:
                raise ValueError("Trade table not found in the extracted game files.")
            core.stage_game_asset(self.active_mod, game_rel)
            destination = core.mod_game_asset(self.active_mod, game_rel)
            destination.parent.mkdir(parents=True, exist_ok=True)
            for sibling in table.parent.glob(table.stem + ".*"):
                if not sibling.is_file() or sibling.is_symlink():
                    continue
                target = destination.parent / sibling.name
                if target.resolve() != sibling.resolve():
                    shutil.copy2(sibling, target)
            return game_rel

        def section_display(sec: dict) -> str:
            return sec.get("display_label") or sec.get("label") or "?"

        def section_position(key_ref: int) -> tuple[list, int | None]:
            current = enrich(core.read_trade_sections(table))
            for pos, sec in enumerate(current):
                if sec["key_ref"] == key_ref:
                    return current, pos
            return current, None

        resource_catalog: list[dict] | None = None

        def add_all_resources(key_ref: int) -> None:
            nonlocal resource_catalog
            if resource_catalog is None:
                try:
                    resource_catalog = loading.run(
                        dialog, "Loading resources...",
                        core.resource_trade_items)
                except (ValueError, OSError) as exc:
                    QMessageBox.critical(dialog, "Could Not Read Items", str(exc))
                    return
            if not resource_catalog:
                QMessageBox.information(dialog, "Add Resources",
                                        "No resource items were found in the game files.")
                return
            try:
                current, pos = section_position(key_ref)
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Read Trade Values", str(exc))
                return
            if pos is None:
                return
            display = section_display(current[pos])
            existing = {(row.get("leaf") or "").casefold() for row in current[pos]["rows"]}
            pending = [entry for entry in resource_catalog
                       if entry["name"].casefold() not in existing]
            if not pending:
                QMessageBox.information(dialog, "Add Resources",
                                        f"Every resource item is already in {display}.")
                return
            if QMessageBox.question(
                    dialog, "Add Resources",
                    f"Add {len(pending)} resource item(s) to {display}?\n\n"
                    "Values follow the game's scrap balance (2x scrap value)."
            ) != QMessageBox.Yes:
                return
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                target = stage_target()
                core.add_trade_rows_bulk(target, pos, pending)
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Add Resources", str(exc))
                return
            finally:
                QApplication.restoreOverrideCursor()
            structure_changed["value"] = True
            self._refresh_workspace()
            reload_sections(key_ref)
            QMessageBox.information(dialog, "Add Resources",
                                    f"Added {len(pending)} resource item(s) to {display}.")

        def add_trade(key_ref: int) -> None:
            nonlocal resource_catalog
            try:
                current, pos = section_position(key_ref)
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Read Trade Values", str(exc))
                return
            if pos is None:
                return
            display = section_display(current[pos])
            owned = {row["ref"] for row in current[pos]["rows"]}
            section_names = {(row.get("leaf") or row["display"]).casefold()
                             for row in current[pos]["rows"]}
            candidates: list[tuple[str, int | None, str | None, str]] = []
            seen: set[str] = set()
            for sec in current:
                for row in sec["rows"]:
                    if row["ref"] in owned:
                        continue
                    key = (row.get("leaf") or row["display"]).casefold()
                    if key in seen:
                        continue
                    seen.add(key)
                    candidates.append((row.get("display_name") or row["display"],
                                       row["ref"], None,
                                       row.get("leaf") or row["display"]))
            if resource_catalog is None:
                try:
                    resource_catalog = loading.run(
                        dialog, "Loading resources...",
                        core.resource_trade_items)
                except (ValueError, OSError):
                    resource_catalog = []
            for entry in custom_items + resource_catalog:
                key = entry["name"].casefold()
                if key in seen or key in section_names:
                    continue
                seen.add(key)
                candidates.append((entry.get("display_name")
                                   or core.pretty_item_name(entry["name"]),
                                   None, entry["path"], entry["name"]))
            if not candidates:
                QMessageBox.information(dialog, "Add Trade",
                                        "Every known item is already in this section.")
                return
            form = QDialog(dialog)
            form.setWindowTitle(f"Add Trade \u2014 {display}")
            form.setMinimumWidth(340)
            form_layout = QFormLayout(form)
            picker = QComboBox()
            for display, ref, path, internal in sorted(
                    candidates, key=lambda c: c[0].casefold()):
                picker.addItem(display, (ref, path, internal))
            form_layout.addRow("Item:", picker)
            form_in = QSpinBox()
            form_in.setRange(0, 99)
            form_in.setValue(1)
            form_layout.addRow("Input:", form_in)
            form_out = QSpinBox()
            form_out.setRange(1, 99)
            form_out.setValue(1)
            form_layout.addRow("Gets:", form_out)
            form_buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            form_layout.addRow(form_buttons)
            form_buttons.accepted.connect(form.accept)
            form_buttons.rejected.connect(form.reject)
            if form.exec() != QDialog.Accepted:
                return
            ref, path, internal_name = picker.currentData()
            value = form_in.value() / form_out.value()
            try:
                target = stage_target()
                if ref is not None:
                    core.add_trade_row(target, pos, ref, value)
                else:
                    core.add_trade_rows_bulk(target, pos, [{
                        "name": internal_name, "path": path, "value": value}])
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Add Trade", str(exc))
                return
            structure_changed["value"] = True
            self._refresh_workspace()
            reload_sections(key_ref)

        def delete_trade(key_ref: int, row: dict | None) -> None:
            if row is None:
                return
            try:
                target = stage_target()
                current, pos = section_position(key_ref)
                if pos is None:
                    return
                display = section_display(current[pos])
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Read Trade Values", str(exc))
                return
            if QMessageBox.question(
                    dialog, "Delete Trade",
                    f"Remove {row.get('display_name') or row['display']} from {display}?") != QMessageBox.Yes:
                return
            try:
                sections = core.remove_trade_row(target, pos, row["ref"])
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Delete Trade", str(exc))
                return
            new_index = max(0, state["index"] - 1)
            for sec in sections:
                if sec["key_ref"] == key_ref:
                    new_index = min(new_index, max(0, sec["count"] - 1))
                    break
            structure_changed["value"] = True
            self._refresh_workspace()
            reload_sections(key_ref, new_index)

        def add_category() -> None:
            nonlocal resource_catalog
            try:
                target = stage_target()
                current = enrich(core.read_trade_sections(target))
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Read Trade Values", str(exc))
                return
            existing_labels = {sec["label"].casefold() for sec in current}
            candidates: list[tuple[str, int | None, str | None]] = []
            seen: set[str] = set()
            for sec in current:
                for row in sec["rows"]:
                    key = (row.get("leaf") or row["display"]).casefold()
                    if key in seen:
                        continue
                    seen.add(key)
                    candidates.append((row.get("display_name") or row["display"],
                                       row["ref"], None))
            if resource_catalog is None:
                try:
                    resource_catalog = loading.run(
                        dialog, "Loading resources...",
                        core.resource_trade_items)
                except (ValueError, OSError):
                    resource_catalog = []
            for entry in resource_catalog:
                key = entry["name"].casefold()
                if key in seen or key in existing_labels:
                    continue
                seen.add(key)
                candidates.append((entry.get("display_name")
                                   or core.pretty_item_name(entry["name"]),
                                   None, entry["path"]))
            if not candidates:
                QMessageBox.information(
                    dialog, "New Category",
                    "No unused items are available as a category key.")
                return
            form = QDialog(dialog)
            form.setWindowTitle("New Trade Category")
            form.setMinimumWidth(340)
            form_layout = QFormLayout(form)
            picker = QComboBox()
            for display, ref, path in sorted(candidates,
                                             key=lambda c: c[0].casefold()):
                picker.addItem(display, (ref, path))
            form_layout.addRow("Category item:", picker)
            form_buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            form_layout.addRow(form_buttons)
            form_buttons.accepted.connect(form.accept)
            form_buttons.rejected.connect(form.reject)
            if form.exec() != QDialog.Accepted:
                return
            ref, path = picker.currentData()
            try:
                sections = core.add_trade_section(
                    target, ref if ref is not None else path)
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Add Category", str(exc))
                return
            structure_changed["value"] = True
            self._refresh_workspace()
            if sections:
                reload_sections(sections[-1]["key_ref"])

        def delete_category(key_ref: int) -> None:
            try:
                target = stage_target()
                current, pos = section_position(key_ref)
                if pos is None:
                    return
                count = len(current[pos]["rows"])
                display = section_display(current[pos])
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Read Trade Values", str(exc))
                return
            if QMessageBox.question(
                    dialog, "Delete Category",
                    f"Delete {display} and its {count} trade(s)?") != QMessageBox.Yes:
                return
            try:
                core.remove_trade_section(target, pos)
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Delete Category", str(exc))
                return
            structure_changed["value"] = True
            self._refresh_workspace()
            reload_sections()

        def on_export_preset() -> None:
            path, _ = QFileDialog.getSaveFileName(dialog, "Export Trade Balance Preset",
                                                  "trade_preset.json", "JSON Files (*.json)")
            if not path:
                return
            try:
                preset = core.export_trade_preset(table)
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(preset, fh, indent=2, ensure_ascii=False)
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Export Preset", str(exc))
                return
            QMessageBox.information(dialog, "Export Preset",
                                    f"Saved preset '{preset['name']}' with "
                                    f"{len(preset['sections'])} section(s).")

        def on_import_preset() -> None:
            path, _ = QFileDialog.getOpenFileName(dialog, "Import Trade Balance Preset",
                                                  "", "JSON Files (*.json)")
            if not path:
                return
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    preset = json.load(fh)
            except (OSError, ValueError) as exc:
                QMessageBox.critical(dialog, "Could Not Load Preset", str(exc))
                return
            try:
                target = stage_target()
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Stage Trade Table", str(exc))
                return
            try:
                core.import_trade_preset(target, preset)
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Import Preset", str(exc))
                return
            structure_changed["value"] = True
            self._refresh_workspace()
            QMessageBox.information(dialog, "Import Preset",
                                    f"Applied preset '{preset.get('name', '')}' to the current table.")
            reload_sections()

        preset_row = QHBoxLayout()
        export_btn = QPushButton("Export Preset...")
        import_btn = QPushButton("Import Preset...")
        export_btn.clicked.connect(on_export_preset)
        import_btn.clicked.connect(on_import_preset)
        import_btn.setEnabled(not compat_mode)
        if compat_mode:
            import_btn.setToolTip(
                "Turn off Compatibility Mode to import a structural preset.")
        preset_row.addWidget(export_btn)
        preset_row.addWidget(import_btn)
        preset_row.addStretch(1)

        try:
            saved_trade = bool(core.read_workspace_editors(
                self.active_mod).get("trade")) if self.active_mod else False
        except (ValueError, OSError):
            saved_trade = False
        revert_btn = QPushButton("Revert Changes")
        revert_btn.setObjectName("rowbtn")
        revert_btn.setEnabled(saved_trade)
        revert_btn.setToolTip(
            "Remove this mod's saved trade table and go back to the game's values.")
        preset_row.addWidget(revert_btn)
        layout.addLayout(preset_row)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)

        reopen_trade = {"value": False}

        def on_revert() -> None:
            if self.active_mod is None:
                return
            if QMessageBox.question(
                    dialog, "Revert Trade Changes",
                    "Remove the trade table this mod saved and go back to the "
                    "game's trade values?\n\nThis cannot be undone.") != QMessageBox.Yes:
                return
            try:
                removed = core.revert_workspace_editor(self.active_mod, "trade")
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Revert Trade Changes", str(exc))
                return
            self._refresh_workspace()
            QMessageBox.information(
                dialog, "Trade Changes Reverted",
                f"Removed {len(removed)} staged trade file(s). "
                "The editor will reopen with the game's values.")
            reopen_trade["value"] = True
            dialog.accept()

        revert_btn.clicked.connect(on_revert)

        def on_save() -> None:
            try:
                current = enrich(core.read_trade_sections(table))
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Read Trade Values", str(exc))
                return
            desired = [(sec["key_ref"], [row["ref"] for row in sec["rows"]])
                       for sec in live_sections]
            actual = [(sec["key_ref"], [row["ref"] for row in sec["rows"]])
                      for sec in current]
            order_changed = desired != actual
            if (not edits and not order_changed
                    and not structure_changed["value"]):
                dialog.accept()
                return
            if compat_mode and (order_changed or structure_changed["value"]):
                QMessageBox.warning(
                    dialog, "Compatibility Mode",
                    "Compatibility Mode only allows trade value changes. "
                    "Turn it off by right-clicking the Trade Platform tile "
                    "before adding, deleting, or reordering.")
                return
            self._backup_before_save("Trade Platform")
            try:
                target = stage_target()
                if edits:
                    core.write_trade_values(target, dict(edits))
                if order_changed:
                    core.set_trade_order(target, live_sections)
                rel = commit_table()
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Save Trade Values", str(exc))
                return
            if self.active_mod is not None and rel:
                try:
                    core.mark_workspace_editor(self.active_mod, "trade", [rel])
                except (ValueError, OSError):
                    pass
            self._refresh_workspace()
            saved = []
            if edits:
                saved.append(f"{len(edits)} trade value(s)")
            if order_changed:
                saved.append("section/row order")
            if structure_changed["value"]:
                saved.append("category/trade list")
            QMessageBox.information(dialog, "Trade Values",
                                    "Saved " + " and ".join(saved) + ".")
            dialog.accept()

        buttons.accepted.connect(on_save)
        buttons.rejected.connect(dialog.reject)
        refresh()
        dialog.exec()
        if work_dir is not None:
            shutil.rmtree(work_dir, ignore_errors=True)
        if reopen_trade["value"]:
            self.edit_trade_platform()

    def _confirm_replace_recipe(self, parent, item_name: str,
                                labels: list[str]) -> bool:
        """Block adding a second recipe and offer to clear the existing one.

        Returns True only when the user chooses to remove the original recipe
        and enter a new one in the current editor.
        """
        dialog = QDialog(parent if parent is not None else self)
        dialog.setWindowTitle("Item Already Has a Recipe")
        dialog.setMinimumWidth(540)
        layout = QVBoxLayout(dialog)
        heading = QLabel("Item Already Has a Construction Recipe")
        heading.setObjectName("detailTitle")
        layout.addWidget(heading)
        used = f" used by {', '.join(labels)}" if labels else ""
        body = QLabel(
            f"<b>{item_name}</b> already has a construction recipe{used}."
            "<br><br>An item can only have one active construction recipe, so "
            "AOY will not add a second one.<br><br>"
            "Choose <b>Remove Original Recipe and Replace</b> to clear the "
            "existing ingredients, then enter the new recipe in this editor. "
            "The recipe is shared, so this changes it everywhere it is used.")
        body.setWordWrap(True)
        body.setTextFormat(Qt.RichText)
        layout.addWidget(body)
        buttons = QDialogButtonBox()
        replace = buttons.addButton(
            "Remove Original Recipe and Replace",
            QDialogButtonBox.DestructiveRole)
        cancel = buttons.addButton("Cancel", QDialogButtonBox.RejectRole)
        replace.clicked.connect(dialog.accept)
        cancel.clicked.connect(dialog.reject)
        cancel.setDefault(True)
        layout.addWidget(buttons)
        return dialog.exec() == QDialog.Accepted

    def edit_gamerules(self) -> None:
        if self.active_mod is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Gamerule Editor")
        dialog.setMinimumSize(620, 480)
        layout = QVBoxLayout(dialog)
        title = QLabel("Gamerule Editor")
        title.setObjectName("title")
        layout.addWidget(title)
        hint = theme.Explanation(
            "Click a rule to change it. Normal means the game's own setting.")
        layout.addWidget(hint)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        holder = QWidget()
        grid = QGridLayout(holder)
        scroll.setWidget(holder)
        layout.addWidget(scroll, 1)

        def refresh_tiles() -> None:
            while grid.count():
                item = grid.takeAt(0)
                if item.widget() is not None:
                    item.widget().deleteLater()
            columns = 3
            values = gamerules.describe_all(self.active_mod)
            for index, (entry, shown) in enumerate(
                    zip(gamerules.GAMERULES, values)):
                button = QPushButton(f'{entry["label"]}\n{shown}')
                button.setObjectName("module")
                button.setMinimumSize(150, 90)
                button.setToolTip(entry["help"])
                button.clicked.connect(
                    lambda _checked=False, e=entry: edit_rule(e))
                grid.addWidget(button, index // columns, index % columns)
            grid.setRowStretch((len(gamerules.GAMERULES) + columns - 1)
                               // columns, 1)

        def edit_rule(entry: dict) -> None:
            form = QDialog(dialog)
            form.setWindowTitle(entry["label"])
            form.setMinimumWidth(380)
            form_layout = QVBoxLayout(form)
            info = theme.Explanation(entry.get("help") or "")
            form_layout.addWidget(info)
            row = QHBoxLayout()
            if entry["kind"] == "float":
                control = QDoubleSpinBox()
                control.setRange(0.01, 100.0)
                control.setDecimals(2)
                control.setSingleStep(0.25)
                control.setSuffix("x normal")
                control.setValue(
                    gamerules.times_normal(self.active_mod, entry["id"]))
            elif entry["kind"] == "bool":
                control = QCheckBox("On")
                control.setChecked(bool(
                    gamerules.read_gamerule(self.active_mod, entry["id"])))
            else:
                control = QSpinBox()
                control.setRange(int(entry["min"]), int(entry["max"]))
                current = gamerules.read_gamerule(self.active_mod, entry["id"])
                control.setValue(int(current if current is not None
                                     else entry["min"]))
            row.addWidget(control, 1)
            normal_button = QPushButton("Back to Normal")
            row.addWidget(normal_button)
            form_layout.addLayout(row)
            buttons = QDialogButtonBox(
                QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            form_layout.addWidget(buttons)
            buttons.accepted.connect(form.accept)
            buttons.rejected.connect(form.reject)
            reset = []
            normal_button.clicked.connect(
                lambda: (reset.append(True), form.accept()))
            if form.exec() != QDialog.Accepted:
                return
            try:
                if reset:
                    touched = gamerules.reset_gamerule(
                        self.active_mod, entry["id"])
                elif entry["kind"] == "float":
                    touched = gamerules.set_gamerule_times(
                        self.active_mod, entry["id"], control.value())
                else:
                    touched = gamerules.set_gamerule(
                        self.active_mod, entry["id"],
                        control.isChecked() if entry["kind"] == "bool"
                        else control.value())
                core.mark_workspace_editor(self.active_mod, "gamerules", touched)
            except (ValueError, OSError) as exc:
                QMessageBox.critical(form, "Could not save gamerule", str(exc))
                return
            refresh_tiles()
            self._refresh_workspace()

        refresh_tiles()
        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_button = QPushButton("Close")
        close_button.clicked.connect(dialog.accept)
        close_row.addWidget(close_button)
        layout.addLayout(close_row)
        dialog.exec()

    def edit_printer_recipes(self) -> None:
        if self.active_mod is None:
            return
        try:
            extracted = core.get_extracted_game_path()
        except OSError:
            extracted = None
        if extracted is None or not extracted.is_dir():
            QMessageBox.warning(
                self, "Game Files Missing",
                "Extracted game files were not found in local/. Run the installer first.")
            return

        printers = list(core.PRINTER_TARGETS)
        try:
            saved_order = json.loads(self.settings.value("printerOrder", "", type=str) or "null")
        except (ValueError, TypeError):
            saved_order = None
        if isinstance(saved_order, list) and set(saved_order) == set(printers):
            printers = saved_order
        compat_mode = self._compat_enabled("printers")

        try:
            prep = loading.run(
                self, "Loading printer recipes...",
                lambda: core.printer_editor_prep(self.active_mod, printers,
                                                 compat_mode))
        except Exception as exc:
            QMessageBox.critical(self, "Could Not Read Printer Recipes",
                                 str(exc))
            return

        self._show_printer_editor(prep, list(printers))

    def _show_printer_editor(self, prep, printers) -> None:
        vanilla_refs = prep["vanilla_refs"]
        catalog = prep["catalog"]
        additions = prep["additions"]
        compat_mode = prep["compat_mode"]
        open_state = prep["open_state"]
        initial_refs = prep["initial_refs"]
        custom_refs = prep["custom_refs"]
        ingredient_names = prep["ingredient_names"]
        catalog_rows = prep.get("catalog_rows") or {}
        current_categories = {
            item_path: info.get("category")
            for item_path, info in catalog_rows.items()
            if isinstance(info, dict) and info.get("category")
        }
        recipe_edits: dict[tuple[str, str], list] = {}
        try:
            extracted = core.get_extracted_game_path()
        except OSError:
            extracted = None

        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("Printer Recipes")
        dialog.setMinimumSize(760, 540)
        layout = QVBoxLayout(dialog)
        if compat_mode:
            compat_note = QLabel(
                "Compatibility Mode is on: adding recipes keeps them in "
                "metadata.json instead of overwriting the vanilla printer "
                "asset. Removing or reordering items will ask before using "
                "the full printer asset.")
            compat_note.setObjectName("warning")
            compat_note.setWordWrap(True)
            layout.addWidget(compat_note)

        # Top row: one button per printer.
        top_scroll = QScrollArea()
        top_scroll.setWidgetResizable(True)
        top_scroll.setFixedHeight(58)
        top_scroll.setFrameShape(QFrame.NoFrame)
        top_host = QWidget()
        top_row = QHBoxLayout(top_host)
        top_row.setContentsMargins(8, 8, 8, 8)
        top_row.setSpacing(8)
        top_scroll.setWidget(top_host)
        layout.addWidget(top_scroll)

        # Game-style carousels: a vertical category picker on the left and a
        # horizontal item picker below, framing the selected recipe.
        screen = QWidget()
        screen_row = QHBoxLayout(screen)
        screen_row.setContentsMargins(0, 0, 0, 0)
        screen_row.setSpacing(6)

        row_scroll = QScrollArea()
        row_scroll.setObjectName("rowbar")
        row_scroll.setWidgetResizable(True)
        row_scroll.setFrameShape(QFrame.NoFrame)
        row_scroll.setFixedWidth(28)
        row_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        row_host = QWidget()
        row_bar = QVBoxLayout(row_host)
        row_bar.setContentsMargins(2, 2, 2, 2)
        row_bar.setSpacing(4)
        row_scroll.setWidget(row_host)
        screen_row.addWidget(row_scroll)

        right = QWidget()
        right_col = QVBoxLayout(right)
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(4)
        detail_host = QWidget()
        detail_col = QVBoxLayout(detail_host)
        detail_col.setContentsMargins(12, 8, 12, 8)
        right_col.addWidget(detail_host, 1)

        col_scroll = QScrollArea()
        col_scroll.setObjectName("colbar")
        col_scroll.setWidgetResizable(True)
        col_scroll.setFrameShape(QFrame.NoFrame)
        col_scroll.setFixedHeight(30)
        col_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        col_host = QWidget()
        col_bar = QHBoxLayout(col_host)
        col_bar.setContentsMargins(2, 2, 2, 2)
        col_bar.setSpacing(6)
        col_scroll.setWidget(col_host)
        right_col.addWidget(col_scroll)

        screen_row.addWidget(right, 1)
        layout.addWidget(screen, 1)

        state = {"printer": printers[0], "index": 0, "row_order": {},
                 "extra_rows": {}, "row_select": {}, "order_changed": set(), "moved": set()}

        def clear(layout) -> None:
            while layout.count():
                entry = layout.takeAt(0)
                widget = entry.widget()
                if widget is not None:
                    widget.hide()
                    widget.deleteLater()
                    continue
                sub = entry.layout()
                if sub is not None:
                    clear(sub)
                    sub.deleteLater()

        def grouped_recipes(printer: str) -> list[dict]:
            items = open_state[printer]
            groups: dict[str, dict] = {}
            appeared: list[str] = []
            for index, item in enumerate(items):
                key = item.get("catalog_row") or "other"
                group = groups.get(key)
                if group is None:
                    sequence = item.get("catalog_sequence")
                    group = {
                        "key": key,
                        "label": item.get("catalog_label") or "Other",
                        "first": index,
                        "category": item.get("catalog_category") or "",
                        "sequence": 10 ** 9 if sequence is None else int(sequence),
                        "base_package": item.get("catalog_base_package") or "",
                        "entries": [],
                    }
                    groups[key] = group
                    appeared.append(key)
                group["entries"].append((index, item))
            # Blank categories the user created stay visible until they add
            # or drag items into them.
            for key in state["extra_rows"].get(printer, []):
                if key in groups:
                    continue
                groups[key] = {
                    "key": key,
                    "label": "New Category",
                    "first": 10 ** 9,
                    "category": "",
                    "sequence": 10 ** 9,
                    "base_package": "",
                    "entries": [],
                    "blank": True,
                }
                appeared.append(key)
            # The game groups rows by catalog category and shows the printer's
            # own category first; within a category, rows follow the editor.
            if appeared:
                counts: dict[str, int] = {}
                for key in appeared:
                    category = groups[key]["category"]
                    counts[category] = counts.get(category, 0) + 1
                own = max(counts, key=counts.get)
                default_order = sorted(
                    appeared,
                    key=lambda k: (groups[k]["category"] != own,
                                   groups[k]["category"],
                                   groups[k]["sequence"],
                                   groups[k]["first"]))
            else:
                default_order = []
            saved = state["row_order"].get(printer)
            if saved is None:
                saved = default_order
            else:
                saved = [key for key in saved if key in groups] \
                    + [key for key in default_order if key not in saved]
            state["row_order"][printer] = saved
            return [groups[key] for key in saved]

        def move_row(source: int, target: int) -> None:
            printer = state["printer"]
            groups = grouped_recipes(printer)
            keys = [group["key"] for group in groups]
            if not (0 <= source < len(keys) and 0 <= target < len(keys)) \
                    or source == target:
                return
            # Only rows from the same catalog category can be reordered.
            if groups[source]["category"] != groups[target]["category"]:
                return
            keys.insert(target, keys.pop(source))
            state["row_order"][printer] = keys
            state["order_changed"].add(printer)
            state["moved"].add(printer)
            refresh()

        def selected_position(groups: list[dict]) -> tuple[int, int]:
            selected_key = state["row_select"].get(state["printer"])
            if selected_key:
                for gp, group in enumerate(groups):
                    if group["key"] == selected_key:
                        for cp, (flat, _item) in enumerate(group["entries"]):
                            if flat == state["index"]:
                                return gp, cp
                        return gp, 0
            for gp, group in enumerate(groups):
                for cp, (flat, _item) in enumerate(group["entries"]):
                    if flat == state["index"]:
                        return gp, cp
            return (0, 0) if groups else (-1, -1)

        def select_recipe_row(row: int) -> None:
            groups = grouped_recipes(state["printer"])
            if not groups:
                return
            row = min(max(row, 0), len(groups) - 1)
            state["row_select"][state["printer"]] = groups[row]["key"]
            _gp, col = selected_position(groups)
            entries = groups[row]["entries"]
            if entries:
                state["index"] = entries[min(col, len(entries) - 1)][0]
            refresh()

        def make_printer_button(name: str, index: int, on_move) -> QPushButton:
            button = ReorderButton(index, on_move, kind="printer")
            button.setText(name)
            button.setCheckable(True)
            button.setObjectName("navbtn")
            return button

        def select_printer(printer: str) -> None:
            state["printer"] = printer
            state["index"] = 0
            refresh()

        def select_recipe(index: int) -> None:
            state["index"] = index
            refresh()

        def real_row(group: dict) -> bool:
            """Whether the game has this category ("Other" is only AOY's)."""
            return bool(group["category"]
                        or str(group["key"]).startswith("__blank"))

        def side_target(groups: list, gp: int, col: int, step: int):
            """The recipe a Move Left or Right swaps with, or None."""
            if not groups or not real_row(groups[gp]):
                return None
            entries = groups[gp]["entries"]
            if 0 <= col + step < len(entries):
                return entries[col + step][0]
            return None

        def row_target(groups: list, gp: int, item: dict | None, step: int):
            """The category a Move Up or Down goes to, or None."""
            if item is None or not (real_row(groups[gp])
                                    or item.get("custom")):
                return None
            row = gp + step
            while 0 <= row < len(groups):
                if real_row(groups[row]):
                    return groups[row]
                row += step
            return None

        def put_in_row(entry: dict, group: dict) -> None:
            """Give a recipe the values of the last place in a category."""
            others = [other for _flat, other in group["entries"]]
            sample = others[0] if others else {
                "catalog_row": group["key"], "catalog_label": "New Category",
                "catalog_sequence": 10 ** 9}
            for key in ("catalog_row", "catalog_label", "catalog_category",
                        "catalog_base_package"):
                entry[key] = sample.get(key) or ""
            entry["catalog_sequence"] = sample.get("catalog_sequence") or 0
            entry["catalog_variation"] = max(
                [int(other.get("catalog_variation") or 0)
                 for other in others] or [-1]) + 1
            entry["catalog_moved"] = True

        def move_side(source: int, target: int) -> None:
            items = open_state[state["printer"]]
            items[source], items[target] = items[target], items[source]
            state["index"] = target
            state["order_changed"].add(state["printer"])
            state["moved"].add(state["printer"])
            refresh()

        def move_to_row(item: dict, group: dict) -> None:
            put_in_row(item, group)
            # The game keeps one category per item, so every printer that
            # makes it shows it in the new one.
            for name in printers:
                items = open_state[name]
                for index, entry in enumerate(items):
                    if entry.get("item_path") != item.get("item_path"):
                        continue
                    entry.update({key: value for key, value in item.items()
                                  if key.startswith("catalog_")})
                    items.append(items.pop(index))
                    break
            printer = state["printer"]
            state["index"] = len(open_state[printer]) - 1
            state["row_select"][printer] = group["key"]
            state["order_changed"].add(printer)
            state["moved"].add(printer)
            refresh()

        def move_printer(source: int, target: int) -> None:
            if 0 <= source < len(printers) and 0 <= target < len(printers) and source != target:
                printers.insert(target, printers.pop(source))
                try:
                    self.settings.setValue("printerOrder", json.dumps(printers))
                except Exception:
                    pass
            refresh()

        def refresh() -> None:
            printer = state["printer"]
            items = open_state[printer]
            if items:
                state["index"] = min(max(state["index"], 0), len(items) - 1)
            else:
                state["index"] = 0

            # Top row: a button per printer (drag to reorder).
            clear(top_row)
            for index, name in enumerate(printers):
                button = make_printer_button(name, index, move_printer)
                button.setChecked(name == printer)
                button.clicked.connect(lambda _c=False, n=name: select_printer(n))
                top_row.addWidget(button)
            top_row.addStretch(1)

            # Vertical carousel: one dot per catalog row (category).
            groups = grouped_recipes(printer)
            gp, col = selected_position(groups)
            clear(row_bar)
            row_bar.addStretch(1)
            for row, group in enumerate(groups):
                marker = ReorderButton(row, move_row,
                                       kind=f"row:{group['category']}")
                marker.setCheckable(True)
                marker.setFixedSize(18, 18)
                marker.setObjectName("pip")
                marker.setChecked(row == gp)
                marker.setToolTip(
                    f"{group['label']} \u2014 {len(group['entries'])} item(s)"
                    "\nDrag to move this category")
                marker.clicked.connect(lambda _c=False, r=row: select_recipe_row(r))
                row_bar.addWidget(marker, 0, Qt.AlignHCenter)
                row_bar.addStretch(1)

            # Horizontal carousel: one dot per recipe in the selected row.
            clear(col_bar)
            col_bar.addStretch(1)
            if groups:
                for flat, item in groups[gp]["entries"]:
                    tip = (item.get("display_name") or item.get("item_name") or "?")
                    if item.get("mod"):
                        tip += "\n(added by this mod)"
                    marker = QPushButton()
                    marker.setCheckable(True)
                    marker.setFixedSize(18, 18)
                    marker.setObjectName("pip")
                    marker.setToolTip(tip)
                    marker.setChecked(flat == state["index"])
                    marker.clicked.connect(lambda _c=False, i=flat: select_recipe(i))
                    col_bar.addWidget(marker)
            col_bar.addStretch(1)

            # Main area: the selected recipe.
            clear(detail_col)
            added = sum(1 for entry in items if entry.get("mod"))
            header = f"{printer} \u2014 {len(items)} recipe(s)"
            if groups:
                header += f" \u00b7 {groups[gp]['label']} ({gp + 1}/{len(groups)})"
            if added:
                header += f" \u00b7 {added} added by this mod"
            header_label = QLabel(header)
            header_label.setObjectName("detailHint")
            detail_col.addWidget(header_label)
            if groups:
                row_hint = theme.Explanation(
                    "Drag the left dots to move a category. Use the Move "
                    "buttons to move the selected item.")
                detail_col.addWidget(row_hint)
            if printer in state["order_changed"]:
                warning = QLabel(
                    "Reordering writes CategorySequenceNumber and "
                    "VariationSequenceNumber into the item catalog. Another mod "
                    "editing the same items can override it.")
                warning.setObjectName("warning")
                warning.setWordWrap(True)
                detail_col.addWidget(warning)
            item = None
            if groups:
                selected_entries = groups[gp]["entries"]
                if selected_entries:
                    item = selected_entries[
                        min(max(col, 0), len(selected_entries) - 1)][1]
            if item is not None:
                name_label = QLabel(item.get("display_name")
                                    or item.get("item_name") or "?")
                name_label.setObjectName("detailTitle")
                name_label.setWordWrap(True)
                path = item.get("blueprint_path") or item.get("item_path") or ""
                name_label.setToolTip(("Added by this mod\n" if item.get("mod") else "") + path)
                detail_col.addWidget(name_label)
                recipe_label = QLabel(recipe_summary(item))
                recipe_label.setObjectName("detailRecipe")
                recipe_label.setWordWrap(True)
                detail_col.addWidget(recipe_label)
            else:
                if groups and not groups[gp]["entries"]:
                    empty = QLabel(
                        "This category is empty. Use + Add Item while it is "
                        "selected to put recipes in it.")
                else:
                    empty = QLabel(
                        "This printer has no recipes. Use + Add Item.")
                empty.setObjectName("detailHint")
                empty.setWordWrap(True)
                detail_col.addWidget(empty)
            has_recipe = bool(item and item.get("recipe_file") and item.get("recipe_export"))
            button_row = QHBoxLayout()
            edit_btn = QPushButton("Edit Recipe")
            edit_btn.setEnabled(has_recipe)
            edit_btn.clicked.connect(
                lambda _c=False, it=item, p=printer: edit_recipe(p, it))
            button_row.addWidget(edit_btn)
            remove_btn = QPushButton("Remove Item")
            remove_btn.setEnabled(item is not None)
            remove_btn.clicked.connect(
                lambda _c=False, it=item, p=printer: remove_item(p, it))
            remove_btn.setToolTip("Removes this recipe from the printer.")
            button_row.addWidget(remove_btn)
            del_cat = QPushButton("Delete Category")
            del_cat.setEnabled(bool(groups))
            del_cat.clicked.connect(
                lambda _c=False, g=(groups[gp] if groups else None), p=printer:
                remove_category(p, g))
            del_cat.setToolTip(
                "Removes every recipe in the selected category.")
            button_row.addWidget(del_cat)
            revert_btn = QPushButton("Revert Changes")
            revert_btn.setObjectName("rowbtn")
            revert_btn.setEnabled(saved_printers)
            revert_btn.setToolTip(
                "Remove this mod's saved printer files and go back to the "
                "game's recipes.")
            revert_btn.clicked.connect(revert_saved)
            button_row.addWidget(revert_btn)
            button_row.addStretch(1)
            new_cat_btn = QPushButton("+ New Category")
            new_cat_btn.clicked.connect(
                lambda _c=False, p=printer: add_category(p))
            button_row.addWidget(new_cat_btn)
            add_btn = QPushButton("+ Add Item")
            add_btn.clicked.connect(lambda _c=False, p=printer: add_item(p))
            button_row.addWidget(add_btn)
            help_btn = QPushButton("Help")
            help_btn.clicked.connect(lambda: self.show_help(dialog))
            button_row.addWidget(help_btn)
            detail_col.addLayout(button_row)
            if item is not None:
                move_row_box = QHBoxLayout()
                for text, step in (("Up", -1), ("Down", 1)):
                    button = QPushButton(f"Move {text}")
                    group = row_target(groups, gp, item, step)
                    button.setEnabled(group is not None)
                    if group is not None:
                        button.setToolTip(
                            f"Moves it to the end of {group['label']}, in "
                            "every printer that makes it.")
                    button.clicked.connect(
                        lambda _c=False, it=item, g=group: move_to_row(it, g))
                    move_row_box.addWidget(button)
                for text, step in (("Left", -1), ("Right", 1)):
                    button = QPushButton(f"Move {text}")
                    other = side_target(groups, gp, col, step)
                    button.setEnabled(other is not None)
                    button.clicked.connect(
                        lambda _c=False, a=groups[gp]["entries"][col][0],
                        b=other:
                        move_side(a, b))
                    move_row_box.addWidget(button)
                move_row_box.addStretch(1)
                detail_col.addLayout(move_row_box)
            detail_col.addStretch(1)

        def effective_ingredients(item: dict) -> list:
            key = (item.get("recipe_file") or "", item.get("recipe_export") or "")
            if key in recipe_edits:
                return recipe_edits[key]
            return item.get("ingredients", [])

        def ingredient_label(g: dict) -> str:
            path = g.get("item_path") or ""
            package = path.rsplit("/", 1)[0] if path else ""
            return (ingredient_names.get(package)
                    or core.pretty_item_name(g.get("item_name") or "?"))

        def recipe_summary(item: dict) -> str:
            if not item.get("recipe_file") or not item.get("recipe_export"):
                return "—"
            ingredients = effective_ingredients(item)
            if not ingredients:
                return "(no ingredients)"
            return ", ".join(
                f"{float(g['count']):g}× {ingredient_label(g)}"
                for g in ingredients)

        def edit_recipe(printer: str, item: dict) -> None:
            if item is None:
                return
            recipe_file = item.get("recipe_file") or ""
            export = item.get("recipe_export") or ""
            if not recipe_file or not export:
                QMessageBox.information(dialog, "No Recipe",
                                        "This item has no construction recipe.")
                return
            # Your own items only exist in the mod, not in the game.
            recipe_path = (core.mod_game_asset(self.active_mod, recipe_file)
                           if item.get("custom")
                           else extracted / Path(recipe_file))
            try:
                available = core.read_recipe_imports(recipe_path)
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Read Item Imports", str(exc))
                return
            current = [dict(g) for g in effective_ingredients(item)]
            import_paths = {entry["item_ref"]: str(entry.get("object_path") or "")
                            for entry in available}
            available_choices = [
                {"item_ref": entry.get("item_ref"),
                 "object_path": str(entry.get("object_path") or ""),
                 "item_name": str(entry.get("item_name") or "")}
                for entry in available
            ]
            known_paths = {choice["object_path"] for choice in available_choices
                           if choice["object_path"]}
            extra_choices: list[dict] = []

            def add_extra(path: str, name: str, display: str = "") -> None:
                path = str(path or "")
                if not path.startswith("/Game/Items/") or path in known_paths:
                    return
                known_paths.add(path)
                extra_choices.append({
                    "item_ref": None,
                    "object_path": path,
                    "item_name": name or path.rsplit("/", 1)[-1],
                    "display_name": display or name,
                })

            for entry in catalog.values():
                # Modded items cannot be crafting ingredients: the game only
                # consumes vanilla resource types for recipe costs.
                if entry.get("custom"):
                    continue
                add_extra(entry.get("item_path") or "",
                          entry.get("item_name") or "",
                          entry.get("display_name") or "")
            try:
                for entry in core.resource_trade_items():
                    add_extra(entry.get("path") or "", entry.get("name") or "",
                              entry.get("display_name") or "")
            except (ValueError, OSError):
                pass

            display_names = core.item_display_names(
                [{"item_path": choice["object_path"]}
                 for choice in available_choices + extra_choices
                 if choice.get("object_path", "").startswith("/Game/")])

            def display_for_path(path: str, fallback: str = "") -> str:
                package = path.rsplit("/", 1)[0] if path else ""
                return display_names.get(package) or core.pretty_item_name(
                    fallback or path.rsplit("/", 1)[-1] or "?")

            def display_for_ref(ref) -> str:
                path = import_paths.get(ref) or ""
                entry = next((e for e in available if e.get("item_ref") == ref), {})
                return display_for_path(path, str(entry.get("item_name") or ""))

            def display_for_choice(choice: dict) -> str:
                if choice.get("item_ref") is not None:
                    return display_for_ref(choice["item_ref"])
                return (choice.get("display_name")
                        or display_for_path(str(choice.get("object_path") or ""),
                                            str(choice.get("item_name") or "")))

            form = QDialog(dialog)
            form.setWindowTitle(
                "Recipe — " + (item.get("display_name")
                               or core.pretty_item_name(
                                   item.get("item_name") or "")))
            form.setMinimumSize(560, 440)
            form_layout = QVBoxLayout(form)
            form_layout.addWidget(QLabel(
                "Ingredient counts (add or remove rows as needed):"))
            table = QTableWidget(0, 3)
            table.setHorizontalHeaderLabels(["Ingredient", "Count", ""])
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
            table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
            table.setColumnWidth(1, 110)
            table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
            table.setColumnWidth(2, 44)
            table.verticalHeader().setVisible(False)
            table.verticalHeader().setDefaultSectionSize(32)
            form_layout.addWidget(table, 1)

            def add_ingredient_row(name: str, ref: int | None, count: float,
                                   item_path: str = "") -> None:
                row = table.rowCount()
                table.insertRow(row)
                cell = QTableWidgetItem(name)
                cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                cell.setData(Qt.UserRole, {"ref": ref, "path": item_path})
                table.setItem(row, 0, cell)
                spin = QDoubleSpinBox()
                spin.setDecimals(2)
                spin.setRange(0, 9999)
                spin.setValue(float(count))
                table.setCellWidget(row, 1, spin)
                remove_btn = QPushButton("✕")
                remove_btn.setObjectName("rowbtn")
                remove_btn.clicked.connect(
                    lambda _checked=False, b=remove_btn: remove_row(b))
                table.setCellWidget(row, 2, remove_btn)

            def refresh_picker() -> None:
                used_refs_now = set()
                used_paths_now = set()
                for row in range(table.rowCount()):
                    cell = table.item(row, 0)
                    if cell is None:
                        continue
                    data = cell.data(Qt.UserRole) or {}
                    ref = data.get("ref")
                    path = data.get("path") or ""
                    if ref not in (None, 0):
                        used_refs_now.add(ref)
                    if path:
                        used_paths_now.add(path)
                remaining = [entry for entry in available_choices
                             if entry.get("item_ref") not in used_refs_now]
                remaining += [entry for entry in extra_choices
                              if entry.get("object_path") not in used_paths_now]
                picker.blockSignals(True)
                picker.clear()
                for entry in sorted(remaining,
                                    key=lambda e: display_for_choice(e).casefold()):
                    picker.addItem(display_for_choice(entry), entry)
                picker.blockSignals(False)

            def remove_row(button: QPushButton) -> None:
                for row in range(table.rowCount()):
                    if table.cellWidget(row, 2) is button:
                        table.removeRow(row)
                        refresh_picker()
                        return

            for ingredient in current:
                ref = ingredient.get("item_ref")
                path = str(ingredient.get("item_path") or "")
                if ref is None and path:
                    leaf = path.rsplit("/", 1)[-1]
                    if not path.endswith(f"/{leaf}/{leaf}"):
                        path = f"{path}/{leaf}"
                    ref = next((number for number, known
                                in import_paths.items() if known == path), None)
                    add_ingredient_row(display_for_path(path), ref,
                                       ingredient.get("count", 1), path)
                    continue
                ref = ref or 0
                add_ingredient_row(display_for_ref(ref), ref,
                                   ingredient.get("count", 1),
                                   import_paths.get(ref, ""))

            add_row = QHBoxLayout()
            picker = QComboBox()
            add_row.addWidget(picker, 1)

            def on_add_ingredient() -> None:
                choice = picker.currentData()
                if not choice:
                    return
                add_ingredient_row(display_for_choice(choice),
                                   choice.get("item_ref"),
                                   1.0,
                                   choice.get("object_path") or "")
                refresh_picker()

            refresh_picker()

            add_btn = QPushButton("＋ Add Ingredient")
            add_btn.clicked.connect(on_add_ingredient)
            add_row.addWidget(add_btn)
            form_layout.addLayout(add_row)
            form_buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            form_layout.addWidget(form_buttons)
            form_buttons.accepted.connect(form.accept)
            form_buttons.rejected.connect(form.reject)
            if form.exec() != QDialog.Accepted:
                return
            desired = []
            for row in range(table.rowCount()):
                cell = table.item(row, 0)
                spin = table.cellWidget(row, 1)
                if cell is None or spin is None:
                    continue
                data = cell.data(Qt.UserRole) or {}
                desired.append({
                    "item_ref": data.get("ref"),
                    "item_path": data.get("path") or "",
                    "item_name": cell.text(),
                    "count": float(spin.value()),
                })
            recipe_edits[(recipe_file, export)] = desired
            refresh()

        def add_category(printer: str) -> None:
            existing = state["extra_rows"].setdefault(printer, [])
            counters = state.setdefault("blank_counter", {})
            counters[printer] = counters.get(printer, 0) + 1
            # The printer's name keeps two printers' new categories apart.
            key = f"__blank {printer} {counters[printer]}"
            while key in existing:
                counters[printer] += 1
                key = f"__blank {printer} {counters[printer]}"
            existing.append(key)
            # Put the empty category at the end and select it.
            order = state["row_order"].get(printer)
            if isinstance(order, list):
                order.append(key)
            state["row_select"][printer] = key
            groups = grouped_recipes(printer)
            for index, group in enumerate(groups):
                if group["key"] == key:
                    select_recipe_row(index)
                    return
            refresh()

        def add_item(printer: str) -> None:
            present = {entry.get("blueprint_path") for entry in open_state[printer]}
            candidates = [entry for path, entry in catalog.items()
                          if path not in present]
            if not candidates:
                QMessageBox.information(
                    dialog, "Add Item",
                    "Every known craftable item is already in this printer.")
                return
            form = QDialog(dialog)
            form.setWindowTitle(f"Add Item — {printer}")
            form.setMinimumWidth(360)
            form_layout = QFormLayout(form)
            picker = QComboBox()
            for entry in sorted(candidates,
                                key=lambda e: (e.get("display_name")
                                               or core.pretty_item_name(
                                                   e.get("item_name") or ""))
                                .casefold()):
                name = (entry.get("display_name")
                        or core.pretty_item_name(entry.get("item_name") or "")
                        or entry.get("blueprint_name") or "?")
                picker.addItem(name, entry)
            form_layout.addRow("Item:", picker)
            form_buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            form_layout.addRow(form_buttons)
            form_buttons.accepted.connect(form.accept)
            form_buttons.rejected.connect(form.reject)
            if form.exec() != QDialog.Accepted:
                return
            choice = picker.currentData()
            if not choice:
                return
            # This item shares one catalog entry with every printer that lists
            # it, so placing it in a different row re-categorises it everywhere.
            blueprint = choice.get("blueprint_path")
            custom = bool(choice.get("custom"))
            elsewhere = [name for name in printers
                         if name != printer and not custom
                         and any(item.get("blueprint_path") == blueprint
                                 for item in open_state[name])]
            if elsewhere:
                label = (choice.get("display_name")
                         or core.pretty_item_name(choice.get("item_name") or "")
                         or choice.get("blueprint_name") or "This item")
                box = QMessageBox(dialog)
                box.setWindowTitle("Move Item")
                box.setIcon(QMessageBox.Question)
                box.setText(f"{label} is also in the {', '.join(elsewhere)}.")
                box.setInformativeText(
                    "Putting it here changes its catalogue category everywhere "
                    "it appears (that printer and the research catalogue).")
                move_button = box.addButton("Move it", QMessageBox.AcceptRole)
                cancel_button = box.addButton("Cancel", QMessageBox.RejectRole)
                box.setDefaultButton(cancel_button)
                box.exec()
                if box.clickedButton() is not move_button:
                    return
            entry = dict(choice)
            entry["mod"] = True
            entry["ingredients"] = [dict(g) for g in (choice.get("ingredients") or [])]
            # Adding while a category is selected drops the recipe at the end
            # of that row; a blank category receives it as its first entry.
            groups = grouped_recipes(printer)
            gp, _col = selected_position(groups)
            row_key = None
            if groups and 0 <= gp < len(groups) and real_row(groups[gp]) \
                    and (not custom or groups[gp].get("blank")):
                # Your own items keep the category picked in the item editor.
                row_key = groups[gp]["key"]
                if entry.get("catalog_row") != row_key:
                    put_in_row(entry, groups[gp])
            open_state[printer].append(entry)
            state["index"] = len(open_state[printer]) - 1
            if row_key:
                state["row_select"][printer] = row_key
            else:
                state["row_select"].pop(printer, None)
            state["order_changed"].add(printer)
            refresh()

        def remove_item(printer: str, item: dict) -> None:
            for index, entry in enumerate(open_state[printer]):
                if entry is item:
                    del open_state[printer][index]
                    break
            state["order_changed"].add(printer)
            refresh()

        def remove_category(printer: str, group: dict) -> None:
            if not group:
                return
            entries = group.get("entries") or []
            if not entries:
                # Empty category created with + New Category.
                key = group.get("key")
                rows = state["extra_rows"].get(printer)
                if rows and key in rows:
                    rows.remove(key)
                order = state["row_order"].get(printer)
                if isinstance(order, list) and key in order:
                    order.remove(key)
                if state["row_select"].get(printer) == key:
                    state["row_select"].pop(printer, None)
                refresh()
                return
            if QMessageBox.question(
                    dialog, "Delete Category",
                    f"Remove all {len(entries)} recipe(s) in {group['label']} "
                    f"from {printer}?") != QMessageBox.Yes:
                return
            remove_ids = {id(item) for _flat, item in entries}
            open_state[printer] = [entry for entry in open_state[printer]
                                   if id(entry) not in remove_ids]
            state["index"] = 0
            state["order_changed"].add(printer)
            refresh()

        try:
            saved_printers = bool(core.read_workspace_editors(
                self.active_mod).get("printers")) if self.active_mod else False
        except (ValueError, OSError):
            saved_printers = False
        reopen_printers = {"value": False}

        def revert_saved() -> None:
            if self.active_mod is None:
                return
            if QMessageBox.question(
                    dialog, "Revert Printer Changes",
                    "Remove the printer and recipe files this mod saved and go "
                    "back to the game's recipes?\n\nThis cannot be undone.") != QMessageBox.Yes:
                return
            try:
                removed = core.revert_workspace_editor(self.active_mod, "printers")
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Revert Printer Changes", str(exc))
                return
            self._refresh_workspace()
            QMessageBox.information(
                dialog, "Printer Changes Reverted",
                f"Removed {len(removed)} staged printer file(s). "
                "The editor will reopen with the game's recipes.")
            reopen_printers["value"] = True
            dialog.accept()

        refresh()

        def apply_recipe_diff(path: Path, export: str, desired: list) -> None:
            # One AOYTrade process applies imports, counts, adds and removals.
            core.set_recipe_ingredients(path, export, desired)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)

        def on_save() -> None:
            if not recipe_edits and not state["order_changed"]:
                dialog.accept()
                return

            changed: dict[str, tuple[list, list, bool]] = {}
            custom_picks: dict[str, list] = {}
            for printer in printers:
                groups = grouped_recipes(printer)
                ordered = [entry for group in groups
                           for _flat, entry in group["entries"]]
                desired_refs = [entry["blueprint_path"] for entry in ordered
                                if entry.get("blueprint_path")]
                # Your own items are kept with each item, not in the
                # game's printer file.
                custom_picks[printer] = [ref for ref in desired_refs
                                         if ref in custom_refs]
                desired_refs = [ref for ref in desired_refs
                                if ref not in custom_refs]
                own_changed = (set(custom_picks[printer])
                               != custom_refs & set(initial_refs[printer]))
                before = [ref for ref in initial_refs[printer]
                          if ref not in custom_refs]
                if printer not in state["order_changed"]:
                    # An item moved in another printer can shift this list,
                    # but nothing was added or removed here.
                    if set(desired_refs) == set(before):
                        continue
                elif (desired_refs == before and own_changed
                        and printer not in state["moved"]):
                    continue
                vanilla = set(vanilla_refs.get(printer) or [])
                filtered = [ref for ref in desired_refs if ref in vanilla]
                baseline = [ref for ref in initial_refs[printer] if ref in vanilla]
                add_only = vanilla <= set(desired_refs) and filtered == baseline
                changed[printer] = (groups, desired_refs, add_only)

            if compat_mode and changed:
                exact = [name for name, (_g, _r, add_only) in changed.items()
                         if not add_only]
                if exact:
                    answer = QMessageBox.question(
                        dialog, "Compatibility Mode",
                        "This save removes or reorders items for:\n  "
                        + "\n  ".join(exact)
                        + "\n\nCompatibility Mode cannot keep those changes "
                          "conflict-free. Overwrite the printer asset instead?")
                    if answer != QMessageBox.Yes:
                        return

            self._backup_before_save("Printers")
            staged: set[str] = set()
            owned: set[str] = set()
            errors: list[str] = []
            compatible: list[str] = []

            own_files = {entry["asset_rel"] for entry
                         in core.custom_item_outputs(self.active_mod)}

            def staged_path(game_rel: str) -> Path:
                if game_rel not in staged:
                    core.stage_game_asset(self.active_mod, game_rel)
                    staged.add(game_rel)
                return core.mod_game_asset(self.active_mod, game_rel)

            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                for (game_rel, export), desired in recipe_edits.items():
                    try:
                        if game_rel in own_files:
                            core.set_custom_item_recipe(
                                self.active_mod, game_rel, desired)
                            continue
                        path = staged_path(game_rel)
                        apply_recipe_diff(path, export, desired)
                    except (ValueError, OSError) as exc:
                        errors.append(f"{Path(game_rel).name}: {exc}")
                for printer, (groups, desired_refs, add_only) in changed.items():
                    if compat_mode and add_only:
                        vanilla = set(vanilla_refs.get(printer) or [])
                        desired_additions = [ref for ref in desired_refs
                                             if ref not in vanilla]
                        if (set(desired_additions)
                                != set(additions.get(printer) or [])):
                            try:
                                core.set_printer_additions(
                                    self.active_mod, printer, desired_additions)
                            except (ValueError, OSError) as exc:
                                errors.append(f"{printer} additions: {exc}")
                        # Compatibility Mode skips the printer asset, but
                        # ordering still has to be written or a recipe moved
                        # into a row simply disappears on reopen.
                        if printer in state["order_changed"]:
                            try:
                                owned.update(core.apply_printer_catalog_order(
                                    self.active_mod, printer, groups,
                                    current_categories=current_categories))
                            except (ValueError, OSError) as exc:
                                errors.append(f"{printer} order: {exc}")
                        compatible.append(printer)
                        continue
                    if desired_refs != [ref for ref in initial_refs[printer]
                                        if ref not in custom_refs]:
                        try:
                            core.set_printer_blueprints(
                                self.active_mod, printer, desired_refs)
                            owned.add(core.PRINTER_TARGETS[printer]["asset"])
                        except (ValueError, OSError) as exc:
                            errors.append(f"{printer}: {exc}")
                    if printer in state["order_changed"]:
                        try:
                            written = core.apply_printer_catalog_order(
                                self.active_mod, printer, groups,
                                current_categories=current_categories)
                            owned.update(written)
                        except (ValueError, OSError) as exc:
                            errors.append(f"{printer} order: {exc}")
                    # The printer asset now carries membership; drop stale integrator adds.
                    if additions.get(printer):
                        try:
                            core.set_printer_additions(self.active_mod, printer, [])
                        except (ValueError, OSError):
                            pass
                if custom_refs:
                    try:
                        core.set_custom_item_printers(self.active_mod,
                                                      custom_picks)
                    except (ValueError, OSError) as exc:
                        errors.append(f"Your own items: {exc}")
            finally:
                QApplication.restoreOverrideCursor()

            owned.update(staged)
            if errors:
                QMessageBox.critical(
                    dialog, "Could Not Save Printer Recipes",
                    "Some changes could not be saved:\n\n" + "\n".join(errors[:12]))
                return
            own_moved = any(
                set(custom_picks[name]) != custom_refs & set(initial_refs[name])
                for name in printers)
            if (compatible or own_moved or state["moved"]
                    or any(rel in own_files for rel, _ in recipe_edits)) \
                    and not owned:
                owned.add(PRINTER_METADATA_MARKER)
            try:
                core.mark_workspace_editor(self.active_mod, "printers", owned)
            except (ValueError, OSError):
                pass
            self._refresh_workspace()
            message = f"Saved {len(recipe_edits)} recipe(s)."
            if own_moved:
                message += " Updated which printers make your own items."
            if compatible:
                message += (" Compatibility Mode kept the new recipes in "
                            "metadata.json without overwriting the vanilla "
                            "printer asset.")
            if changed and len(changed) > len(compatible):
                message += " Updated the mod's printer items."
            if state["order_changed"] and len(changed) > len(compatible):
                message += (" The new category/item order was written into the "
                            "item catalog as well.")
            QMessageBox.information(dialog, "Printer Recipes", message)
            dialog.accept()

        buttons.accepted.connect(on_save)
        buttons.rejected.connect(dialog.reject)
        dialog.exec()
        if reopen_printers["value"]:
            self.edit_printer_recipes()

    def edit_missions(self) -> None:
        if self.active_mod is None:
            return
        try:
            plan = core.read_mission_plan(self.active_mod)
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Read Missions", str(exc))
            return
        missions = plan["missions"]

        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("Missions")
        dialog.setMinimumSize(860, 660)
        room = self.screen().availableGeometry().height() - 60
        dialog.resize(900, min(840, room))
        layout = QVBoxLayout(dialog)

        top = QHBoxLayout()
        mission_picker = QComboBox()
        mission_picker.setMinimumWidth(280)
        add_mission = QPushButton("+ New Mission")
        delete_mission = QPushButton("- Delete Mission")
        top.addWidget(QLabel("Mission:"))
        top.addWidget(mission_picker)
        top.addWidget(add_mission)
        top.addWidget(delete_mission)
        top.addStretch(1)
        layout.addLayout(top)

        form = QFormLayout()
        title_edit = QLineEdit()
        title_edit.setPlaceholderText("Mission title shown in the log")
        icon_edit = QLineEdit()
        icon_edit.setPlaceholderText("/Game/... icon asset path (leave blank for default)")
        icon_browse = QPushButton("Choose...")
        icon_upload = QPushButton("Upload PNG...")
        icon_upload.setToolTip("PNG upload needs Unreal Engine 4.27 texture cooking.")
        icon_row = QHBoxLayout()
        icon_row.addWidget(icon_edit, 1)
        icon_row.addWidget(icon_browse)
        icon_row.addWidget(icon_upload)
        description_edit = QLineEdit()
        description_edit.setPlaceholderText("Mission description")
        priority_spin = QSpinBox()
        priority_spin.setRange(0, 1000000)
        dependencies_edit = QLineEdit()
        dependencies_edit.setPlaceholderText("Mission IDs, or use Choose...")
        dependencies_choose = QPushButton("Choose...")
        dependencies_row = QHBoxLayout()
        dependencies_row.addWidget(dependencies_edit, 1)
        dependencies_row.addWidget(dependencies_choose)
        form.addRow("Title:", title_edit)
        form.addRow("Symbol:", icon_row)
        form.addRow("Description:", description_edit)
        form.addRow("Priority:", priority_spin)
        form.addRow("Dependencies:", dependencies_row)
        layout.addLayout(form)

        tasks_label = QLabel("Tasks")
        tasks_label.setObjectName("detailTitle")
        layout.addWidget(tasks_label)
        tasks = QTableWidget(0, 5)
        tasks.setHorizontalHeaderLabels(["Task", "Type", "Target", "Value", ""])
        tasks.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        tasks.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        tasks.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        tasks.horizontalHeader().setSectionResizeMode(3, QHeaderView.Fixed)
        tasks.setColumnWidth(3, 90)
        tasks.horizontalHeader().setSectionResizeMode(4, QHeaderView.Fixed)
        tasks.setColumnWidth(4, 40)
        tasks.verticalHeader().setVisible(False)
        layout.addWidget(tasks, 1)

        objective_types = [
            ("Pick up item", "EAstroMissionObjectiveType::ItemPickedUp"),
            ("Harvest resource", "EAstroMissionObjectiveType::HarvestResource"),
            ("Print item", "EAstroMissionObjectiveType::PrintItem"),
            ("Use item", "EAstroMissionObjectiveType::ItemUsed"),
            ("Visit planet", "EAstroMissionObjectiveType::PlanetFall"),
            ("Custom", "EAstroMissionObjectiveType::Custom"),
        ]
        planets = core.list_mission_planets()
        item_target_cache = {"loaded": False, "items": []}

        def item_targets() -> list:
            if not item_target_cache["loaded"]:
                QApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    entries = core.list_item_types(self.active_mod)
                except (ValueError, OSError):
                    entries = []
                finally:
                    QApplication.restoreOverrideCursor()
                item_target_cache["items"] = [
                    (entry.get("display_name") or entry["name"], entry["path"])
                    for entry in entries]
                item_target_cache["loaded"] = True
            return item_target_cache["items"]

        def make_target_widget(objective: str, item_path: str = "",
                               planet: str = ""):
            if objective == "EAstroMissionObjectiveType::PlanetFall":
                combo = QComboBox()
                for info in planets:
                    combo.addItem(info["name"], info["id"])
                if planet:
                    index = combo.findData(planet)
                    if index >= 0:
                        combo.setCurrentIndex(index)
                return combo
            combo = QComboBox()
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.NoInsert)
            combo.setMinimumWidth(220)
            for display, path in item_targets():
                combo.addItem(display, path)
            if item_path:
                index = combo.findData(item_path)
                if index < 0:
                    combo.addItem(
                        core.pretty_item_name(item_path.rsplit("/", 1)[-1]),
                        item_path)
                    index = combo.findData(item_path)
                if index >= 0:
                    combo.setCurrentIndex(index)
            completer = combo.completer()
            if completer is not None:
                completer.setFilterMode(Qt.MatchContains)
                completer.setCaseSensitivity(Qt.CaseInsensitive)
            return combo

        def remove_task(button: QPushButton) -> None:
            for row in range(tasks.rowCount()):
                if tasks.cellWidget(row, 4) is button:
                    tasks.removeRow(row)
                    return

        def add_task(description: str = "", value: float = 1.0,
                     objective_type: str = "", item_path: str = "",
                     planet: str = "") -> None:
            row = tasks.rowCount()
            tasks.insertRow(row)
            tasks.setCellWidget(row, 0, QLineEdit(description))
            type_combo = QComboBox()
            for label, objective in objective_types:
                type_combo.addItem(label, objective)
            if objective_type:
                index = type_combo.findData(objective_type)
                if index >= 0:
                    type_combo.setCurrentIndex(index)
            tasks.setCellWidget(row, 1, type_combo)
            tasks.setCellWidget(row, 2, make_target_widget(
                type_combo.currentData() or "", item_path, planet))
            spin = QDoubleSpinBox()
            spin.setDecimals(2)
            spin.setRange(0, 1000000)
            spin.setValue(value)
            tasks.setCellWidget(row, 3, spin)
            btn = QPushButton("✕")
            btn.setObjectName("rowbtn")
            btn.clicked.connect(lambda _c=False, b=btn: remove_task(b))
            tasks.setCellWidget(row, 4, btn)

            def on_type(_index, r=row, combo=type_combo) -> None:
                tasks.setCellWidget(
                    r, 2, make_target_widget(combo.currentData() or ""))
            type_combo.currentIndexChanged.connect(on_type)

        task_row = QHBoxLayout()
        add_task_btn = QPushButton("+ Add Task")
        add_task_btn.clicked.connect(lambda: add_task())
        task_row.addWidget(add_task_btn)
        task_row.addStretch(1)
        layout.addLayout(task_row)

        rewards_label = QLabel("Rewards")
        rewards_label.setObjectName("detailTitle")
        layout.addWidget(rewards_label)
        rewards = QTableWidget(0, 3)
        rewards.setHorizontalHeaderLabels(["Reward", "Count", ""])
        rewards.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        rewards.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        rewards.setColumnWidth(1, 90)
        rewards.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
        rewards.setColumnWidth(2, 40)
        rewards.verticalHeader().setVisible(False)
        layout.addWidget(rewards, 1)

        def remove_reward(button: QPushButton) -> None:
            for row in range(rewards.rowCount()):
                if rewards.cellWidget(row, 2) is button:
                    rewards.removeRow(row)
                    return

        def add_reward(path: str = "", count: int = 1) -> None:
            row = rewards.rowCount()
            rewards.insertRow(row)
            rewards.setCellWidget(
                row, 0,
                make_target_widget("EAstroMissionObjectiveType::ItemPickedUp",
                                   path))
            spin = QSpinBox()
            spin.setRange(1, 1000000)
            spin.setValue(count)
            rewards.setCellWidget(row, 1, spin)
            btn = QPushButton("✕")
            btn.setObjectName("rowbtn")
            btn.clicked.connect(lambda _c=False, b=btn: remove_reward(b))
            rewards.setCellWidget(row, 2, btn)

        reward_row = QHBoxLayout()
        add_reward_btn = QPushButton("+ Add Reward")
        add_reward_btn.clicked.connect(lambda: add_reward())
        reward_row.addWidget(add_reward_btn)
        reward_row.addStretch(1)
        layout.addLayout(reward_row)

        note = theme.Explanation(
            "Tasks define what the mission asks for, such as picking "
            "up an item or visiting a planet. A mission appears once "
                      "its dependency missions are complete.")
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        help_button = buttons.addButton("Help", QDialogButtonBox.ActionRole)
        help_button.clicked.connect(lambda: self.show_help(dialog))
        layout.addWidget(buttons)

        current = {"index": -1}

        def commit() -> None:
            index = current.get("index", -1)
            if not (0 <= index < len(missions)):
                return
            mission = missions[index]
            mission["title"] = title_edit.text().strip()
            mission["icon"] = icon_edit.text().strip()
            mission["description"] = description_edit.text().strip()
            mission["priority"] = int(priority_spin.value())
            mission["dependencies"] = [
                part.strip() for part in dependencies_edit.text().split(",")
                if part.strip()]
            mission["tasks"] = []
            for row in range(tasks.rowCount()):
                text = tasks.cellWidget(row, 0)
                type_combo = tasks.cellWidget(row, 1)
                target = tasks.cellWidget(row, 2)
                value = tasks.cellWidget(row, 3)
                if text is None or value is None:
                    continue
                objective = (type_combo.currentData() if type_combo is not None
                             else "")
                task = {
                    "description": text.text().strip(),
                    "value": float(value.value()),
                }
                if objective:
                    task["objective_type"] = objective
                if isinstance(target, QComboBox):
                    if objective == "EAstroMissionObjectiveType::PlanetFall":
                        planet_id = str(target.currentData() or "")
                        if planet_id:
                            task["planet"] = planet_id
                    else:
                        item_path = str(target.currentData() or "")
                        if not item_path:
                            match = target.findText(target.currentText())
                            if match >= 0:
                                item_path = str(target.itemData(match) or "")
                        if item_path:
                            task["item_path"] = item_path
                mission["tasks"].append(task)
            mission["rewards"] = []
            for row in range(rewards.rowCount()):
                picker = rewards.cellWidget(row, 0)
                count = rewards.cellWidget(row, 1)
                if not isinstance(picker, QComboBox) or count is None:
                    continue
                item_path = str(picker.currentData() or "")
                if not item_path:
                    match = picker.findText(picker.currentText())
                    if match >= 0:
                        item_path = str(picker.itemData(match) or "")
                if item_path:
                    mission["rewards"].append({
                        "item_path": item_path,
                        "count": int(count.value()),
                    })

        def show_index(index: int) -> None:
            current["index"] = index
            if not (0 <= index < len(missions)):
                return
            mission = missions[index]
            title_edit.setText(mission.get("title") or "")
            icon_edit.setText(mission.get("icon") or "")
            description_edit.setText(mission.get("description") or "")
            priority_spin.setValue(int(mission.get("priority") or 1000))
            dependencies_edit.setText(", ".join(mission.get("dependencies") or []))
            tasks.setRowCount(0)
            for task in mission.get("tasks") or []:
                add_task(task.get("description") or "",
                         float(task.get("value") or 1),
                         task.get("objective_type") or "",
                         task.get("item_path") or "",
                         task.get("planet") or "")
            rewards.setRowCount(0)
            for reward in mission.get("rewards") or []:
                add_reward(reward.get("item_path") or "", int(reward.get("count") or 1))

        def refresh_picker(select: int = 0) -> None:
            mission_picker.blockSignals(True)
            mission_picker.clear()
            for index, mission in enumerate(missions):
                mission_picker.addItem(
                    f"{index + 1}. {mission.get('title') or 'Untitled Mission'}")
            mission_picker.blockSignals(False)
            if missions:
                index = min(max(select, 0), len(missions) - 1)
                mission_picker.setCurrentIndex(index)
                show_index(index)
            else:
                current["index"] = -1
                title_edit.clear()
                icon_edit.clear()
                description_edit.clear()
                priority_spin.setValue(1000)
                dependencies_edit.clear()
                tasks.setRowCount(0)
                rewards.setRowCount(0)

        def on_pick(index: int) -> None:
            commit()
            show_index(index)

        def on_new() -> None:
            commit()
            missions.append({
                "id": f"AOY_Mission_{len(missions) + 1}",
                "title": f"New Mission {len(missions) + 1}",
                "icon": "",
                "description": "",
                "category": "Crafting",
                "priority": 1000,
                "dependencies": [],
                "tasks": [],
                "rewards": [],
            })
            refresh_picker(len(missions) - 1)

        def on_delete() -> None:
            index = current.get("index", -1)
            if not (0 <= index < len(missions)):
                return
            if QMessageBox.question(
                    dialog, "Delete Mission",
                    f"Delete {missions[index].get('title') or 'this mission'}?"
            ) != QMessageBox.Yes:
                return
            del missions[index]
            refresh_picker(max(0, index - 1))

        def choose_icon() -> None:
            try:
                icons = core.list_mission_icons()
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Read Icons", str(exc))
                return
            if not icons:
                QMessageBox.information(dialog, "Choose Icon",
                                        "No game icons were found.")
                return
            entries = sorted(
                ({"name": icon["name"], "value": icon["path"],
                  "picture": icon["path"]} for icon in icons),
                key=lambda entry: entry["name"].casefold())
            chosen = itembuilder.pick("Pick an Icon", entries,
                                      icon_edit.text().strip(), dialog)
            if chosen is not None:
                icon_edit.setText(chosen)

        def choose_dependencies() -> None:
            index = current.get("index", -1)
            chosen = {part.strip() for part in dependencies_edit.text().split(",")
                      if part.strip()}
            picker_dialog = QDialog(dialog)
            picker_dialog.setWindowTitle("Choose Dependencies")
            picker_dialog.setMinimumWidth(440)
            picker_layout = QVBoxLayout(picker_dialog)
            listing = QListWidget()
            listing.setSelectionMode(QListWidget.MultiSelection)
            for i, mission in enumerate(missions):
                if i == index:
                    continue
                mission_id = str(mission.get("id") or "")
                item = QListWidgetItem(
                    f"{mission.get('title') or 'Untitled Mission'}  [{mission_id}]")
                item.setData(Qt.UserRole, mission_id)
                listing.addItem(item)
                if mission_id in chosen:
                    item.setSelected(True)
            picker_layout.addWidget(listing)
            picker_buttons = QDialogButtonBox(
                QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            picker_layout.addWidget(picker_buttons)
            picker_buttons.accepted.connect(picker_dialog.accept)
            picker_buttons.rejected.connect(picker_dialog.reject)
            if picker_dialog.exec() == QDialog.Accepted:
                selected = [item.data(Qt.UserRole)
                            for item in listing.selectedItems()]
                dependencies_edit.setText(", ".join(selected))

        def upload_icon() -> None:
            upload_dialog = QDialog(dialog)
            upload_dialog.setWindowTitle("Upload PNG")
            upload_dialog.setMinimumWidth(440)
            upload_layout = QVBoxLayout(upload_dialog)
            message = QLabel(
                "Upload a PNG as a custom mission symbol.\n\n"
                "AOY imports the PNG with Unreal Engine 4.27, cooks it into a "
                "Texture2D, and stages the cooked files inside this mod. Keep the "
                "image small (for example 128x128). The first import can take "
                "around a minute.")
            message.setWordWrap(True)
            upload_layout.addWidget(message)

            def run_upload() -> None:
                png, _selected = QFileDialog.getOpenFileName(
                    upload_dialog, "Choose PNG", "", "PNG images (*.png)")
                if not png:
                    return
                name, accepted = QInputDialog.getText(
                    upload_dialog, "Icon Name",
                    "Icon name (letters, numbers, underscores):",
                    text=Path(png).stem)
                if not accepted or not name.strip():
                    return
                try:
                    result = loading.run(
                        upload_dialog,
                        "Preparing your picture with Unreal Engine.\n"
                        "The first one can take about a minute.",
                        lambda: core.build_texture_icon(
                            self.active_mod, png, name.strip()))
                except Exception as exc:
                    QMessageBox.critical(upload_dialog, "Could Not Build Icon",
                                         str(exc))
                    return
                try:
                    rels = [core.workspace_game_rel(self.active_mod, path)
                            for path in result["files"]]
                    core.mark_workspace_editor(
                        self.active_mod, "missions",
                        [rel for rel in rels if rel])
                except (ValueError, OSError):
                    pass
                icon_edit.setText(result["object_path"])
                QMessageBox.information(
                    upload_dialog, "Icon Ready",
                    f"Staged {len(result['files'])} cooked texture file(s).\n\n"
                    f"Symbol: {result['object_path']}\n\n"
                    "Save the mission to use this icon.")
                upload_dialog.accept()

            choose_png = QPushButton("Choose PNG...")
            choose_png.clicked.connect(run_upload)
            upload_layout.addWidget(choose_png)
            converter = QPushButton("Converter\nhttps://convert.to.it")
            converter.setToolTip("Open https://convert.to.it in your browser")
            converter.clicked.connect(
                lambda: QDesktopServices.openUrl(QUrl("https://convert.to.it")))
            upload_layout.addWidget(converter)
            upload_buttons = QDialogButtonBox(QDialogButtonBox.Close)
            upload_buttons.rejected.connect(upload_dialog.reject)
            upload_layout.addWidget(upload_buttons)
            upload_dialog.exec()

        mission_picker.currentIndexChanged.connect(on_pick)
        add_mission.clicked.connect(on_new)
        delete_mission.clicked.connect(on_delete)
        icon_browse.clicked.connect(choose_icon)
        icon_upload.clicked.connect(upload_icon)
        dependencies_choose.clicked.connect(choose_dependencies)

        def on_save() -> None:
            commit()
            plan["missions"] = missions
            if json.dumps(plan, sort_keys=True, ensure_ascii=False) == snapshot:
                dialog.accept()
                return
            self._backup_before_save("Missions")
            try:
                core.write_mission_plan(self.active_mod, plan)
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Save Missions", str(exc))
                return
            try:
                used_icons = [str(mission.get("icon") or "")
                              for mission in missions if mission.get("icon")]
                core.prune_staged_icons(self.active_mod, used_icons)
            except (ValueError, OSError):
                pass
            try:
                core.rebuild_missions(self.active_mod)
                self._refresh_workspace()
            except (ValueError, OSError) as exc:
                QMessageBox.critical(
                    dialog, "Could Not Build Missions",
                    f"The mission plan was saved, but the game asset could not "
                    f"be built:\n\n{exc}")
                return
            QMessageBox.information(
                dialog, "Missions",
                f"Saved {len(missions)} mission(s) and built the mission asset.")
            dialog.accept()

        buttons.accepted.connect(on_save)
        buttons.rejected.connect(dialog.reject)
        refresh_picker(0)
        if missions:
            # Normalize the visible mission once so an immediate Save does not
            # look like a change just because the UI re-serialized its fields.
            commit()
        snapshot = json.dumps(plan, sort_keys=True, ensure_ascii=False)
        dialog.exec()

    def edit_generators(self) -> None:
        if self.active_mod is None:
            return
        try:
            generators = loading.run(
                self, "Loading generators...",
                lambda: core.list_generators())
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Read Generators", str(exc))
            return
        if not generators:
            QMessageBox.information(self, "Generators",
                                    "No fuel generators were found.")
            return

        try:
            resources = loading.run(self, "Loading resources...",
                                    core.resource_trade_items)
        except (ValueError, OSError):
            resources = []
        item_choices: list[tuple[str, str]] = []
        seen_paths: set[str] = set()
        for entry in resources:
            path = str(entry.get("path") or "")
            if not path or path in seen_paths:
                continue
            seen_paths.add(path)
            item_choices.append((entry.get("display_name")
                                 or core.pretty_item_name(entry["name"]), path))
        item_choices.sort(key=lambda pair: pair[0].casefold())

        def add_choice(path: str, name: str) -> None:
            if path and path not in seen_paths:
                seen_paths.add(path)
                item_choices.append((name or core.pretty_item_name(
                    path.rsplit("/", 1)[-1]), path))

        edits: dict[str, dict] = {}
        current = {"generator": None}

        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("Generators")
        dialog.setMinimumSize(820, 560)
        layout = QVBoxLayout(dialog)

        top = QHBoxLayout()
        top.addWidget(QLabel("Generator:"))
        picker = QComboBox()
        picker.setMinimumWidth(260)
        for generator in generators:
            picker.addItem(generator.get("display_name")
                           or generator["name"].replace("_", " "))
        top.addWidget(picker)
        top.addStretch(1)
        layout.addLayout(top)

        label = QLabel("")
        label.setObjectName("detailTitle")
        layout.addWidget(label)

        detail_host = QWidget()
        detail_layout = QVBoxLayout(detail_host)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(detail_host, 1)

        def commit_current() -> None:
            generator = current.get("generator")
            power = current.get("power_spin")
            table = current.get("table")
            if not generator or power is None or table is None:
                return
            fuel_items = []
            for row in range(table.rowCount()):
                item_picker = table.cellWidget(row, 0)
                if item_picker is None:
                    continue
                path = str(item_picker.currentData() or "")
                if path:
                    fuel_items.append(path)
            edits[generator["rel"]] = {
                "power_output": float(power.value()),
                "fuel_rel": generator["fuel_rel"],
                "fuel_items": fuel_items,
            }

        def remove_row(button: QPushButton) -> None:
            table = current.get("table")
            if table is None:
                return
            for row in range(table.rowCount()):
                if table.cellWidget(row, 1) is button:
                    table.removeRow(row)
                    return

        def add_fuel_row(name: str, path: str) -> None:
            table = current.get("table")
            if table is None:
                return
            row = table.rowCount()
            table.insertRow(row)
            item_picker = QComboBox()
            add_choice(path, name)
            seen: set[str] = set()
            choices = [{"name": name, "path": path}]
            for display, choice_path in item_choices:
                if choice_path in seen:
                    continue
                seen.add(choice_path)
                choices.append({"name": display, "path": choice_path})
            for choice in sorted(choices, key=lambda c: c["name"].casefold()):
                item_picker.addItem(choice["name"], choice["path"])
            index = item_picker.findData(path)
            if index >= 0:
                item_picker.setCurrentIndex(index)
            table.setCellWidget(row, 0, item_picker)
            remove_btn = QPushButton("✕")
            remove_btn.setObjectName("rowbtn")
            remove_btn.clicked.connect(
                lambda _checked=False, b=remove_btn: remove_row(b))
            table.setCellWidget(row, 1, remove_btn)

        def show_generator(generator: dict) -> None:
            clear_layout(detail_layout)
            current["power_spin"] = None
            current["table"] = None
            label.setText(generator.get("display_name")
                          or generator["name"].replace("_", " "))
            power = QDoubleSpinBox()
            power.setDecimals(2)
            power.setRange(0.0, 100000.0)
            power.setValue(float(generator.get("power_output") or 0))
            current["power_spin"] = power
            power_row = QHBoxLayout()
            power_row.addWidget(QLabel("Power output:"))
            power_row.addWidget(power)
            power_row.addStretch(1)
            detail_layout.addLayout(power_row)

            hint = theme.Explanation("Items this generator accepts as fuel.")
            detail_layout.addWidget(hint)
            table = QTableWidget(0, 2)
            table.setHorizontalHeaderLabels(["Fuel item", ""])
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
            table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
            table.setColumnWidth(1, 40)
            table.verticalHeader().setVisible(False)
            current["table"] = table
            for entry in generator.get("fuel_items") or []:
                add_fuel_row(entry.get("display_name")
                             or entry.get("item_name") or "",
                             entry.get("item_path") or "")
            detail_layout.addWidget(table, 1)

            add_row = QHBoxLayout()
            add_btn = QPushButton("+ Add Fuel")
            add_btn.setObjectName("rowbtn")

            def on_add() -> None:
                form = QDialog(dialog)
                form.setWindowTitle("Add Fuel")
                form_layout = QFormLayout(form)
                item_picker = QComboBox()
                for display, path in item_choices:
                    item_picker.addItem(display, path)
                form_layout.addRow("Fuel item:", item_picker)
                form_buttons = QDialogButtonBox(
                    QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
                form_layout.addRow(form_buttons)
                form_buttons.accepted.connect(form.accept)
                form_buttons.rejected.connect(form.reject)
                if form.exec() != QDialog.Accepted:
                    return
                add_fuel_row(item_picker.currentText(),
                             str(item_picker.currentData() or ""))

            add_btn.clicked.connect(on_add)
            add_row.addWidget(add_btn)
            add_row.addStretch(1)
            detail_layout.addLayout(add_row)
            detail_layout.addStretch(1)

        committed = {"ready": False}

        def on_changed(index: int) -> None:
            if committed["ready"]:
                commit_current()
            generator = generators[index]
            current["generator"] = generator
            show_generator(generator)

        picker.currentIndexChanged.connect(on_changed)

        preset_row = QHBoxLayout()
        try:
            saved_generators = bool(core.read_workspace_editors(
                self.active_mod).get("generators"))
        except (ValueError, OSError):
            saved_generators = False
        revert_btn = QPushButton("Revert Changes")
        revert_btn.setObjectName("rowbtn")
        revert_btn.setEnabled(saved_generators)
        revert_btn.setToolTip(
            "Remove this mod's saved generator files and go back to the game's values.")
        preset_row.addWidget(revert_btn)
        preset_row.addStretch(1)
        layout.addLayout(preset_row)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        help_button = buttons.addButton("Help", QDialogButtonBox.ActionRole)
        help_button.clicked.connect(lambda: self.show_help(dialog))
        layout.addWidget(buttons)

        reopen_generators = {"value": False}

        def on_revert() -> None:
            if QMessageBox.question(
                    dialog, "Revert Generator Changes",
                    "Remove the generator files this mod saved and go back to "
                    "the game's values?\n\nThis cannot be undone.") != QMessageBox.Yes:
                return
            try:
                removed = core.revert_workspace_editor(self.active_mod, "generators")
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Revert Generator Changes", str(exc))
                return
            self._refresh_workspace()
            QMessageBox.information(
                dialog, "Generator Changes Reverted",
                f"Removed {len(removed)} staged generator file(s). "
                "The editor will reopen with the game's values.")
            reopen_generators["value"] = True
            dialog.accept()

        revert_btn.clicked.connect(on_revert)

        def on_save() -> None:
            commit_current()
            if not edits:
                dialog.accept()
                return
            self._backup_before_save("Generators")
            owned: set[str] = set()
            errors: list[str] = []
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                for rel, payload in edits.items():
                    try:
                        core.stage_game_asset(self.active_mod, rel)
                        component = core.mod_game_asset(self.active_mod, rel)
                        core.set_generator_power(component, payload["power_output"])
                        owned.add(rel)
                        fuel_rel = payload.get("fuel_rel") or ""
                        if fuel_rel:
                            core.stage_game_asset(self.active_mod, fuel_rel)
                            fuel_path = core.mod_game_asset(self.active_mod, fuel_rel)
                            core.set_generator_fuel(fuel_path, payload.get("fuel_items") or [])
                            owned.add(fuel_rel)
                    except (ValueError, OSError) as exc:
                        errors.append(f"{Path(rel).name}: {exc}")
            finally:
                QApplication.restoreOverrideCursor()
            if errors:
                QMessageBox.critical(
                    dialog, "Could Not Save Generators",
                    "Some changes could not be saved:\n\n" + "\n".join(errors[:12]))
                return
            try:
                core.mark_workspace_editor(self.active_mod, "generators", owned)
            except (ValueError, OSError):
                pass
            self._refresh_workspace()
            QMessageBox.information(
                dialog, "Generators",
                f"Saved changes to {len(edits)} generator(s).")
            dialog.accept()

        buttons.accepted.connect(on_save)
        buttons.rejected.connect(dialog.reject)
        committed["ready"] = True
        on_changed(0)
        dialog.exec()
        if reopen_generators["value"]:
            self.edit_generators()

    def edit_power_devices(self) -> None:
        if self.active_mod is None:
            return
        try:
            devices = loading.run(
                self, "Loading power devices...",
                lambda: core.list_power_devices())
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Read Power Devices", str(exc))
            return
        if not devices:
            QMessageBox.information(self, "Power Generation",
                                    "No solar, wind, RTG or battery devices were found.")
            return

        edits: dict[str, dict] = {}
        current = {"device": None}
        field_labels = {
            "MinPowerOutput": "Minimum power output",
            "MaxPowerOutput": "Maximum power output",
            "NetPowerOutput": "Power output",
            "StorageCapacity": "Storage capacity",
            "ChargeRate": "Charge rate",
            "DischargeRate": "Discharge rate",
        }
        field_order = ("MinPowerOutput", "MaxPowerOutput", "NetPowerOutput",
                       "StorageCapacity", "ChargeRate", "DischargeRate")

        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("Power Generation")
        dialog.setMinimumSize(560, 440)
        layout = QVBoxLayout(dialog)

        top = QHBoxLayout()
        top.addWidget(QLabel("Device:"))
        picker = QComboBox()
        picker.setMinimumWidth(280)
        for device in devices:
            picker.addItem(device.get("display_name") or device["name"])
        top.addWidget(picker)
        top.addStretch(1)
        layout.addLayout(top)

        label = QLabel("")
        label.setObjectName("detailTitle")
        layout.addWidget(label)
        detail_host = QWidget()
        detail_layout = QVBoxLayout(detail_host)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(detail_host, 1)
        spinners: dict = {}

        def clear_detail() -> None:
            spinners.clear()
            while detail_layout.count():
                item = detail_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
                    continue
                sub = item.layout()
                if sub is not None:
                    while sub.count():
                        inner = sub.takeAt(0)
                        inner_widget = inner.widget()
                        if inner_widget is not None:
                            inner_widget.deleteLater()
                    sub.deleteLater()

        def commit_current() -> None:
            device = current.get("device")
            if not device or not spinners:
                return
            edits[device["rel"]] = {
                name: float(spin.value()) for name, spin in spinners.items()}

        def show_device(device: dict) -> None:
            clear_detail()
            current["device"] = device
            label.setText(device.get("display_name") or device["name"])
            fields = device.get("fields") or {}
            for name in field_order:
                if name not in fields:
                    continue
                spin = QDoubleSpinBox()
                spin.setDecimals(2)
                spin.setRange(0.0, 1000000.0)
                spin.setValue(float(fields[name]))
                spinners[name] = spin
                row = QHBoxLayout()
                row.addWidget(QLabel(field_labels.get(name, name)))
                row.addWidget(spin)
                row.addStretch(1)
                detail_layout.addLayout(row)
            detail_layout.addStretch(1)

        ready = {"value": False}

        def on_changed(index: int) -> None:
            if ready["value"]:
                commit_current()
            show_device(devices[index])

        picker.currentIndexChanged.connect(on_changed)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        help_button = buttons.addButton("Help", QDialogButtonBox.ActionRole)
        help_button.clicked.connect(lambda: self.show_help(dialog))
        layout.addWidget(buttons)

        def on_save() -> None:
            commit_current()
            if not edits:
                dialog.accept()
                return
            self._backup_before_save("Power Devices")
            owned: set = set()
            errors: list = []
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                for rel, values in edits.items():
                    try:
                        core.stage_game_asset(self.active_mod, rel)
                        core.set_power_device(
                            core.mod_game_asset(self.active_mod, rel), values)
                        owned.add(rel)
                    except (ValueError, OSError) as exc:
                        errors.append(f"{Path(rel).name}: {exc}")
            finally:
                QApplication.restoreOverrideCursor()
            if errors:
                QMessageBox.critical(dialog, "Could Not Save Power Devices",
                                     "Some devices could not be saved:\n\n"
                                     + "\n".join(errors[:12]))
                return
            try:
                core.mark_workspace_editor(self.active_mod, "power", owned)
            except (ValueError, OSError):
                pass
            self._refresh_workspace()
            QMessageBox.information(dialog, "Power Generation",
                                    f"Saved {len(edits)} device(s).")
            dialog.accept()

        buttons.accepted.connect(on_save)
        buttons.rejected.connect(dialog.reject)
        ready["value"] = True
        show_device(devices[0])
        dialog.exec()

    def edit_canister_capacities(self) -> None:
        if self.active_mod is None:
            return
        try:
            canisters = loading.run(
                self, "Loading canisters...",
                lambda: core.list_canister_capacities(self.active_mod))
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Read Canisters", str(exc))
            return
        if not canisters:
            QMessageBox.information(self, "Canisters",
                                    "No resource canisters were found.")
            return

        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("Canister Capacities")
        dialog.setMinimumSize(680, 460)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(
            "Capacity is how many resources one canister holds. The change "
            "applies to every canister of that type."))

        table = QTableWidget(0, 2)
        table.setHorizontalHeaderLabels(["Canister", "Capacity"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        table.setColumnWidth(1, 200)
        table.verticalHeader().setVisible(False)
        layout.addWidget(table, 1)

        rows = []
        for canister in canisters:
            row = table.rowCount()
            table.insertRow(row)
            name_item = QTableWidgetItem(
                canister.get("display_name") or canister["name"])
            name_item.setFlags(name_item.flags() & ~Qt.ItemIsEditable)
            table.setItem(row, 0, name_item)
            capacity = QDoubleSpinBox()
            capacity.setRange(1.0, 1000000000.0)
            capacity.setDecimals(0)
            capacity.setSingleStep(10)
            capacity.setGroupSeparatorShown(True)
            capacity.setSuffix(" units")
            capacity.setValue(float(canister.get("capacity") or 0))
            table.setCellWidget(row, 1, capacity)
            rows.append((canister, capacity))

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        help_button = buttons.addButton("Help", QDialogButtonBox.ActionRole)
        help_button.clicked.connect(lambda: self.show_help(dialog))
        layout.addWidget(buttons)

        def on_save() -> None:
            changes = []
            for canister, capacity in rows:
                rel = str(canister.get("asset_rel") or "")
                if not rel:
                    continue
                old = float(canister.get("capacity") or 0)
                if capacity.value() == old:
                    continue
                changes.append((rel, capacity.value(), canister["name"]))
            if not changes:
                dialog.accept()
                return

            self._backup_before_save("Canister Capacities")
            owned: set[str] = set()
            errors: list[str] = []
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                for rel, value, name in changes:
                    try:
                        core.set_canister_capacities(
                            self.active_mod, {rel: value})
                        owned.add(rel)
                    except (ValueError, OSError) as exc:
                        errors.append(f"{name}: {exc}")
            finally:
                QApplication.restoreOverrideCursor()
            if owned:
                try:
                    core.mark_workspace_editor(
                        self.active_mod, "canisters", owned)
                except (ValueError, OSError):
                    pass
            if errors:
                if not owned:
                    core.discard_workspace_undo(self.active_mod)
                self._refresh_workspace()
                QMessageBox.critical(
                    dialog, "Could Not Save Canister Capacities",
                    "Some canisters could not be saved:\n\n"
                    + "\n".join(errors[:12]))
                return
            self._refresh_workspace()
            QMessageBox.information(
                dialog, "Canister Capacities",
                f"Saved {len(owned)} canister capacity change(s).")
            dialog.accept()

        buttons.accepted.connect(on_save)
        buttons.rejected.connect(dialog.reject)
        dialog.exec()

    def edit_catalog(self) -> None:
        """Move items around the research catalog and set unlock costs."""
        if self.active_mod is None:
            return
        try:
            pages = loading.run(self, "Loading the research catalog...",
                                lambda: core.read_catalog(self.active_mod))
        except Exception as exc:
            QMessageBox.critical(self, "Could Not Read the Catalog", str(exc))
            return
        window = catalog.CatalogWindow(pages, self)
        window.buttons.addButton("Help", QDialogButtonBox.ActionRole) \
            .clicked.connect(lambda: self.show_help(window))
        if window.exec() != QDialog.Accepted or not window.changed():
            return
        self._backup_before_save("Research Catalog")
        try:
            touched = loading.run(
                self, "Saving the research catalog...",
                lambda: core.save_catalog(self.active_mod, window.pages))
            core.mark_workspace_editor(self.active_mod, "catalog", touched)
        except Exception as exc:
            QMessageBox.critical(self, "Could Not Save the Catalog", str(exc))
            return
        finally:
            self._refresh_workspace()
        QMessageBox.information(
            self, "Research Catalog", "The catalog is saved.\n\nUse File > "
            "Export... to see it in the game.")

    def edit_research_items(self) -> None:
        if self.active_mod is None:
            return
        try:
            items = loading.run(
                self, "Loading research values...",
                lambda: core.list_research_items())
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Read Research Items", str(exc))
            return
        if not items:
            QMessageBox.information(self, "Research",
                                    "No researchable items were found.")
            return

        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("Research")
        dialog.setMinimumSize(760, 620)
        layout = QVBoxLayout(dialog)

        filter_edit = QLineEdit()
        filter_edit.setPlaceholderText("Filter researchable items...")
        layout.addWidget(filter_edit)

        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(["Item", "Byte value", "Research time"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        table.setColumnWidth(1, 120)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
        table.setColumnWidth(2, 140)
        table.verticalHeader().setVisible(False)
        layout.addWidget(table, 1)

        rows = []
        for item in items:
            row = table.rowCount()
            table.insertRow(row)
            name_item = QTableWidgetItem(item.get("display_name") or item["name"])
            name_item.setFlags(name_item.flags() & ~Qt.ItemIsEditable)
            table.setItem(row, 0, name_item)
            points = QDoubleSpinBox()
            points.setRange(0.0, 1000000.0)
            points.setDecimals(1)
            points.setValue(float(item.get("points") or 0))
            table.setCellWidget(row, 1, points)
            seconds = QDoubleSpinBox()
            seconds.setRange(0.0, 1000000.0)
            seconds.setDecimals(0)
            seconds.setValue(float(item.get("seconds") or 0))
            table.setCellWidget(row, 2, seconds)
            rows.append((item, points, seconds))

        def apply_filter(text: str) -> None:
            needle = text.strip().casefold()
            for row in range(table.rowCount()):
                cell = table.item(row, 0)
                hidden = bool(needle) and needle not in (cell.text().casefold()
                                                         if cell else "")
                table.setRowHidden(row, hidden)

        filter_edit.textChanged.connect(apply_filter)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        help_button = buttons.addButton("Help", QDialogButtonBox.ActionRole)
        help_button.clicked.connect(lambda: self.show_help(dialog))
        layout.addWidget(buttons)

        def on_save() -> None:
            self._backup_before_save("Research Chamber")
            owned: set = set()
            errors: list = []
            changed = 0
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                for item, points, seconds in rows:
                    old_points = float(item.get("points") or 0)
                    old_seconds = float(item.get("seconds") or 0)
                    if (points.value() == old_points
                            and seconds.value() == old_seconds):
                        continue
                    rel = item.get("rel") or ""
                    if not rel:
                        continue
                    try:
                        core.stage_game_asset(self.active_mod, rel)
                        core.set_research_item(
                            core.mod_game_asset(self.active_mod, rel),
                            points.value(), seconds.value())
                        owned.add(rel)
                        changed += 1
                    except (ValueError, OSError) as exc:
                        errors.append(f"{item.get('name')}: {exc}")
            finally:
                QApplication.restoreOverrideCursor()
            if errors:
                QMessageBox.critical(dialog, "Could Not Save Research",
                                     "Some items could not be saved:\n\n"
                                     + "\n".join(errors[:12]))
                return
            if changed == 0:
                core.discard_workspace_undo(self.active_mod)
                self._refresh_undo_action()
                dialog.accept()
                return
            try:
                core.mark_workspace_editor(self.active_mod, "research", owned)
            except (ValueError, OSError):
                pass
            self._refresh_workspace()
            QMessageBox.information(dialog, "Research",
                                    f"Saved {changed} research item(s).")
            dialog.accept()

        buttons.accepted.connect(on_save)
        buttons.rejected.connect(dialog.reject)
        dialog.exec()

    def show_edited_items(self) -> None:
        """Tile view: categories as columns, edited items first."""
        if self.active_mod is None:
            return
        data = self._load_item_data()
        if data is None:
            return
        try:
            editors = core.read_workspace_editors(self.active_mod)
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Read Items", str(exc))
            return
        items = data.get("items") or []
        edited_rels = {str(rel).replace("\\", "/")
                       for rel in editors.get("items", []) if rel}
        edited = [item for item in items
                  if item["asset_rel"] in edited_rels
                  and not item.get("custom")]

        categories = ["Edited"]
        grouped: dict[str, list[dict]] = {"Edited": edited}
        edited_ids = {id(item) for item in edited}
        for item in items:
            label = str(item.get("category_label") or "").strip()
            if not label:
                # Uncategorized items stay out of the grid; the full editor
                # (Browse All Items) still lists them.
                continue
            if id(item) in edited_ids:
                # Edited items live in the first column only.
                continue
            if label not in grouped:
                grouped[label] = []
                categories.append(label)
            grouped[label].append(item)
        categories = [name for name in categories if grouped.get(name)]

        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("Edited Items")
        dialog.setMinimumSize(980, 640)
        layout = QVBoxLayout(dialog)
        intro = theme.Explanation(
            "The first column lists items this mod has edited. The other "
            "columns follow the catalog categories. Double-click an item to "
            "edit it.")
        layout.addWidget(intro)

        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        columns_widget = QWidget()
        columns_layout = QHBoxLayout(columns_widget)
        columns_layout.setContentsMargins(0, 0, 0, 0)
        for category in categories:
            column = QVBoxLayout()
            heading = QLabel(
                f"{category} ({len(grouped[category])})")
            heading.setStyleSheet("font-weight: bold;")
            column.addWidget(heading)
            listing = QListWidget()
            listing.setMinimumWidth(210)
            for item in grouped[category]:
                label = (item.get("display_name") or item.get("internal_name")
                         or "Item")
                entry_item = QListWidgetItem(label)
                entry_item.setData(Qt.UserRole, item["asset_rel"])
                entry_item.setToolTip(item.get("item_path") or "")
                listing.addItem(entry_item)
            listing.itemDoubleClicked.connect(
                lambda entry_item: self.edit_items(
                    focus_rel=str(entry_item.data(Qt.UserRole) or "")))
            column.addWidget(listing, 1)
            columns_layout.addLayout(column, 1)
        area.setWidget(columns_widget)
        layout.addWidget(area, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        browse = buttons.addButton("Browse All Items", QDialogButtonBox.ActionRole)
        browse.clicked.connect(self.edit_items)
        help_button = buttons.addButton("Help", QDialogButtonBox.ActionRole)
        help_button.clicked.connect(lambda: self.show_help(dialog))
        buttons.rejected.connect(dialog.reject)
        buttons.button(QDialogButtonBox.Close).clicked.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def add_item(self) -> None:
        self._item_builder()

    def edit_custom_item(self, item_id: str | None) -> None:
        if item_id:
            self._item_builder(str(item_id))

    def _locate_folder(self, title: str, save) -> bool:
        """Ask for a folder and hand it to one of core's save functions."""
        folder = QFileDialog.getExistingDirectory(self, title, str(Path.home()))
        if not folder:
            return False
        try:
            save(folder)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, title, str(exc))
            return False
        QMessageBox.information(self, title, f"Saved:\n{folder}")
        return True

    def locate_game_folder(self) -> None:
        if self._locate_folder("Locate the ASTRONEER Folder",
                               core.save_game_folder):
            self._prepare_game_files()

    def locate_unreal_folder(self) -> None:
        self._locate_folder("Locate the UE_4.27 Folder",
                            core.save_unreal_folder)

    def _locate_kit_project(self) -> bool:
        """Help the user point AOY at the ModdingKit's Astro.uproject."""
        if core.kit_available():
            return True
        guide_url = ("https://astroneermodding.readthedocs.io/en/latest/"
                     "guides/kitSetup.html")
        while True:
            box = QMessageBox(self)
            box.setWindowTitle("Astroneer ModdingKit Required")
            box.setIcon(QMessageBox.Warning)
            box.setText(
                "Custom items are built in the Astroneer ModdingKit, and AOY "
                "couldn't find it on this PC.")
            box.setInformativeText(
                "If you already installed the ModdingKit, click Locate "
                "Astro.uproject... and pick the Astro.uproject inside the "
                "ModdingKit folder (for example "
                "C:\\Users\\You\\Astroneer Modding\\ModdingKit-master\\"
                "Astro.uproject).\n\nIf you haven't installed it yet, click "
                "Open Setup Guide.")
            locate = box.addButton("Locate Astro.uproject...",
                                   QMessageBox.AcceptRole)
            guide = box.addButton("Open Setup Guide", QMessageBox.ActionRole)
            box.addButton("Cancel", QMessageBox.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            if clicked == guide:
                QDesktopServices.openUrl(QUrl(guide_url))
                return False
            if clicked != locate:
                return False
            start = Path.home() / "Astroneer Modding"
            chosen, _selected = QFileDialog.getOpenFileName(
                self, "Locate Astro.uproject",
                str(start if start.is_dir() else Path.home()),
                "Unreal project (Astro.uproject *.uproject);;All files (*)")
            if not chosen:
                return False
            try:
                core.save_kit_project(chosen)
            except (ValueError, OSError) as exc:
                QMessageBox.warning(
                    self, "Astroneer ModdingKit Required",
                    "That file could not be used as the ModdingKit:\n\n"
                    f"{exc}\n\nPick the Astro.uproject inside the ModdingKit "
                    "folder.")
                continue
            if core.kit_available():
                return True
            QMessageBox.warning(
                self, "Astroneer ModdingKit Required",
                "AOY still could not read that Astro.uproject. Pick the one "
                "inside the ModdingKit folder (for example "
                "Astroneer Modding\\ModdingKit-master\\Astro.uproject).")

    def rebuild_all(self) -> None:
        """Make every asset in the mod again, in the order they need."""
        if self.active_mod is None:
            return
        try:
            items = core.read_item_plan(self.active_mod).get("items") or []
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Read Items", str(exc))
            return
        if not items and not core.mod_asset_files(self.active_mod):
            QMessageBox.information(self, "Rebuild All",
                                    "There is nothing in this mod yet.")
            return
        # Only items of your own are made with Unreal.
        if items and not core.kit_available() and not self._locate_kit_project():
            return
        self._backup_before_save("Rebuild All")
        try:
            failed = loading.run(
                self, "Rebuilding your mod...",
                lambda say: core.rebuild_all_assets(self.active_mod, say),
                talks=True)
        except Exception as exc:
            QMessageBox.critical(self, "Could Not Rebuild", str(exc))
            return
        self._refresh_workspace()
        if failed:
            QMessageBox.warning(self, "Some Things Were Not Saved",
                                "\n\n".join(failed))
        else:
            QMessageBox.information(
                self, "Rebuild All",
                "Everything in your mod is rebuilt.\n\n"
                "Use File > Export... to try them in the game.")

    def render_all_previews(self) -> None:
        """Get every catalog picture and model ready ahead of time."""
        def work(say):
            done = {"count": 0}

            def tick(_path):
                done["count"] += 1
                say(f"Getting pictures ready... {done['count']} done")

            return core.render_all_previews(self.active_mod, progress=tick)

        try:
            result = loading.run(
                self, "Getting all the game's pictures ready...", work,
                talks=True)
        except Exception as exc:
            QMessageBox.critical(self, "Could Not Render Previews", str(exc))
            return
        rendered = int(result.get("rendered") or 0)
        skipped = int(result.get("skipped") or 0)
        if skipped:
            QMessageBox.warning(
                self, "Render All Previews",
                f"{rendered} picture(s) are ready, but {skipped} could not "
                "be made.")
        else:
            QMessageBox.information(
                self, "Render All Previews",
                f"All {rendered} game pictures are ready.")

    def _list_slots_in_menu(self) -> None:
        """Put the game's slots and this mod's own ones under Edit Slot."""
        self.edit_slot_menu.clear()
        mod = self.active_mod
        self.edit_slot_menu.menuAction().setEnabled(mod is not None)
        if mod is None:
            return

        def add(slot, edit):
            self.edit_slot_menu.addAction(slot["name"]).triggered.connect(
                lambda _checked=False, i=slot["id"]: getattr(self, edit)(i))
        for slot in core.list_game_slots(mod):
            add(slot, "edit_game_slot")
        own = core.list_slot_types(mod)
        if own:
            self.edit_slot_menu.addSeparator()
        for slot in own:
            add(slot, "edit_slot_type")

    def add_slot_type(self) -> None:
        """Design a new custom slot type for this mod's item IOs."""
        if self.active_mod is None:
            return
        self.edit_slot_type(None)

    def edit_slot_type(self, slot_id: str | None, parent=None) -> list[dict]:
        """Open the slot designer. Gives back the slots there are after it."""
        if self.active_mod is None:
            return []
        self._design_slot(slot_id, parent or self)
        return core.list_slot_types(self.active_mod)

    def _design_slot(self, slot_id: str | None, parent) -> None:
        slot = None
        if slot_id is not None:
            slot = next(
                (entry for entry in core.list_slot_types(self.active_mod)
                 if entry["id"] == slot_id), None)
            if slot is None:
                return
        dialog = slotdesigner.SlotDesignerDialog(
            slot, parent, slot_types=core.list_slot_types(self.active_mod))
        result = dialog.exec()
        if result == 2 and dialog.deleted:
            if slot is not None:
                core.delete_slot_type(self.active_mod, slot["id"])
                self._refresh_workspace()
            return
        if result != QDialog.Accepted:
            return
        try:
            core.save_slot_type(self.active_mod, dialog.slot_data())
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Save Slot Type", str(exc))
            return
        self._refresh_workspace()

    def edit_game_slot(self, slot_id: str) -> None:
        """Choose what fits in one of the game's own slots."""
        if self.active_mod is None:
            return
        slot = next(s for s in core.list_game_slots(self.active_mod)
                    if s["id"] == slot_id)
        dialog = slotdesigner.SlotDesignerDialog(slot, self)
        result = dialog.exec()
        normal = result == 2 and dialog.back_to_normal
        if not normal and result != QDialog.Accepted:
            return
        fits = dialog.slot_data()["fits"]
        if not normal and fits == slot["fits"]:
            return
        try:
            core.backup_workspace(self.active_mod, f"Edit {slot['name']} slot")
            if normal:
                core.reset_game_slot(self.active_mod, slot_id)
            else:
                core.save_game_slot(self.active_mod, slot_id, fits)
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Change the Slot", str(exc))
        self._refresh_workspace()

    def add_note(self) -> None:
        """Write a note, or use a file, to keep inside the mod."""
        self.edit_note("")

    def edit_note(self, name: str) -> None:
        if self.active_mod is None:
            return
        text = ""
        if name:
            path = next((Path(note["path"])
                         for note in core.list_mod_notes(self.active_mod)
                         if note["name"] == name), None)
            if path is None:
                return
            try:
                text = path.read_bytes().decode("utf-8-sig")
            except (OSError, UnicodeDecodeError):
                # Not plain text AOY can save again, so leave it to Windows.
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
                return
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit Note" if name else "Add Note")
        dialog.setMinimumSize(460, 340)
        layout = QVBoxLayout(dialog)
        hint = theme.Explanation(
            "People who open your mod can read this. "
            "It doesn't change the game.")
        layout.addWidget(hint)
        name_edit = QLineEdit(name)
        name_edit.setPlaceholderText("Name, like Read Me or Credits")
        layout.addWidget(name_edit)
        box = QPlainTextEdit(text)
        box.setPlaceholderText("Type your note here")
        layout.addWidget(box, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        if not name:
            file_button = buttons.addButton(
                "Use a File...", QDialogButtonBox.ActionRole)
            file_button.clicked.connect(
                lambda: dialog.reject() if self._add_note_file() else None)
        while dialog.exec() == QDialog.Accepted:
            new = name_edit.text().strip() or "Note"
            try:
                try:
                    saved = core.write_mod_note(
                        self.active_mod, new, box.toPlainText(),
                        overwrite=bool(name) and new == name)
                except FileExistsError:
                    if not self._replace_note(new):
                        return
                    saved = core.write_mod_note(
                        self.active_mod, new, box.toPlainText(),
                        overwrite=True)
            except (ValueError, OSError) as exc:
                QMessageBox.critical(self, "Could Not Save Note", str(exc))
                continue
            if name and saved["name"].casefold() != name.casefold():
                core.remove_mod_note(self.active_mod, name)
            self._refresh_workspace()
            return

    def _replace_note(self, name: str) -> bool:
        return QMessageBox.question(
            self, "Replace Note?",
            f"A note named {name} is already in this mod.\n\n"
            "Replace it?") == QMessageBox.Yes

    def _add_note_file(self) -> bool:
        """Copy a .txt or .md file into the mod; True when it is there."""
        path, _selected = QFileDialog.getOpenFileName(
            self, "Pick a Note", "", "Notes (*.txt *.md)")
        if not path:
            return False
        try:
            try:
                core.add_mod_note(self.active_mod, path)
            except FileExistsError:
                if not self._replace_note(Path(path).name):
                    return False
                core.add_mod_note(self.active_mod, path, overwrite=True)
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Add Note", str(exc))
            return False
        self._refresh_workspace()
        return True

    def show_notes(self) -> None:
        """List the notes inside the mod; open, add or remove them."""
        if self.active_mod is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Notes")
        dialog.setMinimumSize(420, 300)
        layout = QVBoxLayout(dialog)
        title = QLabel("Notes")
        title.setObjectName("title")
        layout.addWidget(title)
        hint = theme.Explanation(
            "Notes ride inside the mod for anyone who opens it. "
            "They never change how it works in game.")
        layout.addWidget(hint)
        listing = QListWidget()
        layout.addWidget(listing, 1)
        row = QHBoxLayout()
        open_button = QPushButton("Open")
        remove_button = QPushButton("Remove")
        add_button = QPushButton("Add Note...")
        row.addWidget(open_button)
        row.addWidget(remove_button)
        row.addStretch(1)
        row.addWidget(add_button)
        layout.addLayout(row)
        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_button = QPushButton("Close")
        close_row.addWidget(close_button)
        layout.addLayout(close_row)
        close_button.clicked.connect(dialog.reject)

        def refresh() -> None:
            notes = core.list_mod_notes(self.active_mod)
            listing.clear()
            for note in notes:
                listing.addItem(note["name"])
            if notes:
                listing.setCurrentRow(0)
            open_button.setEnabled(bool(notes))
            remove_button.setEnabled(bool(notes))
            if not notes:
                dialog.accept()

        def selected() -> str:
            item = listing.currentItem()
            return item.text() if item is not None else ""

        def open_selected() -> None:
            if selected():
                self.edit_note(selected())
                refresh()

        def remove_selected() -> None:
            name = selected()
            if not name:
                return
            if QMessageBox.question(
                    dialog, "Remove Note?",
                    f"Remove the note {name} from this mod?") \
                    != QMessageBox.Yes:
                return
            core.remove_mod_note(self.active_mod, name)
            refresh()
            self._refresh_workspace()

        def add_here() -> None:
            self.add_note()
            refresh()

        open_button.clicked.connect(open_selected)
        remove_button.clicked.connect(remove_selected)
        add_button.clicked.connect(add_here)
        listing.itemDoubleClicked.connect(lambda _item: open_selected())
        refresh()
        dialog.exec()

    def _item_builder(self, item_id: str | None = None) -> None:
        """Create a custom item, or edit one that already exists."""
        if self.active_mod is None:
            return
        if not core.kit_available() and not self._locate_kit_project():
            return
        data = self._load_item_data()
        if data is None:
            return
        try:
            plan = core.read_item_plan(self.active_mod)
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Read Items", str(exc))
            return
        items = data.get("items") or []
        if not items:
            QMessageBox.information(self, "Add Item",
                                    "No item types were found in the game.")
            return
        made = plan.get("items") or []
        entry = item = None
        if item_id:
            entry = next((e for e in made if str(e.get("id")) == item_id), None)
            if entry is None:
                QMessageBox.critical(self, "Custom Item Missing",
                                     f"No custom item named {item_id} was found.")
                return
            item = next((i for i in items if i["asset_rel"]
                         == str(entry.get("asset_rel") or "")), None)

        def build(action: str, payload: dict) -> None:
            self._backup_before_save("Edit Item" if entry else "Add Item")
            if action == "update":
                def work():
                    return core.update_custom_item(
                        self.active_mod, payload["id"], payload["changes"])
            else:
                def work():
                    return core.create_custom_item(
                        self.active_mod, "", payload["class_name"],
                        payload["changes"])
            loading.run(builder, "Building your item with Unreal Engine.\n"
                                 "This takes about a minute.", work)

        def remove(name: str) -> None:
            self._backup_before_save("Delete Item")
            core.delete_custom_item(self.active_mod, name)
            core.prune_workspace_editors(self.active_mod)

        builder = itembuilder.ItemBuilder(
            data, build, [str(e.get("id")) for e in made], entry, item,
            remove, self.show_help, self,
            slot_types=core.list_slot_types(self.active_mod),
            edit_slot=self.edit_slot_type)
        if builder.exec() != QDialog.Accepted:
            return
        self._refresh_workspace()
        if entry is None:
            QMessageBox.information(
                self, "Item Created",
                f"{builder.name.text().strip()} is ready and has its own tile."
                "\n\nUse File > Export... to try it in the game.")

    def _load_item_data(self):
        """Load the item catalogue; None if it failed."""
        try:
            return loading.run(
                self, "Loading the game's items...",
                lambda: core.item_editor_data(self.active_mod))
        except Exception as exc:
            QMessageBox.critical(self, "Could Not Read Items", str(exc))
            return None

    def edit_items(self, focus_rel: str | None = None) -> None:
        if self.active_mod is None:
            return
        data = self._load_item_data()
        if data is None:
            return
        items = data.get("items") or []
        if not items:
            QMessageBox.information(self, "Item Editor",
                                    "No editable item types were found.")
            return
        categories = data.get("categories") or []
        models = {e["value"]: e for e in itembuilder.model_choices(data)}
        icons = {e["value"]: e for e in itembuilder.icon_choices(data)}
        by_rel = {item["asset_rel"]: item for item in items}

        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("Edit Items")
        dialog.setMinimumSize(1040, 720)
        layout = QVBoxLayout(dialog)

        body = QHBoxLayout()
        left = QVBoxLayout()
        filter_edit = QLineEdit()
        filter_edit.setPlaceholderText("Filter items...")
        item_list = QListWidget()
        item_list.setMinimumWidth(340)
        item_list.setMaximumWidth(420)
        item_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left.addWidget(filter_edit)
        left.addWidget(item_list, 1)
        body.addLayout(left)

        right = QVBoxLayout()
        header = QLabel("Select an item")
        header.setObjectName("detailTitle")
        right.addWidget(header)

        form = QFormLayout()
        name_edit = QLineEdit()
        name_edit.setPlaceholderText("Name shown in the catalog and tooltips")
        description_edit = QPlainTextEdit()
        description_edit.setPlaceholderText(
            "Description shown in the item tooltip")
        description_edit.setFixedHeight(90)

        look = {"icon": "", "mesh": ""}     # What the open item uses.
        icon_menu, mesh_menu = QMenu(dialog), QMenu(dialog)
        icon_card = itembuilder.Card("Icon", icon_menu)
        mesh_card = itembuilder.Card("Catalog model", mesh_menu)
        cards = QHBoxLayout()
        cards.addWidget(icon_card, 1)
        cards.addWidget(mesh_card, 1)

        square_check = QCheckBox("Show a square behind the icon")

        category_combo = QComboBox()
        category_combo.addItem("No category", "")
        for category in categories:
            category_combo.addItem(category.get("label")
                                   or category.get("name") or "",
                                   category.get("path") or "")

        category_order = QSpinBox()
        category_order.setRange(0, 9999)
        category_order.setToolTip(
            "Order inside the chosen catalog category. Lower numbers show first.")
        variation_order = QSpinBox()
        variation_order.setRange(0, 9999)
        variation_order.setToolTip(
            "Order among variants that share a base item. Ignored when the "
            "item has no base item.")

        catalog_hint = QLabel(
            "This item is not in the game's catalog, so it has no page, place "
            "or model to change.")
        catalog_hint.setObjectName("detailHint")
        catalog_hint.setWordWrap(True)

        form.addRow("Display name:", name_edit)
        form.addRow("Description:", description_edit)
        form.addRow("Look:", cards)
        form.addRow("", square_check)
        form.addRow("Catalog page:", category_combo)
        form.addRow("Place on the page:", category_order)
        form.addRow("Place in its group:", variation_order)
        form.addRow("", catalog_hint)
        right.addLayout(form)
        right.addStretch(1)
        body.addLayout(right, 1)
        layout.addLayout(body, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        help_button = buttons.addButton("Help", QDialogButtonBox.ActionRole)
        help_button.clicked.connect(lambda: self.show_help(dialog))
        layout.addWidget(buttons)

        drafts: dict[str, dict] = {}
        current = {"rel": None}

        def defaults(item: dict) -> dict:
            default_name = str(item.get("name_text") or "").strip()
            if not item.get("has_name") and not default_name:
                # Items such as the Fault Finder have no Name property; the
                # list shows a name derived from their description. Keep that
                # visible without treating it as a pending change.
                default_name = str(item.get("display_name") or "").strip()
            return {
                "name": default_name,
                "description": str(item.get("description_text") or "").strip()
                if item.get("has_description") else "",
                "icon": str(item.get("icon_path") or "")
                if item.get("has_icon") else "",
                "square_icon_background": bool(item.get("square_background"))
                if item.get("has_square") else False,
                "category": str(item.get("category") or "")
                if item.get("has_category") else "",
                "category_sequence": int(item.get("category_sequence") or 0)
                if item.get("has_category_sequence") else 0,
                "variation_sequence": int(item.get("variation_sequence") or 0)
                if item.get("has_variation_sequence") else 0,
                "catalog_mesh": str(item.get("catalog_mesh") or "")
                if item.get("has_catalog_mesh") else "",
            }

        def show_look() -> None:
            icon, mesh = look["icon"], look["mesh"]
            icon_card.show_choice(itembuilder.asset_name(icon, icons),
                                  game_icon(icon), True)
            mesh_card.show_choice(
                itembuilder.asset_name(mesh, models),
                game_icon(models[mesh]["picture"]) if mesh in models
                else QPixmap(), True)

        def use(kind: str, path: str) -> None:
            look[kind] = path
            show_look()

        def choose(kind: str, title: str, entries: dict) -> None:
            chosen = itembuilder.pick(title, entries.values(), look[kind],
                                      dialog)
            if chosen:
                use(kind, chosen)

        def commit_current() -> None:
            rel = current["rel"]
            if rel is None:
                return
            drafts[rel] = {
                "name": name_edit.text().strip(),
                "description": description_edit.toPlainText().strip(),
                "icon": look["icon"],
                "square_icon_background": square_check.isChecked(),
                "category": str(category_combo.currentData() or ""),
                "category_sequence": int(category_order.value()),
                "variation_sequence": int(variation_order.value()),
                "catalog_mesh": look["mesh"],
            }

        def load_item(rel: str) -> None:
            item = by_rel.get(rel)
            if item is None:
                return
            current["rel"] = rel
            draft = drafts.setdefault(rel, defaults(item))
            header.setText(item.get("display_name") or item.get("internal_name")
                           or "Item")
            name_edit.setText(draft["name"])
            description_edit.setPlainText(draft["description"])
            square_check.setChecked(bool(draft["square_icon_background"]))
            category_edit = draft["category"]
            index = category_combo.findData(category_edit)
            if index < 0 and category_edit:
                category_combo.addItem(
                    item.get("category_label") or core.pretty_item_name(
                        category_edit.rsplit("/", 1)[-1]),
                    category_edit)
                index = category_combo.findData(category_edit)
            category_combo.setCurrentIndex(max(0, index))
            category_order.setValue(int(draft["category_sequence"]))
            variation_order.setValue(int(draft["variation_sequence"]))
            look.update(icon=draft["icon"], mesh=draft["catalog_mesh"])
            show_look()

            catalog = bool(item.get("has_catalog"))
            category_combo.setEnabled(catalog)
            category_order.setEnabled(catalog)
            variation_order.setEnabled(catalog)
            mesh_card.setEnabled(catalog)
            catalog_hint.setVisible(not catalog)

        def apply_filter(text: str) -> None:
            needle = text.strip().casefold()
            for row in range(item_list.count()):
                entry_item = item_list.item(row)
                haystack = (entry_item.text() + " "
                            + str(entry_item.data(Qt.UserRole + 1)
                                  or "")).casefold()
                entry_item.setHidden(bool(needle) and needle not in haystack)

        filter_edit.textChanged.connect(apply_filter)

        names = [str(item.get("display_name") or item.get("internal_name"))
                 for item in items]
        for item, name in zip(items, names):
            if names.count(name) > 1:       # Tell namesakes apart.
                name += f"  ({item.get('internal_name')})"
            if item.get("custom"):
                name += "  · custom"
            entry_item = QListWidgetItem(name)
            entry_item.setData(Qt.UserRole, item["asset_rel"])
            entry_item.setData(Qt.UserRole + 1, item.get("internal_name") or "")
            item_list.addItem(entry_item)

        def on_row_changed(row: int) -> None:
            if not (0 <= row < item_list.count()):
                return
            entry_item = item_list.item(row)
            if entry_item is None:
                return
            rel = entry_item.data(Qt.UserRole)
            if rel == current["rel"]:
                return
            # Keep edits made on the item that is being left behind.
            commit_current()
            load_item(rel)

        item_list.currentRowChanged.connect(on_row_changed)
        def upload_editor_mesh() -> None:
            mesh, _selected = QFileDialog.getOpenFileName(
                dialog, "Pick Your Model", "", "Models (*.fbx *.obj)")
            if not mesh:
                return
            mesh_name = core._safe_asset_name(Path(mesh).stem)
            try:
                result = loading.run(
                    dialog, "Preparing your model with Unreal Engine.\n"
                            "The first one can take a few minutes.",
                    lambda: core.build_static_mesh(
                        self.active_mod, mesh, mesh_name))
            except Exception as exc:
                QMessageBox.critical(dialog, "Could Not Build Mesh", str(exc))
                return
            use("mesh", result["object_path"])
            QMessageBox.information(
                dialog, "Model Ready",
                "Your model is ready. Click Save to use it.")

        icon_menu.addAction("Pick a Game Icon...", lambda: choose(
            "icon", "Pick an Icon", icons))
        icon_menu.addAction("Use No Icon", lambda: use("icon", ""))
        mesh_menu.addAction("Pick a Game Model...", lambda: choose(
            "mesh", "Pick a Model", models))
        mesh_menu.addAction("Use My Own Model...", upload_editor_mesh)
        mesh_menu.addAction("Use No Model", lambda: use("mesh", ""))

        if item_list.count() > 0:
            target_row = 0
            if focus_rel:
                for row in range(item_list.count()):
                    if item_list.item(row).data(Qt.UserRole) == focus_rel:
                        target_row = row
                        break
            item_list.setCurrentRow(target_row)
            if focus_rel:
                filter_edit.clear()
                item_list.scrollToItem(item_list.item(target_row))

        def on_save() -> None:
            commit_current()
            changed: list[tuple[str, dict]] = []
            for rel, item in by_rel.items():
                draft = drafts.get(rel)
                if draft is None:
                    continue
                original = defaults(item)
                changes = {}
                for key in ("name", "description", "icon",
                            "square_icon_background", "category",
                            "category_sequence", "variation_sequence",
                            "catalog_mesh"):
                    if draft.get(key) != original.get(key):
                        changes[key] = draft.get(key)
                if not item.get("has_catalog"):
                    for key in ("category", "category_sequence",
                                "variation_sequence", "catalog_mesh"):
                        changes.pop(key, None)
                if changes:
                    changed.append((rel, changes))
            if not changed:
                dialog.accept()
                return
            self._backup_before_save("Item Editor")
            owned: set[str] = set()
            errors: list[str] = []
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                for rel, changes in changed:
                    try:
                        core.set_item_details(self.active_mod, rel, changes)
                        owned.add(rel)
                    except (ValueError, OSError) as exc:
                        errors.append(f"{by_rel[rel].get('display_name')}: {exc}")
            finally:
                QApplication.restoreOverrideCursor()
            if errors:
                QMessageBox.critical(dialog, "Could Not Save Items",
                                     "Some items could not be saved:\n\n"
                                     + "\n".join(errors[:12]))
                return
            try:
                core.mark_workspace_editor(self.active_mod, "items", owned)
            except (ValueError, OSError):
                pass
            self._refresh_workspace()
            QMessageBox.information(dialog, "Item Editor",
                                    f"Saved {len(owned)} item(s).")
            dialog.accept()

        buttons.accepted.connect(on_save)
        buttons.rejected.connect(dialog.reject)
        dialog.exec()

    def edit_station_recipes(self, station: str) -> None:
        """Open the window of one crafting station."""
        if self.active_mod is None:
            return
        state = {
            "station": station,
            "outputs": {},
            "output_dirty": {},
            "recipe_edits": {},
            "soil_rows": [],
            "commit": None,
            "output": None,
            "soil_dirty": False,
            "planet_editor": None,
        }
        choice_cache: dict = {"items": None}
        usage_cache: dict = {"index": None}
        recipe_cache: dict = {}

        def item_choices() -> list:
            if choice_cache["items"] is None:
                QApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    # Station recipes are ingredients/outputs that the game
                    # charges as vanilla resources, so modded items are not
                    # offered here.
                    entries = core.list_item_types()
                except (ValueError, OSError):
                    entries = []
                finally:
                    QApplication.restoreOverrideCursor()
                choice_cache["items"] = [
                    (entry.get("display_name") or entry["name"], entry["path"])
                    for entry in entries]
            return choice_cache["items"]

        def make_item_combo(path: str) -> QComboBox:
            combo = QComboBox()
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.NoInsert)
            combo.setMinimumWidth(260)
            for display, value in item_choices():
                combo.addItem(display, value)
            if path:
                index = combo.findData(path)
                if index < 0:
                    leaf = path.rstrip("/").rsplit("/", 1)[-1]
                    for i in range(combo.count()):
                        data = str(combo.itemData(i) or "")
                        if data.rstrip("/").rsplit("/", 1)[-1] == leaf:
                            index = i
                            break
                if index < 0:
                    combo.addItem(core.pretty_item_name(path.rsplit("/", 1)[-1]), path)
                    index = combo.count() - 1
                combo.setCurrentIndex(index)
            completer = combo.completer()
            if completer is not None:
                completer.setFilterMode(Qt.MatchContains)
                completer.setCaseSensitivity(Qt.CaseInsensitive)
            return combo

        def cached_recipe(path: str) -> list:
            normalized = core.normalize_item_path(path)
            if normalized not in recipe_cache:
                try:
                    recipe_cache[normalized] = core.read_item_recipe(
                        self.active_mod, normalized)
                except (ValueError, OSError):
                    recipe_cache[normalized] = []
            return recipe_cache[normalized]

        def usage_for(path: str) -> list[str]:
            normalized = core.normalize_item_path(path)
            if usage_cache["index"] is None:
                QApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    usage_cache["index"] = core.recipe_usage_index(self.active_mod)
                except (ValueError, OSError):
                    usage_cache["index"] = {}
                finally:
                    QApplication.restoreOverrideCursor()
            return list(usage_cache["index"].get(normalized) or [])

        def load_outputs(station_name: str) -> list:
            if station_name not in state["outputs"]:
                try:
                    outputs = core.list_station_outputs(
                        station_name, self.active_mod)
                except (ValueError, OSError):
                    outputs = []
                state["outputs"][station_name] = outputs
                state["output_dirty"].setdefault(station_name, False)
            return state["outputs"].get(station_name) or []

        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle(station)
        dialog.setMinimumSize(820, 620)
        layout = QVBoxLayout(dialog)
        host = QWidget()
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(host, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        help_button = buttons.addButton("Help", QDialogButtonBox.ActionRole)
        help_button.clicked.connect(lambda: self.show_help(dialog))
        layout.addWidget(buttons)

        def _pick_path(combo: QComboBox) -> str:
            path = str(combo.currentData() or "")
            if not path:
                index = combo.findText(combo.currentText())
                if index >= 0:
                    path = str(combo.itemData(index) or "")
            return path

        def build_recipe_editor() -> None:
            load_outputs(state["station"])
            host_layout.addWidget(QLabel(f"What the {station} can make:"))
            output_row = QHBoxLayout()
            output_picker = QComboBox()
            output_picker.setMinimumWidth(280)
            output_row.addWidget(output_picker, 1)
            add_output_btn = QPushButton("+ Add Output")
            remove_output_btn = QPushButton("Remove Output")
            output_row.addWidget(add_output_btn)
            output_row.addWidget(remove_output_btn)
            host_layout.addLayout(output_row)
            shared_label = QLabel("")
            shared_label.setWordWrap(True)
            shared_label.setObjectName("detailHint")
            host_layout.addWidget(shared_label)
            host_layout.addWidget(QLabel("What it takes to make it:"))
            table = QTableWidget(0, 3)
            table.setHorizontalHeaderLabels(["Ingredient", "Count", ""])
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
            table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
            table.setColumnWidth(1, 100)
            table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
            table.setColumnWidth(2, 40)
            table.verticalHeader().setVisible(False)
            host_layout.addWidget(table, 1)
            add_row = QHBoxLayout()
            add_btn = QPushButton("+ Add Ingredient")
            add_row.addWidget(add_btn)
            add_row.addStretch(1)
            host_layout.addLayout(add_row)

            def remove_row(button: QPushButton) -> None:
                for row in range(table.rowCount()):
                    if table.cellWidget(row, 2) is button:
                        table.removeRow(row)
                        return

            def add_ingredient(name: str, path: str, count: float) -> None:
                row = table.rowCount()
                table.insertRow(row)
                table.setCellWidget(row, 0, make_item_combo(path))
                spin = QDoubleSpinBox()
                spin.setRange(0, 9999)
                spin.setDecimals(2)
                spin.setValue(float(count))
                table.setCellWidget(row, 1, spin)
                btn = QPushButton("✕")
                btn.setObjectName("rowbtn")
                btn.clicked.connect(lambda _c=False, b=btn: remove_row(b))
                table.setCellWidget(row, 2, btn)

            def recipe_matches(desired: list, baseline: list) -> bool:
                if len(desired) != len(baseline):
                    return False
                for left, right in zip(desired, baseline):
                    if (core.normalize_item_path(left.get("item_path"))
                            != core.normalize_item_path(right.get("item_path"))):
                        return False
                    try:
                        if abs(float(left.get("count") or 0)
                               - float(right.get("count") or 0)) > 1e-6:
                            return False
                    except (TypeError, ValueError):
                        return False
                return True

            def commit_recipe() -> None:
                item = state.get("output")
                if not item:
                    return
                desired = []
                for row in range(table.rowCount()):
                    combo = table.cellWidget(row, 0)
                    spin = table.cellWidget(row, 1)
                    if not isinstance(combo, QComboBox) or spin is None:
                        continue
                    path = _pick_path(combo)
                    if path:
                        desired.append({"item_path": path,
                                        "count": float(spin.value())})
                baseline = cached_recipe(item.get("item_path") or "")
                current = state["outputs"].get(state["station"]) or []
                if not any(core.normalize_item_path(entry.get("item_path"))
                           == core.normalize_item_path(item.get("item_path"))
                           for entry in current):
                    # The output was removed while its recipe was on screen.
                    state["recipe_edits"].pop(item["asset_rel"], None)
                    return
                if recipe_matches(desired, baseline):
                    state["recipe_edits"].pop(item["asset_rel"], None)
                else:
                    state["recipe_edits"][item["asset_rel"]] = {
                        "export": item["export"], "desired": desired}

            def refresh_shared_label() -> None:
                item = state.get("output")
                if not item:
                    shared_label.setText("")
                    return
                others = [label for label in usage_for(item.get("item_path"))
                          if label != state["station"]]
                if others:
                    shared_label.setText(
                        "⚠ This recipe is also shown by "
                        + ", ".join(others)
                        + ". Editing it changes every place it is used.")
                else:
                    shared_label.setText(
                        "This recipe is only used by this station.")

            def load_output(*_args) -> None:
                commit_recipe()
                path = str(output_picker.currentData() or "")
                item = next(
                    (entry for entry in (state["outputs"].get(state["station"]) or [])
                     if core.normalize_item_path(entry.get("item_path"))
                     == core.normalize_item_path(path)), None)
                state["output"] = item
                table.setRowCount(0)
                refresh_shared_label()
                if not item:
                    table.setEnabled(False)
                    add_btn.setEnabled(False)
                    return
                table.setEnabled(True)
                add_btn.setEnabled(True)
                pending = state["recipe_edits"].get(item["asset_rel"])
                if pending is not None:
                    ingredients = pending.get("desired") or []
                else:
                    try:
                        ingredients = core.read_station_recipe(
                            self.active_mod, item["asset_rel"], item["export"])
                    except (ValueError, OSError):
                        ingredients = cached_recipe(item.get("item_path") or "")
                for ingredient in ingredients:
                    add_ingredient(ingredient.get("item_name") or "",
                                   ingredient.get("item_path") or "",
                                   float(ingredient.get("count") or 1))

            def refresh_output_picker(select: str = "") -> None:
                current = select or str(output_picker.currentData() or "")
                output_picker.blockSignals(True)
                output_picker.clear()
                for entry in state["outputs"].get(state["station"]) or []:
                    output_picker.addItem(
                        entry.get("display_name") or entry.get("item_name")
                        or entry.get("item_path") or "",
                        entry.get("item_path") or "")
                index = output_picker.findData(current)
                if index >= 0:
                    output_picker.setCurrentIndex(index)
                output_picker.blockSignals(False)
                load_output()

            def add_output() -> None:
                chooser = QDialog(dialog)
                chooser.setWindowTitle(f"Add {state['station']} Output")
                chooser.setMinimumWidth(460)
                chooser_layout = QVBoxLayout(chooser)
                chooser_layout.addWidget(QLabel(
                    "Choose an item. The station will use the recipe that "
                    "item already has."))
                combo = make_item_combo("")
                chooser_layout.addWidget(combo)
                chooser_buttons = QDialogButtonBox(
                    QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
                chooser_buttons.accepted.connect(chooser.accept)
                chooser_buttons.rejected.connect(chooser.reject)
                chooser_layout.addWidget(chooser_buttons)
                if chooser.exec() != QDialog.Accepted:
                    return
                path = _pick_path(combo)
                if not path:
                    return
                normalized = core.normalize_item_path(path)
                outputs_now = state["outputs"].get(state["station"]) or []
                if any(core.normalize_item_path(entry.get("item_path")) == normalized
                       for entry in outputs_now):
                    QMessageBox.information(
                        dialog, "Already an Output",
                        "That item is already in this station's output list.")
                    return
                name = path.rstrip("/").rsplit("/", 1)[-1]
                display = combo.currentText().strip() or core.pretty_item_name(name)
                item_rel = core.item_asset_rel(normalized)
                item_export = "*"
                others = [label for label in usage_for(normalized)
                          if label != state["station"]]
                replace_recipe = False
                if others:
                    if not self._confirm_replace_recipe(dialog, display, others):
                        return
                    replace_recipe = True
                outputs_now.append({
                    "item_path": normalized,
                    "item_name": name,
                    "display_name": display,
                    "asset_rel": item_rel,
                    "export": item_export,
                })
                state["outputs"][state["station"]] = outputs_now
                state["output_dirty"][state["station"]] = True
                if replace_recipe:
                    # The user chose to remove the original recipe. Show an
                    # empty ingredient table and write the new recipe on Save.
                    state["recipe_edits"][item_rel] = {
                        "export": item_export, "desired": []}
                refresh_output_picker(normalized)

            def remove_output() -> None:
                outputs_now = state["outputs"].get(state["station"]) or []
                path = core.normalize_item_path(output_picker.currentData())
                item = next((entry for entry in outputs_now
                             if core.normalize_item_path(entry.get("item_path"))
                             == path), None)
                if item is None:
                    return
                name = item.get("display_name") or item.get("item_name") or path
                extra = ("\n\nThe station will have no outputs and will not "
                         "craft anything." if len(outputs_now) == 1 else "")
                if QMessageBox.question(
                        dialog, "Remove Output",
                        f"Remove {name} from {state['station']}?{extra}\n\n"
                        "The item type itself is not deleted.",
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No) != QMessageBox.Yes:
                    return
                state["recipe_edits"].pop(item.get("asset_rel") or "", None)
                remaining = [entry for entry in outputs_now if entry is not item]
                state["outputs"][state["station"]] = remaining
                state["output_dirty"][state["station"]] = True
                state["output"] = None
                refresh_output_picker()

            add_btn.clicked.connect(lambda: add_ingredient("", "", 1.0))
            output_picker.currentIndexChanged.connect(load_output)
            add_output_btn.clicked.connect(add_output)
            remove_output_btn.clicked.connect(remove_output)
            state["commit"] = commit_recipe
            state["output"] = None
            refresh_output_picker()

        def build_soil_editor() -> None:
            try:
                rows = core.list_soil_conversions(self.active_mod)
            except (ValueError, OSError) as exc:
                host_layout.addWidget(QLabel(str(exc)))
                return
            host_layout.addWidget(QLabel(
                "Outputs the Soil Centrifuge can produce, with their ratios."))
            table = QTableWidget(0, 3)
            table.setHorizontalHeaderLabels(["Output", "Ratio", ""])
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
            table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
            table.setColumnWidth(1, 100)
            table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
            table.setColumnWidth(2, 40)
            table.verticalHeader().setVisible(False)
            host_layout.addWidget(table, 1)
            row_btn = QHBoxLayout()
            add_btn = QPushButton("+ Add Output")
            row_btn.addWidget(add_btn)
            row_btn.addStretch(1)
            host_layout.addLayout(row_btn)

            def remove_row(button: QPushButton) -> None:
                for row in range(table.rowCount()):
                    if table.cellWidget(row, 2) is button:
                        table.removeRow(row)
                        return

            def add_soil_row(name: str, path: str, ratio: int) -> None:
                row = table.rowCount()
                table.insertRow(row)
                table.setCellWidget(row, 0, make_item_combo(path))
                spin = QSpinBox()
                spin.setRange(1, 1000)
                spin.setValue(int(ratio))
                table.setCellWidget(row, 1, spin)
                btn = QPushButton("✕")
                btn.setObjectName("rowbtn")
                btn.clicked.connect(lambda _c=False, b=btn: remove_row(b))
                table.setCellWidget(row, 2, btn)

            initial = [(core.normalize_item_path(entry.get("item_path")),
                        int(entry.get("ratio") or 1)) for entry in rows]

            def commit_soil() -> None:
                built = []
                for row in range(table.rowCount()):
                    combo = table.cellWidget(row, 0)
                    spin = table.cellWidget(row, 1)
                    if not isinstance(combo, QComboBox) or spin is None:
                        continue
                    path = str(combo.currentData() or "")
                    if not path:
                        index = combo.findText(combo.currentText())
                        if index >= 0:
                            path = str(combo.itemData(index) or "")
                    if path:
                        built.append({"item_path": path,
                                      "ratio": int(spin.value())})
                state["soil_rows"] = built
                signature = [(core.normalize_item_path(row["item_path"]),
                              int(row["ratio"])) for row in built]
                state["soil_dirty"] = signature != initial

            for entry in rows:
                add_soil_row(entry.get("display_name") or entry.get("item_name") or "",
                             entry.get("item_path") or "",
                             int(entry.get("ratio") or 1))
            add_btn.clicked.connect(lambda: add_soil_row("", "", 1))
            state["commit"] = commit_soil

        def build_gas_editor() -> None:
            try:
                planets = core.list_condenser_planets(self.active_mod)
            except (ValueError, OSError) as exc:
                planets = []
                host_layout.addWidget(QLabel(str(exc)))
            host_layout.addWidget(QLabel(
                "How much gas the condenser makes in each place:"))
            planet_editor = CondenserPlanetEditor(planets)
            host_layout.addWidget(planet_editor, 1)
            state["planet_editor"] = planet_editor
            state["commit"] = None

        def on_save() -> None:
            commit = state.get("commit")
            if callable(commit):
                commit()
            self._backup_before_save(station)
            owned: set = set()
            errors: list = []
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                for station_name, dirty in state["output_dirty"].items():
                    if not dirty:
                        continue
                    try:
                        core.set_station_outputs(
                            self.active_mod, station_name,
                            state["outputs"].get(station_name) or [])
                        owned.add(core.STATION_OUTPUT_LISTS[station_name])
                    except (ValueError, OSError) as exc:
                        errors.append(f"{station_name} outputs: {exc}")
                for rel, payload in state["recipe_edits"].items():
                    try:
                        core.set_station_recipe(
                            self.active_mod, rel, payload["export"],
                            payload["desired"])
                        owned.add(rel)
                    except (ValueError, OSError) as exc:
                        errors.append(f"{Path(rel).name}: {exc}")
                if state.get("soil_dirty"):
                    try:
                        core.set_soil_conversions(
                            self.active_mod, state.get("soil_rows") or [])
                        owned.add(core.SOIL_CONVERSION_TABLE)
                    except (ValueError, OSError) as exc:
                        errors.append(f"Soil Centrifuge: {exc}")
                planet_editor = state.get("planet_editor")
                if planet_editor is not None:
                    for planet_name, amounts in planet_editor.dirty_planets().items():
                        try:
                            core.set_condenser_planet(
                                self.active_mod, planet_name, amounts)
                            owned.update(core.condenser_files(planet_name))
                        except (ValueError, OSError) as exc:
                            errors.append(f"{planet_name} gas amounts: {exc}")
            finally:
                QApplication.restoreOverrideCursor()
            if errors:
                if not owned:
                    core.discard_workspace_undo(self.active_mod)
                    self._refresh_undo_action()
                QMessageBox.critical(dialog, f"Could Not Save {station}",
                                     "\n".join(errors[:12]))
                return
            if not owned:
                core.discard_workspace_undo(self.active_mod)
                self._refresh_undo_action()
                dialog.accept()
                return
            try:
                core.mark_workspace_editor(
                    self.active_mod, core.STATION_EDITORS[station], owned)
            except (ValueError, OSError):
                pass
            self._refresh_workspace()
            QMessageBox.information(dialog, station,
                                    f"{station} changes saved.")
            dialog.accept()

        buttons.accepted.connect(on_save)
        buttons.rejected.connect(dialog.reject)
        {"Soil Centrifuge": build_soil_editor,
         "Atmospheric Condenser": build_gas_editor}.get(
            station, build_recipe_editor)()
        dialog.exec()

    def edit_tappable_plants(self) -> None:
        if self.active_mod is None:
            return
        try:
            plants = loading.run(
                self, "Loading plants...",
                lambda: core.list_tappable_plants())
        except (ValueError, OSError) as exc:
            QMessageBox.critical(self, "Could Not Read Tappable Plants", str(exc))
            return
        if not plants:
            QMessageBox.information(self, "Tappable Plants",
                                    "No tappable plants were found.")
            return

        try:
            resources = loading.run(self, "Loading resources...",
                                    core.resource_trade_items)
        except (ValueError, OSError):
            resources = []
        item_choices: list[tuple[str, str]] = []
        seen_paths: set[str] = set()
        for entry in resources:
            path = str(entry.get("path") or "")
            if not path or path in seen_paths:
                continue
            seen_paths.add(path)
            item_choices.append((entry.get("display_name")
                                 or core.pretty_item_name(entry["name"]), path))
        item_choices.sort(key=lambda pair: pair[0].casefold())

        def choice_for(path: str, name: str) -> tuple[str, str]:
            if path and path not in seen_paths:
                item_choices.append((name or core.pretty_item_name(path.rsplit("/", 1)[-1]),
                                     path))
                seen_paths.add(path)
            return (name or core.pretty_item_name(path.rsplit("/", 1)[-1]), path)

        edits: dict[str, dict] = {}
        current = {"plant": None}

        dialog = QDialog(self)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowMinMaxButtonsHint)
        dialog.setWindowTitle("Tappable Plants")
        dialog.setMinimumSize(900, 640)
        layout = QVBoxLayout(dialog)

        top = QHBoxLayout()
        top.addWidget(QLabel("Plant:"))
        plant_picker = QComboBox()
        plant_picker.setMinimumWidth(320)
        for plant in plants:
            plant_picker.addItem(plant.get("display_name")
                                 or plant["name"].replace("_", " "))
        top.addWidget(plant_picker)
        top.addStretch(1)
        layout.addLayout(top)

        list_label = QLabel("")
        list_label.setObjectName("detailTitle")
        layout.addWidget(list_label)

        detail_host = QWidget()
        detail_layout = QVBoxLayout(detail_host)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(detail_host, 1)

        def add_drop_row(stage: str, name: str, path: str, chance: float) -> None:
            drops_table = current.get("table")
            if drops_table is None:
                return
            row = drops_table.rowCount()
            drops_table.insertRow(row)
            stage_item = QTableWidgetItem(stage)
            stage_item.setFlags(stage_item.flags() & ~Qt.ItemIsEditable)
            drops_table.setItem(row, 0, stage_item)
            picker = QComboBox()
            label, value = choice_for(path, name)
            seen: set[str] = set()
            all_choices = [{"name": label, "path": value}]
            for display, choice_path in item_choices:
                if choice_path in seen:
                    continue
                seen.add(choice_path)
                all_choices.append({"name": display, "path": choice_path})
            for choice in sorted(all_choices, key=lambda c: c["name"].casefold()):
                picker.addItem(choice["name"], choice["path"])
            index = picker.findData(value)
            if index >= 0:
                picker.setCurrentIndex(index)
            drops_table.setCellWidget(row, 1, picker)
            spin = QDoubleSpinBox()
            spin.setDecimals(3)
            spin.setRange(0.0, 1.0)
            spin.setSingleStep(0.05)
            spin.setValue(float(chance))
            drops_table.setCellWidget(row, 2, spin)
            remove_btn = QPushButton("✕")
            remove_btn.setObjectName("rowbtn")
            remove_btn.clicked.connect(
                lambda _checked=False, b=remove_btn: remove_row(b))
            drops_table.setCellWidget(row, 3, remove_btn)

        def remove_row(button: QPushButton) -> None:
            drops_table = current.get("table")
            if drops_table is None:
                return
            for row in range(drops_table.rowCount()):
                if drops_table.cellWidget(row, 3) is button:
                    drops_table.removeRow(row)
                    return

        def stage_names() -> list[str]:
            names = []
            plant = current["plant"]
            for drop in (plant.get("drops") or []) if plant else []:
                if drop["stage"] not in names:
                    names.append(drop["stage"])
            drops_table = current.get("table")
            if drops_table is not None:
                for row in range(drops_table.rowCount()):
                    item = drops_table.item(row, 0)
                    if item is not None and item.text() not in names:
                        names.append(item.text())
            return names

        def commit_current() -> None:
            plant = current["plant"]
            if not plant:
                return
            growth = current.get("growth_spin")
            production = current.get("prod_spin")
            payload: dict = {}
            if plant.get("growth_rate") is not None and growth is not None:
                payload["growth_rate"] = float(growth.value())
            if plant.get("production_rate") is not None and production is not None:
                payload["production_rate"] = float(production.value())
            if any(plant.get("drops") or []):
                grouped: dict[str, list[dict]] = {stage: [] for stage in stage_names()}
                drops_table = current.get("table")
                if drops_table is not None:
                    for row in range(drops_table.rowCount()):
                        stage_item = drops_table.item(row, 0)
                        picker = drops_table.cellWidget(row, 1)
                        spin = drops_table.cellWidget(row, 2)
                        if stage_item is None or picker is None or spin is None:
                            continue
                        grouped.setdefault(stage_item.text(), []).append({
                            "object_path": str(picker.currentData() or ""),
                            "chance": float(spin.value()),
                        })
                payload["drops"] = [
                    {"stage": stage, "items": items}
                    for stage, items in grouped.items()]
            if payload:
                edits[plant["rel"]] = payload

        def show_plant(plant: dict) -> None:
            clear_layout(detail_layout)
            current["growth_spin"] = None
            current["prod_spin"] = None
            current["table"] = None
            list_label.setText(plant.get("display_name")
                              or plant["name"].replace("_", " "))
            if plant.get("growth_rate") is not None:
                growth_spin = QDoubleSpinBox()
                growth_spin.setDecimals(4)
                growth_spin.setRange(0.0001, 100.0)
                growth_spin.setSingleStep(0.01)
                growth_spin.setValue(float(plant["growth_rate"]))
                current["growth_spin"] = growth_spin
                form = QHBoxLayout()
                form.addWidget(QLabel("Growth rate:"))
                form.addWidget(growth_spin)
                form.addStretch(1)
                detail_layout.addLayout(form)
            if plant.get("production_rate") is not None:
                prod_spin = QDoubleSpinBox()
                prod_spin.setDecimals(4)
                prod_spin.setRange(0.0, 100.0)
                prod_spin.setSingleStep(0.01)
                prod_spin.setValue(float(plant["production_rate"]))
                current["prod_spin"] = prod_spin
                form = QHBoxLayout()
                form.addWidget(QLabel("Production rate:"))
                form.addWidget(prod_spin)
                form.addStretch(1)
                detail_layout.addLayout(form)
            if plant.get("drops"):
                drops_table = QTableWidget(0, 4)
                drops_table.setHorizontalHeaderLabels(
                    ["Stage", "Dropped item", "Chance", ""])
                drops_table.horizontalHeader().setSectionResizeMode(
                    0, QHeaderView.ResizeToContents)
                drops_table.horizontalHeader().setSectionResizeMode(
                    1, QHeaderView.Stretch)
                drops_table.horizontalHeader().setSectionResizeMode(
                    2, QHeaderView.Fixed)
                drops_table.setColumnWidth(2, 110)
                drops_table.horizontalHeader().setSectionResizeMode(
                    3, QHeaderView.Fixed)
                drops_table.setColumnWidth(3, 40)
                drops_table.verticalHeader().setVisible(False)
                current["table"] = drops_table
                hint = theme.Explanation("Items each life stage drops when tapped.")
                detail_layout.addWidget(hint)
                for drop in plant["drops"]:
                    for entry in drop.get("items") or []:
                        add_drop_row(drop["stage"],
                                     entry.get("display_name")
                                     or entry.get("item_name") or "",
                                     entry.get("item_path") or "",
                                     float(entry.get("chance") or 0))
                detail_layout.addWidget(drops_table, 1)
                add_row = QHBoxLayout()
                add_btn = QPushButton("+ Add Drop")
                add_btn.setObjectName("rowbtn")

                def on_add() -> None:
                    stages = stage_names()
                    if not stages:
                        return
                    form = QDialog(dialog)
                    form.setWindowTitle("Add Drop")
                    form_layout = QFormLayout(form)
                    stage_pick = QComboBox()
                    for stage in stages:
                        stage_pick.addItem(stage)
                    item_pick = QComboBox()
                    for display, path in item_choices:
                        item_pick.addItem(display, path)
                    chance = QDoubleSpinBox()
                    chance.setDecimals(3)
                    chance.setRange(0.0, 1.0)
                    chance.setSingleStep(0.05)
                    chance.setValue(1.0)
                    form_layout.addRow("Stage:", stage_pick)
                    form_layout.addRow("Item:", item_pick)
                    form_layout.addRow("Chance:", chance)
                    form_buttons = QDialogButtonBox(
                        QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
                    form_layout.addRow(form_buttons)
                    form_buttons.accepted.connect(form.accept)
                    form_buttons.rejected.connect(form.reject)
                    if form.exec() != QDialog.Accepted:
                        return
                    add_drop_row(stage_pick.currentText(),
                                 item_pick.currentText(),
                                 str(item_pick.currentData() or ""),
                                 float(chance.value()))

                add_btn.clicked.connect(on_add)
                add_row.addWidget(add_btn)
                add_row.addStretch(1)
                detail_layout.addLayout(add_row)
            else:
                note = QLabel("This seed does not drop items; edit its growth rate.")
                note.setObjectName("detailHint")
                detail_layout.addWidget(note)
            detail_layout.addStretch(1)

        committed = {"ready": False}

        def on_plant_changed(index: int) -> None:
            if committed["ready"]:
                commit_current()
            plant = plants[index]
            current["plant"] = plant
            show_plant(plant)

        plant_picker.currentIndexChanged.connect(on_plant_changed)

        preset_row = QHBoxLayout()
        try:
            saved_plants = bool(core.read_workspace_editors(
                self.active_mod).get("plants"))
        except (ValueError, OSError):
            saved_plants = False
        revert_btn = QPushButton("Revert Changes")
        revert_btn.setObjectName("rowbtn")
        revert_btn.setEnabled(saved_plants)
        revert_btn.setToolTip(
            "Remove this mod's saved plant files and go back to the game's values.")
        preset_row.addWidget(revert_btn)
        preset_row.addStretch(1)
        layout.addLayout(preset_row)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        help_button = buttons.addButton("Help", QDialogButtonBox.ActionRole)
        help_button.clicked.connect(lambda: self.show_help(dialog))
        layout.addWidget(buttons)

        reopen_plants = {"value": False}

        def on_revert() -> None:
            if QMessageBox.question(
                    dialog, "Revert Plant Changes",
                    "Remove the tappable plant files this mod saved and go back "
                    "to the game's values?\n\nThis cannot be undone.") != QMessageBox.Yes:
                return
            try:
                removed = core.revert_workspace_editor(self.active_mod, "plants")
            except (ValueError, OSError) as exc:
                QMessageBox.critical(dialog, "Could Not Revert Plant Changes", str(exc))
                return
            self._refresh_workspace()
            QMessageBox.information(
                dialog, "Plant Changes Reverted",
                f"Removed {len(removed)} staged plant file(s). "
                "The editor will reopen with the game's values.")
            reopen_plants["value"] = True
            dialog.accept()

        revert_btn.clicked.connect(on_revert)

        def on_save() -> None:
            commit_current()
            if not edits:
                dialog.accept()
                return
            self._backup_before_save("Tappable Plants")
            owned: set[str] = set()
            errors: list[str] = []
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                for rel, payload in edits.items():
                    try:
                        core.stage_game_asset(self.active_mod, rel)
                        path = core.mod_game_asset(self.active_mod, rel)
                        core.set_tappable_plant(path, payload)
                        owned.add(rel)
                    except (ValueError, OSError) as exc:
                        errors.append(f"{Path(rel).name}: {exc}")
            finally:
                QApplication.restoreOverrideCursor()
            if errors:
                QMessageBox.critical(
                    dialog, "Could Not Save Tappable Plants",
                    "Some changes could not be saved:\n\n" + "\n".join(errors[:12]))
                return
            try:
                core.mark_workspace_editor(self.active_mod, "plants", owned)
            except (ValueError, OSError):
                pass
            self._refresh_workspace()
            QMessageBox.information(
                dialog, "Tappable Plants",
                f"Saved changes to {len(owned)} plant file(s).")
            dialog.accept()

        buttons.accepted.connect(on_save)
        buttons.rejected.connect(dialog.reject)
        committed["ready"] = True
        on_plant_changed(0)
        dialog.exec()
        if reopen_plants["value"]:
            self.edit_tappable_plants()

    def _build_mod_pak(self):
        """Rebuild the integrator, pak the active mod, and return the .pak path.

        Runs beside the loading window, so it must not touch any widgets.
        """
        if self.active_mod is None:
            raise RuntimeError("No mod is open.")
        meta = core.read_mod_metafile(self.active_mod)
        package_folder_name = meta.get("package_folder")
        if not package_folder_name:
            raise ValueError("Could not find package folder in workspace.")

        input_dir = self.active_mod / package_folder_name
        if not input_dir.is_dir():
            raise FileNotFoundError(f"Package folder not found: {input_dir}")

        try:
            core.rebuild_integrator(self.active_mod)
            core.apply_mod_sync(self.active_mod, self.mod_sync())
            meta = core.read_mod_metafile(self.active_mod)
        except (ValueError, OSError) as exc:
            raise RuntimeError(f"Could not auto-build integrator: {exc}") from exc

        pak_name = core.pak_filename(meta["priority"], meta["mod_name"], meta["version"])
        versions_dir = self.active_mod / "versions"
        versions_dir.mkdir(parents=True, exist_ok=True)
        output_pak = versions_dir / pak_name

        process = core.pack_pak(input_dir, output_pak)
        if process.returncode != 0:
            error_msg = core.format_process_result(process) or f"repak exited with code {process.returncode}"
            raise RuntimeError(error_msg)
        return output_pak

    def _install_pak(self, output_pak: Path, parent=None):
        """Copy an already-built pak into the game's mods folder."""
        try:
            destination = core.install_mod_to_game(output_pak)
        except Exception as exc:
            QMessageBox.critical(parent if parent is not None else self,
                                 "Install Failed", str(exc))
            return None
        QMessageBox.information(
            parent if parent is not None else self,
            "Installed to Game",
            f"Installed {destination.name}\n\ninto:\n{destination.parent}\n\n"
            "Now enable it in the Astroneer Mod Loader and launch the game.",
        )
        return destination

    def validate_mod(self):
        if self.active_mod is None:
            return
        try:
            result = loading.run(
                self, "Checking the mod...",
                lambda say: core.validate_mod(self.active_mod, fix=True,
                                              progress=say), talks=True)
        except Exception as exc:
            QMessageBox.critical(self, "Could Not Validate Mod", str(exc))
            return
        self._refresh_workspace()
        self._show_validation_report(result)

    def _show_validation_report(self, result) -> None:
        issues = result.get("issues") or []
        fixed = result.get("fixed") or []
        errors = [issue for issue in issues
                  if issue.get("severity") == "error"]
        warnings = [issue for issue in issues
                    if issue.get("severity") != "error"]

        dialog = QDialog(self)
        dialog.setWindowTitle("Validate Mod")
        dialog.setMinimumSize(760, 540)
        layout = QVBoxLayout(dialog)
        heading = QLabel(
            "Validation passed" if not errors
            else f"Validation found {len(errors)} error(s)")
        heading.setObjectName("detailTitle")
        layout.addWidget(heading)
        summary = QLabel(
            f"Checked {int(result.get('checked_assets') or 0)} asset(s). "
            f"{len(errors)} error(s), {len(warnings)} warning(s). "
            f"Safe cleanup fixed {len(fixed)} item(s).")
        summary.setWordWrap(True)
        layout.addWidget(summary)

        issue_list = QListWidget()
        if not issues:
            item = QListWidgetItem("Everything looks good.")
            item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
            issue_list.addItem(item)
        for issue in issues:
            prefix = "Error" if issue.get("severity") == "error" else "Warning"
            text = f"{prefix}: {issue.get('message')}"
            path = str(issue.get("path") or "")
            if path:
                text += f"  [{path}]"
            item = QListWidgetItem(text)
            item.setForeground(QColor(theme.tone(
                "bad" if prefix == "Error" else "warn")))
            issue_list.addItem(item)
        layout.addWidget(issue_list, 1)

        if fixed:
            layout.addWidget(QLabel("Automatically fixed:"))
            fixed_list = QListWidget()
            fixed_list.addItems(fixed)
            fixed_list.setSelectionMode(QListWidget.NoSelection)
            fixed_list.setMaximumHeight(130)
            layout.addWidget(fixed_list)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        help_button = buttons.addButton("Help", QDialogButtonBox.ActionRole)
        help_button.clicked.connect(lambda: self.show_help(dialog))
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _confirm_safe_launch(self) -> bool:
        if not self._setting_on("safeLaunchNotice"):
            return True
        box = QMessageBox(
            QMessageBox.Warning, "Safe Launch",
            "This checks, rebuilds and exports your mod, then starts "
            "Astroneer with only this mod on (plus any mods it needs).\n\n"
            "Play in a new world. Worlds "
            "that use your other mods can lose the things from those mods.",
            QMessageBox.Cancel, self)
        box.setInformativeText(
            "Your other mods come back when you close the game. Keep AOY open "
            "until then.")
        go = box.addButton("Safe Launch", QMessageBox.AcceptRole)
        box.setDefaultButton(go)
        quiet = QCheckBox("Don't tell me again")
        box.setCheckBox(quiet)
        box.exec()
        if box.clickedButton() is not go:
            return False
        if quiet.isChecked():
            self.settings.setValue("safeLaunchNotice", False)
        return True

    def safe_launch(self) -> None:
        """Check, rebuild, check, export, then play with only this mod on."""
        if self.active_mod is None:
            return
        mod = self.active_mod
        if not sys.platform.startswith("win"):
            QMessageBox.information(self, "Safe Launch",
                                    "Safe Launch only works on Windows.")
            return
        waiting = self._safe_wait is not None and self._safe_wait.is_alive()
        try:
            if waiting or core.game_running():
                QMessageBox.information(
                    self, "Safe Launch", "Close Astroneer first, then try "
                    "again. If it is still starting, give it a moment.")
                return
            items = core.read_item_plan(mod).get("items") or []
        except Exception as exc:
            QMessageBox.critical(self, "Safe Launch", str(exc))
            return
        if items and not core.kit_available() and not self._locate_kit_project():
            return
        if not self._confirm_safe_launch():
            return
        self._backup_before_save("Safe Launch")

        def work(say):
            """Returns what went wrong: its kind and the details."""
            def check(step):
                say(f"Step {step} of 5: Checking your mod...")
                report = core.validate_mod(mod, fix=True)
                return report if any(
                    issue.get("severity") == "error"
                    for issue in report.get("issues") or []) else None

            report = check(1)
            if report:
                return "report", report
            failed = core.rebuild_all_assets(
                mod, lambda text: say(f"Step 2 of 5: {text}"))
            if failed:
                return "failed", failed
            report = check(3)
            if report:
                return "report", report
            say("Step 4 of 5: Exporting your mod...")
            for clean in (core.cleanup_workspace, core.prune_workspace_editors):
                try:
                    clean(mod)
                except (ValueError, OSError):
                    pass
            pak = self._build_mod_pak()
            say("Step 5 of 5: Starting Astroneer with only this mod...")
            extra = core.safe_launch_extra_paks(mod)
            core.start_safe_mods(pak, extra)
            try:
                core.launch_game()
            except OSError:
                core.end_safe_mods()
                raise
            return None

        try:
            problem = loading.run(self, "Getting your mod ready...", work,
                                  talks=True)
        except Exception as exc:
            self._refresh_workspace()
            QMessageBox.critical(self, "Safe Launch Stopped", str(exc))
            return
        self._refresh_workspace()
        if problem is None:
            self._watch_safe_launch()
        elif problem[0] == "report":
            self._show_validation_report(problem[1])
        else:
            QMessageBox.warning(self, "Safe Launch Stopped",
                                "Some things couldn't be rebuilt:\n\n"
                                + "\n\n".join(problem[1]))

    def _watch_safe_launch(self, start_within: float = 300) -> None:
        """Put the other mods back once the game closes."""
        self._safe_wait = threading.Thread(target=core.wait_for_game,
                                           args=(start_within,), daemon=True)
        self._safe_wait.start()

    def _finish_safe_launch(self) -> None:
        """AOY was closed during a Safe Launch: finish it now."""
        if core.safe_mods_active():
            self._watch_safe_launch(0)

    def export_mod(self):
        if self.active_mod is None:
            return
        # Export always cleans safe, regenerable clutter first so temp files,
        # orphaned sidecars and the old Undo folder never end up in the pak.
        cleanup: list[str] = []
        for clean in (core.cleanup_workspace, core.prune_workspace_editors):
            try:
                cleanup.extend(clean(self.active_mod))
            except (ValueError, OSError):
                pass
        if cleanup:
            self._refresh_workspace()

        try:
            output_pak = loading.run(
                self, "Exporting the mod...", self._build_mod_pak)
        except Exception as exc:
            QMessageBox.critical(self, "Export Failed", str(exc))
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("Export Complete")
        dialog.setMinimumWidth(500)
        layout = QVBoxLayout(dialog)

        heading = QLabel("Export Complete")
        heading.setObjectName("detailTitle")
        layout.addWidget(heading)

        body = QLabel(
            f"Mod successfully exported to:\n<b>{output_pak.name}</b>\n\n"
            f"in folder:\n{output_pak.parent}"
        )
        body.setTextFormat(Qt.RichText)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(body)

        cleanup_label = QLabel(
            f"Safe cleanup removed {len(cleanup)} item(s):" if cleanup
            else "Safe cleanup: nothing needed to be removed.")
        cleanup_label.setObjectName("detailHint")
        layout.addWidget(cleanup_label)
        if cleanup:
            cleanup_list = QListWidget()
            cleanup_list.addItems(cleanup)
            cleanup_list.setSelectionMode(QListWidget.NoSelection)
            cleanup_list.setMaximumHeight(150)
            layout.addWidget(cleanup_list)

        hint = theme.Explanation("Install it now, or close this window.")
        layout.addWidget(hint)

        buttons = QDialogButtonBox()
        install_btn = buttons.addButton("Install to Game", QDialogButtonBox.AcceptRole)
        close_btn = buttons.addButton("Close", QDialogButtonBox.RejectRole)
        install_btn.setDefault(True)

        def on_install() -> None:
            if self._install_pak(output_pak, dialog) is not None:
                dialog.accept()

        install_btn.clicked.connect(on_install)
        close_btn.clicked.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def return_home(self):
        self.show_home()

    def closeEvent(self, event):
        try:
            core.clear_all_undo()
        except Exception:
            pass
        super().closeEvent(event)

    def exit_app(self):
        try:
            core.clear_all_undo()
        except Exception:
            pass
        try:
            print("\n\n\nHope you enjoyed!\n\n\n")
        except (EOFError, OSError):
            pass
        sys.exit()


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    window = AOYWindow()
    window.show()
    window._finish_safe_launch()
    core.start_warm_up()
    app.exec()


if __name__ == "__main__":
    main()
