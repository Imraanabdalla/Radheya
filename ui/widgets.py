"""Small building blocks of the desktop window."""

from __future__ import annotations

import hashlib
import threading
from typing import Callable

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QLineEdit, QTableWidget, QTableWidgetItem

from utils.logger import get_logger

log = get_logger("ui")


class Bridge(QObject):
    """Brings assistant events and finished background work into the GUI thread."""
    event = Signal(str, dict)
    _finished = Signal(object)

    def __init__(self):
        super().__init__()
        self._finished.connect(self._call)

    @Slot(object)
    def _call(self, fn):
        fn()

    def run(self, work: Callable, done: Callable | None = None) -> None:
        """Do `work` in the background, then call `done(result)` in the GUI thread."""
        def job():
            try:
                result = work()
            except Exception as e:  # noqa: BLE001
                log.exception("Background work failed")
                result = e
            if done:
                try:
                    self._finished.emit(lambda: done(result))
                except RuntimeError:            # the window was closed meanwhile
                    pass
        threading.Thread(target=job, name="ui-work", daemon=True).start()


class SingleInstance(QObject):
    """One window per data folder: starting the app again brings the open window to the front.
    Two copies would both listen to the microphone and both read every reminder aloud."""
    activated = Signal()

    def __init__(self, data_folder: str):
        super().__init__()
        self._name = "radheya-" + hashlib.sha256(data_folder.lower().encode()).hexdigest()[:16]
        self._server: QLocalServer | None = None

    def is_first(self) -> bool:
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        if socket.waitForConnected(500):
            socket.disconnectFromServer()
            return False
        QLocalServer.removeServer(self._name)       # left behind by a crash
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.UserAccessOption)
        self._server.newConnection.connect(self._someone_called)
        if not self._server.listen(self._name):
            log.warning("Single-instance check is off: %s", self._server.errorString())
        return True

    def _someone_called(self):
        while (socket := self._server.nextPendingConnection()) is not None:
            socket.disconnected.connect(socket.deleteLater)
        self.activated.emit()


def app_icon(color: str = "#7c5cff") -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.NoPen)
    p.drawEllipse(4, 4, 56, 56)
    p.setBrush(QColor("white"))
    for i, h in enumerate((14, 26, 36, 26, 14)):
        p.drawRoundedRect(15 + i * 7, 32 - h // 2, 4, h, 2, 2)
    p.end()
    return QIcon(pm)


class PromptEdit(QLineEdit):
    """Line edit with ↑/↓ history of previously typed commands."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.history: list[str] = []
        self._pos = 0

    def remember(self, text: str):
        if text and (not self.history or self.history[-1] != text):
            self.history.append(text)
        self._pos = len(self.history)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Up and self.history:
            self._pos = max(0, self._pos - 1)
            self.setText(self.history[self._pos])
        elif e.key() == Qt.Key_Down and self.history:
            self._pos = min(len(self.history), self._pos + 1)
            self.setText(self.history[self._pos] if self._pos < len(self.history) else "")
        else:
            super().keyPressEvent(e)


def make_table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setAlternatingRowColors(True)
    t.horizontalHeader().setStretchLastSection(True)
    t.setShowGrid(False)
    return t


def fill_table(t: QTableWidget, rows: list[list], ids: list | None = None):
    """Show the rows. `ids` are kept with them (see selected_id), and the selection survives."""
    selected = selected_id(t)
    t.setRowCount(0)
    t.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            item = QTableWidgetItem("" if value is None else str(value))
            if j == 0 and ids:
                item.setData(Qt.UserRole, ids[i])
            t.setItem(i, j, item)
    t.resizeColumnsToContents()
    if t.columnCount() > 1:
        t.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
    if ids and selected in ids:
        t.selectRow(ids.index(selected))


def selected_id(t: QTableWidget):
    item = t.item(t.currentRow(), 0) if t.currentRow() >= 0 else None
    return item.data(Qt.UserRole) if item else None
