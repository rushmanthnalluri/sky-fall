from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QPushButton, QSystemTrayIcon, QVBoxLayout


class Compact(QFrame):
    def __init__(self, bar):
        super().__init__(bar)
        self.bar = bar
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.orb = QPushButton()
        self.orb.setObjectName("orb")
        self.orb.setFixedSize(56, 56)
        self.orb.setIcon(bar.windowIcon())
        self.orb.setIconSize(self.orb.size())
        self.orb.setAccessibleName("Expand Skyfall")
        self.orb.clicked.connect(bar.expand)
        layout.addWidget(self.orb, 0, Qt.AlignCenter)
        self.capsule = capsule = QFrame()
        capsule.setObjectName("task")
        capsule.setFixedHeight(28)
        pill = QHBoxLayout(capsule)
        pill.setContentsMargins(9, 3, 5, 3)
        pill.setSpacing(5)
        self.summary = QPushButton()
        self.summary.clicked.connect(bar.expand)
        self.halt = QPushButton("■")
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
        short = self.summary.fontMetrics().elidedText(status, Qt.ElideRight, 200)
        if self.summary.text() != short or self.halt.isHidden() == active:
            self.halt.setVisible(active)
            self.summary.setText(short)
            self.summary.setFixedWidth(self.summary.fontMetrics().horizontalAdvance(short) + 6)
            self.capsule.setFixedWidth(self.summary.width() + (40 if active else 18))
            self.setFixedWidth(max(56, self.capsule.width()))
            self.summary.setToolTip(status)
            self.bar.fit()
