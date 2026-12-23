"""AOY node graph editor.

A small Blueprint-style canvas: drag nodes, wire ports, and compile the graph
into the JSON body that ``AOYTrade bp-add-function`` turns into Kismet
bytecode.  Execution runs left-to-right from an On Use event; value ports feed
conditions.
"""
import json

import core

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QIntValidator, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QGraphicsItem, QGraphicsObject, QGraphicsPathItem, QGraphicsScene,
    QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton,
    QSpinBox, QVBoxLayout,
)

NODE_W = 168.0
PORT_R = 6.0
ROW_H = 22.0

# kind -> (title, inputs, outputs, color)
KINDS = {
    "event": ("On Use", [], ["exec"], "#4b7bec"),
    "if": ("If", ["exec", "cond"], ["exec"], "#8e44ad"),
    "destroy": ("Destroy", ["exec"], [], "#c0392b"),
    "call": ("Call", ["exec"], [], "#c0392b"),
    "constant": ("Constant", [], ["value"], "#16a085"),
    "int": ("Int", [], ["value"], "#16a085"),
    "math": ("Math", ["a", "b"], ["value"], "#1e7f6b"),
    "bool": ("Boolean", ["a", "b"], ["value"], "#2d6a4f"),
    "cmp": ("Compare", ["a", "b"], ["value"], "#d35400"),
    "input_io": ("Input IO", [], ["value"], "#7c3aed"),
    "output_io": ("Output IO", ["exec"], [], "#b23c17"),
    "and": ("And", ["a", "b"], ["bool"], "#2d6a4f"),
    "or": ("Or", ["a", "b"], ["bool"], "#2d6a4f"),
    "not": ("Not", ["a"], ["bool"], "#2d6a4f"),
}

# Kinds with an embedded dropdown/value editor.
CONTROLS = {
    "constant": "constant",
    "math": "math",
    "bool": "bool",
    "cmp": "cmp",
    "input_io": "input_io",
    "output_io": "output_io",
}

VALUE_KINDS = ("constant", "int", "math", "bool", "cmp", "input_io",
               "and", "or", "not")
EXEC_KINDS = ("event", "if", "destroy", "output_io", "call")


class PortItem(QGraphicsItem):
    def __init__(self, node, name, is_input, index):
        super().__init__(node)
        self.node = node
        self.name = name
        self.is_input = is_input
        self.index = index
        self.edges = []
        self.setZValue(2)
        self.setAcceptHoverEvents(True)

    def boundingRect(self):
        return QRectF(-PORT_R, -PORT_R, PORT_R * 2, PORT_R * 2)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QBrush(QColor("#e8e8ea" if self.is_input else "#ffd166")))
        painter.setPen(QPen(QColor("#1b1b1f"), 1.4))
        painter.drawEllipse(QPointF(0, 0), PORT_R, PORT_R)

    def scene_center(self):
        return self.mapToScene(QPointF(0, 0))


class EdgeItem(QGraphicsPathItem):
    def __init__(self, source, target):
        super().__init__()
        self.source = source
        self.target = target
        self.setZValue(1)
        self.setPen(QPen(QColor("#9aa4b2"), 2.2))

    def refresh(self):
        a = self.source.scene_center()
        b = self.target.scene_center()
        path = QPainterPath(a)
        dx = max(40.0, abs(b.x() - a.x()) * 0.5)
        path.cubicTo(a + QPointF(dx, 0), b - QPointF(dx, 0), b)
        self.setPath(path)


class NodeItem(QGraphicsObject):
    CONTROL_STYLE = (
        "QComboBox, QLineEdit { background:#101d38; color:#eef1f7;"
        " border:1px solid #263b63; border-radius:5px; padding:3px; }"
        " QCheckBox { color:#eef1f7; background:transparent; }")

    def __init__(self, kind, node_id):
        super().__init__()
        self.kind = kind
        self.node_id = node_id
        self.value = ""          # legacy cmp op / call path
        self.int_value = 1
        self.const_type = "int"
        self.const_value = "1"
        self.math_op = "add"
        self.bool_op = "and"
        self.cmp_op = "gt"
        self.io_id = "1"
        self.io_mode = "take"
        self.io_amount_type = "float"
        self.io_amount = "0"
        self.ports = []
        self.proxies = []
        self.type_combo = None
        self.value_edit = None
        self.bool_check = None
        self.op_combo = None
        self.io_edit = None
        self.mode_combo = None
        self.amount_type_combo = None
        self.amount_edit = None
        self.setFlag(QGraphicsItem.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges, True)
        self.setZValue(3)
        title, inputs, outputs, _ = KINDS[kind]
        self.title = title
        self.control = CONTROLS.get(kind)
        if self.control == "constant":
            self.port_top = 74.0
        elif self.control == "input_io":
            self.port_top = 82.0
        elif self.control == "output_io":
            self.port_top = 108.0
        elif self.control:
            self.port_top = 58.0
        else:
            self.port_top = 30.0
        row = 0
        for name in inputs:
            p = PortItem(self, name, True, row)
            p.setPos(-4.0, self.port_top + row * ROW_H)
            self.ports.append(p)
            row += 1
        row = 0
        for name in outputs:
            p = PortItem(self, name, False, row)
            p.setPos(NODE_W + 4.0, self.port_top + row * ROW_H)
            self.ports.append(p)
            row += 1
        self.height = (self.port_top
                       + max(len(inputs), len(outputs), 1) * ROW_H + 6.0)

    def build_controls(self, scene):
        """Add embedded dropdowns/editors once the node is in a scene."""
        if not self.control:
            return
        if self.control == "constant":
            self.type_combo = QComboBox()
            for label, value in (("Int", "int"), ("Float", "float"),
                                 ("Bool", "bool"), ("String", "str")):
                self.type_combo.addItem(label, value)
            self.type_combo.setCurrentIndex(
                max(0, self.type_combo.findData(self.const_type)))
            self.value_edit = QLineEdit(self.const_value)
            self.bool_check = QCheckBox("True")
            self.bool_check.setChecked(
                str(self.const_value).lower() in ("true", "1"))
            self.type_combo.currentIndexChanged.connect(
                self._const_type_changed)
            for widget, pos in ((self.type_combo, (10, 24)),
                                (self.value_edit, (10, 50)),
                                (self.bool_check, (12, 50))):
                widget.setStyleSheet(self.CONTROL_STYLE)
                widget.setFixedWidth(int(NODE_W - 20))
                proxy = scene.addWidget(widget)
                proxy.setParentItem(self)
                proxy.setPos(*pos)
                self.proxies.append(proxy)
            self._const_type_changed()
        elif self.control in ("math", "bool", "cmp"):
            self.op_combo = QComboBox()
            if self.control == "math":
                options = (("Add", "add"), ("Subtract", "subtract"),
                           ("Multiply", "multiply"), ("Divide", "divide"))
                current = self.math_op
            elif self.control == "bool":
                options = (("AND", "and"), ("OR", "or"),
                           ("XOR", "xor"), ("NOT", "not"))
                current = self.bool_op
            else:
                options = ((">", "gt"), ("<", "lt"), (">=", "gte"),
                           ("<=", "lte"), ("==", "eq"), ("!=", "neq"))
                current = self.cmp_op
            for label, value in options:
                self.op_combo.addItem(label, value)
            self.op_combo.setCurrentIndex(
                max(0, self.op_combo.findData(current)))
            self.op_combo.setStyleSheet(self.CONTROL_STYLE)
            self.op_combo.setFixedWidth(int(NODE_W - 20))
            proxy = scene.addWidget(self.op_combo)
            proxy.setParentItem(self)
            proxy.setPos(10, 24)
            self.proxies.append(proxy)
        elif self.control == "input_io":
            self.io_edit = QLineEdit(self.io_id)
            self.io_edit.setValidator(QIntValidator(1, 999999, self.io_edit))
            self.amount_type_combo = QComboBox()
            self.amount_type_combo.addItem("Float", "float")
            self.amount_type_combo.addItem("Int", "int")
            self.amount_type_combo.setCurrentIndex(
                max(0, self.amount_type_combo.findData(self.io_amount_type)))
            for widget, pos, width in (
                    (self.io_edit, (10, 24), NODE_W - 20),
                    (self.amount_type_combo, (10, 50), NODE_W - 20)):
                widget.setStyleSheet(self.CONTROL_STYLE)
                widget.setFixedWidth(int(width))
                proxy = scene.addWidget(widget)
                proxy.setParentItem(self)
                proxy.setPos(*pos)
                self.proxies.append(proxy)
        elif self.control == "output_io":
            self.io_edit = QLineEdit(self.io_id)
            self.io_edit.setValidator(QIntValidator(1, 999999, self.io_edit))
            self.mode_combo = QComboBox()
            self.mode_combo.addItem("Take Power", "take")
            self.mode_combo.addItem("Output Power", "output")
            self.mode_combo.setCurrentIndex(
                1 if self.io_mode == "output" else 0)
            self.amount_type_combo = QComboBox()
            self.amount_type_combo.addItem("Float", "float")
            self.amount_type_combo.addItem("Int", "int")
            self.amount_type_combo.setCurrentIndex(
                max(0, self.amount_type_combo.findData(self.io_amount_type)))
            self.amount_edit = QLineEdit(self.io_amount)
            for widget, pos, width in (
                    (self.io_edit, (10, 24), NODE_W - 20),
                    (self.mode_combo, (10, 48), NODE_W - 20),
                    (self.amount_type_combo, (10, 72), 58),
                    (self.amount_edit, (74, 72), NODE_W - 84)):
                widget.setStyleSheet(self.CONTROL_STYLE)
                widget.setFixedWidth(int(width))
                proxy = scene.addWidget(widget)
                proxy.setParentItem(self)
                proxy.setPos(*pos)
                self.proxies.append(proxy)

    def _const_type_changed(self, *_args):
        if self.type_combo is None:
            return
        kind = self.type_combo.currentData()
        is_bool = kind == "bool"
        self.value_edit.setVisible(not is_bool)
        self.bool_check.setVisible(is_bool)

    def control_data(self):
        if self.control == "constant":
            if self.type_combo.currentData() == "bool":
                value = "true" if self.bool_check.isChecked() else "false"
            else:
                value = self.value_edit.text()
            return {"const_type": self.type_combo.currentData(),
                    "const_value": value}
        if self.control in ("math", "bool", "cmp"):
            return {"op": self.op_combo.currentData()}
        if self.control == "input_io":
            return {"io_id": self.io_edit.text().strip() or "1",
                    "amount_type": self.amount_type_combo.currentData()}
        if self.control == "output_io":
            return {"io_id": self.io_edit.text().strip() or "1",
                    "io_mode": self.mode_combo.currentData(),
                    "amount_type": self.amount_type_combo.currentData(),
                    "amount_value": self.amount_edit.text().strip() or "0"}
        return {}

    def restore_controls(self, data):
        if self.control == "constant":
            self.const_type = str(data.get("const_type") or "int")
            self.const_value = str(data.get("const_value") or "1")
            if self.type_combo is not None:
                self.type_combo.setCurrentIndex(
                    max(0, self.type_combo.findData(self.const_type)))
                self.value_edit.setText(self.const_value)
                self.bool_check.setChecked(
                    self.const_value.lower() in ("true", "1"))
                self._const_type_changed()
        elif self.control in ("math", "bool", "cmp"):
            key = {"math": "math_op", "bool": "bool_op",
                   "cmp": "cmp_op"}[self.control]
            value = str(data.get("op") or getattr(self, key))
            setattr(self, key, value)
            if self.op_combo is not None:
                self.op_combo.setCurrentIndex(
                    max(0, self.op_combo.findData(value)))
        elif self.control == "input_io":
            self.io_id = str(data.get("io_id") or "1")
            self.io_amount_type = str(data.get("amount_type") or "float")
            if self.io_edit is not None:
                self.io_edit.setText(self.io_id)
                self.amount_type_combo.setCurrentIndex(
                    max(0, self.amount_type_combo.findData(
                        self.io_amount_type)))
        elif self.control == "output_io":
            self.io_id = str(data.get("io_id") or "1")
            self.io_mode = str(data.get("io_mode") or "take")
            self.io_amount_type = str(data.get("amount_type") or "float")
            self.io_amount = str(data.get("amount_value") or "0")
            if self.io_edit is not None:
                self.io_edit.setText(self.io_id)
                self.mode_combo.setCurrentIndex(
                    1 if self.io_mode == "output" else 0)
                self.amount_type_combo.setCurrentIndex(
                    max(0, self.amount_type_combo.findData(
                        self.io_amount_type)))
                self.amount_edit.setText(self.io_amount)

    def boundingRect(self):
        return QRectF(-PORT_R, -2, NODE_W + PORT_R * 2, self.height + 4)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0, 0, NODE_W, self.height)
        color = QColor(KINDS[self.kind][3])
        painter.setBrush(QBrush(QColor("#22242b")))
        painter.setPen(QPen(color.lighter(140), 2.0 if self.isSelected() else 1.4))
        painter.drawRoundedRect(rect, 7, 7)
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(QRectF(0, 0, NODE_W, 20), 7, 7)
        painter.setPen(QPen(QColor("#ffffff")))
        font = QFont()
        font.setPointSizeF(9.5)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(8, 0, NODE_W - 16, 20),
                         Qt.AlignVCenter | Qt.AlignLeft, self.title)
        font.setBold(False)
        font.setPointSizeF(8.5)
        painter.setFont(font)
        painter.setPen(QPen(QColor("#c8ccd4")))
        for port in self.ports:
            label = port.name
            if self.kind == "call" and not port.is_input:
                label = ""
            if self.kind == "int" and not port.is_input:
                label = str(self.int_value)
            if port.is_input:
                painter.drawText(QRectF(10, self.port_top
                                        + port.index * ROW_H,
                                        NODE_W - 20, ROW_H),
                                 Qt.AlignVCenter | Qt.AlignLeft, label)
            else:
                painter.drawText(QRectF(10, self.port_top
                                        + port.index * ROW_H,
                                        NODE_W - 20, ROW_H),
                                 Qt.AlignVCenter | Qt.AlignRight, label)
        if self.kind == "call" and self.value:
            short = self.value.rsplit("/", 1)[-1]
            painter.drawText(QRectF(8, self.height - ROW_H, NODE_W - 16, ROW_H),
                             Qt.AlignVCenter | Qt.AlignLeft, short)

    def port(self, name, is_input):
        for p in self.ports:
            if p.name == name and p.is_input == is_input:
                return p
        return None

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionHasChanged:
            for p in self.ports:
                for e in p.edges:
                    e.refresh()
        return super().itemChange(change, value)


class NodeView(QGraphicsView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.scene_ = QGraphicsScene(self)
        self.scene_.setSceneRect(-4000, -4000, 8000, 8000)
        self.setScene(self.scene_)
        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setBackgroundBrush(QBrush(QColor("#17181c")))
        self._drag_port = None
        self._rubber = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            item = self.itemAt(event.pos())
            while item is not None and not isinstance(item, PortItem):
                item = item.parentItem()
            if isinstance(item, PortItem) and not item.is_input:
                self._drag_port = item
                self._rubber = QGraphicsPathItem()
                self._rubber.setPen(QPen(QColor("#ffd166"), 2, Qt.DashLine))
                self.scene_.addItem(self._rubber)
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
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
        if self._drag_port is not None:
            source = self._drag_port
            self._drag_port = None
            if self._rubber is not None:
                self.scene_.removeItem(self._rubber)
                self._rubber = None
            item = self.itemAt(event.pos())
            while item is not None and not isinstance(item, PortItem):
                item = item.parentItem()
            if isinstance(item, PortItem) and item.is_input \
                    and item.node is not source.node:
                connect(source, item)
            return
        super().mouseReleaseEvent(event)


def connect(source, target):
    for edge in list(target.edges):
        disconnect(edge)
    edge = EdgeItem(source, target)
    edge.refresh()
    source.node.scene().addItem(edge) if source.node.scene() else None
    source.edges.append(edge)
    target.edges.append(edge)


def disconnect(edge):
    if edge in edge.source.edges:
        edge.source.edges.remove(edge)
    if edge in edge.target.edges:
        edge.target.edges.remove(edge)
    if edge.scene() is not None:
        edge.scene().removeItem(edge)


def compile_graph(graph):
    return core.compile_logic_graph(graph)


def _iter_nodes(graph):
    return graph.get("nodes") or []


class NodeGraphDialog(QDialog):
    def __init__(self, graph=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Item Logic")
        self.resize(900, 620)
        layout = QVBoxLayout(self)
        hint = QLabel(
            "Wire <b>On Use</b> into <b>If</b> / <b>Destroy</b> / <b>Call</b> "
            "or <b>Output IO</b>. Feed conditions from <b>Compare</b>, "
            "<b>Boolean</b>, <b>Math</b>, <b>Constant</b> and <b>Input IO</b>. "
            "<b>Input IO</b> reads network power; <b>Output IO</b> outputs or "
            "takes the chosen power per second when it runs.")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        bar = QHBoxLayout()
        self.kind_combo = QComboBox()
        for kind in ("if", "destroy", "constant", "math", "bool", "cmp",
                     "input_io", "output_io", "call", "int", "and", "or",
                     "not"):
            self.kind_combo.addItem(KINDS[kind][0], kind)
        add_button = QPushButton("Add Node")
        add_button.clicked.connect(self.add_node)
        bar.addWidget(QLabel("Node:"))
        bar.addWidget(self.kind_combo)
        bar.addWidget(add_button)
        bar.addStretch(1)
        layout.addLayout(bar)

        self.view = NodeView(self)
        layout.addWidget(self.view, 1)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.try_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._next_id = 1
        self._nodes = {}
        if graph:
            self.load_graph(graph)
        else:
            self._add("event", -260.0, 40.0)

    def _add(self, kind, x, y, node_id=None):
        node = NodeItem(kind, node_id if node_id is not None else self._next_id)
        if node_id is None:
            self._next_id += 1
        else:
            self._next_id = max(self._next_id, node_id + 1)
        node.setPos(x, y)
        self.view.scene_.addItem(node)
        node.build_controls(self.view.scene_)
        for port in node.ports:
            port.edges = []
        self._nodes[node.node_id] = node
        return node

    def add_node(self):
        kind = self.kind_combo.currentData()
        node = self._add(kind, 40.0, 40.0 + len(self._nodes) * 34.0)
        if kind == "call":
            node.value = "/Script/Engine/Actor/K2_DestroyActor"
        self.view.scene_.clearSelection()
        node.setSelected(True)

    def contextMenuEvent(self, event):
        node = self.view.itemAt(event.pos())
        while node is not None and not isinstance(node, NodeItem):
            node = node.parentItem()
        menu = QMenu(self)
        if isinstance(node, NodeItem) and node.kind == "call":
            edit = menu.addAction("Set called function...")
            action = menu.exec(event.globalPos())
            if action == edit:
                text, ok = self._ask("Function path", node.value)
                if ok and text:
                    node.value = text
                    node.update()
            return
        menu.addAction("Delete selected").triggered.connect(self.delete_selected)
        menu.exec(event.globalPos())

    def _ask(self, title, value):
        from PySide6.QtWidgets import QInputDialog
        return QInputDialog.getText(self, title, title, QLineEdit.Normal, value)

    def _set_op(self, node, op):
        node.value = op
        node.update()

    def delete_selected(self):
        for item in list(self.view.scene_.selectedItems()):
            if isinstance(item, NodeItem):
                for port in item.ports:
                    for edge in list(port.edges):
                        disconnect(edge)
                self._nodes.pop(item.node_id, None)
                self.view.scene_.removeItem(item)

    def load_graph(self, graph):
        for data in _iter_nodes(graph):
            node = self._add(data["kind"], float(data.get("x", 0)),
                             float(data.get("y", 0)), int(data["id"]))
            node.value = data.get("value") or ""
            node.int_value = int(data.get("int_value", 1))
            node.restore_controls(data)
        nodes = {n.node_id: n for n in self._nodes.values()}
        for edge in graph.get("edges") or []:
            try:
                src = nodes[int(edge["from"][0])]
                dst = nodes[int(edge["to"][0])]
            except (KeyError, IndexError, ValueError):
                continue
            source_port = src.port(str(edge["from"][1]), False)
            target_port = dst.port(str(edge["to"][1]), True)
            if source_port and target_port:
                connect(source_port, target_port)

    def to_graph(self):
        nodes = []
        edges = []
        for node in self._nodes.values():
            pos = node.pos()
            item = {"id": node.node_id, "kind": node.kind,
                    "x": round(pos.x(), 1), "y": round(pos.y(), 1)}
            if node.kind == "call":
                item["value"] = node.value
            elif node.kind == "int":
                item["int_value"] = node.int_value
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
        try:
            compile_graph(graph)
        except ValueError as exc:
            self.status.setText(f"<span style='color:#ff7b72'>{exc}</span>")
            return
        self.status.setText("")
        self.graph = graph
        self.accept()