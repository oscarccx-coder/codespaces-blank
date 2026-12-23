"""Host the original offline NeuroMap HTML in an Apollo desktop app.

The WebEngine profile is private to NeuroMap. No credentials or Apollo model
API are exposed to the page. External reference links are opened in the user's
browser only after a user gesture. The same source works without WebEngine.
"""
import hashlib
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QPushButton, QVBoxLayout, QWidget

_PROFILES = {}


def allowed_local(url, source):
    try:
        return url.isLocalFile() and Path(url.toLocalFile()).resolve() == source.resolve()
    except (OSError, ValueError, RuntimeError):
        return False


def external_url_allowed(url):
    return url.scheme().lower() == "https" and bool(url.host()) and not url.userInfo()


def build_neuromap(base, source, parent=None):
    base, source = Path(base).resolve(), Path(source).resolve()
    root = QWidget(parent)
    layout = QVBoxLayout(root)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    if not source.is_file() or not source.is_relative_to(base):
        layout.addWidget(QLabel("NeuroMap source was not found. Reinstall the Apollo code update."))
        return root

    try:
        from PySide6.QtWebEngineCore import (
            QWebEnginePage, QWebEngineProfile, QWebEngineSettings, QWebEngineUrlRequestInterceptor,
        )
        from PySide6.QtWebEngineWidgets import QWebEngineView
    except ImportError:
        label = QLabel("Qt WebEngine is unavailable. NeuroMap can still open offline in your system browser.")
        label.setWordWrap(True)
        layout.addWidget(label)
        button = QPushButton("Open NeuroMap in browser")
        button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(source))))
        layout.addWidget(button)
        layout.addStretch()
        return root

    class OfflineInterceptor(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, request):
            url = request.requestUrl()
            scheme = url.scheme().lower()
            if scheme == "file":
                request.block(not allowed_local(url, source))
            elif scheme not in ("about", "data", "blob", "qrc"):
                request.block(True)

    class OfflinePage(QWebEnginePage):
        def acceptNavigationRequest(self, url, kind, main_frame):
            if not main_frame:
                return False
            if allowed_local(url, source) or url.toString() == "about:blank":
                return True
            if external_url_allowed(url) and kind == QWebEnginePage.NavigationTypeLinkClicked:
                QDesktopServices.openUrl(url)
            return False

    # Keep one profile per Apollo installation across cached windows and module
    # reloads. Qt requires the profile to outlive all of its web pages.
    key = str(base)
    if key not in _PROFILES:
        storage = base / "storage" / "neuromap"
        storage.mkdir(parents=True, exist_ok=True)
        if not storage.resolve().is_relative_to(base) or storage.is_symlink():
            raise PermissionError("NeuroMap storage must remain inside Apollo's private data directory.")
        for child in (storage / "web", storage / "cache"):
            if child.is_symlink() or not child.resolve().is_relative_to(storage.resolve()):
                raise PermissionError("NeuroMap profile cannot use redirected storage.")
        profile = QWebEngineProfile("ApolloNeuroMap-" + hashlib.sha256(key.encode()).hexdigest()[:12],
                                    QApplication.instance())
        profile.setPersistentStoragePath(str(storage / "web"))
        profile.setCachePath(str(storage / "cache"))
        profile.setHttpCacheType(QWebEngineProfile.NoCache)
        profile.setPersistentCookiesPolicy(QWebEngineProfile.NoPersistentCookies)
        interceptor = OfflineInterceptor(profile)
        profile.setUrlRequestInterceptor(interceptor)

        def download(request):
            # Only the app's explicit JSON export action may download.
            if request.url().scheme() != "blob" or request.downloadFileName() != "neuromap-profile.json":
                request.cancel()
                return
            filename, _ = QFileDialog.getSaveFileName(QApplication.activeWindow(),
                "Export NeuroMap profile", "neuromap-profile.json", "JSON files (*.json)")
            if not filename:
                request.cancel()
                return
            target = Path(filename)
            request.setDownloadDirectory(str(target.parent))
            request.setDownloadFileName(target.name)
            request.accept()

        profile.downloadRequested.connect(download)
        _PROFILES[key] = (profile, interceptor)

    profile, _ = _PROFILES[key]
    web = QWebEngineView(root)
    page = OfflinePage(profile, web)
    web.setPage(page)
    settings = page.settings()
    settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, False)
    settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, False)
    settings.setAttribute(QWebEngineSettings.LocalStorageEnabled, True)
    settings.setAttribute(QWebEngineSettings.JavascriptCanOpenWindows, True)
    settings.setAttribute(QWebEngineSettings.PluginsEnabled, False)

    def new_window(request):
        url = request.requestedUrl()
        if request.isUserInitiated() and external_url_allowed(url):
            QDesktopServices.openUrl(url)

    page.newWindowRequested.connect(new_window)
    web.setObjectName("neuroMapWeb")
    web.setMinimumHeight(460)
    layout.addWidget(web, 1)
    web.setUrl(QUrl.fromLocalFile(str(source)))
    return root
