from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QPushButton, QSystemTrayIcon, QVBoxLayout

from .chrome import icon


class Compact(QFrame):
    def __init__(self, bar):
        super().__init__(bar)
        self.bar = bar
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.orb = QPushButton()
        self.orb.setObjectName("orb")
        self.orb.setFixedSize(60, 60)
        self.orb.setIcon(bar.windowIcon())
        self.orb.setIconSize(self.orb.size())
        self.orb.setAccessibleName("Expand Skyfall")
        self.orb.clicked.connect(bar.expand)
        layout.addWidget(self.orb, 0, Qt.AlignCenter)
        self.capsule = capsule = QFrame()
        capsule.setObjectName("task")
        capsule.setFixedHeight(28)
        pill = QHBoxLayout(capsule)
        pill.setContentsMargins(11, 2, 5, 2)
        pill.setSpacing(6)
        self.summary = QPushButton()
        self.summary.clicked.connect(bar.expand)
        self.halt = QPushButton()
        self.halt.setIcon(icon("stop"))
        self.halt.setObjectName("halt")
        self.halt.setFixedSize(18, 18)
        self.halt.setAccessibleName("Stop task")
        self.halt.setToolTip("Stop task")
        self.halt.clicked.connect(bar.stop)
        pill.addWidget(self.summary)
        pill.addWidget(self.halt)
        layout.addWidget(capsule, 0, Qt.AlignCenter)
        self.tray = QSystemTrayIcon(bar.windowIcon(), bar)
        menu = QMenu(bar)
        menu.addAction("Open Skyfall", bar.expand)
        menu.addAction("Conversation", bar.sidebar.toggle)
        self.orb.setContextMenuPolicy(Qt.CustomContextMenu)
        self.orb.customContextMenuRequested.connect(lambda _: bar.sidebar.toggle())
        menu.addAction("Settings", bar.settings)
        menu.addAction("Stop task", bar.stop)
        menu.addAction("Quit Skyfall", bar.close)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("Skyfall")
        self.tray.activated.connect(self.tray_click)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
        self.hide()

    def tray_click(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.bar.expand()

    def refresh(self, active, mic):
        status = self.bar.status.text()
        self.orb.setToolTip("Expand Skyfall · Mic: " + mic)
        if not active and status.startswith("Listening locally"):
            status = "Skyfall · " + mic
        short = self.summary.fontMetrics().elidedText(status, Qt.ElideRight, 200)
        if self.summary.text() != short or self.halt.isHidden() == active:
            self.halt.setVisible(active)
            self.summary.setText(short)
            self.summary.setFixedWidth(self.summary.fontMetrics().horizontalAdvance(short) + 2)
            self.capsule.setFixedWidth(self.summary.width() + (38 if active else 20))
            self.setFixedWidth(max(56, self.capsule.width()))
            self.summary.setToolTip(status)
            self.bar.fit()
