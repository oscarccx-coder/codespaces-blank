"""Real Qt desktop app windows, page identity and arrangement tests."""
import ast
import importlib.util
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock
import unittest

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtCore import Qt,QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QWidget,QStackedWidget,QVBoxLayout,QLineEdit,QLabel,QPushButton,QScrollArea,QTreeWidget,QTextEdit,QHeaderView
from apollo_desktop import DesktopPage,DESKTOP_STYLE
from apollo_desktop_windows import DesktopWindowManager,WindowLayoutStore,WINDOW_STYLE
from apollo_ui_layout import scroll_page


def method(name,**scope):
    path=Path(__file__).resolve().parents[1]/"main.py"
    cls=next(n for n in ast.parse(path.read_text(encoding="utf-8")).body
             if isinstance(n,ast.ClassDef) and n.name=="ApolloWindow")
    fn=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name==name)
    exec(compile(ast.Module(body=[fn],type_ignores=[]),str(path),"exec"),scope)
    return scope[name]


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def workspace(self,path=None):
        stack=QStackedWidget()
        self.addCleanup(stack.close)
        desktop=DesktopPage(lambda _:False)
        stack.addWidget(desktop)
        stack.resize(1200,800)
        stack.setStyleSheet(DESKTOP_STYLE+WINDOW_STYLE)
        stack.show()
        manager=DesktopWindowManager(desktop,stack,path)
        manager.close_requested.connect(manager.close)
        self.app.processEvents()
        return stack,desktop,manager

    def page(self,stack,scroll=False):
        body=QWidget()
        layout=QVBoxLayout(body)
        layout.addWidget(QLabel("Existing application"))
        edit=QLineEdit("Draft survives")
        layout.addWidget(edit)
        layout.addWidget(QPushButton("Existing action"))
        layout.addStretch()
        page=scroll_page(body) if scroll else body
        stack.addWidget(page)
        return page,edit

    def test_multiple_real_pages_reopen_minimise_close_preserve_draft(self):
        stack,desktop,manager=self.workspace()
        files,entry=self.page(stack,True)
        chat,draft=self.page(stack)
        first=manager.open("module::file_manager",files,"Apollo File Manager")
        second=manager.open("Chat",chat,"Apollo Chat")
        self.app.processEvents()
        self.assertTrue(first.isVisible())
        self.assertTrue(second.isVisible())
        self.assertEqual(manager.active_key,"Chat")
        self.assertIs(stack.currentWidget(),desktop)
        self.assertIs(first.page,files)
        self.assertIs(second.page,chat)
        self.assertLess(first.width(),desktop.width())
        entry.setText("File draft")
        draft.setText("Chat draft")
        manager.minimise("Chat")
        self.assertTrue(second.isHidden())
        self.assertEqual(manager.active_key,"module::file_manager")
        self.assertIs(manager.open("Chat",chat,"Apollo Chat"),second)
        self.assertEqual(draft.text(),"Chat draft")
        second.close_button.click()
        self.assertNotIn("Chat",manager.windows)
        self.assertGreaterEqual(stack.indexOf(chat),0)
        self.assertEqual(draft.text(),"Chat draft")
        reopened=manager.open("Chat",chat,"Apollo Chat")
        self.assertIs(reopened.page,chat)
        self.assertEqual(draft.text(),"Chat draft")
        self.assertEqual(entry.text(),"File draft")
        manager.show_desktop()
        self.assertTrue(all(w.isHidden() for w in manager.windows.values()))
        self.assertIsNone(manager.active_key)
        self.assertIs(manager.open("module::file_manager",files,"Apollo File Manager"),first)

    def test_drag_resize_snap_restore_and_saved_geometry(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/"windows.json"
            stack,desktop,manager=self.workspace(path)
            page,entry=self.page(stack,True)
            window=manager.open("module::file_manager",page,"Files")
            self.app.processEvents()
            initial=window.pos()
            c=window.handle.rect().center()
            QTest.mousePress(window.handle,Qt.LeftButton,pos=c)
            QTest.mouseMove(window.handle,c+QPoint(-70,-35),delay=30)
            QTest.mouseRelease(window.handle,Qt.LeftButton,pos=window.handle.rect().center())
            self.assertNotEqual(initial,window.pos())
            oldsize=window.size()
            c=window.grip.rect().center()
            QTest.mousePress(window.grip,Qt.LeftButton,pos=c)
            QTest.mouseMove(window.grip,c+QPoint(-90,-65),delay=30)
            QTest.mouseRelease(window.grip,Qt.LeftButton,pos=window.grip.rect().center())
            self.assertNotEqual(oldsize,window.size())
            normal=window.geometry()
            saved=WindowLayoutStore(path).values["module::file_manager"]
            self.assertEqual(saved[-1],"normal")
            window.max_button.click()
            self.assertEqual(window.geometry(),desktop.rect())
            window.max_button.click()
            self.assertEqual(window.geometry(),normal)
            window.set_mode("left")
            self.assertEqual(window.width(),desktop.width()//2)
            window.set_mode("right")
            self.assertEqual(window.x(),desktop.width()//2)
            window.set_mode("normal")
            self.assertEqual(window.geometry(),normal)
            manager.close("module::file_manager")
            self.assertIs(manager.open("module::file_manager",page,"Files").page,page)
            self.assertEqual(manager.windows["module::file_manager"].geometry(),normal)
            stack.resize(900,600)
            self.app.processEvents()
            self.assertTrue(desktop.rect().contains(manager.windows["module::file_manager"].geometry()))

    def test_focus_raises_window_and_close_selects_next(self):
        stack,desktop,manager=self.workspace()
        a,ae=self.page(stack)
        b,be=self.page(stack)
        first=manager.open("Chat",a,"Chat")
        second=manager.open("Settings",b,"Settings")
        self.app.processEvents()
        QTest.mouseClick(first.handle,Qt.LeftButton,pos=first.handle.rect().center())
        self.assertEqual(manager.active_key,"Chat")
        self.assertTrue(first.property("activeWindow"))
        self.assertFalse(second.property("activeWindow"))
        first.close_button.click()
        self.assertEqual(manager.active_key,"Settings")

    def test_real_file_manager_in_internal_window(self):
        path=Path(__file__).resolve().parents[1]/"modules"/"file_manager"/"module.py"
        spec=importlib.util.spec_from_file_location("apollo_window_test_files",path)
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with TemporaryDirectory() as directory:
            file_manager=module.Module({"base_dir":directory})
            Path(directory,"workspace","Lab Notes.md").write_text("Example laboratory notes",encoding="utf-8")
            stack,desktop,manager=self.workspace()
            stack.resize(1600,900)
            full_style=next(ast.literal_eval(n.value) for n in
                ast.parse((Path(__file__).resolve().parents[1]/"main.py").read_text(encoding="utf-8")).body
                if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="APP_STYLE" for t in n.targets))
            stack.setStyleSheet(full_style+DESKTOP_STYLE+WINDOW_STYLE)
            body=file_manager.build_classic_ui()
            page=scroll_page(body)
            stack.addWidget(page)
            window=manager.open("module::file_manager",page,"File Manager")
            self.app.processEvents()
            trees=body.findChildren(QTreeWidget)
            self.assertEqual(len(trees),2)
            tree,item=next((tree,tree.topLevelItem(i)) for tree in trees
                           for i in range(tree.topLevelItemCount()) if tree.topLevelItem(i).text(0)=="Lab Notes.md")
            self.assertEqual(tree.header().sectionResizeMode(0),QHeaderView.Stretch)
            tree.itemDoubleClicked.emit(item,0)
            editor=body.findChild(QTextEdit)
            self.assertEqual(editor.toPlainText(),"Example laboratory notes")
            manager.minimise("module::file_manager")
            self.assertIs(manager.open("module::file_manager",page,"File Manager"),window)
            manager.close("module::file_manager")
            self.assertIs(manager.open("module::file_manager",page,"File Manager").page,page)
            self.assertEqual(editor.toPlainText(),"Example laboratory notes")
            self.assertEqual(Path(directory,"workspace","Lab Notes.md").read_text(encoding="utf-8"),"Example laboratory notes")

    def test_actual_main_switching_maintains_desktop_and_current_view(self):
        stack,desktop,manager=self.workspace()
        files,_=self.page(stack,True)
        speak,_=self.page(stack)
        owner=SimpleNamespace(stack=stack,desktop_page=desktop,desktop_windows=manager,
            pages={"Apps":desktop,"module::file_manager":files,"Speak":speak},
            sidebar_state=SimpleNamespace(display_label=lambda key,default:default),
            sidebar_default_labels={"module::file_manager":"Files"},
            _set_foreground_page=Mock(),_apply_desktop_fullscreen=Mock(),
            isFullScreen=lambda:False,_set_speak_fullscreen=Mock())
        current=method("_current_page_key")
        owner._current_page_key=lambda:current(owner)
        switch=method("switch_page")
        switch(owner,"module::file_manager")
        self.assertIs(stack.currentWidget(),desktop)
        self.assertEqual(current(owner),"module::file_manager")
        self.assertIs(manager.windows["module::file_manager"].page,files)
        switch(owner,"Speak")
        self.assertIs(stack.currentWidget(),speak)
        self.assertEqual(current(owner),"Speak")
        switch(owner,"module::file_manager")
        self.assertEqual(len(manager.windows),1)
        switch(owner,"Apps")
        self.assertEqual(current(owner),"Apps")
        self.assertTrue(manager.windows["module::file_manager"].isHidden())


if __name__=="__main__":
    unittest.main()
