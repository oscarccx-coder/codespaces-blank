"""Single-flight background read-only UI probes, independent of chat workers."""
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot


class _ProbeSignals(QObject):
    finished = Signal(object, object, object)


class _ProbeTask(QRunnable):
    def __init__(self, key, call):
        super().__init__()
        self.key, self.call = key, call
        self.signals = _ProbeSignals()

    @Slot()
    def run(self):
        value = error = None
        try:
            value = self.call()
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        self.signals.finished.emit(self.key, value, error)


class UiProbe(QObject):
    """Never queue a second request while one is outstanding.

    Callables must do read-only, bounded work and never touch widgets. Results
    arrive on the owning GUI thread. The key allows rejecting stale replies.
    """
    result = Signal(object, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.running = False
        self.closed = False

    def start(self, key, call):
        if self.running or self.closed:
            return False
        self.running = True
        task = _ProbeTask(key, call)
        task.signals.finished.connect(self._finished, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(task)
        return True

    @Slot(object, object, object)
    def _finished(self, key, value, error):
        self.running = False
        if not self.closed:
            self.result.emit(key, value, error)

    def stop(self):
        # A bounded request may finish after the window closes. Ignore results;
        # no worker owns a QWidget or prevents the window from closing.
        self.closed = True


class VisiblePoll(QObject):
    """A presentation timer that is active only while its widget is visible.

    Use for display refreshes only, never to pause actual background missions,
    voice training, microphone management, or other durable work.
    """
    def __init__(self, widget, milliseconds, callback):
        from PySide6.QtCore import QTimer
        super().__init__(widget)
        self.widget, self.callback = widget, callback
        self.timer = QTimer(self)
        self.timer.setInterval(milliseconds)
        self.timer.timeout.connect(self._tick)
        widget.installEventFilter(self)
        if widget.isVisible():
            self.timer.start()

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent, QTimer
        if obj is self.widget:
            if event.type() == QEvent.Show:
                self.timer.start()
                QTimer.singleShot(0, self._tick)
            elif event.type() == QEvent.Hide:
                self.timer.stop()
        return False

    @Slot()
    def _tick(self):
        if self.widget.isVisible() and not self.widget.window().isMinimized():
            self.callback()
