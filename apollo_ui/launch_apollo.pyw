"""Windows desktop entry point: show the splash before importing the app."""
from pathlib import Path
import os
import sys
import tempfile
import traceback

BASE_DIR = Path(__file__).resolve().parent


def launch_log():
    for directory in (BASE_DIR / "storage" / "logs", Path(tempfile.gettempdir()) / "Apollo"):
        try:
            directory.mkdir(parents=True, exist_ok=True)
            return (directory / "apollo_launch.log").open("a", encoding="utf-8", buffering=1)
        except OSError:
            pass
    return None


def show_failure(app, splash, log):
    if splash is not None:
        splash.close()
    message = ("Apollo could not start. Run Setup/01_INSTALL_APOLLO.bat to repair "
               "the private Python environment if needed.")
    if log is not None:
        message += "\n\nStartup log: " + log.name
    if app is not None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.critical(None, "Apollo startup", message)
    elif os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "Apollo startup", 0x10)
    elif sys.stderr is not None:
        print(message, file=sys.stderr)


def launch():
    log = launch_log()
    # pythonw has no console streams; preserve diagnostics for imports/workers.
    if log is not None:
        if sys.stdout is None:
            sys.stdout = log
        if sys.stderr is None:
            sys.stderr = log
    app = splash = None
    try:
        os.chdir(BASE_DIR)
        if str(BASE_DIR) not in sys.path:
            sys.path.insert(0, str(BASE_DIR))
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QApplication
        from apollo_splash import ApolloSplash
        app = QApplication(sys.argv)
        app.setApplicationName("Apollo")
        app.setStyle("Fusion")
        splash = ApolloSplash(BASE_DIR, QApplication.screenAt(QCursor.pos()))
        splash.show()
        splash.stage("Loading interface and local modules…")
        from apollo_startup_audio import startup_sound_folder
        try:
            startup_sound_folder(BASE_DIR).mkdir(parents=True, exist_ok=True)
        except OSError:
            # An inaccessible optional sound folder must not block Apollo.
            pass
        import main
        main.main(app=app, splash=splash)
    except Exception:
        if log is not None:
            traceback.print_exc(file=log)
        elif sys.stderr is not None:
            traceback.print_exc()
        show_failure(app, splash, log)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(launch())
