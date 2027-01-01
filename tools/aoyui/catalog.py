"""The Research Catalog window: see its pages and move things around."""
import textwrap
from functools import partial

import theme
from modelview import game_icon

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFrame,
                               QGridLayout, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QMenu, QPushButton, QScrollArea,
                               QSpinBox, QToolButton, QVBoxLayout, QWidget)

ACROSS = 7                      # Tiles before a row wraps.
MOST = 2_000_000_000


def _seen(place: dict) -> list[dict]:
    """The items of a row the game shows; the others just come along."""
    return [item for item in place["items"] if item["shown"]]


class CatalogWindow(QDialog):
    def __init__(self, pages: list[dict], parent=None):
        super().__init__(parent)
        self.pages = pages
        self.page, self.item = 0, None
        self.tiles: list[QToolButton] = []
        self._icons: dict[str, QIcon] = {}
        self._start = self._state()
        self.setWindowFlags(self.windowFlags() | Qt.WindowMinMaxButtonsHint)
        self.setWindowTitle("Research Catalog")
        self.setMinimumSize(900, 680)
        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        self.page_buttons = []
        shown = [number for number, page in enumerate(pages)
                 if any(_seen(place) for place in page["places"])]
        for number, page in enumerate(pages):
            button = QPushButton(page["label"])
            button.setObjectName("navbtn")
            button.setCheckable(True)
            button.clicked.connect(partial(self.open_page, number))
            button.setHidden(number not in shown)
            self.page_buttons.append(button)
            top.addWidget(button)
        top.addStretch(1)
        layout.addLayout(top)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find an item...")
        self.search.setFixedWidth(240)
        self.search.textEdited.connect(self.find)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        layout.addWidget(self.scroll, 1)

        self.title = QLabel()
        self.title.setObjectName("detailTitle")
        heading = QHBoxLayout()
        heading.addWidget(self.title, 1)
        heading.addWidget(self.search)
        layout.addLayout(heading)
        moves = QHBoxLayout()

        def button(text, tip, action):
            made = QPushButton(text)
            made.setToolTip(tip)
            made.setAutoDefault(False)
            if action:
                made.clicked.connect(action)
            moves.addWidget(made)
            return made

        self.left = button("Move Left", "Swap with the item before it",
                           lambda: self.move_side(-1))
        self.right = button("Move Right", "Swap with the item after it",
                            lambda: self.move_side(1))
        self.up = button("Move Up", "Move to the row above",
                         lambda: self.move_row(-1))
        self.down = button("Move Down", "Move to the row below",
                           lambda: self.move_row(1))
        self.own_row = button("Own Row", "Give it a new row at the end of "
                              "this page", lambda: self.send_to(self.page))
        self.to_page = button("Move to Page", "Move to the end of another page",
                              None)
        menu = QMenu(self.to_page)
        for number, page in enumerate(pages):
            menu.addAction(page["label"], partial(self.send_to, number))
        menu.aboutToShow.connect(lambda: [
            action.setVisible(number in shown and number != self.page)
            for number, action in enumerate(menu.actions())])
        self.to_page.setMenu(menu)
        moves.addStretch(1)
        layout.addLayout(moves)

        extra = QHBoxLayout()
        self.whole = QCheckBox("Move the whole row")
        self.whole.toggled.connect(self._show_choices)
        extra.addWidget(self.whole)
        extra.addStretch(1)
        extra.addWidget(QLabel("Unlock cost:"))
        self.free = QCheckBox("Free")
        self.free.toggled.connect(
            lambda free: self.set_costs([self.item], 0 if free else 1000))
        extra.addWidget(self.free)
        self.cost = QSpinBox()
        self.cost.setRange(0, MOST)
        self.cost.setSingleStep(100)
        self.cost.setGroupSeparatorShown(True)
        self.cost.setSuffix(" bytes")
        self.cost.valueChanged.connect(self._cost_typed)
        extra.addWidget(self.cost)
        self.many = QPushButton("Set Many...")
        self.many.setAutoDefault(False)
        many = QMenu(self.many)
        many.addAction("Everything on This Page",
                       lambda: self.ask_costs([self.pages[self.page]]))
        many.addAction("The Whole Catalog", lambda: self.ask_costs(self.pages))
        self.many.setMenu(many)
        extra.addWidget(self.many)
        layout.addLayout(extra)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.open_page(0)

    # ---- What is where ----------------------------------------------------
    def _state(self) -> list:
        return [[[(item["package"], item["cost"]) for item in place["items"]]
                 for place in page["places"]] for page in self.pages]

    def changed(self) -> bool:
        return self._state() != self._start or any(
            item["was"].get("new") for page in self.pages
            for place in page["places"] for item in place["items"])

    def _rows(self) -> list[dict]:
        """This page's rows that have something to show."""
        return [place for place in self.pages[self.page]["places"]
                if _seen(place)]

    def _place(self) -> dict | None:
        return next((place for place in self._rows()
                     if any(item is self.item for item in place["items"])), None)

    # ---- Showing it -------------------------------------------------------
    def open_page(self, number: int, _checked: bool = False) -> None:
        self.page = number
        self.item = next((item for place in self._rows()
                          for item in _seen(place)), None)
        self.scroll.verticalScrollBar().setValue(0)
        self.refresh()

    def _icon(self, path: str) -> QIcon:
        if path not in self._icons:
            self._icons[path] = QIcon(theme.tinted(game_icon(path),
                                                    "on_button"))
        return self._icons[path]

    def refresh(self) -> None:
        kept = self.scroll.verticalScrollBar().value()
        host = QWidget()
        column = QVBoxLayout(host)
        self.tiles = []
        chosen = None
        for place in self._rows():
            frame = QFrame()
            frame.setObjectName("panel")
            grid = QGridLayout(frame)
            for spot, item in enumerate(_seen(place)):
                tile = QToolButton()
                tile.setObjectName("tile")
                tile.setText("\n".join(textwrap.wrap(
                    item["name"], 17, max_lines=2, placeholder="...")))
                tile.setToolTip(item["name"] + (
                    "\n(your item)" if item["custom"] else ""))
                tile.setIcon(self._icon(item["icon"]))
                tile.setIconSize(QSize(40, 40))
                tile.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
                tile.setFixedSize(120, 94)
                tile.setCheckable(True)
                tile.setChecked(item is self.item)
                tile.clicked.connect(partial(self.select, item))
                grid.addWidget(tile, spot // ACROSS, spot % ACROSS)
                self.tiles.append(tile)
                if item is self.item:
                    chosen = tile
            grid.setColumnStretch(ACROSS, 1)
            column.addWidget(frame)
        if not self.tiles:
            column.addWidget(QLabel("This page is empty."))
        column.addStretch(1)
        self.scroll.setWidget(host)
        self.scroll.verticalScrollBar().setValue(kept)
        if chosen is not None:
            QTimer.singleShot(
                0, chosen, lambda: self.scroll.ensureWidgetVisible(chosen))
        for number, button in enumerate(self.page_buttons):
            button.setChecked(number == self.page)
        self._show_choices()

    def _show_choices(self) -> None:
        place, rows, whole = self._place(), self._rows(), self.whole.isChecked()
        for button in (self.left, self.right, self.up, self.down, self.own_row,
                       self.to_page, self.cost, self.free, self.whole):
            button.setEnabled(place is not None)
        self.title.setText(self.item["name"] if self.item else "")
        if place is None:
            return
        seen = _seen(place)
        self.left.setEnabled(not whole and self.item is not seen[0])
        self.right.setEnabled(not whole and self.item is not seen[-1])
        self.up.setEnabled(place is not rows[0])
        self.down.setEnabled(place is not rows[-1])
        self.own_row.setEnabled(not whole and len(seen) > 1)
        cost = self.item["cost"]
        self.free.blockSignals(True)
        self.free.setEnabled(cost is not None)
        self.free.setChecked(cost == 0)
        self.free.blockSignals(False)
        self.cost.blockSignals(True)
        self.cost.setEnabled(bool(cost))
        self.cost.setSpecialValueText("" if cost == 0 else "Creative only")
        self.cost.setValue(self.item["cost"] or 0)
        self.cost.blockSignals(False)
        self.cost.setToolTip("Only in Creative Mode, where nothing needs "
                             "unlocking" if cost is None else "")

    def select(self, item: dict, _checked: bool = False) -> None:
        self.item = item
        seen = [i for place in self._rows() for i in _seen(place)]
        for tile, other in zip(self.tiles, seen):
            tile.setChecked(other is item)
        self._show_choices()

    def find(self, text: str) -> None:
        wanted = text.strip().casefold()
        if not wanted:
            return
        found = [(number, item) for number, page in enumerate(self.pages)
                 for place in page["places"] for item in _seen(place)
                 if wanted in item["name"].casefold()]
        # The closest name first: "Button" before "Button Repeater".
        found.sort(key=lambda one: (
            not one[1]["name"].casefold().startswith(wanted),
            len(one[1]["name"])))
        if not found:
            self.title.setText(f'Nothing is called "{text.strip()}"')
            return
        self.page, self.item = found[0]
        self.refresh()

    # ---- Moving -----------------------------------------------------------
    def move_side(self, step: int) -> None:
        place = self._place()
        seen, items = _seen(place), place["items"]
        spots = [next(n for n, i in enumerate(items) if i is one) for one in (
            self.item, seen[[i is self.item for i in seen].index(True) + step])]
        first, second = spots
        items[first], items[second] = items[second], items[first]
        self.refresh()

    def _take(self, place: dict) -> None:
        """Lift the chosen item out of its row, and an empty row away."""
        place["items"] = [i for i in place["items"] if i is not self.item]
        if not place["items"]:
            self._drop(place)

    def _drop(self, place: dict) -> None:
        page = self.pages[self.page]
        page["places"] = [p for p in page["places"] if p is not place]

    def move_row(self, step: int) -> None:
        place, rows = self._place(), self._rows()
        other = rows[[row is place for row in rows].index(True) + step]
        if self.whole.isChecked():
            places = self.pages[self.page]["places"]
            first, second = (next(n for n, p in enumerate(places) if p is one)
                             for one in (place, other))
            places[first], places[second] = other, place
        else:
            self._take(place)
            other["items"].append(self.item)
        self.refresh()

    def send_to(self, number: int, _checked: bool = False) -> None:
        """Put the item, or its whole row, at the end of a page."""
        place = self._place()
        if self.whole.isChecked():
            self._drop(place)
            self.pages[number]["places"].append(place)
        else:
            self._take(place)
            self.pages[number]["places"].append({"items": [self.item]})
        self.page = number
        self.refresh()

    # ---- Costs ------------------------------------------------------------
    def _cost_typed(self, value: int) -> None:
        if self.item is not None and self.item["cost"] is not None:
            self.item["cost"] = value

    def costed(self, pages: list[dict]) -> list[dict]:
        return [item for page in pages for place in page["places"]
                for item in _seen(place) if item["cost"] is not None]

    def set_costs(self, items: list[dict], value: int) -> None:
        for item in items:
            item["cost"] = value
        self._show_choices()

    def ask_costs(self, pages: list[dict]) -> None:
        items = self.costed(pages)
        value, ok = QInputDialog.getInt(
            self, "Unlock Cost", f"Bytes to unlock each of these {len(items)} "
            "items (0 is free):", 1000, 0, MOST, 100)
        if ok:
            self.set_costs(items, value)
