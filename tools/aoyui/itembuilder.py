"""The Add Item window: a name, a look, and what the item does."""
import re
from functools import partial
from pathlib import Path

import core
import features
import loading
import theme
from modelview import PreviewBox, game_icon

from PySide6.QtCore import QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QColorDialog, QComboBox,
                               QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox,
                               QPlainTextEdit, QPushButton, QScrollArea,
                               QSizePolicy, QSpinBox, QVBoxLayout, QWidget)

PICTURE = 64
START = "Astro/Content/Items/ItemTypes/Components/Beacon.uasset"


# ---- Names instead of file paths ------------------------------------------
def _plain_name(text: str) -> str:
    """'ui_icon_comp_beacon' and the like as something a person would say."""
    text = re.sub(r"(?i)^(ui|catalog(ue)?|icon|comp|item|package)[ _]+", "",
                  text.strip())
    shorter = re.sub(r"(?i)^(icon|comp|item|package)[ _]+", "", text)
    while shorter != text:
        text, shorter = shorter, re.sub(
            r"(?i)^(icon|comp|item|package)[ _]+", "", shorter)
    text = core.pretty_item_name(text)
    return text[:1].upper() + text[1:]


def _item_name(item: dict) -> str:
    return str(item.get("display_name") or item.get("internal_name") or "Item")


def _owners(data: dict, key: str) -> dict:
    """The first item that uses each icon or model."""
    owners: dict = {}
    for item in data.get("items") or []:
        if item.get(key) and not item.get("custom"):
            owners.setdefault(str(item[key]), item)
    return owners


def _sorted(entries) -> list[dict]:
    return sorted(entries, key=lambda entry: entry["name"].casefold())


def model_choices(data: dict) -> list[dict]:
    owners = _owners(data, "catalog_mesh")

    def picture_for(path: str) -> str:
        item = owners.get(path)
        if item is not None and item.get("icon_path"):
            return str(item.get("icon_path") or "")
        # A model with no item of its own (for example Plant Hazard C) can
        # borrow the picture of its family, like Plant Hazard A.
        leaf = path.rstrip("/").rsplit("/", 1)[-1]
        base = re.sub(r"(_[A-Za-z]|_\d+)$", "", leaf)
        if base == leaf:
            return ""
        for key in sorted(owners):
            other = key.rstrip("/").rsplit("/", 1)[-1]
            if other == base or other.startswith(base + "_"):
                icon = str(owners[key].get("icon_path") or "")
                if icon:
                    return icon
        return ""

    entries = []
    for mesh in data.get("meshes") or []:
        path = str(mesh.get("path") or "")
        item = owners.get(path)
        entries.append({
            "name": (_item_name(item) if item else
                     _plain_name(str(mesh.get("label") or mesh.get("name")
                                     or "Model"))),
            "value": path,
            "picture": picture_for(path)})
    return _sorted(entries)


def icon_choices(data: dict) -> list[dict]:
    owners = _owners(data, "icon_path")
    entries = []
    for icon in data.get("icons") or []:
        path = str(icon.get("path") or "")
        item = owners.get(path)
        entries.append({
            "name": (_item_name(item) if item else
                     _plain_name(str(icon.get("label") or icon.get("name")
                                     or "Icon"))),
            "value": path, "picture": path})
    return _sorted(entries)


def item_choices(data: dict) -> list[dict]:
    return _sorted({"name": _item_name(item), "value": item["asset_rel"],
                    "picture": str(item.get("icon_path") or "")}
                   for item in data.get("items") or []
                   if not item.get("custom") and item.get("catalog_mesh"))


class Picker(QDialog):
    """A searchable wall of pictures with their names."""

    def __init__(self, title: str, entries: list[dict], current: str = "",
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 560)
        layout = QVBoxLayout(self)
        search = QLineEdit()
        search.setPlaceholderText("Search by name...")
        search.setClearButtonEnabled(True)
        layout.addWidget(search)
        self._list = QListWidget()
        self._list.setViewMode(QListWidget.IconMode)
        self._list.setResizeMode(QListWidget.Adjust)
        self._list.setMovement(QListWidget.Static)
        self._list.setUniformItemSizes(True)
        self._list.setWordWrap(True)
        self._list.setIconSize(QSize(PICTURE, PICTURE))
        self._list.setTextElideMode(Qt.ElideNone)
        self._list.setGridSize(QSize(142, 142))
        layout.addWidget(self._list, 1)
        blank = QPixmap(PICTURE, PICTURE)
        blank.fill(Qt.transparent)
        blank = QIcon(blank)
        self._waiting = {}
        for row, entry in enumerate(entries):
            item = QListWidgetItem(blank, entry["name"])
            item.setData(Qt.UserRole, entry["value"])
            item.setToolTip(entry["name"])
            item.setSizeHint(QSize(134, 134))    # Room for two lines.
            item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            self._list.addItem(item)
            if entry["picture"]:
                self._waiting[row] = entry["picture"]
            if entry["value"] == current:
                self._list.setCurrentRow(row)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        use = buttons.addButton("Use This", QDialogButtonBox.AcceptRole)
        use.setDefault(True)
        use.setEnabled(self.chosen() is not None)
        self._list.itemSelectionChanged.connect(
            lambda: use.setEnabled(self.chosen() is not None))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._list.itemDoubleClicked.connect(lambda _item: self.accept())
        search.textChanged.connect(self._search)
        search.setFocus()
        # Only pictures on screen are read, a few at a time.
        loader = QTimer(self)
        loader.timeout.connect(self._load_pictures)
        loader.start(15)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._list.currentItem() is not None:
            self._list.scrollToItem(self._list.currentItem(),
                                    QListWidget.PositionAtCenter)

    def _search(self, text: str) -> None:
        words = text.casefold().split()
        for row in range(self._list.count()):
            item = self._list.item(row)
            name = item.text().casefold()
            item.setHidden(not all(word in name for word in words))

    def _load_pictures(self) -> None:
        area = self._list.viewport().rect()
        found = 0
        for row in list(self._waiting):
            item = self._list.item(row)
            if item.isHidden() \
                    or not self._list.visualItemRect(item).intersects(area):
                continue
            picture = game_icon(self._waiting.pop(row))
            if not picture.isNull():
                item.setIcon(QIcon(theme.tinted(picture, "text")))
            found += 1
            if found == 4:
                return

    def chosen(self) -> str | None:
        item = self._list.currentItem()
        return None if item is None or item.isHidden() \
            else str(item.data(Qt.UserRole))


SIZES = ("Small, like a beacon", "Medium, like a medium battery",
         "Large, like a large battery", "Extra large, like an XL canister")


def pick(title: str, entries, current: str = "", parent=None) -> str | None:
    """Ask for one of ``entries``; None if nothing was picked."""
    picker = Picker(title, list(entries), current, parent)
    chosen = picker.chosen() if picker.exec() == QDialog.Accepted else None
    picker.deleteLater()
    return chosen


def asset_name(path: str, choices: dict) -> str:
    """What to call a game asset, without its path."""
    if path in choices:
        return choices[path]["name"]
    return _plain_name(path.rsplit("/", 1)[-1]) if path else "None"


class Card(QPushButton):
    """A big button showing what is chosen; clicking it offers other choices."""

    def __init__(self, heading: str, menu: QMenu):
        super().__init__()
        self.setObjectName("module")
        self.setMinimumHeight(92)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(heading)
        self.picture = QLabel()
        self.picture.setFixedSize(60, 60)
        self.picture.setAlignment(Qt.AlignCenter)
        title = QLabel(heading)
        title.setObjectName("cardTitle")
        self.name = QLabel()
        self.name.setObjectName("cardText")
        self.name.setWordWrap(True)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addStretch(1)
        words.addWidget(title)
        words.addWidget(self.name)
        words.addStretch(1)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 14, 10)
        row.setSpacing(12)
        row.addWidget(self.picture)
        row.addLayout(words, 1)
        for label in (self.picture, title, self.name):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.clicked.connect(
            lambda: menu.popup(self.mapToGlobal(QPoint(8, self.height() - 4))))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        QTimer.singleShot(0, self, self._fit)   # Once the words are placed.

    def _fit(self) -> None:
        """Grow so a long name isn't cut off."""
        missing = (self.name.heightForWidth(self.name.width())
                   - self.name.height())
        if missing > 0:
            self.setMinimumHeight(self.height() + missing)

    def show_choice(self, name: str, picture: QPixmap, game: bool) -> None:
        self.name.setText(name)
        self.picture.setVisible(not picture.isNull())
        if not picture.isNull():
            if game:
                picture = theme.tinted(picture, "on_button")
            self.picture.setPixmap(picture.scaled(
                56, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.setMinimumHeight(92)
        QTimer.singleShot(0, self, self._fit)


def badge_picture(icon: QPixmap, color: str, background: str) -> QPixmap:
    """An icon the way the game shows it next to an item's name."""
    side = 256
    inner = round(side * (0.7 if background else 1.0))
    tinted = icon.scaled(inner, inner, Qt.KeepAspectRatio,
                         Qt.SmoothTransformation)
    shape = tinted.copy()
    painter = QPainter(tinted)
    painter.setCompositionMode(QPainter.CompositionMode_Multiply)
    painter.fillRect(tinted.rect(), QColor(color))
    painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    painter.drawPixmap(0, 0, shape)
    painter.end()
    shown = QPixmap(side, side)
    shown.fill(Qt.transparent)
    painter = QPainter(shown)
    painter.setRenderHint(QPainter.Antialiasing)
    if background:
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(background))
        painter.drawRoundedRect(shown.rect(), 44, 44)
    painter.drawPixmap((side - tinted.width()) // 2,
                       (side - tinted.height()) // 2, tinted)
    painter.end()
    return shown


class ItemBuilder(QDialog):
    """Makes or edits a custom item.

    ``build(action, payload)`` does the work and raises if it fails.
    """

    def __init__(self, data: dict, build, taken=(), entry: dict | None = None,
                 item: dict | None = None, remove=None, show_help=None,
                 parent=None, slot_types=(), edit_slot=None):
        """``edit_slot`` gets a slot's id and this window,
        and give back the slots there are afterwards."""
        super().__init__(parent)
        self._slot_types = list(slot_types or ())
        self._edit_slot = edit_slot
        self._blocked: set[str] = set()
        self._allowed: set[str] = set()     # For an item without a size.
        self._items = [
            {"name": _item_name(item), "value": str(item.get("item_path") or "")}
            for item in data.get("items") or []
            if not item.get("custom") and str(item.get("item_path") or "")]
        self.setWindowFlags(self.windowFlags() | Qt.WindowMinMaxButtonsHint)
        self.setWindowTitle("Edit Item" if entry else "Add Item")
        self.setMinimumSize(820, 560)
        self.resize(1040, 700)
        self._data, self._build, self._remove = data, build, remove
        self._taken = {str(name).casefold() for name in taken}
        self._entry = entry or {}
        self._named_by_hand = bool(entry)
        self._models = {e["value"]: e for e in model_choices(data)}
        self._icons = {e["value"]: e for e in icon_choices(data)}
        # What is chosen. A file of the user's own wins over a game asset.
        self.mesh = self.mesh_file = self.icon = self.icon_file = ""
        self.surface_file = ""
        self.logic = self._entry.get("logic") or None
        self.connectors = self._entry.get("connectors") or []
        self.paint = self._entry.get("paint") or []
        self._preview_number = 0
        # The catalog model that was picked. The item itself may have the
        # upright one from the world, which comes with its slots.
        self.picked = ""
        self.finding = False
        self._brought: list = []
        self._board = None              # The number of the Link node it brought.
        self._size_before = None
        # How big the model looks. Worked out, as the game's catalog models
        # are far bigger than the real things.
        self.model_size = 1

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        top = QHBoxLayout()
        title = QLabel("Edit your item" if entry else "Make a new item")
        title.setObjectName("detailTitle")
        top.addWidget(title)
        top.addStretch(1)
        if not entry:
            copy = QPushButton("Copy a Game Item...")
            copy.setToolTip("Fill everything in from an item in the game, "
                            "then change what you like")
            copy.clicked.connect(self._choose_start)
            top.addWidget(copy)
        layout.addLayout(top)

        body = QHBoxLayout()
        body.setSpacing(18)
        scroll = self._scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(self._make_form())
        body.addWidget(scroll, 5)
        body.addLayout(self._make_preview(), 4)
        layout.addLayout(body, 1)

        self.problem = QLabel()
        self.problem.setObjectName("warning")
        bottom = QHBoxLayout()
        bottom.addWidget(self.problem, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        if show_help is not None:
            helper = buttons.addButton("Help", QDialogButtonBox.HelpRole)
            helper.clicked.connect(lambda: show_help(self))
        if entry and remove is not None:
            delete = buttons.addButton("Delete Item",
                                       QDialogButtonBox.DestructiveRole)
            delete.clicked.connect(self._delete)
        create = buttons.addButton("Save Item" if entry else "Create Item",
                                   QDialogButtonBox.AcceptRole)
        create.setObjectName("primary")
        create.setDefault(True)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        bottom.addWidget(buttons)
        layout.addLayout(bottom)

        if entry:
            self._fill_from_entry(item or {})
        else:
            self._fill_new()
        self.name.setFocus()

    # ---- building the window -----------------------------------------
    def _make_form(self) -> QWidget:
        page = QWidget()
        form = QVBoxLayout(page)
        form.setContentsMargins(0, 0, 8, 0)
        form.setSpacing(8)

        def heading(text: str) -> QLabel:
            if form.count():
                form.addSpacing(8)
            label = QLabel(text)
            label.setObjectName("section")
            form.addWidget(label)
            return label

        heading("What is it called?")
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name, such as Super Lamp")
        self.name.setMaxLength(80)
        self.name.textChanged.connect(self._renamed)
        form.addWidget(self.name)
        self.subtitle = QLineEdit()
        self.subtitle.setPlaceholderText(
            "Small text under the name (optional), such as Power Source")
        self.subtitle.setMaxLength(60)
        form.addWidget(self.subtitle)
        self.description = QPlainTextEdit()
        self.description.setPlaceholderText(
            "Description (optional), shown when you look at the item")
        self.description.setFixedHeight(66)
        self.description.setTabChangesFocus(True)
        form.addWidget(self.description)


        heading("What does it look like?")
        model_menu, icon_menu = QMenu(self), QMenu(self)
        model_menu.addAction("Pick a Game Model...", self._choose_model)
        model_menu.addAction("Use My Own Model...", self._choose_model_file)
        model_menu.addSeparator()
        model_menu.addAction("Wrap a Picture Around It...",
                             self._choose_surface)
        self._unwrap = model_menu.addAction(
            "Remove the Picture Around It", lambda: self.use_surface_file(""))
        icon_menu.addAction("Pick a Game Icon...", self._choose_icon)
        icon_menu.addAction("Use My Own Picture...", self._choose_icon_file)
        self.model_card = Card("Model", model_menu)
        self.icon_card = Card("Icon", icon_menu)
        cards = QHBoxLayout()
        cards.setSpacing(10)
        cards.addWidget(self.model_card, 1)
        cards.addWidget(self.icon_card, 1)
        form.addLayout(cards)
        self.color_button = QPushButton("Icon Color")
        self.color_button.setToolTip("The color of the picture next to your "
                                     "item's name")
        self.back_button = QPushButton("Icon Background")
        self.back_button.setToolTip("The color behind that picture")
        color_menu, back_menu = QMenu(self), QMenu(self)
        color_menu.addAction("Pick a Color...", self.pick_icon_color)
        color_menu.addAction("Keep the Icon's Own Colors",
                             lambda: self.set_badge(color="#ffffff"))
        back_menu.addAction("Pick a Color...", self.pick_icon_background)
        back_menu.addAction("No Background",
                            lambda: self.set_badge(background=""))
        self.color_button.setMenu(color_menu)
        self.back_button.setMenu(back_menu)
        for button in (self.color_button, self.back_button):
            # Share the row evenly instead of widening the form.
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        badge = QHBoxLayout()
        badge.setSpacing(10)
        badge.addWidget(self.color_button, 1)
        badge.addWidget(self.back_button, 1)
        form.addLayout(badge)

        heading("Which slot size does it fit?")
        self.size_box = QComboBox()
        self.size_box.addItem("None  -  doesn't fit the game's slots",
                              core.NO_SIZE)
        for number, words in enumerate(SIZES, 1):
            self.size_box.addItem(f"T{number}  -  {words}", number)
        self.size_box.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.size_box.setMinimumContentsLength(12)
        self.size_box.setCurrentIndex(self.size_box.findData(1))
        self.size_box.currentIndexChanged.connect(
            lambda _index: self._show_slots())
        self.size_box.setToolTip("The item fits into slots of this size. It "
                                 "doesn't change how big the item looks.")
        form.addWidget(self.size_box)
        self.tiny = QCheckBox("Tiny (T0), not ready yet")
        self.tiny.setToolTip("This will come in a later version of AOY.")
        self.tiny.setEnabled(False)
        form.addWidget(self.tiny)

        self.movable = QCheckBox("Can be picked up")
        self.movable.setToolTip("Turn this off for an item that can't be "
                                "grabbed with the cursor.")
        self.movable.setChecked(True)
        form.addWidget(self.movable)

        self.slots_heading = heading("Which of your slots does it fit in?")
        self.slots_form = QVBoxLayout()
        self.slots_form.setSpacing(6)
        form.addLayout(self.slots_form)
        self._make_slots()

        heading("What does it do?")
        self.feature_button = QPushButton("Paint, Power and Logic...")
        self.feature_button.clicked.connect(self._edit_features)
        form.addWidget(self.feature_button)
        self.feature_text = QLabel()
        self.feature_text.setWordWrap(True)
        self.feature_text.setObjectName("detailHint")
        form.addWidget(self.feature_text)

        self.more = QPushButton("More Options")
        self.more.setObjectName("quiet")
        self.more.setCheckable(True)
        form.addSpacing(4)
        form.addWidget(self.more, alignment=Qt.AlignLeft)
        extra = QWidget()
        rows = QFormLayout(extra)
        rows.setContentsMargins(0, 0, 0, 0)
        self.page = QComboBox()
        self.page.addItem("Automatic", "")
        self.page.setToolTip("Automatic picks the page for your item's size")
        for category in self._data.get("categories") or []:
            self.page.addItem(str(category.get("label")
                                  or category.get("name") or ""),
                              str(category.get("path") or ""))
        self.place, self.variant = QSpinBox(), QSpinBox()
        for box, words in ((self.place, "Lower numbers come first"),
                           (self.variant, "Order among items that share the "
                                          "same place")):
            box.setRange(0, 9999)
            box.setToolTip(words)
            box.setEnabled(False)
            self.page.currentIndexChanged.connect(
                lambda _index, b=box: b.setEnabled(bool(self.page.currentData())))
        self.internal = QLineEdit()
        self.internal.setToolTip("What the game calls it behind the scenes. "
                                 "It is made from the name for you.")
        self.internal.setReadOnly(bool(self._entry))
        self.internal.textEdited.connect(
            lambda _text: setattr(self, "_named_by_hand", True))
        rows.addRow("Catalog page:", self.page)
        rows.addRow("Place on the page:", self.place)
        rows.addRow("Place in its group:", self.variant)
        rows.addRow("Internal name:", self.internal)
        extra.hide()

        def open_extra(shown: bool) -> None:
            extra.setVisible(shown)
            if shown:                   # Bring what just opened into view.
                QTimer.singleShot(
                    0, extra, lambda: self._scroll.ensureWidgetVisible(extra))

        self.more.toggled.connect(open_extra)
        form.addWidget(extra)
        form.addStretch(1)
        return page

    def _make_slots(self) -> None:
        """A checkbox and a button for each slot this mod made."""
        while self.slots_form.count():
            row = self.slots_form.takeAt(0).widget()
            row.hide()
            row.deleteLater()
        self.slot_checks: dict[str, QCheckBox] = {}
        self.slot_buttons: dict[str, QPushButton] = {}
        for slot in self._slot_types:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            check = QCheckBox(slot["name"])
            # A long name is cut off instead of widening the form.
            check.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            check.toggled.connect(
                lambda on, i=slot["id"]: self._tick_slot(i, on))
            line.addWidget(check, 1)
            self.slot_checks[slot["id"]] = check
            if self._edit_slot is not None:
                button = QPushButton("Edit Slot")
                button.clicked.connect(
                    lambda _checked=False, i=slot["id"]: self._change_slot(i))
                line.addWidget(button)
                self.slot_buttons[slot["id"]] = button
            self.slots_form.addWidget(row)
        self.slots_heading.setVisible(bool(self._slot_types))
        self._show_slots()

    def _tick_slot(self, slot_id: str, on: bool) -> None:
        """An item with a size fits unless unticked; one without must be ticked."""
        none = self.size_box.currentData() == core.NO_SIZE
        slots = self._allowed if none else self._blocked
        (slots.add if on == none else slots.discard)(slot_id)

    def _change_slot(self, slot_id: str) -> None:
        self._slot_types = list(self._edit_slot(slot_id, self))
        self._make_slots()

    def _show_slots(self) -> None:
        """Tick the slots this item fits in at its size."""
        for slot in self._slot_types:
            check = self.slot_checks.get(slot["id"])
            if check is None:
                continue
            fits = core.slot_accepts_size(slot, self.size_box.currentData())
            check.blockSignals(True)
            check.setEnabled(bool(fits))
            none = self.size_box.currentData() == core.NO_SIZE
            ticked = (slot["id"] in self._allowed if none
                      else slot["id"] not in self._blocked)
            check.setChecked(fits is None or (fits and ticked))
            check.blockSignals(False)
            check.setToolTip(
                f"{slot['name']} takes every item until you choose sizes for "
                "it with Edit Slot." if fits is None else
                f"Tick to let this item go in {slot['name']}."
                if fits and none else
                f"Untick to keep this item out of {slot['name']}." if fits else
                f"{slot['name']} has no spot for this size. Edit Slot can add "
                "one.")

    def _make_preview(self) -> QVBoxLayout:
        side = QVBoxLayout()
        side.setSpacing(8)
        row = QHBoxLayout()
        self._tabs = QButtonGroup(self)
        self.model_tab, self.icon_tab = QPushButton("Model"), QPushButton("Icon")
        for tab, show in ((self.model_tab, self.show_model),
                          (self.icon_tab, self.show_icon)):
            tab.setCheckable(True)
            self._tabs.addButton(tab)
            # Looked up on each click, so it always shows the latest choice.
            tab.clicked.connect(lambda _checked=False, s=show: s())
            row.addWidget(tab)
        row.addStretch(1)
        self.preview = PreviewBox()
        light = QPushButton("Light / Dark")
        light.setToolTip("Change the colour behind the preview")
        light.clicked.connect(self.preview.toggle_background)
        row.addWidget(light)
        side.addLayout(row)
        side.addWidget(self.preview, 1)
        self.show_slow = QPushButton("Show This Model (about a minute)")
        self.show_slow.clicked.connect(lambda: self._load_model(self.mesh_file))
        self.show_slow.hide()
        side.addWidget(self.show_slow)
        hint = theme.Explanation("Drag to turn it, scroll to zoom, double-click to reset.")
        side.addWidget(hint)
        return side

    # ---- filling it in -----------------------------------------------
    def _fill_new(self) -> None:
        """Start with a working model and icon, so only a name is needed."""
        items = self._data.get("items") or []
        first = next((i for i in items if i.get("asset_rel") == START), None)
        if first is None:
            first = next((i for i in items if i.get("catalog_mesh")), {})
        self._badge_from(first.get("square_background", True))
        self.icon = str(first.get("icon_path") or "")
        self.mesh = str(first.get("catalog_mesh") or "")
        self._renamed(self.name.text())
        self._show_choices()
        self.show_model()

    def start_from(self, asset_rel: str) -> None:
        """Copy the settings of an item in the game."""
        item = next((i for i in self._data.get("items") or []
                     if i.get("asset_rel") == asset_rel), None)
        if item is None:
            return
        self._fill(item)
        self.name.setText(_item_name(item))
        self.icon_file = ""
        self.use_model(str(item.get("catalog_mesh") or ""),
                       str(item.get("pickup_actor") or ""))

    def _fill(self, item: dict) -> None:
        self.description.setPlainText(str(item.get("description_text") or ""))
        self._badge_from(item.get("square_background"))
        self.page.setCurrentIndex(
            max(0, self.page.findData(str(item.get("category") or ""))))
        self.place.setValue(int(item.get("category_sequence") or 0))
        self.variant.setValue(int(item.get("variation_sequence") or 0))
        self.icon = str(item.get("icon_path") or "")

    def _fill_from_entry(self, item: dict) -> None:
        entry = self._entry
        # What was chosen here still counts if the built item lacks it.
        self._fill({**item,
                    "icon_path": item.get("icon_path") or entry.get("icon"),
                    "category": (item.get("category") if entry.get("spot")
                                 or "category" not in entry
                                 else entry["category"])})
        self.name.setText(str(item.get("name_text")
                              or entry.get("display_name") or ""))
        self.subtitle.setText(str(entry.get("tooltip_subtitle") or ""))
        # T0 is not a choice any more, so those items open as the smallest.
        self.size_box.setCurrentIndex(self.size_box.findData(
            core._item_size(entry.get("size")) or 1))
        self.model_size = core.model_size(entry) or 1
        self._blocked = set(core._blocked_slots(entry.get("blocked_slots")))
        if core._item_size(entry.get("size")) == core.NO_SIZE:
            refused = core.refused_slots(entry, self._slot_types)
            self._allowed = {
                slot["id"] for slot in self._slot_types
                if slot["id"] not in refused
                and core.slot_accepts_size(slot, core.NO_SIZE)}
        else:
            self._allowed = set(entry.get("allowed_slots") or [])
        self._show_slots()
        self.movable.setChecked(entry.get("movable") is not False)
        self.internal.setText(str(entry.get("class_name")
                                  or entry.get("id") or ""))
        self._badge_from(item.get("square_background"), entry)
        self.icon_file = str(entry.get("icon_source") or "")
        self.mesh_file = str(entry.get("mesh_source") or "")
        if not self.mesh_file:
            self.mesh = str(entry.get("catalog_mesh") or "")
            self.picked = str(entry.get("picked_model") or "")
        # Paint is baked over this picture again, so keep the original one.
        self.surface_file = str(entry.get("surface_base",
                                          entry.get("surface_source")) or "")
        self._show_choices()
        self.show_model()

    def _renamed(self, text: str) -> None:
        if self._named_by_hand:
            return
        words = "_".join(re.findall(r"[A-Za-z0-9]+", text))[:40].strip("_")
        name = base = "AOY_" + (words or "Item")
        number = 2
        while name.casefold() in self._taken:
            name = f"{base}{number}"
            number += 1
        self.internal.setText(name)

    # ---- choosing a look ---------------------------------------------
    def _file(self, title: str, kinds: str) -> str:
        return QFileDialog.getOpenFileName(self, title, "", kinds)[0]

    def _choose_start(self) -> None:
        chosen = pick("Copy a Game Item", item_choices(self._data), "", self)
        if chosen:
            self.start_from(chosen)

    def _choose_model(self) -> None:
        chosen = pick("Pick a Model", self._models.values(),
                      self.picked or self.mesh, self)
        if chosen:
            self.use_model(chosen)

    def _choose_model_file(self) -> None:
        path = self._file("Pick Your Model", "Models (*.fbx *.obj)")
        if path:
            self.use_model_file(path)

    def _choose_icon(self) -> None:
        chosen = pick("Pick an Icon", self._icons.values(), self.icon, self)
        if chosen:
            self.icon, self.icon_file = chosen, ""
            self._show_choices()
            self.show_icon()

    def _choose_icon_file(self) -> None:
        path = self._file("Pick Your Icon", "Pictures (*.png)")
        if path:
            self.icon, self.icon_file = "", path
            self._show_choices()
            self.show_icon()

    def _choose_surface(self) -> None:
        path = self._file("Pick the Picture to Wrap", "Pictures (*.png)")
        if path:
            self.use_surface_file(path)

    def use_model(self, path: str, actor: str = "") -> None:
        if path == (self.picked or self.mesh) and not self.mesh_file \
                and self._brought:
            return                      # It is already here, slots and all.
        if self._model_changes(path != (self.picked or self.mesh)
                               or bool(self.mesh_file)):
            self.mesh, self.mesh_file, self.picked = path, "", path
            self._find_slots(path, actor)
        self._show_choices()
        self.show_model()

    def _find_slots(self, path: str, actor: str) -> None:
        """Look up how big this model is, and the slots the game puts on it."""
        self.finding = False
        item = next((item for item in self._data.get("items") or []
                     if item.get("catalog_mesh") == path
                     and not item.get("custom")
                     and item.get("pickup_actor")), {})
        actor = actor or str(item.get("pickup_actor") or "")
        name = _item_name(item) if item else ""
        self.model_size = core.real_model_size(path, name=name)
        if not actor:
            return
        bare = not self.connectors and not self.paint
        self.finding = self._search = object()

        def done(found, search=self._search) -> None:
            if search is not self.finding:
                return                  # Another model was picked meanwhile.
            self.finding = False
            size, model = found or (self.model_size, None)
            self.model_size = size
            if model:
                self._bring_slots(model)
            self._show_choices()

        def look():
            size = core.real_model_size(path, actor, name)
            found = core.game_item_model(actor) if bare else None
            for kind in {point[7] for point in (found or {}).get(
                    "connectors", ())}:
                core.slot_triangles(kind)       # Ready for the model window.
            return size, found

        loading.later(self, look, done,
                      lambda _error, s=self._search: done(None, s))

    def _bring_slots(self, found: dict) -> None:
        self.mesh = found["mesh"]
        self.connectors = [list(point) for point in found["connectors"]]
        self._brought = [list(point) for point in self.connectors]
        self._size_before = self.size_box.currentIndex()
        self.size_box.setCurrentIndex(self.size_box.findData(found["size"]))
        # The slots only line up while the model is as big as it is made.
        self.model_size = core.NO_SIZE
        self._bring_board(found.get("powered") or [])
        self.show_model()

    def _bring_board(self, powered: list) -> None:
        """Link what the game links on this model, with a Link node to change it."""
        if len(powered) < core.BOARD_SMALLEST:
            return
        graph = self.logic or {"nodes": [], "edges": []}
        nodes = graph["nodes"]
        if any(node.get("kind") == "board" for node in nodes):
            return                      # An item has only one power network.
        self._board = max((int(node["id"]) for node in nodes), default=0) + 1
        self.logic = {**graph, "nodes": [*nodes, {
            "id": self._board, "kind": "board",
            "x": max((float(node.get("x") or 0) + 300 for node in nodes),
                     default=0.0), "y": 0.0,
            "board_type": "power", "ios": list(powered)}]}

    def _forget_board(self) -> None:
        """Take the Link node away again with the slots it links."""
        if self._board is not None and self.logic:
            nodes = [node for node in self.logic["nodes"]
                     if (node["id"], node["kind"]) != (self._board, "board")]
            self.logic = {**self.logic, "nodes": nodes} if nodes else None
        self._board = None

    def _forget_slots(self) -> None:
        """Take away the slots a model brought, if nobody changed them."""
        if self._brought and self.connectors == self._brought \
                and not self.paint:
            self.connectors = []
            self.size_box.setCurrentIndex(self._size_before)
            self._forget_board()
        self._brought = []

    def use_model_file(self, path: str) -> None:
        if self._model_changes(path != self.mesh_file):
            self.mesh, self.mesh_file, self.picked = "", path, ""
            self.model_size = core.NO_SIZE
            self.finding = False
        self._show_choices()
        self.show_model()

    def _model_changes(self, different: bool) -> bool:
        """Paint and IOs sit on one model; ask before they are lost."""
        if different:
            self._forget_slots()
        if different and (self.paint or self.connectors):
            answer = QMessageBox.question(
                self, "Change the Model",
                "The paint and IOs were placed on the old model, so they "
                "will be removed. Change the model anyway?")
            if answer != QMessageBox.Yes:
                return False
            self.paint, self.connectors = [], []
            self._forget_board()
        return True

    def use_surface_file(self, path: str) -> None:
        self.surface_file = path
        self._show_choices()

    def _show_choices(self) -> None:
        """Make the cards say what is chosen, by name and never by path."""
        entry = self._models.get(self.picked or self.mesh)
        name = (Path(self.mesh_file).name if self.mesh_file
                else asset_name(self.picked or self.mesh, self._models))
        if self.surface_file:
            name += f"\nwrapped in {Path(self.surface_file).name}"
        self.model_card.show_choice(
            name, game_icon(entry["picture"]) if entry else QPixmap(), True)
        self._unwrap.setVisible(bool(self.surface_file))

        name = (Path(self.icon_file).name if self.icon_file
                else asset_name(self.icon, self._icons))
        own = QPixmap(self.icon_file) if self.icon_file else QPixmap()
        self.icon_card.show_choice(
            name, own if self.icon_file else game_icon(self.icon),
            not self.icon_file)

        def count(number: int, word: str) -> str:
            return f"{number} {word}{'' if number == 1 else 's'}"

        parts = []
        if self.paint:
            parts.append(count(len(self.paint), "painted face"))
        if self.connectors:
            parts.append(count(len(self.connectors), "IO"))
        if self.logic and self.logic.get("nodes"):
            parts.append(count(len(self.logic["nodes"]), "logic node"))
        self.feature_button.setEnabled(not self.finding)
        self.feature_text.setText(
            "Looking for the slots on this model..." if self.finding else
            ", ".join(parts) + (". The slots came with the model."
                                if self._brought else "") if parts else
            "Nothing yet. It will be an item you can carry and place.")

    def _badge_from(self, square, entry: dict | None = None) -> None:
        self.icon_color, self.icon_background = core.badge_colors(
            {"square_icon_background": bool(square),
             "icon_color": (entry or {}).get("icon_color"),
             "icon_background": (entry or {}).get("icon_background")})
        self._show_badge()

    def _show_badge(self) -> None:
        for button, color in ((self.color_button, self.icon_color),
                              (self.back_button, self.icon_background)):
            swatch = QPixmap(16, 16)
            swatch.fill(QColor(color) if color else Qt.transparent)
            painter = QPainter(swatch)
            painter.setPen(QColor("#808080"))
            painter.drawRect(0, 0, 15, 15)
            if not color:
                painter.drawLine(0, 15, 15, 0)
            painter.end()
            button.setIcon(QIcon(swatch))

    def set_badge(self, color: str | None = None,
                  background: str | None = None) -> None:
        if color is not None:
            self.icon_color = color
        if background is not None:
            self.icon_background = background
        self._show_badge()
        self.show_icon()

    def pick_icon_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self.icon_color), self,
                                       "Icon Color")
        if chosen.isValid():
            self.set_badge(color=chosen.name())

    def pick_icon_background(self) -> None:
        chosen = QColorDialog.getColor(
            QColor(self.icon_background or "#ffffff"), self, "Icon Background")
        if chosen.isValid():
            self.set_badge(background=chosen.name())

    # ---- preview -----------------------------------------------------
    def show_icon(self) -> None:
        self._preview_number += 1       # Ignore a model still being loaded.
        self.icon_tab.setChecked(True)
        self.show_slow.hide()
        picture = (QPixmap(self.icon_file) if self.icon_file
                   else game_icon(self.icon))
        if picture.isNull():
            self.preview.setText("No icon yet. Click the Icon card to pick one.")
        else:
            self.preview.show_picture(badge_picture(
                picture, self.icon_color, self.icon_background))

    def show_model(self) -> None:
        self._preview_number += 1
        self.model_tab.setChecked(True)
        slow = self.mesh_file.lower().endswith(".fbx")
        self.show_slow.setVisible(slow)
        if slow:
            self.preview.setText("Unreal has to open this model first.\n"
                                 "You can also create the item without looking.")
        elif self.mesh_file or self.mesh:
            self._load_model(self.mesh_file or self.mesh)
        else:
            self.preview.setText("No model yet. Click the Model card to pick one.")

    def _load_model(self, source: str) -> None:
        self._preview_number += 1
        number = self._preview_number
        self.show_slow.hide()
        self.preview.set_busy(True)

        def load():
            return core.load_mesh_triangles(str(core.preview_mesh_path(source)))

        def finish(show, value) -> None:
            if number == self._preview_number:
                show(value)

        loading.later(
            self, load, partial(finish, self.preview.show_model),
            partial(finish, lambda error: self.preview.setText(
                f"This model can't be shown.\n{error}")))

    # ---- finishing ---------------------------------------------------
    def _edit_features(self) -> None:
        editor = features.FeaturesDialog(
            self.mesh_file or self.mesh, self.logic, self,
            connectors=self.connectors, paint=self.paint,
            size=self.model_size, slot_types=self._slot_types,
            items=self._items)
        if editor.exec() == QDialog.Accepted:
            self.logic = getattr(editor, "graph", None)
            self.connectors = [
                [round(float(v), 4) if index < 6 else str(v)
                 for index, v in enumerate(point)]
                for point in editor.canvas.connectors()]
            self.paint = editor.canvas.paint_changes()
            self._show_choices()

    def changes(self) -> dict:
        return {
            "name": self.name.text().strip(),
            "description": self.description.toPlainText().strip(),
            "tooltip_subtitle": self.subtitle.text().strip(),
            "size": self.size_box.currentData(),
            "model_size": self.model_size,
            "movable": self.movable.isChecked(),
            "blocked_slots": sorted(self._blocked & set(self.slot_checks)),
            "allowed_slots": sorted(self._allowed & set(self.slot_checks)),
            "icon": self.icon,
            "icon_source": self.icon_file,
            "square_icon_background": bool(self.icon_background),
            "icon_color": self.icon_color,
            "icon_background": self.icon_background,
            "category": str(self.page.currentData() or ""),
            "category_sequence": self.place.value(),
            "variation_sequence": self.variant.value(),
            "catalog_mesh": self.mesh,
            "picked_model": self.picked,
            "mesh_source": self.mesh_file,
            "surface_source": self.surface_file,
            "logic": self.logic,
            "connectors": self.connectors,
            "paint": self.paint,
        }

    def _check(self) -> str:
        """What still needs doing, or an empty string."""
        if self.finding:
            return "Still looking for the slots on this model. Try again."
        if not self.name.text().strip():
            self.name.setFocus()
            return "Give your item a name first."
        if self._entry:
            return ""
        internal = self.internal.text().strip()
        try:
            core._validate_new_item_class(internal)
        except ValueError:
            self.more.setChecked(True)
            return ("The internal name needs 3 to 61 letters, numbers or _, "
                    "starting with a letter.")
        if internal.casefold() in self._taken:
            self.more.setChecked(True)
            return "Another item already has that internal name."
        return ""

    def save(self) -> None:
        problem = self._check()
        self.problem.setText(problem)
        if problem:
            return
        payload: dict = {"changes": self.changes()}
        if self._entry:
            payload["id"] = str(self._entry["id"])
        else:
            payload["class_name"] = self.internal.text().strip()
        try:
            self._build("update" if self._entry else "create", payload)
        except Exception as error:      # Unreal can fail in many ways.
            QMessageBox.critical(self, "Could Not Build the Item", str(error))
            return
        self.accept()

    def _delete(self) -> None:
        if QMessageBox.question(
                self, "Delete Item",
                f"Delete {self.name.text().strip() or 'this item'} from the "
                "mod?") != QMessageBox.Yes:
            return
        try:
            self._remove(str(self._entry["id"]))
        except (ValueError, OSError) as error:
            QMessageBox.critical(self, "Could Not Delete the Item", str(error))
            return
        self.accept()
