"""Disposable Qt Win32 timeline, shortcut transport and export-dialog target."""
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QVBoxLayout, QWidget


class Timeline(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint)
        self.setWindowTitle("Skyfall disposable timeline")
        self.resize(720,420)
        self.move(120,120)
        self.x=120
        self.mode="Stopped"
        self.setFocusPolicy(Qt.StrongFocus)
    def paintEvent(self,event):
        p=QPainter(self)
        p.fillRect(self.rect(),QColor("#1e2536"))
        p.setPen(Qt.white)
        for i in range(3):
            y=55+80*i
            p.fillRect(15,y,690,70,QColor("#30364b"))
            p.fillRect(self.x if i==0 else 60+i*85,y,155,66,QColor("#138988" if i==0 else "#6638b0"))
            p.drawText(20,y+36,"Track "+str(i+1))
        p.drawText(42,330,self.mode)
        p.drawText(40,385,"Ctrl M   Export media")
    def mouseMoveEvent(self,event):
        if event.buttons() & Qt.LeftButton:
            self.x=round(event.position().x())-24
            self.update()
    def mouseReleaseEvent(self,event):
        print("drag",self.x,flush=True)
    def keyPressEvent(self,event):
        if event.key()==Qt.Key_Control:return
        self.mode=event.text().upper()
        if event.key()==Qt.Key_S and event.modifiers() & Qt.ControlModifier:self.mode="Saved"
        if event.key()==Qt.Key_M and event.modifiers() & Qt.ControlModifier:
            dialog=QDialog(self)
            dialog.setWindowTitle("Export Media")
            box=QVBoxLayout(dialog)
            button=QPushButton("Save")
            button.clicked.connect(dialog.accept)
            box.addWidget(button)
            print("export",flush=True)
            self.mode="Saved" if dialog.exec() else "Cancelled"
        self.update()
        print(self.mode,flush=True)

if __name__=="__main__":
    app=QApplication(sys.argv)
    t=Timeline()
    t.show()
    import os
    print(os.getpid(),flush=True)
    app.exec()



