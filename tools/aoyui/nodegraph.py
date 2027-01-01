"""AOY node graph editor, styled after Unreal Engine's Blueprint editor.

Drag from a pin on the right of a node to a pin on the left of another node.
Arrow pins carry "do this next" order; coloured round pins carry values
(numbers, true/false, text).  The graph compiles into the JSON body that
``AOYTrade bp-add-function`` turns into Kismet bytecode.

Only Astroneer item logic is offered: On Use, On Tick and Timer events plus
a handful of friendly action and value nodes (including saved variables).
"""
import json
import sys

import core
import theme

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QKeySequence,
                           QLinearGradient, QPainter, QPainterPath,
                           QPainterPathStroker, QPen, QShortcut)
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QGraphicsItem,
    QGraphicsObject, QGraphicsPathItem, QGraphicsRectItem, QGraphicsScene,
    QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QPushButton, QVBoxLayout, QWidget, QMessageBox)

NODE_W = 236.0
PORT_R = 6.5
ROW_H = 24.0
TITLE_H = 28.0
CONTROL_STEP = 26.0
NODE_Z = 3

# Palette: (group title, [entries]).  ``kind`` is what the compiler expects;
# ``event`` distinguishes the two event nodes sharing kind "event".
CATALOG = (
    ("Events — when should this run?", (
        {"kind": "event", "event": "use",
         "label": "On Use — when a player uses this item"},
        {"kind": "event", "event": "tick",
         "label": "On Tick — all the time, many times a second"},
        {"kind": "timer",
         "label": "Timer — again and again, every few seconds"},
    )),
    ("Actions — things the item does", (
        {"kind": "if", "label": "If — do one thing or another"},
        {"kind": "destroy", "label": "Destroy Item — make this item disappear"},
        {"kind": "toggle",
         "label": "Toggle — a switch that flips on and off"},
        {"kind": "lock",
         "label": "Lock — hold this item in place, or let go again"},
        {"kind": "io",
         "label": "IO — give or take power, or move items in a slot"},
        {"kind": "board",
         "label": "Link — link IOs together, so power flows between them"},
        {"kind": "setvar",
         "label": "Set Variable — remember something for later"},
        {"kind": "setattr",
         "label": "Change Attribute — change this item's name or words"},
    )),
    ("Values — numbers, text, keys and true/false", (
        {"kind": "constant",
         "label": "Value — a number, words, key, item or true/false"},
        {"kind": "math", "label": "Math — add, subtract, multiply, divide"},
        {"kind": "cmp", "label": "Compare — is it bigger, smaller or the same?"},
        {"kind": "bool", "label": "Logic — are both true? is one of them true?"},
        {"kind": "getvar",
         "label": "Get Variable — get what you remembered"},
        {"kind": "list_count",
         "label": "Count Items — how many items are in a slot"},
        {"kind": "list_item",
         "label": "Item in List — pick one item from a slot"},
    )),
)

# What an IO node offers, by the type of the IO picked on it: which pins and
# which rows of boxes. A new IO type only needs a line here.
CABLE_PLUG = "cable_plug"
STORAGE_IO_TYPES = ("t1", "t2", "t3", "t4")
IO_TYPES = {
    CABLE_PLUG: {"kind": "power",
                 "pins": ("exec", "amount", "mode",
                          "generated", "consumed", "stored"), "rows": 1},
    **{name: {"kind": "storage",
              "pins": ("exec", "item", "number", "list"), "rows": 1}
       for name in STORAGE_IO_TYPES},
}
CUSTOM_IO_TYPES = {}


def set_custom_slot_types(slot_types) -> None:
    """Teach the IO node about this mod's custom slot types."""
    CUSTOM_IO_TYPES.clear()
    for entry in slot_types or ():
        if not isinstance(entry, dict):
            continue
        slot_id = str(entry.get("id") or "").strip()
        if slot_id and slot_id not in IO_TYPES:
            CUSTOM_IO_TYPES[slot_id] = {
                "kind": "storage",
                "pins": ("exec", "item", "number", "list"), "rows": 1}


def io_type_info(io_type):
    name = str(io_type or CABLE_PLUG)
    return IO_TYPES.get(name) or CUSTOM_IO_TYPES.get(name) or IO_TYPES[CABLE_PLUG]

# kind -> (title, inputs, outputs, header colour)
KINDS = {
    "event": ("Event", [], ["exec"], "#b03a2e"),
    "if": ("If", ["cond", "true", "false"], ["any"], "#3d6fa8"),
    "destroy": ("Destroy Item", ["exec"], [], "#a94442"),
    "toggle": ("Toggle", ["exec"], ["exec", "value"], "#9b59b6"),
    "lock": ("Lock", ["exec"], ["exec", "value"], "#a94442"),
    "call": ("Call", ["exec"], [], "#a94442"),
    "constant": ("Value", [], ["value"], "#1f8a70"),
    "int": ("Value", [], ["value"], "#1f8a70"),
    "math": ("Math", ["a", "b"], ["value"], "#2f8f5b"),
    "bool": ("Logic", ["a", "b"], ["value"], "#9b59b6"),
    "cmp": ("Compare", ["a", "b"], ["value"], "#b9770e"),
    "io": ("IO", ["exec", "amount", "item", "number"],
           ["exec", "value", "list"], "#c76b1a"),
    "board": ("Link", [], [], "#c76b1a"),
    "and": ("And", ["a", "b"], ["bool"], "#9b59b6"),
    "or": ("Or", ["a", "b"], ["bool"], "#9b59b6"),
    "not": ("Not", ["a"], ["bool"], "#9b59b6"),
    "timer": ("Timer", [], ["exec"], "#b03a2e"),
    "setvar": ("Set Variable", ["exec", "value"], ["exec"], "#2e6f8f"),
    "getvar": ("Get Variable", [], ["value"], "#2a9d8f"),
    "setattr": ("Change Attribute", ["exec"], ["exec"], "#8e6c3a"),
    "list_count": ("Count Items", ["list"], ["value"], "#2a8fb0"),
    "list_item": ("Item in List", ["list", "number"], ["value"], "#c26a1b"),
}

# Port definitions per kind: (name, label, pin_kind).
EVENT_PORTS = {
    "use": ([("text", "Text (instead of USE)", "str"),
             ("key", "Key to press (instead of F)", "key")],
            [("exec", "", "exec")]),
    "tick": ([], [("exec", "", "exec"),
                  ("dt", "Seconds since last frame", "float")]),
}
PORT_LAYOUT = {
    "if": ([("cond", "Check (true/false)", "bool"), ("true", "True", "any"),
            ("false", "False", "any")],
           [("any", "Any", "any")]),
    "destroy": ([("exec", "", "exec")], []),
    "toggle": ([("exec", "", "exec")],
               [("exec", "", "exec"), ("value", "Is on (true/false)", "bool")]),
    "lock": ([("exec", "", "exec")],
             [("exec", "", "exec"),
              ("value", "Is locked (true/false)", "bool")]),
    "call": ([("exec", "", "exec")], []),
    "constant": ([], [("value", "Value", "dynamic")]),
    "int": ([], [("value", "Value", "number")]),
    "math": ([("a", "A", "number"), ("b", "B", "number")],
             [("value", "Result", "number")]),
    "bool": ([("a", "A", "bool"), ("b", "B", "bool")],
             [("value", "Result (true/false)", "bool")]),
    "cmp": ([("a", "A", "dynamic"), ("b", "B", "dynamic")],
            [("value", "Result (true/false)", "bool")]),
    "io": ([("exec", "", "exec"), ("amount", "Amount", "number"),
            ("mode", "Mode (1 give, 2 take)", "number"),
            ("item", "Item", "item"), ("number", "Number", "number")],
           [("exec", "", "exec"),
            ("value", "Power available", "number"),
            ("generated", "Power generated", "number"),
            ("consumed", "Power consumed", "number"),
            ("stored", "Power stored", "number"),
            ("list", "Items on it", "list")]),
    "board": ([], []),
    "and": ([("a", "A", "bool"), ("b", "B", "bool")],
            [("bool", "Result (true/false)", "bool")]),
    "or": ([("a", "A", "bool"), ("b", "B", "bool")],
           [("bool", "Result (true/false)", "bool")]),
    "not": ([("a", "A", "bool")], [("bool", "Result (true/false)", "bool")]),
    "timer": ([("every", "Every (seconds)", "number")],
              [("exec", "", "exec")]),
    "setvar": ([("exec", "", "exec"), ("value", "Value", "dynamic")],
               [("exec", "", "exec")]),
    "getvar": ([], [("value", "Value", "dynamic")]),
    "setattr": ([("exec", "", "exec")], [("exec", "", "exec")]),
    "list_count": ([("list", "List", "list")],
                   [("value", "Count", "number")]),
    "list_item": ([("list", "List", "list"),
                   ("number", "Position (0 = first)", "number")],
                  [("value", "Item", "item")]),
}

# kind -> embedded control type
CONTROLS = {
    "constant": "constant",
    "math": "math",
    "bool": "bool",
    "cmp": "cmp",
    "io": "io",
    "board": "board",
    "toggle": "toggle",
    "setvar": "variable",
    "getvar": "variable",
    "timer": "timer",
    "setattr": "attribute",
}

PIN_COLORS = {
    "exec": "#f2f2f2",
    "number": "#8ac926",
    "bool": "#ef5350",
    "str": "#ff6bd6",
    "key": "#ffd166",
    "list": "#4fc3f7",
    "item": "#ff9e3d",
    "dynamic": "#c2c7d4",
}

HELP = {
    ("event", "use"): (
        "On Use",
        "Runs once every time the player uses this item. Plug in a Text to "
        "change the word USE, and a Key to change which button they press. "
        "Send two Texts through an If to switch the word while playing. "
        "Leave both empty for the normal USE."),
    ("event", "tick"): (
        "On Tick",
        "Runs on every single frame while the item is in the world. The dt "
        "pin gives the seconds since the last frame — drag it into Math if "
        "you want something to change smoothly over time."),
    "if": (
        "If",
        "Picks one of two things. While Check is true, whatever is plugged "
        "into True comes out of Any; while it's false, it's whatever is "
        "plugged into False. They take values or arrows. An empty side "
        "gives 0, false or no text, and stops an arrow."),
    "destroy": (
        "Destroy Item",
        "Deletes this item from the world. Usually put it after an If so it "
        "only disappears when your condition is met."),
    "toggle": (
        "Toggle",
        "A switch. Pick whether it starts on (true) or off (false); each time "
        "the arrow reaches it, it flips. Plug 'Is on' into an If to do something only "
        "while it's on. With Save state, it is remembered when the game is "
        "saved, along with the power your IOs were moving."),
    "lock": (
        "Lock",
        "Holds this item in place so nobody can pick it up. The next time the "
        "arrow reaches it, it lets go again. Plug 'Is locked' into an If "
        "to show Unlock or Lock on the On Use button. It is remembered when "
        "the game is saved."),
    "io": (
        "IO",
        "Uses the IO you pick. A cable plug can both give and take power: "
        "follow the arrows to move Amount per second. Plug a number "
        "into Mode to choose what it does each time it runs: 1 gives power, "
        "2 takes power, anything else turns it off. Three number pins tell "
        "you about the network this item is plugged into: Power generated, "
        "Power consumed and Power stored (the charge in its batteries). "
        "A storage slot (T1-T4 or one of your own slot types) "
        "adds, removes, modifies or replaces the items on it and gives the "
        "List of items on it."),
    "board": (
        "Link",
        "Links IOs together, so power flows between all of them. Nothing on "
        "an item is linked until a Link node does it. Pick one IO in each box, "
        "and press + or - for more or fewer boxes. 'What it sits on' is the "
        "slot this item is placed on. It needs no wires. An item has one "
        "power network, so put everything you want linked on one Link node, "
        "together with any cable plug an IO node uses."),
    "constant": (
        "Value",
        "A fixed value. Choose Number, true/false, Text, a Key or an Item "
        "from the game. For a Key, click its button and press any key or "
        "mouse button; for an Item, pick it from the list."),
    "math": (
        "Math",
        "Does arithmetic with the two numbers plugged into A and B. The "
        "result comes out of the green Result pin."),
    "cmp": (
        "Compare",
        "Checks two values and outputs true or false on its Result pin. "
        "Plug Result into an If node."),
    "bool": (
        "Logic",
        "Combines true/false values with AND, OR, XOR or NOT. Plug the "
        "Result into an If node. (NOT only uses pin A.)"),
    "call": (
        "Call (advanced)",
        "Old engine call node kept for compatibility. It is hidden from the "
        "palette; use Destroy Item instead."),
    "int": (
        "Value",
        "Old whole-number node kept for compatibility."),
    "and": (
        "And",
        "Old logic node kept for compatibility; use Logic instead."),
    "or": (
        "Or",
        "Old logic node kept for compatibility; use Logic instead."),
    "not": (
        "Not",
        "Old logic node kept for compatibility; use Logic instead."),
    "timer": (
        "Timer",
        "Runs the arrow every few seconds while the item is in the "
        "world. Type the seconds in the Every box (5 by default), or plug a "
        "number into the Every pin to use that instead."),
    "setvar": (
        "Set Variable",
        "Remembers a number or a true/false value on this item under a name "
        "you type. Pick Number or True/False, type a name like Count or "
        "Ready, and plug a matching value into Value. Give each thing you "
        "remember a different name."),
    "getvar": (
        "Get Variable",
        "Reads back what a Set Variable node saved under the same name. "
        "Pick the same Number or True/False type. Before anything sets it, "
        "a number is 0 and true/false is false."),
    "setattr": (
        "Change Attribute",
        "Changes what this item is called or what its tooltip says while "
        "the game is running. Pick Title, Description or Subtitle in the "
        "dropdown and type the new words in the box. The arrow carries "
        "on afterwards, so you can chain several changes together."),
    "list_count": (
        "Count Items",
        "Tells you how many items are on a storage slot. Plug the List from "
        "a storage IO node into its List pin; the Count pin gives a number "
        "you can put into Math or Compare."),
    "list_item": (
        "Item in List",
        "Gets the item at a position on a storage slot. Plug the List from "
        "a storage IO node into List; 0 in Number means the first item, 1 "
        "the second, and so on. The Item pin can feed Add Item or Replace "
        "Item, or Compare to check what the item is."),
}

CONTROLS_HELP = (
    "<b>Add a node:</b> right-click empty space.<br>"
    "<b>Remove a wire:</b> right-click it.<br>"
    "<b>Move around:</b> arrow keys.<br>"
    "<b>Zoom:</b> mouse wheel, or - and =.<br>"
    "<b>Pick several nodes:</b> drag on empty space.<br>"
    "<b>Undo / redo:</b> Ctrl+Z / Ctrl+Y.<br><br>"
    "<b>Arrows</b> say what happens next.<br>"
    "<b>Colored dots</b> carry something: green = number, red = true/false, "
    "pink = text, yellow = key, orange = item, blue = list of items. Dots "
    "of the same color go together. <b>Any</b> takes everything.")

DEFAULT_HELP = (
    "Click a node, or point at it, to see what it does here.")


def node_ports(kind, event="use"):
    if kind == "event":
        return EVENT_PORTS.get(event or "use", EVENT_PORTS["use"])
    return PORT_LAYOUT.get(kind, ([], []))


def help_for(kind, event=None):
    if kind == "event":
        return HELP[("event", "tick" if event == "tick" else "use")]
    return HELP.get(kind, (KINDS.get(kind, ("Node",))[0], ""))


# ---- Picking a key by pressing it ------------------------------------------
QT_KEYS = {
    **{getattr(Qt, f"Key_{letter}"): letter
       for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"},
    **{getattr(Qt, f"Key_F{number}"): f"F{number}" for number in range(1, 13)},
    **{getattr(Qt, f"Key_{number}"): name for number, name in enumerate((
        "Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven",
        "Eight", "Nine"))},
    Qt.Key_Space: "SpaceBar", Qt.Key_Return: "Enter", Qt.Key_Enter: "Enter",
    Qt.Key_Escape: "Escape", Qt.Key_Tab: "Tab", Qt.Key_Backtab: "Tab",
    Qt.Key_Backspace: "BackSpace", Qt.Key_CapsLock: "CapsLock",
    Qt.Key_Shift: "LeftShift", Qt.Key_Control: "LeftControl",
    Qt.Key_Alt: "LeftAlt", Qt.Key_AltGr: "RightAlt",
    Qt.Key_Up: "Up", Qt.Key_Down: "Down", Qt.Key_Left: "Left",
    Qt.Key_Right: "Right", Qt.Key_Home: "Home", Qt.Key_End: "End",
    Qt.Key_PageUp: "PageUp", Qt.Key_PageDown: "PageDown",
    Qt.Key_Insert: "Insert", Qt.Key_Delete: "Delete", Qt.Key_Pause: "Pause",
    Qt.Key_ScrollLock: "ScrollLock", Qt.Key_NumLock: "NumLock",
    Qt.Key_Semicolon: "Semicolon", Qt.Key_Colon: "Semicolon",
    Qt.Key_Equal: "Equals", Qt.Key_Plus: "Equals", Qt.Key_Comma: "Comma",
    Qt.Key_Less: "Comma", Qt.Key_Minus: "Hyphen", Qt.Key_Underscore: "Hyphen",
    Qt.Key_Period: "Period", Qt.Key_Greater: "Period", Qt.Key_Slash: "Slash",
    Qt.Key_Question: "Slash", Qt.Key_QuoteLeft: "Tilde",
    Qt.Key_AsciiTilde: "Tilde", Qt.Key_BracketLeft: "LeftBracket",
    Qt.Key_BraceLeft: "LeftBracket", Qt.Key_Backslash: "Backslash",
    Qt.Key_Bar: "Backslash", Qt.Key_BracketRight: "RightBracket",
    Qt.Key_BraceRight: "RightBracket", Qt.Key_Apostrophe: "Apostrophe",
    Qt.Key_QuoteDbl: "Apostrophe",
}
NUMPAD_KEYS = {
    Qt.Key_Asterisk: "Multiply", Qt.Key_Plus: "Add",
    Qt.Key_Minus: "Subtract", Qt.Key_Period: "Decimal",
    Qt.Key_Comma: "Decimal", Qt.Key_Slash: "Divide",
}
MOUSE_KEYS = {
    Qt.LeftButton: "LeftMouseButton", Qt.RightButton: "RightMouseButton",
    Qt.MiddleButton: "MiddleMouseButton", Qt.BackButton: "ThumbMouseButton",
    Qt.ForwardButton: "ThumbMouseButton2",
}


def key_name(event) -> str:
    """The game's name for a pressed key, or an empty string."""
    key = Qt.Key(event.key())
    if event.modifiers() & Qt.KeypadModifier:
        if key in NUMPAD_KEYS:
            return NUMPAD_KEYS[key]
        if Qt.Key_0 <= key <= Qt.Key_9:
            return "NumPad" + QT_KEYS[key]
    name = QT_KEYS.get(key, "")
    if sys.platform == "win32":
        code = event.nativeScanCode()
        if name == "LeftShift" and code & 0xFF == 0x36:
            return "RightShift"
        if name in ("LeftControl", "LeftAlt") and code & 0x100:
            return name.replace("Left", "Right")
    return name


class KeyButton(QPushButton):
    """Click it, then press the key, mouse button or wheel you want."""

    changed = Signal()

    def __init__(self, key: str = "", parent=None):
        super().__init__(parent)
        self._key = key
        self._listening = False
        self.clicked.connect(self._listen)
        self.setFocusPolicy(Qt.StrongFocus)
        self._refresh()

    def key(self) -> str:
        return self._key

    def set_key(self, key: str) -> None:
        self._key = key if key in core.LOGIC_KEYS else ""
        self._listening = False
        self._refresh()
        self.changed.emit()

    def _refresh(self) -> None:
        self.setText("Press any key or button..." if self._listening
                     else core.LOGIC_KEYS.get(self._key, "Click to choose"))

    def _listen(self) -> None:
        self._listening = True
        self.setFocus()
        self._refresh()

    def event(self, event) -> bool:
        if self._listening:
            kind = event.type()
            if kind == QEvent.ShortcutOverride:
                event.accept()          # Keep Esc and Tab from the window.
                return True
            if kind == QEvent.KeyPress:
                name = key_name(event)
                if name:
                    self.set_key(name)
                return True
            if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
                if event.button() in MOUSE_KEYS:
                    self.set_key(MOUSE_KEYS[event.button()])
                return True
            if kind == QEvent.Wheel and event.angleDelta().y():
                self.set_key("MouseScrollUp" if event.angleDelta().y() > 0
                             else "MouseScrollDown")
                return True
            if kind == QEvent.FocusOut:
                self._listening = False
                self._refresh()
        return super().event(event)


class PortItem(QGraphicsItem):
    def __init__(self, node, name, label, pin_kind, is_input, index):
        super().__init__(node)
        self.node = node
        self.name = name
        self.label = label
        self.pin_kind = pin_kind
        self.is_input = is_input
        self.index = index
        self.edges = []
        self.hover = False
        self.setZValue(2)
        self.setAcceptHoverEvents(True)

    @property
    def is_exec(self):
        return flow_of(self) == "exec"

    def color(self):
        kind = self.node.pin_kind(self)
        return QColor(theme.drawn(PIN_COLORS.get(kind, PIN_COLORS["dynamic"]),
                                  "#f3f5f9"))

    def boundingRect(self):
        r = 10.0
        return QRectF(-r, -r, r * 2, r * 2)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing)
        color = self.color()
        connected = bool(self.edges)
        if self.is_exec:
            # UE-style arrow pin pointing along the flow.
            path = QPainterPath()
            path.moveTo(-6.0, -6.5)
            path.lineTo(2.5, -6.5)
            path.lineTo(7.5, 0.0)
            path.lineTo(2.5, 6.5)
            path.lineTo(-6.0, 6.5)
            path.closeSubpath()
            painter.setPen(QPen(QColor("#15171c"), 1.4))
            if connected:
                painter.setBrush(QBrush(QColor(
                    theme.by_mode("#ffffff", "#2b3346"))))
            elif self.hover:
                painter.setBrush(QBrush(QColor(
                    theme.by_mode("#d0d6e2", "#6b778f"))))
            else:
                painter.setBrush(QBrush(QColor(
                    theme.by_mode("#3a3f4b", "#cdd4e0"))))
            painter.drawPath(path)
        else:
            painter.setPen(QPen(QColor("#15171c"), 1.4))
            if connected:
                painter.setBrush(QBrush(color))
            elif self.hover:
                painter.setBrush(QBrush(color.lighter(130)))
            else:
                painter.setBrush(QBrush(QColor(
                    theme.by_mode("#232731", "#ffffff"))))
            painter.drawEllipse(QPointF(0, 0), PORT_R, PORT_R)
            if not connected:
                painter.setPen(QPen(color, 1.8))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(0, 0), PORT_R, PORT_R)

    def hoverEnterEvent(self, event):
        self.hover = True
        self.update()
        self.scene().update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self.hover = False
        self.update()
        self.scene().update()
        super().hoverLeaveEvent(event)

    def scene_center(self):
        return self.mapToScene(QPointF(0, 0))


class EdgeItem(QGraphicsPathItem):
    def __init__(self, source, target):
        super().__init__()
        self.source = source
        self.target = target
        self.setZValue(1)
        self.refresh()

    def refresh(self):
        # An IO node hides the pins its IO doesn't have.
        self.setVisible(self.source.isVisible() and self.target.isVisible())
        color = self.source.color()
        pen = QPen(color, 3.0, Qt.SolidLine, Qt.RoundCap)
        if self.source.is_exec:
            pen = QPen(QColor(theme.by_mode("#e8eaf0", "#3a4560")), 3.2,
                       Qt.SolidLine, Qt.RoundCap)
        self.setPen(pen)
        a = self.source.scene_center()
        b = self.target.scene_center()
        path = QPainterPath(a)
        dx = max(42.0, abs(b.x() - a.x()) * 0.5)
        path.cubicTo(a + QPointF(dx, 0), b - QPointF(dx, 0), b)
        self.setPath(path)

    def shape(self):
        """A wider strip than the wire itself, so it's easy to click."""
        stroker = QPainterPathStroker()
        stroker.setWidth(14.0)
        return stroker.createStroke(self.path())

    def boundingRect(self):
        return super().boundingRect().adjusted(-7, -7, 7, 7)


class NodeCombo(QComboBox):
    """A dropdown on a node, whose open list is in front of everything."""

    def _raise(self, amount: int) -> None:
        proxy = self.graphicsProxyWidget()
        if proxy is not None:
            proxy.setZValue(amount)
            proxy.parentItem().setZValue(NODE_Z + amount)

    def showPopup(self) -> None:
        self._raise(1)
        super().showPopup()

    def hidePopup(self) -> None:
        super().hidePopup()
        self._raise(0)


class NodeItem(QGraphicsObject):
    CONTROL_STYLE = (
        "QComboBox, QLineEdit { background:#101d38; color:#eef1f7;"
        " border:1px solid #2b3f68; border-radius:5px; padding:2px 4px;"
        " font-size:12px; }"
        " QPushButton { background:#101d38; color:#ffd166;"
        " border:1px solid #2b3f68; border-radius:5px; padding:2px 4px;"
        " font-size:12px; min-height:0; }"
        " QPushButton:disabled { color:#4a5570; border-color:#1f2c49; }"
        " QComboBox::drop-down { border:none; width:18px; }"
        " QLabel { color:#cfd5e2; background:transparent; font-size:12px; }"
        " QCheckBox { color:#eef1f7; background:transparent; font-size:12px; }")

    def __init__(self, kind, node_id, event="use"):
        super().__init__()
        self.kind = kind
        self.node_id = node_id
        self.event_type = "tick" if (kind == "event" and event == "tick") else "use"
        self.value = ""            # legacy call path
        self.int_value = 1
        self.const_type = "number"
        self.const_value = "1"
        self.math_op = "add"
        self.bool_op = "and"
        self.cmp_op = "gt"
        self.io_id = ""
        self.io_mode = ""
        self.io_action = "remove"
        self.action_combo = None
        self._io_combo_proxy = None
        self._io_action_proxy = None
        self.ports = []
        self.proxies = []
        self.type_combo = None
        self.value_edit = None
        self.bool_check = None
        self.key_button = None
        self.item_button = None
        self.item_name = ""
        self.op_combo = None
        self.start_combo = None
        self.io_combo = None
        self.var_name = ""
        self.var_type = "number"
        self.timer_value = "5"
        self.name_edit = None
        self.var_type_combo = None
        self.seconds_edit = None
        self.attr_name = "title"
        self.attr_text = ""
        self.attr_combo = None
        self.attr_edit = None
        self.ios = []
        self.board_picks = [""] * core.BOARD_SMALLEST
        self.board_combos = []
        self.dialog = None
        self._hover = False
        self.setFlag(QGraphicsItem.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(NODE_Z)

        title, _inputs, _outputs, color = KINDS[kind]
        if kind == "event":
            title = "On Tick" if self.event_type == "tick" else "On Use"
            color = "#b03a2e" if self.event_type == "use" else "#c0392b"
        self.title = title
        self.color = QColor(color)
        self.control = CONTROLS.get(kind)
        inputs, outputs = node_ports(kind, self.event_type)

        self.port_top = TITLE_H + 8.0
        self.row_count = (0 if kind == "board" else
                          max(len(inputs), len(outputs), 1))
        control_rows = {
            None: 0,
            "constant": 2,
            "io": 2,
            "board": core.BOARD_SMALLEST + 2,
            "math": 1,
            "bool": 1,
            "cmp": 1,
            "toggle": 2,
            "variable": 2,
            "timer": 1,
            "attribute": 2,
        }.get(self.control, 0)
        self.controls_top = (self.port_top + self.row_count * ROW_H
                             + (6.0 if control_rows else 0.0))
        if control_rows:
            self.height = self.controls_top + control_rows * CONTROL_STEP + 4.0
        else:
            self.height = self.port_top + self.row_count * ROW_H + 6.0

        for index, (name, label, pin_kind) in enumerate(inputs):
            p = PortItem(self, name, label, pin_kind, True, index)
            p.setPos(-5.0, self.port_top + index * ROW_H + ROW_H / 2.0)
            self.ports.append(p)
        for index, (name, label, pin_kind) in enumerate(outputs):
            p = PortItem(self, name, label, pin_kind, False, index)
            p.setPos(NODE_W + 5.0,
                     self.port_top + index * ROW_H + ROW_H / 2.0)
            self.ports.append(p)

        title_text, description = help_for(kind, self.event_type)
        self.setToolTip(f"<b>{title_text}</b><br>{description}")

    # ---- embedded controls ------------------------------------------
    def _row_y(self, row):
        return self.controls_top + row * CONTROL_STEP

    def _add_control(self, scene, widget, x, y, width):
        style = self.CONTROL_STYLE
        for dark, light in (("#101d38", "#f3f6fb"), ("#eef1f7", "#1c2436"),
                            ("#2b3f68", "#b4c0d6"), ("#ffd166", "#8a4a08"),
                            ("#4a5570", "#a3adbf"), ("#1f2c49", "#d9dfea"),
                            ("#cfd5e2", "#3a4560")):
            style = style.replace(dark, theme.by_mode(dark, light))
        widget.setStyleSheet(style)
        widget.setFixedWidth(int(width))
        widget.setFixedHeight(23)
        proxy = scene.addWidget(widget)
        proxy.setParentItem(self)
        proxy.setPos(x, y)
        self.proxies.append(proxy)
        return proxy

    def build_controls(self, scene, ios=None):
        self.ios = list(ios or [])
        if not self.control:
            return
        w = NODE_W - 20.0
        if self.control == "constant":
            self.type_combo = NodeCombo()
            for label, value in (("Number", "number"),
                                 ("True / False", "bool"),
                                 ("Text", "str"), ("Key", "key"),
                                 ("Item", "item")):
                self.type_combo.addItem(label, value)
            self.type_combo.setCurrentIndex(
                max(0, self.type_combo.findData(self.const_type)))
            self.value_edit = QLineEdit(self.const_value)
            self.value_edit.setPlaceholderText("Type a value...")
            self.bool_check = QCheckBox("True")
            self.bool_check.setChecked(
                str(self.const_value).lower() in ("true", "1"))
            self.key_button = KeyButton(self.const_value)
            self.item_button = QPushButton("Pick Item...")
            self.item_button.setToolTip(
                "Pick the game item this value gives to an Item pin.")
            self.item_button.clicked.connect(self._pick_item)
            self.type_combo.currentIndexChanged.connect(
                self._const_type_changed)
            self._add_control(scene, self.type_combo, 10, self._row_y(0), w)
            self._add_control(scene, self.value_edit, 10, self._row_y(1), w)
            self._add_control(scene, self.bool_check, 12, self._row_y(1), w)
            self._add_control(scene, self.key_button, 10, self._row_y(1), w)
            self._add_control(scene, self.item_button, 10, self._row_y(1), w)
            self._const_type_changed()
        elif self.control in ("math", "bool", "cmp"):
            self.op_combo = NodeCombo()
            if self.control == "math":
                options = (("Add (+)", "add"), ("Subtract (−)", "subtract"),
                           ("Multiply (×)", "multiply"),
                           ("Divide (÷)", "divide"))
                current = self.math_op
            elif self.control == "bool":
                options = (("AND — both must be true", "and"),
                           ("OR — at least one is true", "or"),
                           ("XOR — only one is true", "xor"),
                           ("NOT — flips true and false", "not"))
                current = self.bool_op
            else:
                options = (("A is greater than B  (>)", "gt"),
                           ("A is less than B  (<)", "lt"),
                           ("A is greater or equal  (>=)", "gte"),
                           ("A is less or equal  (<=)", "lte"),
                           ("A is the same as B  (==)", "eq"),
                           ("A is different from B  (!=)", "neq"))
                current = self.cmp_op
            for label, value in options:
                self.op_combo.addItem(label, value)
            self.op_combo.setCurrentIndex(
                max(0, self.op_combo.findData(current)))
            self.op_combo.currentIndexChanged.connect(self._op_changed)
            self._add_control(scene, self.op_combo, 10, self._row_y(0), w)
        elif self.control == "toggle":
            self.start_combo = NodeCombo()
            self.start_combo.addItem("Starts off", False)
            self.start_combo.addItem("Starts on", True)
            self._add_control(scene, self.start_combo, 10, self._row_y(0), w)
            self.save_check = QCheckBox("Save state")
            self.save_check.setChecked(True)
            self.save_check.setToolTip(
                "On: it is still on or off after the game is saved and loaded.\n"
                "Off: it goes back to how it starts.")
            self._add_control(scene, self.save_check, 10, self._row_y(1), w)
        elif self.control == "io":
            self.io_combo = NodeCombo()
            self._io_combo_proxy = self._add_control(
                scene, self.io_combo, 10, self._row_y(0), w)
            self.io_combo.currentIndexChanged.connect(self._io_picked)
            self.set_ios(self.ios)
            self.action_combo = NodeCombo()
            self.action_combo.addItem("Remove Item", "remove")
            self.action_combo.addItem("Add Item", "add")
            self.action_combo.addItem("Modify Item", "modify")
            self.action_combo.addItem("Replace Item", "replace")
            self.action_combo.setCurrentIndex(max(
                0, self.action_combo.findData(self.io_action)))
            self.action_combo.currentIndexChanged.connect(
                self._io_action_changed)
            self._io_action_proxy = self._add_control(
                scene, self.action_combo, 10, self._row_y(1), w)
            self._show_io_type()
        elif self.control == "board":
            self.board_type_combo = NodeCombo()
            self.board_type_combo.addItem("Power", "power")
            self.board_type_combo.addItem("Storage (not yet)", "storage")
            self.board_type_combo.model().item(1).setEnabled(False)
            self.board_type_combo.setToolTip("What this node links.")
            self._add_control(scene, self.board_type_combo, 10,
                              self._row_y(0), w)
            self.fewer_button = QPushButton("−")
            self.fewer_button.setToolTip("Remove the last box")
            self.fewer_button.clicked.connect(
                lambda: self._resize_board(len(self.board_picks) - 1))
            self.more_button = QPushButton("+")
            self.more_button.setToolTip("Add another box")
            self.more_button.clicked.connect(
                lambda: self._resize_board(len(self.board_picks) + 1))
            half = (w - 6) / 2
            self._board_buttons = [
                self._add_control(scene, self.fewer_button, 10, 0, half),
                self._add_control(scene, self.more_button, 16 + half, 0, half)]
            self._resize_board(len(self.board_picks))
        elif self.control == "variable":
            self.name_edit = QLineEdit(self.var_name)
            self.name_edit.setPlaceholderText("Name, like Count or Ready")
            self.name_edit.setToolTip(
                "Set and Get Variable nodes with the same name share one "
                "value.")
            self.var_type_combo = NodeCombo()
            self.var_type_combo.addItem("Number", "number")
            self.var_type_combo.addItem("True / False", "bool")
            self.var_type_combo.setCurrentIndex(max(
                0, self.var_type_combo.findData(self.var_type)))
            self.var_type_combo.currentIndexChanged.connect(
                self._variable_type_changed)
            self._add_control(scene, self.name_edit, 10, self._row_y(0), w)
            self._add_control(scene, self.var_type_combo, 10,
                              self._row_y(1), w)
            self._variable_type_changed()
        elif self.control == "timer":
            box = QWidget()
            row = QHBoxLayout(box)
            row.setContentsMargins(2, 0, 2, 0)
            row.setSpacing(4)
            row.addWidget(QLabel("Every"))
            self.seconds_edit = QLineEdit(self.timer_value)
            self.seconds_edit.setPlaceholderText("5")
            self.seconds_edit.setAlignment(Qt.AlignRight)
            self.seconds_edit.setToolTip(
                "How many seconds between runs. Must be more than 0.")
            row.addWidget(self.seconds_edit, 1)
            row.addWidget(QLabel("seconds"))
            self._add_control(scene, box, 10, self._row_y(0), w)
        elif self.control == "attribute":
            self.attr_combo = NodeCombo()
            self.attr_combo.addItem("Title (the name)", "title")
            self.attr_combo.addItem("Description (the words under it)",
                                    "description")
            self.attr_combo.addItem("Subtitle (the small line)", "subtitle")
            self.attr_combo.setCurrentIndex(max(
                0, self.attr_combo.findData(self.attr_name)))
            self.attr_edit = QLineEdit(self.attr_text)
            self.attr_edit.setPlaceholderText("New words to show")
            self.attr_edit.setToolTip(
                "What the item changes to while the game is running.")
            self._add_control(scene, self.attr_combo, 10, self._row_y(0), w)
            self._add_control(scene, self.attr_edit, 10, self._row_y(1), w)
        self._connect_edits()

    def _edited(self, *_args):
        if self.dialog is not None:
            self.dialog.record()

    def _connect_edits(self):
        """Tell Undo about control changes the player makes."""
        for proxy in self.proxies:
            widget = proxy.widget()
            if widget in self.board_combos:
                continue                # Those come and go, see _board_picked.
            if isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self._edited)
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(self._edited)
            elif isinstance(widget, QLineEdit):
                widget.editingFinished.connect(self._edited)
            elif isinstance(widget, KeyButton):
                widget.changed.connect(self._edited)
            elif isinstance(widget, QPushButton):
                widget.clicked.connect(self._edited)

    def _board_choices(self):
        """Everything a Link node can link: ([label, id], ...)."""
        found = []
        for io in self.ios:
            io_id = str(io.get("id") or "").strip()
            if io_id and io_id not in [known for _label, known in found]:
                plug = io_type_info(io.get("type"))["kind"] == "power"
                found.append((f"IO {io_id} ({'plug' if plug else 'slot'})",
                              io_id))
        return [*found, ("What it sits on", core.POWER_BASE)]

    def _resize_board(self, count):
        """Give a Link node this many boxes, with the + and - below them."""
        most = max(core.BOARD_SMALLEST, len(self._board_choices()),
                   len(self.board_picks))
        count = min(max(count, core.BOARD_SMALLEST), most)
        self.board_picks = (self.board_picks + [""] * count)[:count]
        while len(self.board_combos) > count:
            proxy = self.board_combos.pop().graphicsProxyWidget()
            self.proxies.remove(proxy)
            proxy.scene().removeItem(proxy)
            proxy.deleteLater()
        while len(self.board_combos) < count:
            combo = NodeCombo()
            self._add_control(self.more_button.graphicsProxyWidget().scene(),
                              combo, 10,
                              self._row_y(1 + len(self.board_combos)),
                              NODE_W - 20.0)
            combo.currentIndexChanged.connect(self._board_picked)
            self.board_combos.append(combo)
        for proxy in self._board_buttons:
            proxy.setY(self._row_y(1 + count))
        self.prepareGeometryChange()
        self.height = self._row_y(2 + count) + 4.0
        self._fill_board()
        self.update()

    def _fill_board(self):
        """List the IOs in every box, except what another box has."""
        choices = self._board_choices()
        for combo, pick in zip(self.board_combos, self.board_picks):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("Pick an IO...", "")
            for label, io_id in choices:
                combo.addItem(label, io_id)
                taken = io_id != pick and io_id in self.board_picks
                combo.model().item(combo.count() - 1).setEnabled(not taken)
            if combo.findData(pick) < 0:
                combo.addItem(f"IO {pick}  (not on this item)", pick)
            combo.setCurrentIndex(combo.findData(pick))
            combo.blockSignals(False)
        count = len(self.board_picks)
        self.fewer_button.setEnabled(count > core.BOARD_SMALLEST)
        self.more_button.setEnabled(count < len(choices))

    def _board_picked(self, *_args):
        self.board_picks = [str(combo.currentData() or "")
                            for combo in self.board_combos]
        self._fill_board()
        self._edited()

    def _variable_type_changed(self, *_args):
        if self.var_type_combo is None:
            return
        self.var_type = str(self.var_type_combo.currentData() or "number")
        self._pins_changed()

    def _io_entry(self, io_id):
        for io in self.ios:
            if str(io.get("id") or "").strip() == str(io_id):
                return io
        return None

    def io_type(self):
        io = self._io_entry(self.current_io_id()) or {}
        return io_type_info(io.get("type"))

    def _show_io_type(self):
        """Only offer the pins and boxes the picked IO's type has."""
        if self.control != "io" or self.io_combo is None:
            return
        offered = self.io_type()
        storage = offered.get("kind") == "storage"
        action = str(self.action_combo.currentData()
                     if self.action_combo is not None else self.io_action)
        self.io_action = action

        def shown(port):
            if port.name not in offered["pins"]:
                return False
            if storage and port.name == "number" and action == "add":
                return False
            if storage and port.name == "item" \
                    and action in ("remove", "modify"):
                return False
            return True

        inputs = [port for port in self.ports if port.is_input and shown(port)]
        outputs = [port for port in self.ports
                   if not port.is_input and shown(port)]
        for port in self.ports:
            port.setVisible(port in inputs or port in outputs)
        for index, port in enumerate(inputs):
            port.setPos(-5.0, self.port_top + index * ROW_H + ROW_H / 2.0)
        for index, port in enumerate(outputs):
            port.setPos(NODE_W + 5.0,
                        self.port_top + index * ROW_H + ROW_H / 2.0)
        rows = max(len(inputs), len(outputs), 1)
        has_controls = offered.get("rows", 0) > 0
        self.prepareGeometryChange()
        control_rows = (2 if storage else 1) if has_controls else 0
        self.controls_top = (self.port_top + rows * ROW_H
                             + (6.0 if has_controls else 0.0))
        self.height = (self.controls_top
                       + control_rows * CONTROL_STEP + 4.0)
        if self.action_combo is not None:
            self.action_combo.setVisible(has_controls and storage)
        if self._io_combo_proxy is not None:
            self._io_combo_proxy.setPos(10, self._row_y(0))
        if self._io_action_proxy is not None:
            self._io_action_proxy.setPos(10, self._row_y(1))
        self._pins_changed()

    def _io_action_changed(self, *_args):
        if self.action_combo is None:
            return
        self.io_action = str(self.action_combo.currentData() or "remove")
        self._show_io_type()

    def _io_picked(self, *_args):
        if self.io_combo is None:
            return
        self.io_id = str(self.io_combo.currentData() or "")
        self._show_io_type()

    def _pins_changed(self, *_args):
        if self.scene() is not None:
            for port in self.ports:
                refresh_wires(port)
            self.scene().update()
        self.update()

    def show_needed_pins(self):
        """NOT only looks at one thing, so it has no B pin."""
        if self.kind != "bool" or self.op_combo is None:
            return
        pin = self.port("b", True)
        needed = self.op_combo.currentData() != "not"
        if not needed:
            for edge in list(pin.edges):
                disconnect(edge)
        pin.setVisible(needed)

    def _op_changed(self, *_args):
        self.show_needed_pins()
        self._pins_changed()
        if self.dialog is not None and self.isSelected():
            self.dialog.show_help_for(self)

    def _const_type_changed(self, *_args):
        if self.type_combo is None:
            return
        kind = self.type_combo.currentData()
        is_bool = kind == "bool"
        self.value_edit.setVisible(kind not in ("bool", "key", "item"))
        self.bool_check.setVisible(is_bool)
        self.key_button.setVisible(kind == "key")
        self.item_button.setVisible(kind == "item")
        self._show_item_name()
        self._pins_changed()

    def _show_item_name(self) -> None:
        if self.item_button is None:
            return
        if self.item_name and self.const_value:
            self.item_button.setText(self.item_name)
        else:
            self.item_button.setText("Pick Item...")

    def _pick_item(self, *_args):
        items = list(getattr(self.dialog, "items", ()) or ())
        if not items:
            return
        dialog = QDialog(self.dialog)
        dialog.setWindowTitle("Pick an Item")
        dialog.resize(420, 460)
        layout = QVBoxLayout(dialog)
        search = QLineEdit()
        search.setPlaceholderText("Search by name...")
        search.setClearButtonEnabled(True)
        layout.addWidget(search)
        listing = QListWidget()
        for entry in items:
            row = QListWidgetItem(str(entry.get("name") or "Item"))
            row.setData(Qt.UserRole, str(entry.get("value") or ""))
            listing.addItem(row)
        layout.addWidget(listing, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok
                                   | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        def filter_items(text: str) -> None:
            words = text.casefold().split()
            for row in range(listing.count()):
                entry = listing.item(row)
                name = entry.text().casefold()
                entry.setHidden(not all(word in name for word in words))

        def picked(_item=None) -> None:
            if listing.currentItem() is not None:
                dialog.accept()

        search.textChanged.connect(filter_items)
        listing.itemDoubleClicked.connect(picked)
        if dialog.exec() == QDialog.Accepted and listing.currentItem():
            self.const_value = str(listing.currentItem().data(Qt.UserRole))
            self.item_name = listing.currentItem().text()
            self._show_item_name()
            if self.dialog is not None:
                self.dialog.show_help_for(self)
            self._pins_changed()

    def set_ios(self, ios):
        """Refresh the IO dropdown with the item's current IO connectors."""
        self.ios = list(ios or [])
        if self.board_combos:
            self._fill_board()
        if self.io_combo is None:
            return
        current = str(self.io_combo.currentData() or "").strip()
        if not current:
            current = str(self.io_id or "").strip()
        self.io_combo.blockSignals(True)
        self.io_combo.clear()
        seen = set()
        ordered_ids = []
        for io in self.ios:
            io_id = str(io.get("id") or "").strip()
            if not io_id or io_id in seen:
                continue
            seen.add(io_id)
            ordered_ids.append(io_id)
            self.io_combo.addItem(f"IO {io_id}", io_id)
        if not current and ordered_ids:
            current = ordered_ids[0]
        if current and current not in seen:
            self.io_combo.addItem(f"IO {current}  (not on this item)", current)
        if not seen and not current:
            self.io_combo.addItem("No IOs yet — add one in Model tab", "")
        index = self.io_combo.findData(current)
        if index < 0:
            index = 0
        self.io_combo.setCurrentIndex(index)
        self.io_combo.blockSignals(False)
        self.io_id = str(self.io_combo.currentData() or "")
        self._show_io_type()

    def _select_io(self, io_id):
        self.io_id = io_id
        if self.io_combo is None:
            return
        self.io_combo.blockSignals(True)
        index = self.io_combo.findData(io_id)
        if index < 0:
            if io_id:
                self.io_combo.addItem(
                    f"IO {io_id}  (not on this item)", io_id)
                index = self.io_combo.count() - 1
            else:
                index = 0
        self.io_combo.setCurrentIndex(index)
        self.io_combo.blockSignals(False)
        self._show_io_type()

    def current_io_id(self):
        if self.io_combo is not None:
            return str(self.io_combo.currentData() or "").strip()
        return str(self.io_id or "").strip()

    def control_data(self):
        if self.control == "constant":
            if self.type_combo.currentData() == "bool":
                value = "true" if self.bool_check.isChecked() else "false"
            elif self.type_combo.currentData() == "key":
                value = self.key_button.key()
            elif self.type_combo.currentData() == "item":
                value = str(self.const_value or "")
            else:
                value = self.value_edit.text()
            return {"const_type": self.type_combo.currentData(),
                    "const_value": value}
        if self.control in ("math", "bool", "cmp"):
            return {"op": self.op_combo.currentData()}
        if self.control == "toggle":
            return {"starts_on": bool(self.start_combo.currentData()),
                    "save_state": self.save_check.isChecked()}
        if self.control == "board":
            return {"board_type": str(self.board_type_combo.currentData()),
                    "ios": list(self.board_picks)}
        if self.control == "io":
            if self.io_type().get("kind") == "storage":
                return {"io_id": self.current_io_id(),
                        "io_action": str(
                            self.action_combo.currentData()
                            if self.action_combo is not None
                            else self.io_action)}
            data = {"io_id": self.current_io_id()}
            if self.io_mode in ("take", "output"):
                # Kept for the two old IO nodes that became one; new cable
                # plug nodes pick give or take with the Mode number pin.
                data["io_mode"] = self.io_mode
            return data
        if self.control == "variable":
            name = (self.name_edit.text() if self.name_edit is not None
                    else self.var_name)
            kind = (self.var_type_combo.currentData()
                    if self.var_type_combo is not None else self.var_type)
            return {"var_name": name, "var_type": str(kind or "number")}
        if self.control == "timer":
            seconds = (self.seconds_edit.text()
                       if self.seconds_edit is not None else self.timer_value)
            return {"seconds": seconds}
        if self.control == "attribute":
            name = (self.attr_combo.currentData()
                    if self.attr_combo is not None else self.attr_name)
            text = (self.attr_edit.text() if self.attr_edit is not None
                    else self.attr_text)
            return {"attribute": str(name or "title"), "text": text}
        return {}

    def restore_controls(self, data):
        if self.control == "constant":
            kind = str(data.get("const_type") or "number")
            if kind in ("int", "float"):
                kind = "number"
            self.const_type = kind
            self.const_value = str(data.get("const_value")
                                   if data.get("const_value") is not None
                                   else ("0" if kind == "item" else "1"))
            if self.type_combo is not None:
                self.type_combo.setCurrentIndex(
                    max(0, self.type_combo.findData(self.const_type)))
                self.value_edit.setText(self.const_value)
                self.key_button.set_key(self.const_value)
                self.bool_check.setChecked(
                    self.const_value.lower() in ("true", "1"))
                if self.item_button is not None:
                    name = next((str(entry.get("name") or "")
                                 for entry in getattr(self.dialog, "items", ())
                                 if str(entry.get("value") or "")
                                 == self.const_value), "")
                    self.item_name = name
                self._const_type_changed()
        elif self.control in ("math", "bool", "cmp"):
            key = {"math": "math_op", "bool": "bool_op",
                   "cmp": "cmp_op"}[self.control]
            value = str(data.get("op") or getattr(self, key))
            setattr(self, key, value)
            if self.op_combo is not None:
                index = self.op_combo.findData(value)
                if index < 0:
                    self.op_combo.addItem(value, value)
                    index = self.op_combo.count() - 1
                self.op_combo.setCurrentIndex(index)
        elif self.control == "toggle":
            self.start_combo.setCurrentIndex(1 if data.get("starts_on") else 0)
            self.save_check.setChecked(data.get("save_state") is not False)
        elif self.control == "board":
            self.board_type_combo.setCurrentIndex(max(
                0, self.board_type_combo.findData(data.get("board_type"))))
            self.board_picks = [str(io_id or "")
                                for io_id in data.get("ios") or []]
            self._resize_board(len(self.board_picks))
        elif self.control == "io":
            if "io_id" in data:
                target = str(data.get("io_id") or "").strip()
                self._select_io(target)
            if data.get("io_mode") is not None:
                self.io_mode = str(data.get("io_mode") or "take")
            if data.get("io_action") is not None:
                self.io_action = str(data.get("io_action") or "remove")
            if self.action_combo is not None:
                self.action_combo.blockSignals(True)
                self.action_combo.setCurrentIndex(max(
                    0, self.action_combo.findData(self.io_action)))
                self.action_combo.blockSignals(False)
            self._show_io_type()
        elif self.control == "variable":
            self.var_name = str(data.get("var_name") or "")
            self.var_type = ("bool" if str(data.get("var_type")) == "bool"
                             else "number")
            if self.name_edit is not None:
                self.name_edit.setText(self.var_name)
            if self.var_type_combo is not None:
                self.var_type_combo.blockSignals(True)
                self.var_type_combo.setCurrentIndex(max(
                    0, self.var_type_combo.findData(self.var_type)))
                self.var_type_combo.blockSignals(False)
        elif self.control == "timer":
            raw = data.get("seconds")
            self.timer_value = str("5" if raw is None else raw)
            if self.seconds_edit is not None:
                self.seconds_edit.setText(self.timer_value)
        elif self.control == "attribute":
            name = str(data.get("attribute") or "title").lower()
            self.attr_name = (name if name in ("title", "description",
                                               "subtitle") else "title")
            self.attr_text = str(data.get("text") or "")
            if self.attr_combo is not None:
                self.attr_combo.setCurrentIndex(max(
                    0, self.attr_combo.findData(self.attr_name)))
            if self.attr_edit is not None:
                self.attr_edit.setText(self.attr_text)
        self._pins_changed()

    # ---- pin helpers ------------------------------------------------
    def pin_kind(self, port):
        if port.pin_kind == "any":
            _pins, ends = through_ifs(port)
            sources = [end for end in ends if not end.is_input]
            if sources:
                return sources[0].node.pin_kind(sources[0])
            return "exec" if flow_of(port) == "exec" else "dynamic"
        if port.pin_kind != "dynamic":
            return port.pin_kind
        if self.kind == "constant" and self.type_combo is not None:
            kind = str(self.type_combo.currentData() or "number")
            return "number" if kind in ("int", "float") else kind
        if self.kind in ("setvar", "getvar") and port.name == "value":
            kind = (self.var_type_combo.currentData()
                    if self.var_type_combo is not None else self.var_type)
            return "bool" if str(kind) == "bool" else "number"
        if self.kind == "cmp":
            return "number" if port.is_input else "bool"
        return "dynamic"

    def port(self, name, is_input):
        for p in self.ports:
            if p.name == name and p.is_input == is_input:
                return p
        return None

    # ---- painting ---------------------------------------------------
    def boundingRect(self):
        return QRectF(-14, -6, NODE_W + 28, self.height + 16)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0, 0, NODE_W, self.height)
        selected = self.isSelected()
        # drop shadow
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 95))
        painter.drawRoundedRect(rect.translated(3, 4), 9, 9)
        # body
        painter.setBrush(QColor(theme.by_mode("#1e2129", "#ffffff")))
        border = QColor(theme.by_mode("#ffb347", "#d9701a") if selected
                        else theme.by_mode("#0f1014", "#b4bccb"))
        painter.setPen(QPen(border, 2.4 if selected else 1.4))
        painter.drawRoundedRect(rect, 8, 8)
        # header (rounded top, square bottom)
        header_path = QPainterPath()
        header_path.setFillRule(Qt.WindingFill)
        header_path.addRoundedRect(QRectF(0, 0, NODE_W, TITLE_H), 8, 8)
        header_path.addRect(QRectF(0, TITLE_H - 8, NODE_W, 8))
        gradient = QLinearGradient(0, 0, 0, TITLE_H)
        gradient.setColorAt(0.0, self.color.lighter(128))
        gradient.setColorAt(0.55, self.color)
        gradient.setColorAt(1.0, self.color.darker(112))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(gradient))
        painter.drawPath(header_path.simplified())
        # header accent line
        painter.setPen(QPen(self.color.lighter(150), 1.0))
        painter.drawLine(QPointF(1, TITLE_H), QPointF(NODE_W - 1, TITLE_H))
        # title
        painter.setPen(QPen(QColor("#ffffff")))
        font = QFont()
        font.setPointSizeF(10.0)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(12, 0, NODE_W - 24, TITLE_H),
                         Qt.AlignVCenter | Qt.AlignLeft, self.title)
        # pin labels
        font.setBold(False)
        font.setPointSizeF(8.4)
        painter.setFont(font)
        for port in self.ports:
            if port.pin_kind == "exec" or not port.label or not port.isVisible():
                continue
            y = self.port_top + port.index * ROW_H
            label_rect = QRectF(14 if port.is_input else NODE_W - 190,
                                y, 176, ROW_H)
            painter.setPen(QPen(QColor(
                theme.by_mode("#cfd5e2", "#3a4560"))))
            align = (Qt.AlignVCenter | Qt.AlignLeft if port.is_input
                     else Qt.AlignVCenter | Qt.AlignRight)
            painter.drawText(label_rect, align, port.label)
        if self.kind == "call" and self.value:
            short = self.value.rsplit("/", 1)[-1]
            painter.drawText(QRectF(10, self.height - ROW_H - 2,
                                    NODE_W - 20, ROW_H),
                             Qt.AlignVCenter | Qt.AlignLeft, short)

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionHasChanged:
            for p in self.ports:
                for e in p.edges:
                    e.refresh()
        return super().itemChange(change, value)

    def hoverEnterEvent(self, event):
        self._hover = True
        if self.dialog is not None:
            self.dialog.show_help_for(self)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self._hover = False
        if self.dialog is not None:
            self.dialog.show_help_for(None)
        super().hoverLeaveEvent(event)


MOVES = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0),
         Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}
MOVE_STEP = 60


class NodeView(QGraphicsView):
    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.owner = owner
        self.scene_ = QGraphicsScene(self)
        self.scene_.setSceneRect(-4000, -4000, 8000, 8000)
        self.setScene(self.scene_)
        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.NoDrag)
        self.setBackgroundBrush(QBrush(QColor(
            theme.by_mode("#1a1c22", "#f3f5f9"))))
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self._drag_port = None
        self._rubber = None
        self._band = None
        self._band_origin = None
        self._band_additive = False
        self._band_moved = False

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)
        painter.setPen(QPen(QColor(
            theme.by_mode("#23262f", "#dfe4ed")), 1))
        step = 28
        left = int(rect.left()) - (int(rect.left()) % step)
        top = int(rect.top()) - (int(rect.top()) % step)
        x = left
        while x < rect.right():
            painter.drawLine(int(x), int(rect.top()), int(x), int(rect.bottom()))
            x += step
        y = top
        while y < rect.bottom():
            painter.drawLine(int(rect.left()), int(y), int(rect.right()), int(y))
            y += step

    def zoom(self, factor):
        """Scale the graph, keeping it readable and findable."""
        now = self.transform().m11()
        factor = max(0.25, min(2.5, now * factor)) / now
        self.scale(factor, factor)

    def wheelEvent(self, event):
        if event.angleDelta().y():
            self.zoom(1.15 ** (event.angleDelta().y() / 120))
        event.accept()

    def keyPressEvent(self, event):
        """Arrow keys move around; - and = zoom on the middle."""
        if event.modifiers() & Qt.ControlModifier:
            key = event.key()
            if key == Qt.Key_Z and not (event.modifiers() & Qt.ShiftModifier):
                self.owner.undo()
                event.accept()
                return
            if key == Qt.Key_Y or (key == Qt.Key_Z
                                   and event.modifiers() & Qt.ShiftModifier):
                self.owner.redo()
                event.accept()
                return
        if self.scene_.focusItem() is not None:     # Typing in a node.
            super().keyPressEvent(event)
            return
        key = event.key()
        if key in MOVES:
            across, down = MOVES[key]
            for bar, way in ((self.horizontalScrollBar(), across),
                             (self.verticalScrollBar(), down)):
                bar.setValue(bar.value() + way * MOVE_STEP)
        elif key in (Qt.Key_Equal, Qt.Key_Plus, Qt.Key_Minus,
                     Qt.Key_Underscore):
            self.setTransformationAnchor(QGraphicsView.AnchorViewCenter)
            self.zoom(1 / 1.15 if key in (Qt.Key_Minus, Qt.Key_Underscore)
                      else 1.15)
            self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def _hit_item(self, pos):
        """The pin, node or wire under a view position (None on canvas)."""
        item = self.itemAt(pos)
        while item is not None and not isinstance(
                item, (PortItem, NodeItem, EdgeItem)):
            item = item.parentItem()
        return item

    def _start_band(self, event):
        self._band_origin = self.mapToScene(event.pos())
        self._band_additive = bool(
            event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier))
        self._band_moved = False
        self._band = QGraphicsRectItem()
        self._band.setPen(QPen(QColor("#7aa2ff"), 1.4, Qt.DashLine))
        self._band.setBrush(QBrush(QColor(122, 162, 255, 36)))
        self._band.setZValue(NODE_Z + 10)
        self.scene_.addItem(self._band)
        if not self._band_additive:
            self.scene_.clearSelection()
        self.setFocus()

    def _update_band(self, scene_pos):
        rect = QRectF(self._band_origin, scene_pos).normalized()
        self._band.setRect(rect)
        if rect.width() > 2 or rect.height() > 2:
            self._band_moved = True
        keep = set(self.scene_.selectedItems()) \
            if self._band_additive else set()
        for node in self.owner._nodes.values():
            node.setSelected(node in keep
                             or rect.intersects(node.sceneBoundingRect()))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            item = self._hit_item(event.pos())
            if isinstance(item, PortItem):
                if item.is_input and item.edges:
                    # Pull the wire off; letting go on nothing removes it.
                    edge = item.edges[-1]
                    item = edge.source
                    disconnect(edge)
                if not item.is_input:
                    self._drag_port = item
                    self._rubber = QGraphicsPathItem()
                    self._rubber.setPen(QPen(item.color(), 2.4, Qt.DashLine))
                    self._rubber.setZValue(5)
                    self.scene_.addItem(self._rubber)
                    return
            elif not isinstance(item, NodeItem):
                self._start_band(event)
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._band is not None:
            self._update_band(self.mapToScene(event.pos()))
            return
        if self._drag_port is not None:
            a = self._drag_port.scene_center()
            b = self.mapToScene(event.pos())
            path = QPainterPath(a)
            dx = max(30.0, abs(b.x() - a.x()) * 0.5)
            path.cubicTo(a + QPointF(dx, 0), b - QPointF(dx, 0), b)
            self._rubber.setPath(path)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._band is not None:
            if self._band_origin is not None:
                self._update_band(self.mapToScene(event.pos()))
            band = self._band
            self._band = None
            self._band_origin = None
            if band is not None and band.scene() is not None:
                self.scene_.removeItem(band)
            return
        if self._drag_port is not None:
            source = self._drag_port
            self._drag_port = None
            if self._rubber is not None:
                self.scene_.removeItem(self._rubber)
                self._rubber = None
            item = self._hit_item(event.pos())
            if isinstance(item, PortItem) and item.is_input \
                    and item.node is not source.node:
                if not connect(source, item):
                    self.owner.show_status(
                        "Those two pins don't fit together. Arrow pins "
                        "go to arrow pins, Key pins to Key pins, and "
                        "other values to values.")
                else:
                    self.owner.show_status("")
            self.owner.record()
            return
        super().mouseReleaseEvent(event)
        self.owner.record()

    def contextMenuEvent(self, event):
        view_pos = event.pos()
        scene_pos = self.mapToScene(view_pos)
        item = self.itemAt(view_pos)
        node = item
        while node is not None and not isinstance(node, NodeItem):
            node = node.parentItem()
        menu = QMenu(self)
        menu.setStyleSheet(
            f"QMenu {{ background:{theme.tone('panel')};"
            f" color:{theme.tone('text')};"
            f" border:1px solid {theme.tone('button_edge')}; }}"
            " QMenu::item { padding:6px 18px; }"
            f" QMenu::item:selected {{ background:{theme.tone('picked')}; }}")
        while item is not None and not isinstance(item, (PortItem, EdgeItem)):
            item = item.parentItem()
        wires = [item] if isinstance(item, EdgeItem) else (
            list(item.edges) if item is not None else [])
        if wires:
            action = menu.addAction(
                "Remove wire" if len(wires) == 1 else "Remove these wires")

            def remove_wires():
                for edge in wires:
                    disconnect(edge)
                self.owner.record()

            action.triggered.connect(remove_wires)
            menu.exec(event.globalPos())
            return
        if isinstance(node, NodeItem):
            if node.kind == "call":
                edit = menu.addAction("Set engine function path...")
                action = menu.exec(event.globalPos())
                if action == edit:
                    text, ok = self.owner._ask("Function path", node.value)
                    if ok and text:
                        node.value = text
                        node.update()
                        self.owner.record()
                return
            action = menu.addAction(f"Delete '{node.title}'")
            action.triggered.connect(lambda: self.owner.delete_node(node))
            menu.exec(event.globalPos())
            return
        for group, entries in CATALOG:
            submenu = menu.addMenu(group)
            for entry in entries:
                action = submenu.addAction(entry["label"])
                action.triggered.connect(
                    lambda _checked=False, e=entry:
                        self.owner.add_node_at(e["kind"], scene_pos,
                                               e.get("event")))
        menu.exec(event.globalPos())


def through_ifs(port, ignore=()):
    """Follow wires through Ifs: their open pins, and the real pins beyond."""
    pins, ends, waiting = [], [], [port]
    while waiting:
        pin = waiting.pop()
        if pin in pins or pin in ends:
            continue
        if pin.pin_kind != "any":
            ends.append(pin)
            continue
        pins.append(pin)
        waiting += [other for other in pin.node.ports
                    if other.pin_kind == "any"]
        waiting += [edge.source if pin.is_input else edge.target
                    for edge in pin.edges if edge not in ignore]
    return pins, ends


def flow_of(port, ignore=()):
    """Whether a pin carries "exec", a "key" or a "value"; None if open."""
    if port.pin_kind == "any":
        ends = through_ifs(port, ignore)[1]
        return flow_of(ends[0]) if ends else None
    kind = port.node.pin_kind(port)
    return kind if kind in ("exec", "key") else "value"


def refresh_wires(port):
    """Redraw a pin's wires, and those behind any If it leads to."""
    ports = {port}
    for edge in port.edges:
        ports.update(through_ifs(edge.target if port is edge.source
                                 else edge.source)[0])
    for each in ports:
        for edge in each.edges:
            edge.refresh()


def connect(source, target):
    # Arrows only fit arrows, and a key is only ever a key. The wire that is
    # about to be replaced has no say in what an Any pin is.
    flows = {flow_of(source), flow_of(target, target.edges)} - {None}
    if len(flows) > 1:
        return False
    if flows == {"exec"}:
        for edge in list(source.edges):
            disconnect(edge)
    for edge in list(target.edges):
        # Any number of arrows can lead to one place; a value pin takes one.
        if (edge.source is source or flows != {"exec"}
                or flow_of(edge.source) != "exec"):
            disconnect(edge)
    edge = EdgeItem(source, target)
    if source.node.scene() is not None:
        source.node.scene().addItem(edge)
    source.edges.append(edge)
    target.edges.append(edge)
    if flows == {"exec"}:           # An arrow only ever leads to one place.
        for pin in through_ifs(target)[0]:
            for extra in [] if pin.is_input else pin.edges[1:]:
                disconnect(extra)
    refresh_wires(source)
    refresh_wires(target)
    return True


def disconnect(edge):
    if edge in edge.source.edges:
        edge.source.edges.remove(edge)
    if edge in edge.target.edges:
        edge.target.edges.remove(edge)
    if edge.scene() is not None:
        edge.scene().removeItem(edge)
    refresh_wires(edge.source)
    refresh_wires(edge.target)


def compile_graph(graph, ios=None):
    return core.compile_logic_graph(graph, ios)


def _iter_nodes(graph):
    return graph.get("nodes") or []


class NodeGraphDialog(QDialog):
    def __init__(self, graph=None, parent=None, ios=None, slot_types=(),
                 items=()):
        super().__init__(parent)
        set_custom_slot_types(slot_types)
        self.setWindowTitle("Item Logic")
        self.resize(1020, 700)
        self.ios = list(ios or [])
        self.items = list(items or [])
        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        self.hint = theme.Explanation(
            "Right-click to add a node. Drag from a dot on its right side to "
            "a dot on the left side of the next one.")
        top.addWidget(self.hint, 100)
        top.addStretch(1)
        self.controls_btn = QPushButton("Controls and Colors")
        self.controls_btn.clicked.connect(lambda: QMessageBox.information(
            self, "Controls and Colors", CONTROLS_HELP))
        top.addWidget(self.controls_btn)
        layout.addLayout(top)

        bar = QHBoxLayout()
        self.kind_combo = QComboBox()
        self._combo_entries = []
        for group, entries in CATALOG:
            self.kind_combo.addItem(group)
            self.kind_combo.model().item(self.kind_combo.count() - 1).setEnabled(False)
            for entry in entries:
                self.kind_combo.addItem("   " + entry["label"], entry)
                self._combo_entries.append(entry)
        self.kind_combo.setCurrentIndex(1)      # The first is a heading.
        self.kind_combo.setMinimumWidth(360)
        add_button = QPushButton("Add Node")
        add_button.clicked.connect(self.add_node)
        delete_button = QPushButton("Delete Selected")
        delete_button.clicked.connect(self.delete_selected)
        bar.addWidget(QLabel("Add node:"))
        bar.addWidget(self.kind_combo, 1)
        bar.addWidget(add_button)
        bar.addWidget(delete_button)
        layout.addLayout(bar)

        self.view = NodeView(self, self)
        layout.addWidget(self.view, 1)

        self.help = QLabel(DEFAULT_HELP)
        self.help.setWordWrap(True)
        self.help.setMinimumHeight(46)
        self.help.setStyleSheet(
            f"background:{theme.tone('field')};"
            f" border:1px solid {theme.tone('edge')};"
            f" border-radius:6px; padding:8px; color:{theme.tone('text')};")
        layout.addWidget(self.help)
        self.view.scene_.selectionChanged.connect(self._selection_changed)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.try_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._next_id = 1
        self._nodes = {}
        self.graph = None
        self._restoring = False
        self._history = []
        self._history_pos = -1
        if graph and graph.get("nodes"):
            self.load_graph(graph)
        else:
            self._add("event", -340.0, 40.0, event="use")
        self._centered = False
        self._reset_history()
        self._shortcuts = []
        for keys, action in (("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo),
                             ("Ctrl+Shift+Z", self.redo)):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.WindowShortcut)
            shortcut.activated.connect(action)
            self._shortcuts.append(shortcut)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._centered:
            self._centered = True
            rect = self.view.scene_.itemsBoundingRect()
            if not rect.isNull():
                self.view.centerOn(rect.center())

    # ---- status / help ----------------------------------------------
    def show_status(self, text):
        self.status.setText(text)
        if text:
            self.status.setStyleSheet(f"color:{theme.tone('bad')};")

    def show_help_for(self, node):
        if node is not None:
            title, description = help_for(node.kind, node.event_type)
            self.help.setText(f"<b>{title}</b> — {description}")
            return
        selected = [item for item in self.view.scene_.selectedItems()
                    if isinstance(item, NodeItem)]
        if selected:
            title, description = help_for(selected[0].kind, selected[0].event_type)
            self.help.setText(f"<b>{title}</b> — {description}")
        else:
            self.help.setText(DEFAULT_HELP)

    def _selection_changed(self):
        selected = [item for item in self.view.scene_.selectedItems()
                    if isinstance(item, NodeItem)]
        self.show_help_for(selected[0] if selected else None)

    # ---- graph editing ----------------------------------------------
    def set_ios(self, ios):
        self.ios = list(ios or [])
        for node in self._nodes.values():
            node.set_ios(self.ios)

    def _add(self, kind, x, y, node_id=None, event=None):
        node = NodeItem(kind, node_id if node_id is not None else self._next_id,
                        event=event or "use")
        node.dialog = self
        if node_id is None:
            self._next_id += 1
        else:
            self._next_id = max(self._next_id, node_id + 1)
        node.setPos(x, y)
        self.view.scene_.addItem(node)
        node.build_controls(self.view.scene_, self.ios)
        for port in node.ports:
            port.edges = []
        self._nodes[node.node_id] = node
        return node

    def add_node_at(self, kind, scene_pos, event=None):
        node = self._add(kind, scene_pos.x(), scene_pos.y(), event=event)
        if kind == "call":
            node.value = "/Script/Engine/Actor/K2_DestroyActor"
        self.view.scene_.clearSelection()
        node.setSelected(True)
        self.show_help_for(node)
        self.view.setFocus()
        self.record()
        return node

    def add_node(self):
        entry = self.kind_combo.currentData()
        if not isinstance(entry, dict):
            return
        center = self.view.mapToScene(self.view.viewport().rect().center())
        offset = (len(self._nodes) % 5) * 26.0
        self.add_node_at(
            entry["kind"],
            QPointF(center.x() - NODE_W / 2.0 + offset,
                    center.y() - 80.0 + offset),
            entry.get("event"))

    def delete_node(self, node, record=True):
        for port in node.ports:
            for edge in list(port.edges):
                disconnect(edge)
        self._nodes.pop(node.node_id, None)
        if node.scene() is not None:
            node.scene().removeItem(node)
        node.deleteLater()
        self.show_help_for(None)
        if record:
            self.record()

    def contextMenuEvent(self, event):
        # Events inside the graphics view are handled by NodeView itself.
        super().contextMenuEvent(event)

    def _ask(self, title, value):
        from PySide6.QtWidgets import QInputDialog
        return QInputDialog.getText(self, title, title, QLineEdit.Normal, value)

    def delete_selected(self):
        removed = False
        for item in list(self.view.scene_.selectedItems()):
            if isinstance(item, NodeItem):
                self.delete_node(item, record=False)
                removed = True
        if removed:
            self.record()

    def _clear(self):
        for node in list(self._nodes.values()):
            for port in node.ports:
                for edge in list(port.edges):
                    disconnect(edge)
            if node.scene() is not None:
                node.scene().removeItem(node)
            node.deleteLater()
        self._nodes = {}
        self._next_id = 1

    # ---- undo / redo -------------------------------------------------
    def _history_key(self):
        return json.dumps(self.to_graph(), sort_keys=True, ensure_ascii=False)

    def _reset_history(self):
        self._history = [self._history_key()]
        self._history_pos = 0

    def record(self):
        """Save the graph after a change, unless nothing changed."""
        if self._restoring or self._history_pos < 0:
            return
        key = self._history_key()
        if key == self._history[self._history_pos]:
            return
        self._history = self._history[:self._history_pos + 1]
        self._history.append(key)
        if len(self._history) > 100:
            self._history = self._history[-100:]
        self._history_pos = len(self._history) - 1

    def undo(self):
        if self._restoring:
            return
        self.record()
        if self._history_pos <= 0:
            return
        self._history_pos -= 1
        self._apply_history()

    def redo(self):
        if self._restoring:
            return
        self.record()
        if self._history_pos >= len(self._history) - 1:
            return
        self._history_pos += 1
        self._apply_history()

    def _apply_history(self):
        self._restoring = True
        try:
            self.load_graph(json.loads(self._history[self._history_pos]))
        finally:
            self._restoring = False
        self.view.scene_.clearSelection()
        self.status.setText("")

    def load_graph(self, graph):
        previous = self._restoring
        self._restoring = True
        try:
            self._load_graph(graph)
        finally:
            self._restoring = previous

    def _load_graph(self, graph):
        self._clear()
        mapping = {}
        for data in _iter_nodes(graph):
            raw_kind = str(data.get("kind") or "event")
            kind = raw_kind
            event = data.get("event") or data.get("event_type")
            item_data = dict(data)
            if kind == "int":
                kind = "constant"
                item_data["const_type"] = "int"
                item_data["const_value"] = str(data.get("int_value", 1))
            elif kind in ("input_io", "output_io"):
                kind = "io"             # They were two nodes once.
                if raw_kind == "input_io" and not item_data.get("io_mode"):
                    item_data["io_mode"] = "take"
            elif kind in ("and", "or", "not"):
                item_data["op"] = kind
                kind = "bool"
            elif kind == "event":
                event = "tick" if str(event or "use").lower() == "tick" else "use"
            node = self._add(kind, float(data.get("x", 0)),
                             float(data.get("y", 0)), int(data["id"]),
                             event=event)
            node.value = data.get("value") or ""
            node.int_value = int(data.get("int_value", 1))
            node.restore_controls(item_data)
            mapping[int(data["id"])] = (raw_kind, node)
        for edge in core.logic_edges(graph):
            try:
                src_raw, src = mapping[int(edge["from"][0])]
                _dst_raw, dst = mapping[int(edge["to"][0])]
            except (KeyError, IndexError, ValueError):
                continue
            src_port_name = str(edge["from"][1])
            if src_raw in ("and", "or", "not") and src_port_name == "bool":
                src_port_name = "value"
            dst_port_name = str(edge["to"][1])
            source_port = src.port(src_port_name, False)
            target_port = dst.port(dst_port_name, True)
            if source_port and target_port:
                connect(source_port, target_port)
        for data in _iter_nodes(graph):
            self._wire_typed_amount(data, mapping[int(data["id"])][1])
        for node in self._nodes.values():
            node.show_needed_pins()

    def _wire_typed_amount(self, data, node):
        """IO amounts were typed into the node once; make it a Value."""
        pin = node.port("amount", True)
        if (pin is None or pin.edges or data.get("amount_value") is None
                or not node.port("exec", True).edges):
            return
        value = self._add("constant", node.pos().x() - NODE_W - 50,
                          node.pos().y() + 110)
        value.restore_controls({
            "const_type": "number",
            "const_value": str(data["amount_value"])})
        connect(value.port("value", False), pin)

    def to_graph(self):
        nodes = []
        edges = []
        for node in self._nodes.values():
            pos = node.pos()
            item = {"id": node.node_id, "kind": node.kind,
                    "x": round(pos.x(), 1), "y": round(pos.y(), 1)}
            if node.kind == "event":
                item["event"] = node.event_type
            if node.kind == "call":
                item["value"] = node.value
            elif node.kind == "int":
                item["int_value"] = node.int_value
            elif node.kind in ("and", "or", "not"):
                item["op"] = node.kind
            else:
                item.update(node.control_data())
            nodes.append(item)
        for node in self._nodes.values():
            for port in node.ports:
                if port.is_input:
                    continue
                for edge in port.edges:
                    edges.append({"from": [node.node_id, port.name],
                                  "to": [edge.target.node.node_id,
                                         edge.target.name]})
        return {"nodes": nodes, "edges": edges}

    def try_accept(self):
        graph = self.to_graph()
        ios = ([] if any(node["kind"] == "board" for node in graph["nodes"])
               else None)
        if self.ios:
            ios = [{"id": str(io.get("id")), "type": str(io.get("type")
                                                        or "cable_plug")}
                   for io in self.ios if str(io.get("id") or "").strip()]
        try:
            compile_graph(graph, ios)
        except ValueError as exc:
            self.show_status(str(exc))
            return
        self.show_status("")
        self.graph = graph
        self.accept()
