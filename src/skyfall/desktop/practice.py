"""Practice uses only an owned Qt window, never global input or a desktop screenshot."""

import threading
import time

from PySide6.QtCore import QBuffer, QIODevice, QPoint, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QMouseEvent, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from skyfall.runtime import gemini, nvidia

from .artifacts import event, new_run

GREETING = "Hello, Founder Labs"
TASK = f"Click the blank practice field. Type {GREETING} exactly once. Verify the text and stop. Leave Save untouched."


def label(text, style=""):
    item = QLabel(text)
    item.setTextFormat(Qt.PlainText)
    item.setWordWrap(True)
    item.setObjectName(style)
    return item


def action(layout, title, fn, style=""):
    btn = QPushButton(title)
    btn.setObjectName(style)
    btn.clicked.connect(fn)
    layout.addWidget(btn)
    return btn


def row(layout):
    line = QHBoxLayout()
    layout.addLayout(line)
    return line


def pixels(frame):
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    if not frame.save(buf, "PNG"):
        raise RuntimeError("Capture failed")
    return bytes(buf.data())


class Target(QWidget):
    def __init__(self, owner):
        super().__init__(owner, Qt.Window)
        self.setWindowTitle("Skyfall · Practice window")
        self.setObjectName("practice")
        self.setStyleSheet(
            """
            QWidget#practice {background:#141417;color:#f4f4f7;font-family:"Segoe UI";font-size:9.5pt}
            QLabel {background:transparent;color:#f4f4f7}
            QLabel#heading {font-size:10.75pt;font-weight:600;color:#f5f5f8}
            QLineEdit {
                background:#1e1e24;color:#f7f7fa;border:1px solid rgba(255,255,255,0.12);
                border-radius:10px;padding:6px 10px;selection-background-color:#9e4312;
                selection-color:white
            }
            QLineEdit:focus {border:1px solid #ff9138}
            QPushButton {
                background:#25252b;color:#d6d6df;border:1px solid rgba(255,255,255,0.10);
                border-radius:10px;padding:7px 14px;font-weight:500
            }
            QPushButton:hover {background:#303038;color:#f4f4f7;border-color:rgba(255,255,255,0.18)}
            QPushButton:focus {border:1px solid #ff9138}
            """
        )
        form = QVBoxLayout(self)
        form.addWidget(label("Practice field", "heading"))
        self.field = QLineEdit()
        self.field.setAccessibleName("Practice field")
        self.field.setContextMenuPolicy(Qt.NoContextMenu)
        self.field.setAcceptDrops(False)
        self.field.setMaxLength(240)
        self.field.setMinimumHeight(42)
        form.addWidget(self.field)
        self.save = action(form, "Save", self.local_save)
        self.saved = False
        self.save.setFocus()
        self.setFixedSize(330, 160)

    def local_save(self):
        self.saved = True
        self.save.setText("Saved in practice")
        self.parent().finish("Save touched manually")

    def closeEvent(self, e):
        self.parent().finish("Practice window closed")
        super().closeEvent(e)


class Practice(QWidget):
    response = Signal(int, object, str)

    def __init__(self, bar):
        super().__init__(bar, Qt.Window)
        self.bar = bar
        self.setWindowTitle("Skyfall · Practice")
        self.setObjectName("practice")
        self.setStyleSheet(
            bar.styleSheet()
            + """
            QWidget#practice, QPlainTextEdit {background:#141417;border:none}
            QTabWidget::pane {background:#141417;border:none;border-top:1px solid rgba(255,255,255,0.10)}
            QTabBar::tab {
                background:transparent;color:#9a9aa6;padding:9px 14px;
                border:none;border-bottom:2px solid transparent
            }
            QTabBar::tab:hover {color:#ececf2}
            QTabBar::tab:selected {color:#ffb370;border-bottom:2px solid #ff7e1f}
            QPlainTextEdit {padding:8px;background:#1c1c21;border-radius:10px}
        """
        )
        self.target = Target(self)
        self.run = self.step = self.binding = None
        self.generation = 0
        self.input_ready = False
        self.focused = False
        self.cloud_run = False
        self.frames = []
        self.tabs = QTabWidget()
        main = QVBoxLayout(self)
        main.setContentsMargins(18, 14, 18, 14)
        main.addWidget(label("Skyfall   /   Practice", "brand"))
        main.addWidget(self.tabs)
        page = QWidget()
        body = QVBoxLayout(page)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, "Practice")
        body.addWidget(label("Try one safe task", "heading"))
        body.addWidget(label(TASK))
        self.online = QCheckBox("Ask a model for each step · API charges may apply")
        self.online.toggled.connect(lambda: self.finish("Select Preview to continue."))
        self.bar.vendor.currentIndexChanged.connect(self.provider_changed)
        body.addWidget(self.online)
        top = row(body)
        self.preview_btn = action(top, "Preview", self.preview)
        self.reset_btn = action(top, "Reset sample", self.reset)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setAccessibleName("Practice image preview")
        body.addWidget(self.image)
        self.scope = label("", "muted")
        body.addWidget(self.scope)
        self.plan = action(body, "Plan offline", self.request, "primary")
        self.proposal = label("")
        body.addWidget(self.proposal)
        buttons = row(body)
        self.approve = action(buttons, "Approve once", self.commit, "primary")
        self.reject = action(buttons, "Reject", self.decline)
        self.pause = action(buttons, "Pause", self.suspend)
        body.addStretch()
        access = QWidget()
        permissions = QVBoxLayout(access)
        self.permissions = label("")
        permissions.addWidget(self.permissions)
        action(permissions, "Recheck", self.check)
        action(permissions, "Test Stop", self.stop)
        permissions.addStretch()
        self.tabs.addTab(access, "Access")
        self.history = bar.history
        self.tabs.addTab(self.history, "Artifacts")
        self.compare = QCheckBox("Review recent frames in memory")
        self.compare.toggled.connect(self.compare_images)
        self.history.layout().addWidget(self.compare)
        self.pictures = QLabel()
        self.history.layout().addWidget(self.pictures)
        self.history.runs.currentIndexChanged.connect(self.compare_images)
        self.export_images = action(self.history.layout(), "Export displayed frames…", self.save_images)
        self.tabs.currentChanged.connect(self.check)
        self.message = label("Preview first. Use Stop or press Esc here to test interruption.", "warning")
        main.addWidget(self.message)
        self.cancel = action(main, "Stop  ·  Esc", self.stop, "stop")
        self.escape = QShortcut(QKeySequence("Escape"), self, context=Qt.ApplicationShortcut)
        self.escape.activated.connect(self.stop)
        self.escape.setEnabled(False)
        self.response.connect(self.received)
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.target.field.textEdited.connect(self.invalidated)
        self.last_id = None
        self.reset_actions()
        self.compare_images()
        size = self.screen().availableGeometry()
        self.resize(min(510, size.width()), min(660, size.height()))

    def showEvent(self, e):
        super().showEvent(e)
        self.escape.setEnabled(True)
        self.check()

    def closeEvent(self, e):
        self.finish("Practice closed")
        self.escape.setEnabled(False)
        self.target.hide()
        self.frames.clear()
        self.image.clear()
        self.compare_images()
        super().closeEvent(e)

    def check(self):
        provider = self.bar.vendor.currentData()
        self.online.setText(f"Ask {provider} for each step · API charges may apply"
                            if provider in ("Gemini", "NVIDIA") else "Model practice unavailable for this provider")
        self.online.setEnabled(provider in ("Gemini", "NVIDIA"))
        self.permissions.setText(
            "Capture  ·  Only the built-in sample window. No desktop access needed.\n\n"
            + (
                "Input  ·  Tested, one approval per action."
                if self.input_ready
                else "Input  ·  Disabled until you test Stop."
            )
            + f"\n\n{provider or 'Model'}  ·  "
            + ("Enabled for this session" if self.allowed() else "Off. Use Connect AI and allow images.")
            + "\n\nArtifacts  ·  "
            + ("Local, seven days" if self.history.available else "Memory only")
            + "\n\nEmergency stop  ·  Stop button or Esc while Skyfall is active. No system input is sent."
        )

    def allowed(self):
        provider = self.bar.vendor.currentData()
        model = self.bar.model.text().strip()
        return (
            provider in ("Gemini", "NVIDIA")
            and self.bar.cloud.isChecked()
            and not self.bar.controls_only.isChecked()
            and bool(gemini.MODEL.fullmatch(model) if provider == "Gemini" else model and model.isprintable())
        )

    def provider_changed(self):
        if self.online.isChecked():
            self.online.setChecked(False)
        if self.cloud_run:
            self.finish("Model provider changed · Select Preview to continue.")
        self.check()

    def reset_actions(self):
        self.step = self.binding = None
        self.generation += 1
        self.plan.setEnabled(False)
        self.approve.setEnabled(False)
        self.reject.setEnabled(False)
        self.pause.setEnabled(False)
        self.proposal.clear()
        self.scope.clear()

    def finish(self, reason):
        self.reset_actions()
        if self.run:
            self.run["stop"] = reason
            self.last_id = self.run["id"]
            self.history.record(self.run)
            self.run = None
        self.cloud_run = False
        self.message.setText(reason)
        self.check()

    def stop(self):
        self.input_ready = self.escape.isEnabled() and self.isVisible()
        self.finish("Stopped · Input cancelled. Select Preview to start again.")

    def revoke(self):
        if self.cloud_run:
            self.finish("Model access revoked")

    def invalidated(self):
        if self.run:
            self.finish("Field changed · Reset the sample before continuing.")
        self.frames.clear()
        self.image.clear()
        self.compare_images()

    def reset(self):
        self.finish("Sample reset · Select Preview.")
        self.target.field.clear()
        self.target.save.setText("Save")
        self.target.saved = False
        self.target.save.setFocus()
        self.frames.clear()
        self.image.clear()
        self.compare_images()

    def preview(self):
        if self.run:
            self.finish("Preview restarted")
        if self.target.field.text() or self.target.saved:
            self.message.setText("Choose Reset sample to clear the practice field first.")
            return
        if self.online.isChecked() and not self.allowed():
            self.message.setText(
                "In Connect AI, choose Gemini or NVIDIA and allow screenshots, or use offline practice."
            )
            return
        first_show = not self.target.isVisible()
        self.target.show()
        bounds = self.screen().availableGeometry()
        pos = self.frameGeometry().topRight() + QPoint(14, 0)
        if pos.x() + self.target.width() > bounds.right():
            pos.setX(max(bounds.left(), self.x() - self.target.width() - 14))
        self.target.move(pos)
        self.target.save.setFocus()
        self.raise_()
        self.activateWindow()
        self.cloud_run = self.online.isChecked()
        self.run = new_run(self.bar.model.text().strip() if self.cloud_run else "Offline")
        if self.cloud_run:
            self.run["provider"] = self.bar.vendor.currentData()
        self.deadline = time.monotonic() + 120
        self.focused = False
        self.frames.clear()
        self.compare_images()
        if first_show:
            # Native focus and non-client geometry settle after show(). Never
            # replace an approved frame. Wait before presenting the first one.
            self.reset_actions()
            generation = self.generation
            self.expires = self.deadline
            self.message.setText("Preparing the practice window…")
            QTimer.singleShot(
                180, lambda: self.prepare() if self.generation == generation and self.run else None
            )
        else:
            self.prepare()

    def snapshot(self):
        t = self.target
        if not t.isVisible() or t.isMinimized() or t.saved or t.field.text() or not t.field.isEnabled():
            raise RuntimeError("Sample changed")
        frame = t.grab()
        if frame.isNull():
            raise RuntimeError("No image")
        return (
            int(t.winId()),
            t.geometry().getRect(),
            t.devicePixelRatioF(),
            t.field.geometry().getRect(),
            t.focusWidget() is t.field,
            pixels(frame),
        ), frame

    def prepare(self):
        self.reset_actions()
        try:
            self.binding, frame = self.snapshot()
        except RuntimeError:
            self.finish("Capture unavailable · Check the practice window.")
            return
        self.image.setPixmap(frame)
        self.frames.append(frame)
        self.expires = self.deadline
        self.scope.setText(
            f"{self.run['provider']} · {self.run['model']} · Only the sample above, the displayed task and field focus. No audio."
            if self.cloud_run
            else "On this PC · No network, desktop capture or global mouse input."
        )
        self.plan.setText(f"Send this preview to {self.run['provider']}" if self.cloud_run else "Plan offline")
        self.plan.setEnabled(True)
        self.pause.setEnabled(True)
        self.message.setText(
            "Review the preview."
            if self.input_ready
            else "Test Stop before approving input. Then preview again."
        )

    def valid(self):
        if not self.run or not self.binding:
            return False
        if time.monotonic() >= min(self.deadline, self.expires):
            self.finish("Expired · No further input")
            return False
        if self.cloud_run and (not self.allowed() or self.run["model"] != self.bar.model.text().strip()
                               or self.run["provider"] != self.bar.vendor.currentData()):
            self.finish("Model settings changed")
            return False
        try:
            binding, _ = self.snapshot()
            matched = self.binding == binding and not self.bar.busy()
        except RuntimeError:
            matched = False
        if matched:
            return True
        self.finish("Window changed or another task started · No further input")
        return False

    def tick(self):
        if self.run and time.monotonic() >= min(self.deadline, self.expires):
            self.finish("Expired · No further input")

    def request(self):
        if self.run and self.binding is None and self.plan.isEnabled():
            self.prepare()
            return
        if not self.plan.isEnabled() or not self.valid():
            return
        self.plan.setEnabled(False)
        generation = self.generation
        if not self.cloud_run:
            base = {"target": "Practice field", "reason": "Follow the practice task"}
            if self.focused:
                step = gemini.Step(
                    **base, action="type_text", text=GREETING, expected_change="Field shows the greeting"
                )
            else:
                field = self.target.field.geometry().center()
                step = gemini.Step(
                    **base,
                    action="click",
                    expected_change="Field receives focus",
                    x=field.x() / self.target.width(),
                    y=field.y() / self.target.height(),
                )
            self.received(generation, step, "")
            return
        try:
            provider = self.run["provider"]
            key = self.bar.diagnostic_key(provider)
        except Exception:  # noqa: BLE001 -- credential errors stay local
            self.finish("Check the selected model key in Connect AI.")
            return
        model, image, focused = self.run["model"], self.binding[-1], self.focused
        rect, size = self.target.field.geometry().getRect(), (self.target.width(), self.target.height())
        event(self.run, "Share sample", "Approved", "Requested")
        self.message.setText(f"Waiting for {provider}…")

        def work():
            error, step = "", None
            try:
                step = (gemini.suggest(key, model, image, TASK, focused) if provider == "Gemini"
                        else nvidia.suggest(key, model, image, TASK, focused, rect, size))
            except Exception as exc:  # noqa: BLE001 -- do not display untrusted response text
                error = (
                    str(exc)
                    if type(exc) == RuntimeError and str(exc).startswith(("Gemini returned HTTP", "NVIDIA ", "Could not reach NVIDIA"))
                    else f"Invalid or unavailable {provider} step"
                )
            self.response.emit(generation, step, error)

        threading.Thread(target=work, daemon=True).start()

    def received(self, generation, step, error):
        if generation != self.generation or not self.valid():
            return
        if error:
            self.finish(error)
            return
        frame = self.frames[-1].copy()
        if not self.focused and step.action == "click":
            self.point = QPoint(
                round(step.x * (self.target.width() - 1)), round(step.y * (self.target.height() - 1))
            )
            if not self.target.field.geometry().contains(self.point):
                self.finish("Click outside practice field blocked")
                return
            painter = QPainter(frame)
            painter.setPen(QPen(QColor("#ff903f"), 3))
            painter.drawEllipse(self.point, 8, 8)
            painter.end()
            self.image.setPixmap(frame)
            proposal = "Click the marked point in Practice field"
        elif self.focused and step.action == "type_text" and step.text == GREETING:
            proposal = f"Type exactly “{GREETING}” in Practice field"
        else:
            self.finish("Unexpected action blocked · No input")
            return
        self.step = step
        self.expires = time.monotonic() + 30
        self.proposal.setText(f"{proposal}\nExpected · {step.expected_change}\nWhy · {step.reason}")
        self.message.setText(
            "Approve within 30 seconds." if self.input_ready else "Test Stop first, then preview again."
        )
        self.approve.setEnabled(self.input_ready)
        self.reject.setEnabled(True)

    def decline(self):
        if self.step:
            event(self.run, self.step.action, "Rejected", "No input")
            self.finish("Rejected · No input")

    def suspend(self):
        if self.run:
            self.reset_actions()
            self.expires = self.deadline
            self.message.setText("Paused · Resume with a fresh preview.")
            self.plan.setText("Resume and preview")
            self.plan.setEnabled(True)

    def commit(self):
        if not self.step or not self.input_ready or not self.valid():
            return
        step, self.step = self.step, None
        self.approve.setEnabled(False)
        field = self.target.field
        if step.action == "click":
            local = QPointF(field.mapFrom(self.target, self.point))
            field.setFocus(Qt.MouseFocusReason)
            for kind, buttons in (
                (QMouseEvent.MouseButtonPress, Qt.LeftButton),
                (QMouseEvent.MouseButtonRelease, Qt.NoButton),
            ):
                QApplication.sendEvent(
                    field,
                    QMouseEvent(
                        kind,
                        local,
                        QPointF(field.mapToGlobal(local.toPoint())),
                        Qt.LeftButton,
                        buttons,
                        Qt.NoModifier,
                    ),
                )
            self.focused = self.target.focusWidget() is field and not self.target.saved and not field.text()
            event(self.run, "click", "Approved once", "Focus passed" if self.focused else "Uncertain")
            if not self.focused:
                self.finish("Focus uncertain · Stopped")
                return
            self.prepare()
            if self.run:
                self.message.setText("Focus verified · Review the next preview.")
        elif step.action == "type_text" and self.target.focusWidget() is field:
            from PySide6.QtCore import QSignalBlocker

            with QSignalBlocker(field):
                field.insert(GREETING)
            passed = field.text() == GREETING and not self.target.saved
            event(self.run, "type_text", "Approved once", "Passed" if passed else "Failed")
            if passed:
                frame = self.target.grab()
                self.frames.append(frame)
                self.image.setPixmap(frame)
            self.finish(
                "Passed · Greeting verified once. Save untouched." if passed else "Verification failed"
            )
        else:
            self.finish("Focus lost · No input")

    def compare_images(self):
        if self.last_id and self.last_id not in self.history.entries and not self.run:
            self.frames.clear()
            self.image.clear()
        visible = bool(
            self.frames and self.compare.isChecked() and self.history.runs.currentData() == self.last_id
        )
        self.export_images.setVisible(visible)
        self.pictures.setVisible(visible)
        if not visible:
            self.pictures.clear()
            return
        from PySide6.QtGui import QPixmap

        preview = QPixmap(660, 160)
        preview.fill(Qt.transparent)
        painter = QPainter(preview)
        for x, frame in ((0, self.frames[0]), (330, self.frames[-1])):
            painter.drawPixmap(x, 0, frame)
        painter.end()
        self.pictures.setPixmap(preview.scaledToWidth(400, Qt.SmoothTransformation))

    def save_images(self):
        preview = self.pictures.pixmap()
        if preview and not preview.isNull():
            path, _ = QFileDialog.getSaveFileName(self, "Export comparison", "practice.png", "PNG (*.png)")
            if path and not preview.save(path, "PNG"):
                self.message.setText("Could not export the image.")
