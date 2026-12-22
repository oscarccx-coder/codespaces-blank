"""Responsive hosts for Apollo forms.

Keep a viewport smaller than the form without forcing the form's controls
below their natural minimum sizes. Qt handles width-dependent label wrapping,
scrollbars, focus navigation and DPI scaling; no global font shrinking.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy, QLayout, QLabel


def wrap_long_labels(widget):
    """Make explanatory text wrap rather than widen the entire window."""
    for label in widget.findChildren(QLabel):
        text = label.text()
        pixmap = label.pixmap()
        if (len(text) >= 56 and not label.wordWrap()
                and label.maximumHeight() >= 16777215
                and label.textFormat() != Qt.RichText
                and not text.lstrip().startswith("<")
                and (pixmap is None or pixmap.isNull())):
            label.setWordWrap(True)


def scroll_page(widget, name="apolloPageScrollHost"):
    wrap_long_labels(widget)
    if isinstance(widget, QScrollArea):
        return widget
    layout = widget.layout()
    if layout is not None:
        # Propagate changes after dynamic content or font changes as well as
        # the initial size. Do not freeze the size from an early size hint.
        layout.setSizeConstraint(QLayout.SetMinimumSize)
    host = QScrollArea()
    host.setObjectName(name)
    host.setFrameShape(QFrame.NoFrame)
    host.setWidgetResizable(True)
    host.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    host.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    host.setWidget(widget)
    return host
