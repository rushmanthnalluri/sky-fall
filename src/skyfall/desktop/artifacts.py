"""Local, text-only practice timeline. No screenshots, field values or model messages on disk."""

import json
import os
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


def folder():
    return Path(os.environ["LOCALAPPDATA"]) / "Skyfall" / "practice"


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_run(model, task="Practice greeting"):
    return {
        "id": uuid.uuid4().hex,
        "started": now(),
        "task": task,
        "model": model,
        "steps": [],
        "stop": "Pending",
    }


def event(run, action, decision, result):
    # A proposal, its approval and its verification describe one action.
    if run["steps"] and run["steps"][-1]["verification"] == "Pending":
        pending = run["steps"][-1]
        if pending["action"] == action and decision != "Proposed":
            if decision != "Executed" or pending["decision"] == "Proposed":
                pending["decision"] = decision
            pending["verification"] = result
            return
        pending["verification"] = "Superseded"
    run["steps"].append({"time": now(), "action": action, "decision": decision, "verification": result})


def finish_run(run, outcome):
    run["stop"] = outcome
    if run["steps"] and run["steps"][-1]["verification"] == "Pending":
        run["steps"][-1]["verification"] = outcome


def markdown(run):
    rows = ["# " + run["task"], "", run["started"], run["model"], ""]
    rows += [
        "- " + " · ".join(step[k] for k in ("time", "action", "decision", "verification"))
        for step in run["steps"]
    ]
    return "\n".join([*rows, "", run["stop"], ""])


class Artifacts(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        self.info = QLabel("Local records expire after seven days. Images stay in memory.")
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.runs = QComboBox()
        self.runs.setAccessibleName("Skyfall runs")
        layout.addWidget(self.runs)
        self.format = QComboBox()
        self.format.addItems(["Timeline", "JSON", "Markdown"])
        layout.addWidget(self.format)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        layout.addWidget(self.preview)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.export = QPushButton("Export preview…")
        self.export.clicked.connect(self.save)
        row.addWidget(self.export)
        for title, all_runs in (("Delete run", False), ("Clear history", True)):
            button = QPushButton(title)
            button.clicked.connect(lambda _, all_runs=all_runs: self.remove(all_runs))
            row.addWidget(button)
        self.entries = {}
        self.available = False
        self.runs.currentIndexChanged.connect(self.refresh)
        self.format.currentIndexChanged.connect(self.refresh)
        self.load()

    def load(self):
        try:
            folder().mkdir(parents=True, exist_ok=True)
            self.available = True
            for path in sorted(folder().glob("*.json"), key=lambda p: p.stat().st_mtime):
                if len(path.stem) != 32 or not path.stem.isalnum() or path.is_symlink():
                    continue
                if time.time() - path.stat().st_mtime > 604800:
                    path.unlink()
                    continue
                if path.stat().st_size > 65536:
                    continue
                try:
                    run = json.loads(path.read_text(encoding="utf-8"))
                    if run["id"] == path.stem and type(run["steps"]) is list:
                        markdown(run)
                        self.entries[path.stem] = run
                except (ValueError, KeyError, TypeError, RecursionError):
                    continue
        except OSError:
            self.unavailable()
        self.rebuild()

    def unavailable(self):
        self.available = False
        self.info.setText("Storage unavailable. New records stay in memory until you close the app.")

    def record(self, run):
        key = run["id"]
        self.entries[key] = run
        if self.available:
            try:
                with (folder() / (key + ".json")).open("x", encoding="utf-8") as file:
                    json.dump(run, file)
            except OSError:
                self.unavailable()
        self.rebuild()

    def rebuild(self):
        self.runs.clear()
        for key, run in reversed(self.entries.items()):
            self.runs.addItem(f"{run['started'][:19]}  ·  {run['task']}", key)
        self.refresh()

    def refresh(self):
        run = self.entries.get(self.runs.currentData())
        self.export.setEnabled(bool(run) and self.format.currentIndex() > 0)
        if not run:
            self.preview.setPlainText("Complete a task or practice run to see its timeline.")
        elif self.format.currentIndex() == 1:
            self.preview.setPlainText(json.dumps(run, indent=2))
        elif self.format.currentIndex() == 2:
            self.preview.setPlainText(markdown(run))
        else:
            self.preview.setPlainText(markdown(run).replace("# ", "").replace("- ", ""))

    def save(self):
        ext = "json" if self.format.currentIndex() == 1 else "md"
        content = self.preview.toPlainText()
        path, _ = QFileDialog.getSaveFileName(
            self, "Export displayed record", f"practice.{ext}", f"Record (*.{ext})"
        )
        if path:
            try:
                Path(path).write_text(content, encoding="utf-8")
            except OSError:
                self.info.setText("Could not write this file. Choose another location.")

    def remove(self, all_runs):
        selected = self.runs.currentData()
        if not selected:
            return
        question = "Delete all Skyfall run records?" if all_runs else "Delete this run record?"
        if (
            QMessageBox.question(
                self, "Practice history", question, QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            != QMessageBox.Yes
        ):
            return
        for key in list(self.entries) if all_runs else [selected]:
            try:
                (folder() / (key + ".json")).unlink(missing_ok=True)
                del self.entries[key]
            except OSError:
                self.info.setText("Could not remove a record. Check folder permissions.")
        self.rebuild()
