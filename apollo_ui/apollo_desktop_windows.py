"""Native internal Apollo application windows, not additional app instances.

The desktop owns each frame. The existing page is reparented into it and returned
to the original stack on close, so forms, running tasks and permissions survive.
"""
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtCore import QObject, QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLayout, QMenu, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

MODES = ("normal", "max", "left", "right")
KEY = re.compile(r"^(?:[A-Za-z][A-Za-z0-9_-]{0,79}|module::[A-Za-z0-9_-]{1,80})$")


class WindowLayoutStore:
    """Persist only owner-local window geometry, not application contents."""
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.values = {}
        if self.path:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                for key, value in raw.items():
                    if (KEY.fullmatch(key) and isinstance(value, list) and len(value) == 5
                            and all(type(n) in (int,float) and 0 <= n <= 1 for n in value[:4])
                            and value[2] > 0 and value[3] > 0 and value[4] in MODES):
                        self.values[key] = tuple(value)
            except (OSError, ValueError, TypeError, AttributeError):
                pass

    def save(self, key, normal, mode):
        if not KEY.fullmatch(key) or mode not in MODES:
            raise ValueError("Invalid application placement")
        if key.startswith("file_window_"):
            return
        next_values = dict(self.values, **{key: (*normal,mode)})
        if self.path:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            temp = None
            try:
                with NamedTemporaryFile(mode="w",encoding="utf-8",dir=self.path.parent,
                                        prefix=".windows-",delete=False) as handle:
                    temp = Path(handle.name)
                    json.dump(next_values,handle,indent=2)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp,self.path)
            finally:
                if temp is not None and temp.exists():
                    temp.unlink()
        self.values = next_values


class DragLabel(QLabel):
    dragged = Signal(QPoint,QPoint)
    released = Signal(QPoint)
    double_clicked = Signal()

    def __init__(self, title="", parent=None, *, resize=False):
        super().__init__(title,parent)
        self.resize_handle = resize
        self._start = self._last = None
        self._moved = False
        self.setCursor(Qt.SizeFDiagCursor if resize else Qt.SizeAllCursor)
        self.setFocusPolicy(Qt.StrongFocus if not resize else Qt.NoFocus)

    def mousePressEvent(self,event):
        if event.button() == Qt.LeftButton:
            self._start = self._last = event.globalPosition().toPoint()
            self._moved = False
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if self._last is not None and event.buttons() & Qt.LeftButton:
            now = event.globalPosition().toPoint()
            if self._moved or (now-self._start).manhattanLength() >= QApplication.startDragDistance():
                self._moved = True
                self.dragged.emit(now-self._last,now)
                self._last = now
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        if self._last is not None and event.button() == Qt.LeftButton:
            self._start = self._last = None
            if self._moved:
                self.released.emit(event.globalPosition().toPoint())
            self._moved = False
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self,event):
        if not self.resize_handle and event.button() == Qt.LeftButton:
            self._start = self._last = None
            self._moved = False
            self.double_clicked.emit()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


class DesktopAppWindow(QFrame):
    def __init__(self, manager, key, page, title, normal, mode):
        super().__init__(manager.desktop)
        self.manager, self.key, self.page = manager,key,page
        self.normal, self.mode = normal,mode
        self.title = title
        self.setObjectName("desktopAppWindow")
        self.setProperty("activeWindow",False)
        self.setAccessibleName(title+" application window")
        self.setMinimumSize(0,0)
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Ignored)
        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SetNoConstraint)
        layout.setContentsMargins(1,1,1,1)
        layout.setSpacing(0)
        self.titlebar = QFrame()
        self.titlebar.setObjectName("desktopWindowTitlebar")
        self.titlebar.setFixedHeight(42)
        top = QHBoxLayout(self.titlebar)
        top.setContentsMargins(10,0,5,0)
        top.setSpacing(3)
        self.handle = DragLabel(title)
        self.handle.setObjectName("desktopWindowTitle")
        self.handle.setToolTip(title+" · Drag to move · Double-click to maximise or restore")
        self.handle.setAccessibleName("Move "+title+" window")
        self.handle.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Expanding)
        top.addWidget(self.handle,1)
        self.min_button = self._button("−","Minimise",lambda:manager.minimise(key))
        self.max_button = self._button("□","Maximise",self.toggle_maximise)
        self.close_button = self._button("×","Close",lambda:manager.close_requested.emit(key))
        self.close_button.setObjectName("desktopWindowClose")
        for button in (self.min_button,self.max_button,self.close_button):
            top.addWidget(button)
        layout.addWidget(self.titlebar)
        self.handle.dragged.connect(self._move)
        self.handle.released.connect(self._released)
        self.handle.double_clicked.connect(self.toggle_maximise)
        self.handle.setContextMenuPolicy(Qt.CustomContextMenu)
        self.handle.customContextMenuRequested.connect(self._menu)

        # Both native scroll pages and unwrapped settings/gateway pages remain
        # usable at small window sizes without forcing the desktop to grow.
        self.wrapper = None
        if isinstance(page,QScrollArea):
            self.content = page
        else:
            self.wrapper = QScrollArea()
            self.wrapper.setObjectName("desktopWindowScroll")
            self.wrapper.setFrameShape(QFrame.NoFrame)
            self.wrapper.setWidgetResizable(True)
            self.wrapper.setWidget(page)
            self.content = self.wrapper
        self.content.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Ignored)
        self.content.setMinimumSize(0,0)
        layout.addWidget(self.content,1)
        footer = QWidget()
        footer.setObjectName("desktopWindowFooter")
        footer.setFixedHeight(16)
        row = QHBoxLayout(footer)
        row.setContentsMargins(0,0,2,0)
        row.addStretch()
        self.grip = DragLabel("◢",resize=True)
        self.grip.setObjectName("desktopWindowGrip")
        self.grip.setAccessibleName("Resize "+title+" window")
        self.grip.setToolTip("Drag to resize")
        self.grip.setFixedSize(20,16)
        row.addWidget(self.grip)
        layout.addWidget(footer)
        self.grip.dragged.connect(self._resize)
        self.grip.released.connect(lambda _:self.remember())
        self.apply_geometry()

    def _button(self,text,action,callback):
        button = QPushButton(text)
        button.setObjectName("desktopWindowControl")
        button.setFixedSize(36,32)
        button.setToolTip(action+" "+self.title)
        button.setAccessibleName(action+" "+self.title)
        button.clicked.connect(callback)
        return button

    def set_active(self, active):
        if self.property("activeWindow") == active:
            return
        self.setProperty("activeWindow",active)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def set_title(self, title):
        self.title = title
        self.handle.setText(title)
        self.handle.setToolTip(title+" · Drag to move · Double-click to maximise or restore")

    def apply_geometry(self):
        desktop = self.manager.desktop
        w,h = max(1,desktop.width()),max(1,desktop.height())
        if self.mode == "max":
            rect = QRect(0,0,w,h)
        elif self.mode in ("left","right"):
            half = w//2
            rect = QRect(0 if self.mode=="left" else half,0,half if self.mode=="left" else w-half,h)
        else:
            x,y,width,height = self.normal
            width = max(min(340,w),min(w,round(width*w)))
            height = max(min(240,h),min(h,round(height*h)))
            rect = QRect(max(0,min(w-width,round(x*w))),max(0,min(h-height,round(y*h))),width,height)
        self.setGeometry(rect)
        self.max_button.setText("❐" if self.mode != "normal" else "□")
        self.max_button.setToolTip("Restore "+self.title if self.mode != "normal" else "Maximise "+self.title)
        self.max_button.setAccessibleName(self.max_button.toolTip())
        self.grip.setVisible(self.mode=="normal")

    def remember(self):
        if self.mode=="normal":
            w,h = max(1,self.manager.desktop.width()),max(1,self.manager.desktop.height())
            self.normal = (self.x()/w,self.y()/h,min(1.,self.width()/w),min(1.,self.height()/h))
        self.manager.save(self)

    def set_mode(self,mode):
        if mode not in MODES:
            return
        if self.mode=="normal":
            self.remember()
        self.mode = mode
        self.apply_geometry()
        self.manager.save(self)
        self.manager.activate(self.key)

    def toggle_maximise(self):
        self.set_mode("normal" if self.mode!="normal" else "max")

    def _move(self,delta,global_pos):
        desktop = self.manager.desktop
        if self.mode!="normal":
            self.mode="normal"
            self.apply_geometry()
            pos = desktop.mapFromGlobal(global_pos)
            x,y = pos.x()-self.width()//2,pos.y()-20
        else:
            x,y = self.x()+delta.x(),self.y()+delta.y()
        self.move(max(0,min(desktop.width()-self.width(),x)),
                  max(0,min(desktop.height()-self.height(),y)))

    def _released(self,global_pos):
        pos = self.manager.desktop.mapFromGlobal(global_pos)
        self.remember()
        if pos.y()<12:
            self.set_mode("max")
        elif pos.x()<12:
            self.set_mode("left")
        elif pos.x()>=self.manager.desktop.width()-12:
            self.set_mode("right")

    def _resize(self,delta,_global_pos):
        if self.mode!="normal":
            return
        w,h = self.manager.desktop.width()-self.x(),self.manager.desktop.height()-self.y()
        self.resize(max(min(340,w),min(w,self.width()+delta.x())),
                    max(min(240,h),min(h,self.height()+delta.y())))

    def _menu(self,point):
        menu=QMenu(self)
        for text,mode in (("Restore","normal"),("Maximise","max"),("Snap left","left"),("Snap right","right")):
            action=menu.addAction(text)
            action.setEnabled(mode!=self.mode)
            action.triggered.connect(lambda checked=False,m=mode:self.set_mode(m))
        menu.addSeparator()
        menu.addAction("Minimise").triggered.connect(lambda:self.manager.minimise(self.key))
        menu.addAction("Close window").triggered.connect(lambda:self.manager.close_requested.emit(self.key))
        menu.exec(self.handle.mapToGlobal(point))

    def detach_page(self):
        self.layout().removeWidget(self.content)
        if self.wrapper is not None:
            return self.wrapper.takeWidget()
        self.page.hide()
        self.page.setParent(None)
        return self.page


class DesktopWindowManager(QObject):
    active_changed = Signal(str)
    close_requested = Signal(str)
    write_error = Signal(str)

    def __init__(self,desktop,stack,layout_path=None):
        super().__init__(desktop)
        self.desktop,self.stack=desktop,stack
        self.store=WindowLayoutStore(layout_path)
        self.windows={}
        self.order=[]
        self.active_key=None
        desktop.installEventFilter(self)
        app=QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def _initial(self,key):
        w,h=max(900,self.desktop.width()),max(600,self.desktop.height())
        wide=key in ("Chat","Settings","Gateway","module::file_manager") or key.startswith("file_window_")
        width=min(w,max(min(620,w),round(w*(.80 if wide else .68))))
        height=min(h,max(min(440,h),round(h*(.86 if key=='module::file_manager' else .76))))
        offset=(len(self.windows)%5)*26
        x=min(max(0,w-width),max(0,(w-width)//2+offset))
        y=min(max(0,h-height),max(0,(h-height)//2+offset))
        return (x/w,y/h,width/w,height/h),"normal"

    def open(self,key,page,title):
        if key in self.windows:
            window=self.windows[key]
            window.set_title(title)
        else:
            if self.stack.indexOf(page)>=0:
                self.stack.removeWidget(page)
            stored=self.store.values.get(key)
            normal,mode=(stored[:4],stored[4]) if stored else self._initial(key)
            window=DesktopAppWindow(self,key,page,title,normal,mode)
            self.windows[key]=window
        window.content.show()
        window.page.show()
        window.apply_geometry()
        window.show()
        self.activate(key)
        return window

    def activate(self,key):
        window=self.windows.get(key)
        if window is None or window.isHidden():
            return
        window.raise_()
        if key in self.order:
            self.order.remove(key)
        self.order.append(key)
        self._set_active(key)

    def _set_active(self,key):
        if self.active_key==key:
            return
        self.active_key=key
        for k,window in self.windows.items():
            window.set_active(k==key)
        self.active_changed.emit(key or "Apps")

    def _next(self):
        for key in reversed(self.order):
            if key in self.windows and not self.windows[key].isHidden():
                self.activate(key)
                return
        self._set_active(None)

    def minimise(self,key):
        window=self.windows.get(key)
        if window is None:
            return
        window.hide()
        if self.active_key==key:
            self._next()

    def show_desktop(self):
        for window in self.windows.values():
            window.hide()
        self._set_active(None)

    def close(self,key):
        window=self.windows.pop(key,None)
        if window is None:
            return
        self.save(window)
        window.hide()
        page=window.detach_page()
        if page is not None:
            self.stack.addWidget(page)
            page.hide()
        if key in self.order:
            self.order.remove(key)
        window.deleteLater()
        if self.active_key==key:
            self._next()

    def save(self,window):
        try:
            self.store.save(window.key,window.normal,window.mode)
        except (OSError,ValueError) as exc:
            self.write_error.emit("Could not save window layout: "+str(exc))

    def eventFilter(self,watched,event):
        if watched is self.desktop and event.type()==QEvent.Resize:
            for window in self.windows.values():
                window.apply_geometry()
        elif event.type() in (QEvent.MouseButtonPress,QEvent.FocusIn) and isinstance(watched,QWidget):
            if self.desktop.isVisible():
                child=watched
                while child is not None and isinstance(child,QWidget):
                    if isinstance(child,DesktopAppWindow):
                        if child.manager is self and child.key in self.windows and not child.isHidden():
                            self.activate(child.key)
                        break
                    child=child.parentWidget()
        return super().eventFilter(watched,event)


WINDOW_STYLE = """
QFrame#desktopAppWindow { background:#07191a; border:1px solid #17675d; border-radius:7px; }
QFrame#desktopAppWindow[activeWindow="true"] { border:1px solid #24caae; }
QFrame#desktopWindowTitlebar { background:#0a292b; border:0; }
QLabel#desktopWindowTitle { background:transparent; color:#e7fffb; font-weight:600; }
QPushButton#desktopWindowControl,QPushButton#desktopWindowClose { border:0; background:transparent; padding:0; font-size:17px; }
QPushButton#desktopWindowControl:hover { background:#0c3935; }
QPushButton#desktopWindowClose:hover { background:#813840; color:#ffffff; }
QWidget#desktopWindowFooter { background:#0a2223; }
QLabel#desktopWindowGrip { color:#9ff7e5; font-size:12px; background:transparent; }
QScrollArea#desktopWindowScroll { border:0; }
"""
