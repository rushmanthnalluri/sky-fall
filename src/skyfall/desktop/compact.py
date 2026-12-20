from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QPushButton, QSystemTrayIcon, QVBoxLayout

from .chrome import icon
from .orb import OrbWidget


class Compact(QFrame):
    _DRAG_THRESHOLD = 6

    def __init__(self, bar):
        super().__init__(bar)
        self.bar = bar
        self._press_pos = None
        self._drag_origin = None
        self._dragging = False
        self._sized = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.orb = OrbWidget(size=72, core_ratio=0.64, interactive=True)
        self.orb.setObjectName("orb")
        self.orb.setAccessibleName("Expand Skyfall")
        self.orb.clicked.connect(bar.expand)
        layout.addWidget(self.orb, 0, Qt.AlignCenter)

        self.capsule = capsule = QFrame()
        capsule.setObjectName("task")
        capsule.setProperty("active", "false")
        capsule.setFixedHeight(28)
        self.pill = pill = QHBoxLayout(capsule)
        pill.setContentsMargins(12, 0, 12, 0)
        pill.setSpacing(4)

        self.summary = QPushButton()
        self.summary.clicked.connect(bar.expand)
        self.halt = QPushButton()
        self.halt.setIcon(icon("stop"))
        self.halt.setIconSize(QSize(14, 14))
        self.halt.setObjectName("halt")
        self.halt.setFixedSize(20, 20)
        self.halt.setCursor(Qt.PointingHandCursor)
        self.halt.setAccessibleName("Stop task")
        self.halt.setToolTip("Stop task")
        self.halt.clicked.connect(bar.stop)
        pill.addWidget(self.summary)
        pill.addWidget(self.halt)
        layout.addWidget(capsule, 0, Qt.AlignCenter)
        for widget in (self.orb, self.summary, self.capsule):
            widget.installEventFilter(self)

        self.tray = QSystemTrayIcon(bar.windowIcon(), bar)
        menu = QMenu(bar)
        menu.addAction("Open Skyfall", bar.expand)
        menu.addAction("Conversation", bar.sidebar.toggle)
        self.mute_action = menu.addAction("Mute microphone", bar.toggle_mute)
        self.orb.setContextMenuPolicy(Qt.CustomContextMenu)
        self.orb.customContextMenuRequested.connect(lambda _: bar.sidebar.toggle())
        menu.addAction("Settings", bar.settings)
        self.stop_action = menu.addAction("Stop task", bar.stop)
        menu.addSeparator()
        menu.addAction("Quit Skyfall", bar.close)
        menu.aboutToShow.connect(self._sync_menu)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("Skyfall")
        self.tray.activated.connect(self.tray_click)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
        self._sync_menu()
        self.hide()

    def _sync_menu(self):
        voice = getattr(self.bar, "voice", None)
        speech = getattr(voice, "speech", None)
        muted = getattr(speech, "mode", "wake") == "muted"
        self.mute_action.setText("Restore microphone" if muted else "Mute microphone")
        active = bool(self.bar.busy())
        self.stop_action.setVisible(active)
        self.stop_action.setEnabled(active)

    def _handle_drag_event(self, event, target=None):
        kind = event.type()
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._press_pos = event.globalPosition().toPoint()
            self._drag_origin = self.bar.frameGeometry().topLeft()
            self._dragging = False
            return False
        if kind == QEvent.MouseMove and self._press_pos is not None and (event.buttons() & Qt.LeftButton):
            delta = event.globalPosition().toPoint() - self._press_pos
            if not self._dragging and (delta.x() ** 2 + delta.y() ** 2) >= self._DRAG_THRESHOLD ** 2:
                self._dragging = True
            if self._dragging:
                self.bar.move(self._drag_origin + delta)
                return True
            return False
        if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            was_dragging = self._dragging
            self._press_pos = None
            self._drag_origin = None
            self._dragging = False
            if was_dragging:
                if isinstance(target, QPushButton):
                    target.setDown(False)
                return True
        return False

    def eventFilter(self, watched, event):
        if (
            event.type() in (QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease)
            and self._handle_drag_event(event, watched)
        ):
            return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):
        if not self._handle_drag_event(event, self):
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._handle_drag_event(event, self):
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._handle_drag_event(event, self):
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def tray_click(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.bar.expand()

    def refresh(self, active, mic, state="idle", level=0, muted=False):
        self.orb.set_state(state, level=level, muted=muted)
        status = self.bar.status.text()
        self.orb.setToolTip("Expand Skyfall · Mic: " + mic)
        if not active and status.startswith("Listening locally"):
            status = "Skyfall · " + mic
        short = self.summary.fontMetrics().elidedText(status, Qt.ElideRight, 200)
        target_active = "true" if active else "false"
        active_changed = self.capsule.property("active") != target_active
        if active_changed:
            self.capsule.setProperty("active", target_active)
            self.capsule.style().unpolish(self.capsule)
            self.capsule.style().polish(self.capsule)
        if not self._sized or self.summary.text() != short or self.halt.isHidden() == active or active_changed:
            self._sized = True
            self.halt.setVisible(active)
            self.pill.setContentsMargins(12, 0, 6 if active else 12, 0)
            self.summary.setText(short)
            self.summary.setFixedWidth(self.summary.fontMetrics().horizontalAdvance(short) + 2)
            self.capsule.setFixedWidth(self.summary.width() + (42 if active else 24))
            self.setFixedWidth(max(self.orb.width(), self.capsule.width()))
            self.summary.setToolTip(status)
            self.bar.fit()
