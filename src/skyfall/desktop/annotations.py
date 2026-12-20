"""Session-only ink and notes. Only placement mode and the close button receive input."""

from itertools import pairwise

from PySide6.QtCore import QLineF, QObject, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPolygon,
    QTransform,
)
from PySide6.QtWidgets import QInputDialog, QLabel, QPushButton, QWidget

from skyfall.runtime.planner import INK_COLORS

from .overlay import exclude_from_capture

TOOL = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
PASSIVE = TOOL | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus


def paint_line(painter, points, color, width, style):
    painter.setRenderHint(QPainter.Antialiasing)
    ink = QColor(INK_COLORS[color])
    layers = []
    if style == "marker":
        ink.setAlpha(105)
    else:
        layers.append((QColor("#edffffff"), width + 3))
    layers.append((ink, width))
    for brush, size in layers:
        painter.setPen(QPen(brush, size, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        if len(points) == 1:
            painter.drawPoint(points[0])
        else:
            painter.drawPolyline(points)


def outline(points):
    path = QPainterPath()
    path.moveTo(points.first())
    for point in list(points)[1:]:
        path.lineTo(point)
    return path


def sweep(points, width):
    path = outline(points)
    if path.isEmpty():
        path.addEllipse(points.first(), width / 2, width / 2)
        return path
    stroker = QPainterPathStroker()
    stroker.setCapStyle(Qt.RoundCap)
    stroker.setJoinStyle(Qt.RoundJoin)
    stroker.setWidth(width)
    return stroker.createStroke(path)


def fragment_envelope(points, previous, width, old_width):
    """Widen only centerline intervals inside this piece, with flat ends at cuts."""
    segments = [QLineF(a, b) for a, b in pairwise(points) if a != b]
    if not segments:
        # A dot has no centerline. Sweep the surviving area radially about
        # the original center, including pieces that no longer own the center.
        origin = points.first()
        expanded = previous
        for diameter in range(old_width + 1, width + 1):
            ratio = diameter / old_width
            grow = QTransform().translate(origin.x(), origin.y())
            grow.scale(ratio, ratio)
            grow.translate(-origin.x(), -origin.y())
            expanded = expanded.united(grow.map(previous))
        return expanded
    center = QPainterPath()
    edges = [QLineF(a, b) for polygon in previous.toSubpathPolygons() for a, b in pairwise(polygon)]
    for segment in segments:
        a, b = segment.p1(), segment.p2()
        intervals = [0.0, 1.0]
        if not previous.contains(QRectF(a, b).normalized().adjusted(-0.01, -0.01, 0.01, 0.01)):
            for edge in edges:
                kind, p = segment.intersects(edge)
                if kind == QLineF.BoundedIntersection:
                    intervals.append(QLineF(segment.p1(), p).length() / segment.length())
        for lo, hi in pairwise(sorted(intervals)):
            if hi - lo < 1e-8 or not previous.contains(segment.pointAt((lo + hi) / 2)):
                continue
            start = segment.pointAt(lo)
            if center.isEmpty() or center.currentPosition() != start:
                center.moveTo(start)
            center.lineTo(segment.pointAt(hi))
    stroker = QPainterPathStroker()
    stroker.setCapStyle(Qt.FlatCap)
    stroker.setJoinStyle(Qt.RoundJoin)
    stroker.setWidth(width)
    expanded = previous.united(stroker.createStroke(center))
    # Restore the outward semicircle at original endpoints only. Rounding
    # the new ends at an eraser boundary can bridge a short cut.
    for tangent in (segments[0], QLineF(segments[-1].p2(), segments[-1].p1())):
        point = tangent.p1()
        if previous.contains(point):
            circle = QRectF(point.x() - width / 2, point.y() - width / 2, width, width)
            cap = QPainterPath(point)
            cap.arcTo(circle, tangent.angle() + 90, 180)
            cap.closeSubpath()
            expanded = expanded.united(cap)
    return expanded


def selection_border(painter, item):
    if item.selected:
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor("#ff8a32"), 1, Qt.DashLine))
        painter.drawRect(item.rect().adjusted(1, 1, -2, -2))


def components(shape):
    """Split a filled path into outer contours, retaining holes and nested islands."""
    contours = []
    for polygon in shape.simplified().toSubpathPolygons():
        path = QPainterPath()
        path.addPolygon(polygon)
        path.closeSubpath()
        if not path.isEmpty():
            contours.append(path)
    if len(contours) > 256:
        raise RuntimeError("Too many fragments. Try a shorter eraser sweep.")
    contours.sort(key=lambda p: p.boundingRect().width() * p.boundingRect().height(), reverse=True)
    parts = []
    parents = []
    for i, path in enumerate(contours):
        parent = next((j for j in reversed(range(i)) if contours[j].contains(path)), None)
        if parent is None or parents[parent] is None:
            parents.append(len(parts))
            parts.append(path)
        else:
            index = parents[parent]
            parts[index] = parts[index].subtracted(path)
            parents.append(None)
    return sorted(parts, key=lambda p: (p.boundingRect().left(), p.boundingRect().top()))


class Stroke(QWidget):
    selected = False

    def __init__(self, points, color="blue", width=4, style="pen", fragment=None, cuts=None):
        super().__init__(None, PASSIVE)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.restyle(points, color, width, style, fragment, cuts)

    def restyle(self, points, color, width, style, fragment=None, cuts=None):
        self.ink = (color, width, style)
        pad = width // 2 + 3
        bounds = points.boundingRect().adjusted(-pad, -pad, pad, pad)
        if fragment is not None:
            bounds = fragment.boundingRect().toAlignedRect().adjusted(-1, -1, 1, 1)
            fragment = fragment.translated(-bounds.x(), -bounds.y())
        self.fragment = fragment
        self.cuts = cuts.translated(-bounds.x(), -bounds.y()) if cuts is not None else QPainterPath()
        self.setGeometry(bounds)
        self.points = points.translated(-bounds.topLeft())
        self.update()

    def change_ink(self, ink):
        points = self.points.translated(self.pos())
        if self.fragment is None:
            self.restyle(points, *ink)
            return
        cuts = self.cuts.translated(self.x(), self.y())
        previous = self.shape()
        width = ink[1] + (3 if ink[2] == "pen" else 0)
        old_width = self.ink[1] + (3 if self.ink[2] == "pen" else 0)
        envelope = fragment_envelope(points, previous, width, old_width)
        mask = sweep(points, width).intersected(envelope).subtracted(cuts)
        if not mask.isEmpty():
            self.restyle(points, *ink, mask, cuts)

    def hit(self, pos):
        if self.fragment is not None:
            return self.fragment.contains(self.mapFromGlobal(pos))
        return sweep(self.points, self.ink[1] + 10).contains(self.mapFromGlobal(pos))

    def shape(self):
        if self.fragment is not None:
            return self.fragment.translated(self.x(), self.y())
        width = self.ink[1] + (3 if self.ink[2] == "pen" else 0)
        return sweep(self.points, width).translated(self.x(), self.y())

    def paintEvent(self, event):
        with QPainter(self) as painter:
            if self.fragment is not None:
                painter.setClipPath(self.fragment)
            paint_line(painter, self.points, *self.ink)
            painter.setClipping(False)
            selection_border(painter, self)


LABEL_COLORS = {**INK_COLORS, "black": "#141414", "white": "#ffffff", "orange": "#ff8a32"}


class Note(QLabel):
    selected = False

    def __init__(self, text, color="yellow", size=15, background=True):
        super().__init__(None, PASSIVE)
        self.color = color
        self.background = background
        self.text_color = None
        self.background_color = None
        self.font_size = size
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setTextFormat(Qt.PlainText)
        self.setText(text)
        self.setWordWrap(True)
        self.setMaximumWidth(320)
        self.setStyleSheet(f"background:transparent;color:#352c15;padding:12px;font:{size * 0.75:g}pt 'Segoe UI'")
        self.adjustSize()
        self.base_size = self.size()

    def shape(self):
        path = QPainterPath()
        path.addRect(QRectF(self.geometry()))
        return path

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            accent = QColor(INK_COLORS[self.color])
            if self.background:
                painter.setPen(accent)
                tint = QColor.fromRgb(*(round(185 + v * 0.27) for v in accent.getRgb()[:3]))
                painter.setBrush(QColor(LABEL_COLORS[self.background_color]) if self.background_color else tint)
                painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 10, 10)
            selection_border(painter, self)
            painter.scale(self.width() / self.base_size.width(), self.height() / self.base_size.height())
            ink = QColor("#352c15") if self.background else accent
            painter.setPen(QColor(LABEL_COLORS[self.text_color]) if self.text_color else ink)
            painter.drawText(
                QRect(QPoint(), self.base_size).adjusted(12, 10, -12, -10),
                Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap | Qt.TextWrapAnywhere,
                self.text(),
            )


class Placement(QWidget):
    placed = Signal(object)
    picked = Signal(object, object)
    cancelled = Signal()

    def __init__(self):
        super().__init__(None, TOOL)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.CrossCursor)
        self.points = QPolygon()
        self.note = ""
        self.ink = ("blue", 4, "pen")
        self.mode = "draw"
        self.group_box = QRect()

    def begin(self, screen, note):
        self.points.clear()
        self.group_box = QRect()
        self.note = note
        self.setGeometry(screen.availableGeometry())
        self.show()
        exclude_from_capture(self)
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self.update()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            self.cancelled.emit()
        elif event.button() == Qt.LeftButton:
            self.points.clear()
            self.points.append(event.position().toPoint())
            self.update()

    def mouseMoveEvent(self, event):
        if (
            self.points
            and not self.note
            and self.mode in ("draw", "erase", "group")
            and event.buttons() & Qt.LeftButton
        ):
            self.points.append(event.position().toPoint())
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or not self.points:
            return
        point = event.position().toPoint()
        if point != self.points.last():
            self.points.append(point)
        origin = self.mapToGlobal(QPoint())
        if self.mode != "draw":
            self.picked.emit(origin + self.points.first(), origin + point)
            return
        if self.note:
            item = Note(self.note)
            area = self.geometry()
            item.move(
                max(area.left(), min(origin.x() + point.x(), area.right() - item.width() + 1)),
                max(area.top(), min(origin.y() + point.y(), area.bottom() - item.height() + 1)),
            )
        else:
            item = Stroke(self.points.translated(origin), *self.ink)
        self.placed.emit(item)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            # Non-zero alpha lets the temporary placement layer receive mouse events on Windows.
            painter.fillRect(self.rect(), QColor(18, 16, 14, 14))
            if self.points and not self.note and self.mode == "draw":
                paint_line(painter, self.points, *self.ink)
            if self.mode == "erase" and self.points:
                painter.fillPath(sweep(self.points, self.ink[1]), QColor(250, 250, 250, 180))
            if self.mode == "group":
                painter.setPen(QPen(QColor("#ff8a32"), 2, Qt.DashLine))
                painter.setBrush(QColor(255, 138, 50, 32))
                if self.points:
                    painter.drawRect(QRect(self.points.first(), self.points.last()).normalized())
                if self.group_box.isValid():
                    painter.drawRect(self.group_box)
                    painter.fillRect(
                        QRect(
                            self.group_box.bottomRight() - QPoint(7, 7),
                            self.group_box.bottomRight() + QPoint(7, 7),
                        ),
                        QColor("#ff8a32"),
                    )
            if not self.points:
                hint = "Click to place note" if self.note else "Drag to draw · Release to finish"
                if self.mode == "erase":
                    hint = "Drag to erase ink · Click for whole mark"
                elif self.mode == "select":
                    hint = "Drag to move · Click to edit"
                elif self.mode == "group":
                    hint = (
                        "Drag inside to move · Drag orange corner to resize"
                        if self.group_box.isValid()
                        else "Drag a box around marks"
                    )
                banner_w = min(560, max(260, self.width() - 32))
                rect = QRect((self.width() - banner_w) // 2, 14, banner_w, 36)
                painter.setBrush(QColor("#24262c"))
                painter.setPen(Qt.NoPen)
                painter.drawRoundedRect(rect, 18, 18)
                painter.setPen(Qt.white)
                painter.drawText(rect, Qt.AlignCenter, hint + " · Esc or right-click to cancel")


class Annotations(QObject):
    changed = Signal(bool)
    error = Signal(str)

    def __init__(self, guide):
        super().__init__(guide)
        self.guide = guide
        self.items = []
        self.generated = {}
        self.selection = []
        self.selection_context = None
        self.placement = Placement()
        self.placement.cancelled.connect(self.cancel)
        self.placement.placed.connect(self.add)
        self.placement.picked.connect(self.pick)
        self.timeout = QTimer(self, singleShot=True)
        self.timeout.timeout.connect(self.cancel)
        self.close = QPushButton("×", None)
        self.close.setWindowFlags(TOOL | Qt.WindowDoesNotAcceptFocus)
        self.close.setAttribute(Qt.WA_ShowWithoutActivating)
        self.close.setAttribute(Qt.WA_TranslucentBackground)
        self.close.setAccessibleName("Remove annotation")
        self.close.setFixedSize(24, 24)
        self.close.setStyleSheet(
            "background:#252930;color:white;border:none;border-radius:12px;font:13.5pt 'Segoe UI'"
        )
        self.close.clicked.connect(self.remove)
        self.current = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.hover(QCursor.pos()))
        guide.visibility.connect(self.sync)

    def begin(self, screen, note="", mode="draw", ink=("blue", 4, "pen")):
        self.deselect()
        self.close.hide()
        self.current = None
        self.placement.mode = mode
        self.placement.ink = ink
        self.placement.begin(screen, note)
        self.timeout.start(60000)
        self.sync()

    def pick(self, start, end):
        mode, ink = self.placement.mode, self.placement.ink
        area = self.placement.geometry()
        sweep_points = self.placement.points.translated(area.topLeft())
        extent = sweep_points.boundingRect()
        if mode == "group" or (mode == "erase" and extent.width() + extent.height() > 5):
            items = [item for item in self.items if QRectF(area).contains(item.shape().boundingRect())]
            try:
                if mode == "group":
                    if self.group_gesture(items, area, start, end):
                        return
                else:
                    self.erase(items, sweep_points, ink[1], manual=True)
            except RuntimeError as exc:
                self.error.emit(str(exc))
            self.cancel()
            return
        self.cancel()
        for item in reversed(self.items):
            if not area.contains(item.geometry().center()):
                continue
            if not item.geometry().contains(start) or (isinstance(item, Stroke) and not item.hit(start)):
                continue
            if mode == "erase":
                self.discard(item)
                self.sync()
                return
            delta = end - start
            if delta.manhattanLength() < 4:
                if isinstance(item, Stroke):
                    item.change_ink(ink)
                else:
                    text, ok = QInputDialog.getText(
                        None,
                        "Edit note",
                        "Text (up to 240 characters)",
                        text=item.text(),
                    )
                    if not ok or not text.strip() or len(text) > 240 or item not in self.items:
                        return
                    item.setText(text)
                    item.color = ink[0]
                    item.setMaximumWidth(320)
                    item.adjustSize()
                    item.base_size = item.size()
                delta = QPoint()
            # User-edited annotations are now manual, including moved assistant marks.
            self.generated.pop(item, None)
            item.move(
                max(area.left(), min(item.x() + delta.x(), area.right() - item.width() + 1)),
                max(area.top(), min(item.y() + delta.y(), area.bottom() - item.height() + 1)),
            )
            return

    def group_gesture(self, items, area, start, end):
        layer = self.placement
        box = layer.group_box.translated(area.topLeft())
        context = ("manual", area)
        resize = box.isValid() and (start - box.bottomRight()).manhattanLength() <= 16
        if not box.isValid() or not (resize or box.contains(start)):
            self.deselect()
            region = QRectF(QRect(start, end).normalized()).intersected(QRectF(area))
            bounds = QRectF()
            for item in items:
                rect = item.shape().boundingRect()
                if region.contains(rect):
                    self.selection.append(item)
                    item.selected = True
                    item.update()
                    bounds = bounds.united(rect)
            if not self.selection:
                raise RuntimeError("Enclose at least one complete mark")
            self.selection_context = context
            layer.group_box = bounds.toAlignedRect().translated(-area.topLeft())
            layer.points.clear()
            layer.update()
            self.timeout.start(60000)
            return True
        delta = end - start
        args = {"dx": delta.x(), "dy": delta.y(), "width_percent": 100, "height_percent": 100}
        if resize:
            args.update(
                dx=0,
                dy=0,
                width_percent=round(100 * (box.width() + delta.x()) / box.width()),
                height_percent=round(100 * (box.height() + delta.y()) / box.height()),
            )
            if not all(10 <= args[k] <= 400 for k in ("width_percent", "height_percent")):
                raise RuntimeError("Resize between 10% and 400%")
        selected = self.selection.copy()
        self.transform(context, QRectF(area), args, 1)
        for item in selected:
            self.generated.pop(item, None)
        return False

    def cancel(self):
        if self.placement.mode == "group" and self.placement.isVisible():
            self.deselect()
        self.timeout.stop()
        self.placement.hide()
        self.placement.note = ""
        self.placement.points.clear()
        self.sync()

    def add(self, item):
        self.items.append(item)
        item.setAttribute(Qt.WA_ShowWithoutActivating)
        item.show()
        exclude_from_capture(item)
        self.cancel()

    def deselect(self):
        for item in self.selection:
            item.selected = False
            item.update()
        self.selection.clear()
        self.selection_context = None

    def erase(self, items, coords, width, *, manual=False):
        path = sweep(coords, width)
        changes = []
        generated_count = len(self.generated)
        count = len(self.items)
        for item in items:
            shape = item.shape()
            if not path.intersects(shape):
                continue
            parts = [] if isinstance(item, Note) else components(shape.subtracted(path))
            count += len(parts) - 1
            if item in self.generated:
                generated_count += (0 if manual else len(parts)) - 1
            changes.append((item, parts))
        if generated_count > 32 or count > max(128, len(self.items)):
            raise RuntimeError("Too many fragments. Clear some marks first.")
        self.deselect()
        for item, parts in changes:
            index = self.items.index(item)
            owner = None if manual else self.generated.get(item)
            for part in parts:
                cuts = item.cuts.translated(item.x(), item.y()).united(path)
                piece = Stroke(item.points.translated(item.pos()), *item.ink, fragment=part, cuts=cuts)
                self.items.insert(index, piece)
                index += 1
                if owner is not None:
                    self.generated[piece] = owner
                piece.setAttribute(Qt.WA_ShowWithoutActivating)
                piece.show()
                exclude_from_capture(piece)
            self.discard(item)
        self.sync()
        return {"erased": len(changes)}

    def transform(self, context, bounds, args, scale):
        if not self.selection or self.selection_context != context:
            raise RuntimeError("Select marks in this window first")
        rect = QRectF()
        for item in self.selection:
            rect = rect.united(item.shape().boundingRect())
        matrix = QTransform()
        matrix.translate(rect.x() + args["dx"] / scale, rect.y() + args["dy"] / scale)
        matrix.scale(args["width_percent"] / 100, args["height_percent"] / 100)
        matrix.translate(-rect.x(), -rect.y())
        changes = []
        for item in self.selection:
            if isinstance(item, Stroke):
                points = matrix.map(item.points.translated(item.pos()))
                fragment = matrix.map(item.shape()) if item.fragment is not None else None
                color, width, style = item.ink
                shape = sweep(points, width + (3 if style == "pen" else 0))
                if fragment is not None:
                    shape = fragment = shape.intersected(fragment)
                if (
                    shape.isEmpty()
                    or not bounds.contains(shape.boundingRect())
                    or (fragment is None and not bounds.contains(QRectF(points.boundingRect())))
                ):
                    raise RuntimeError("Stroke would leave the target")
                changes.append((item, points, fragment))
            else:
                target = matrix.mapRect(QRectF(item.geometry())).toRect()
                if min(target.width(), target.height()) < 12 or not bounds.contains(QRectF(target)):
                    raise RuntimeError("Label would be too small or leave the target")
                changes.append((item, target, None))
        # Validate the entire group before mutating any member.
        self.deselect()
        for item, target, fragment in changes:
            if isinstance(item, Stroke):
                color, width, style = item.ink
                cuts = matrix.map(item.cuts.translated(item.x(), item.y()))
                item.restyle(target, args.get("color", color), width, style, fragment, cuts)
            else:
                item.setMaximumWidth(max(320, target.width()))
                item.setGeometry(target)
                item.color = args.get("color", item.color)
                item.text_color = args.get("text_color", item.text_color)
                if "background_color" in args:
                    item.background = True
                    item.background_color = args["background_color"]
            item.update()
        return {"transformed": len(changes)}

    def render(self, binding, region, op, args):
        """Render validated, physical window-relative coordinates on the GUI thread."""
        if op == "clear_annotations" and args.get("scope", "assistant") == "assistant":
            for item, owner in list(self.generated.items()):
                if owner == binding:
                    self.discard(item)
            self.sync()
            return None
        if op in ("place_label", "draw_stroke") and len(self.generated) >= 32:
            raise RuntimeError("Clear some annotations first")
        origin_x, origin_y = region[:2]
        points = args.get("points", [args])
        if op in ("clear_annotations", "transform_selection", "list_annotations"):
            points = [{"x": region[2] / 2, "y": region[3] / 2}]
        for screen in QGuiApplication.screens():
            area = screen.geometry()
            scale = screen.devicePixelRatio()
            # On Windows Qt scales screen sizes, retaining native desktop origins.
            coords = QPolygon(
                [
                    QPoint(
                        area.left() + round((origin_x + p["x"] - area.left()) / scale),
                        area.top() + round((origin_y + p["y"] - area.top()) / scale),
                    )
                    for p in points
                ]
            )
            if area.contains(coords.boundingRect()):
                break
        else:
            raise RuntimeError("Keep each annotation on one visible screen")
        if op == "clear_annotations":
            self.clear_screen(screen)
            return None
        if op in ("erase_path", "select_outline", "transform_selection", "list_annotations"):
            left = area.left() + (origin_x - area.left()) / scale
            top = area.top() + (origin_y - area.top()) / scale
            bounds = QRectF(left, top, region[2] / scale, region[3] / scale).intersected(QRectF(area))
            context = (binding.copy(), tuple(region), screen.name(), scale)
            items = [
                item
                for item, owner in self.generated.items()
                if owner == binding and bounds.contains(item.shape().boundingRect())
            ]
            if op == "list_annotations":
                result = []
                for item in items:
                    box = item.shape().boundingRect()
                    result.append(
                        {
                            "kind": "stroke" if isinstance(item, Stroke) else "label",
                            "bounds": [
                                round(v * scale)
                                for v in (box.x() - left, box.y() - top, box.width(), box.height())
                            ],
                        }
                    )
                return result
            if op == "erase_path":
                return self.erase(items, coords, args.get("width", 16) / scale)
            if op == "select_outline":
                polygon = outline(coords)
                polygon.closeSubpath()
                self.deselect()
                self.selection_context = context
                for item in items:
                    if polygon.contains(item.shape()):
                        self.selection.append(item)
                        item.selected = True
                        item.update()
                return {"selected": len(self.selection)}
            return self.transform(context, bounds, args, scale)
        if op == "draw_stroke":
            style = args.get("style", "pen")
            width = args.get("width", 16 if style == "marker" else 4)
            item = Stroke(coords, args.get("color", "blue"), max(1, round(width / scale)), style)
        elif op == "place_label":
            size = max(1, round(args["size"] / scale)) if "size" in args else 15
            item = Note(args["text"], args.get("color", "yellow"), size, args.get("background", True))
            item.text_color = args.get("text_color")
            item.background_color = args.get("background_color")
            if item.height() > area.height() or item.width() > area.width():
                item.deleteLater()
                raise RuntimeError("Label too large for this screen. Shorten it or reduce size.")
            item.move(
                min(coords.first().x(), area.right() - item.width() + 1),
                min(coords.first().y(), area.bottom() - item.height() + 1),
            )
        else:
            raise RuntimeError("Unknown annotation")
        self.generated[item] = binding.copy()
        self.add(item)
        return None

    def sync(self):
        active = bool(self.items or self.guide.isVisible())
        if active and not self.placement.isVisible():
            self.timer.start(80)
        else:
            self.timer.stop()
        if not active or (self.current and not self.current.isVisible()):
            self.current = None
            self.close.hide()
        self.changed.emit(active or self.placement.isVisible())

    def hover(self, pos):
        if self.current and self.close.geometry().adjusted(-4, -4, 4, 4).contains(pos):
            return
        candidates = [self.guide, *reversed(self.items)]
        item = next((w for w in candidates if w.isVisible() and w.geometry().contains(pos)), None)
        if item is self.current:
            return
        self.current = item
        if item is None:
            self.close.hide()
            return
        area = item.screen().availableGeometry()
        self.close.move(
            max(area.left(), min(item.x() - 8, area.right() - 23)),
            max(area.top(), min(item.y() - 8, area.bottom() - 23)),
        )
        self.close.show()
        exclude_from_capture(self.close)
        self.close.raise_()

    def remove(self):
        item = self.current
        self.current = None
        self.close.hide()
        if item is self.guide:
            item.hide()
        elif item in self.items:
            self.discard(item)
        self.sync()

    def discard(self, item):
        if item in self.selection:
            self.deselect()
        self.generated.pop(item, None)
        self.items.remove(item)
        item.hide()
        item.deleteLater()
        if self.current is item:
            self.current = None
            self.close.hide()

    def clear_screen(self, screen, *, assistant_only=False):
        area = screen.geometry()
        if not assistant_only:
            if self.placement.isVisible() and area.contains(self.placement.geometry().center()):
                self.cancel()
            if self.guide.isVisible() and area.contains(self.guide.geometry().center()):
                self.guide.hide()
        for item in self.items.copy():
            if area.contains(item.geometry().center()) and (not assistant_only or item in self.generated):
                self.discard(item)
        self.sync()

    def clear(self):
        self.cancel()
        self.guide.hide()
        for item in self.items.copy():
            self.discard(item)
        self.sync()
