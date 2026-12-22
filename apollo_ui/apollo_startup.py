"""A short, skippable, theme-aware Apollo interface reveal.

The intro is presentation only: it does not start a model, a microphone, a
speech worker, or report that any background capability has finished loading.
"""
from array import array
import math
import sys
import tempfile
import time
import wave
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QApplication, QWidget

from apollo_theme import Theme

DURATION = 4.0
LETTERS = "APOLLO"


def clamp(v):
    return min(1., max(0., v))


def ease(v):
    v = clamp(v)
    return v*v*(3-2*v)


def mix(a, b, fraction):
    return a + (b-a)*fraction


def startup_preferences(state):
    state = state if isinstance(state, dict) else {}
    return (state.get("startup_animation", True) is not False,
            state.get("startup_sound", True) is not False)


def intro_enabled(state, *, replay=False):
    state = state if isinstance(state, dict) else {}
    animation, _ = startup_preferences(state)
    return (animation or replay) and not bool(state.get("core_reduced_motion", False))


def startup_chime(path):
    """Original quiet electronic power-up sound. No recording or media download."""
    rate = 22050
    duration = 3.25
    count = round(rate * duration)
    pcm = array("h")
    for i in range(count):
        t = i/rate
        attack = ease(t/.18)
        release = ease((duration-t)/.5)
        # A low, ascending synthesised tone and six short, soft harmonic pulses.
        phase = math.tau*(86*t+21*t*t)
        signal = .14*math.sin(phase)*attack*math.exp(-t*.65)
        signal += .045*math.sin(phase*2.01)*attack*math.exp(-t*.7)
        for j, f in enumerate((220, 262, 294, 330, 392, 440)):
            d = t-(.62+j*.22)
            if 0 <= d < .42:
                env = ease(d/.025)*math.exp(-d*10)*ease((.42-d)/.08)
                signal += env*(.09*math.sin(math.tau*f*d)+.025*math.sin(math.tau*f*2*d))
        d = t-2.5
        if d >= 0:
            env = ease(d/.12)*math.exp(-d*2.8)
            signal += .065*env*(math.sin(math.tau*330*d)+.5*math.sin(math.tau*495*d))
        pcm.append(round(32767*signal*release))
    if sys.byteorder != "little":
        pcm.byteswap()
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())


class StartupSound:
    """Best-effort local audio. Missing Qt Multimedia/audio devices fail silently."""
    def __init__(self, owner, started):
        self.effect = None
        self.temp = None
        self.started = started
        self.played = False
        try:
            from PySide6.QtMultimedia import QSoundEffect
            self.sound_type = QSoundEffect
            self.temp = tempfile.TemporaryDirectory(prefix="apollo-startup-")
            path = Path(self.temp.name)/"startup.wav"
            startup_chime(path)
            self.effect = QSoundEffect(owner)
            self.effect.setVolume(.28)
            self.effect.setLoopCount(1)
            self.effect.statusChanged.connect(self._ready)
            self.effect.setSource(QUrl.fromLocalFile(str(path)))
            self._ready()
        except Exception:
            self.stop()

    def _ready(self):
        if (self.effect is not None and not self.played
                and time.monotonic()-self.started < .9
                and self.effect.status() == self.sound_type.Status.Ready):
            self.played = True
            self.effect.play()

    def stop(self):
        effect, self.effect = self.effect, None
        if effect is not None:
            try:
                effect.stop()
                effect.setSource(QUrl())
                effect.deleteLater()
            except RuntimeError:
                pass
        if self.temp is not None:
            try:
                self.temp.cleanup()
            except OSError:
                pass
            self.temp = None


def colour(theme, value, alpha=255, role="accent"):
    c = QColor(theme.color(value, role))
    c.setAlpha(round(max(0, min(255, alpha))))
    return c


def core_destination(canvas, overlay):
    """Match the live canvas' own centre and radius in overlay coordinates."""
    if canvas is None or not canvas.isVisible() or canvas.width() < 1 or canvas.height() < 1:
        return None
    w, h = canvas.width(), canvas.height()
    wallpaper = canvas.wallpaper
    if wallpaper:
        r = min(h*.34, w*.24, 300)
    elif canvas.expanded:
        r = min(h*.235, w*.26, 360)
    else:
        r = min(h*.265, w*.19, 92)
    pt = overlay.mapFromGlobal(canvas.mapToGlobal(canvas.rect().topLeft()))
    return (pt.x()+w*(.61 if wallpaper else .5), pt.y()+h/2-6, r)


def paint_intro(p, width, height, elapsed, theme, destination=None):
    """Deterministic, CPU-painted animation; also used for snapshot tests."""
    t = min(DURATION, max(0., elapsed))
    power = ease(t/.75)
    settle = ease((t-2.02)/.92)
    handoff = ease((t-2.96)/1.04)
    fade = 1-handoff
    r = min(width*.205, height*.32, 260.)
    x, y = width*.5, height*.49
    if destination:
        x = mix(x, destination[0], handoff)
        y = mix(y, destination[1], handoff)
        r = mix(r, destination[2], handoff)
    # Localised, muted flicker below 2 Hz; no full-screen strobe.
    flicker = .81+.19*math.sin(t*math.tau*.8)**2 if t < .75 else 1.
    p.setRenderHint(QPainter.Antialiasing)
    p.fillRect(QRectF(0, 0, width, height), colour(theme, "#020605", 255*fade))
    p.save()
    p.translate(x, y)
    glow = QRadialGradient(QPointF(0, 0), max(1, r*1.85))
    glow.setColorAt(0, colour(theme, "#35d578", 48*power*fade, "glow"))
    glow.setColorAt(.48, colour(theme, "#146b3b", 44*power*fade, "glow"))
    glow.setColorAt(1, colour(theme, "#07170c", 0, "glow"))
    p.setPen(Qt.NoPen)
    p.setBrush(glow)
    p.drawEllipse(QPointF(0, 0), r*1.85, r*1.85)

    # A glowing sphere gradually appears behind the mechanical rings.
    sphere = QRadialGradient(QPointF(-r*.28, -r*.36), max(1, r*1.4))
    sphere.setColorAt(0, colour(theme, "#1a5633", 220*power*fade))
    sphere.setColorAt(.68, colour(theme, "#0a4326", 160*power*fade))
    sphere.setColorAt(1, colour(theme, "#020906", 120*power*fade))
    p.setBrush(sphere)
    p.setPen(QPen(colour(theme, "#56ff94", 200*power*fade*flicker), 1.6))
    p.drawEllipse(QPointF(0, 0), r, r)
    p.setBrush(Qt.NoBrush)
    for i, scale in enumerate((1.13, 1.29, 1.44)):
        radius = r*scale
        box = QRectF(-radius, -radius, radius*2, radius*2)
        p.setPen(QPen(colour(theme, "#17432a", 180*power*fade), .8))
        p.drawEllipse(box)
        activation = ease((t-i*.13)/.68)
        p.setPen(QPen(colour(theme, "#65ff9c", (190-i*35)*activation*fade*flicker), 2-i*.4))
        direction = 1 if i != 1 else -1
        for offset, length in ((0, 80), (132, 34), (248, 48)):
            p.drawArc(box, round((offset+direction*t*(40-i*8))*16), round(length*activation*16))
    for i in range(72):
        angle = i*math.tau/72
        activation = ease((t-.12-i*.005)/.52)
        inner, outer = r*1.36, r*(1.41 if i%6 == 0 else 1.385)
        p.setPen(QPen(colour(theme, "#44845a", 180*activation*fade), 1 if i%6 == 0 else .55))
        p.drawLine(QPointF(math.cos(angle)*inner, math.sin(angle)*inner),
                   QPointF(math.cos(angle)*outer, math.sin(angle)*outer))

    # Each glyph arrives on the rotating orbit, then rolls toward the front.
    font = QFont("Segoe UI")
    font.setPixelSize(max(12, round(r*.20)))
    font.setWeight(QFont.Weight.DemiBold)
    p.setFont(font)
    for i, letter in enumerate(LETTERS):
        visible = ease((t-.57-i*.225)/.25)
        if not visible:
            continue
        angle = -math.pi*.91+i*math.pi*.164+1.25*(1-ease((t-.4)/1.65))
        orbit = r*1.12
        gx = mix(math.cos(angle)*orbit, (i-2.5)*r*.24, settle)
        gy = mix(math.sin(angle)*orbit, -r*.10, settle)
        p.save()
        p.translate(gx, gy)
        p.rotate(math.degrees(angle+math.pi/2)*(1-settle))
        p.setPen(colour(theme, "#d5ffe3", 255*visible*fade, "text"))
        p.drawText(QRectF(-r*.14, -r*.19, r*.28, r*.38), Qt.AlignCenter, letter)
        p.restore()

    # A short non-speech power-on trace becomes the real activity core.
    wave_in = ease((t-2.28)/.58)
    if wave_in:
        for side in (-1, 1):
            path = QPainterPath()
            for j in range(81):
                u = j/40-1
                profile = max(0, 1-u*u)**.8
                amplitude = r*(.025+.12*(1-settle))*profile
                yy = side*amplitude + math.sin(u*10+t*5)*r*.015*profile
                point = QPointF(u*r*.85, yy+r*.20*(1-handoff))
                if j == 0:
                    path.moveTo(point)
                else:
                    path.lineTo(point)
            for line, alpha in ((7, 25), (2, 220)):
                p.setPen(QPen(colour(theme, "#65ff9c", alpha*wave_in*fade, "wave"), line))
                p.drawPath(path)
    p.restore()
    p.setFont(QFont("Segoe UI", 10))
    p.setPen(colour(theme, "#a3cdb0", 225*fade, "text"))
    p.drawText(QRectF(0, height-45, width, 28), Qt.AlignCenter, "Esc or click to skip")


class StartupOverlay(QWidget):
    finished = Signal()

    def __init__(self, parent, theme=Theme(), target=lambda: None, *, sound=False):
        super().__init__(parent)
        self.setObjectName("apolloStartupOverlay")
        self.setStyleSheet("QWidget#apolloStartupOverlay { background: transparent; border: 0; }")
        self.setAutoFillBackground(False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Apollo startup animation")
        self.setAccessibleDescription("Press Escape or click to skip the startup animation.")
        self.theme, self.target = theme, target
        self.sound_enabled = sound
        self.audio = None
        self.started = None
        self.elapsed = 0.
        self.done = False
        self.previous_focus = QApplication.focusWidget()
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.tick)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.show()
        self.raise_()

    def set_apollo_theme(self, theme):
        self.theme = theme
        self.update()

    def begin(self):
        if self.done or self.started is not None:
            return
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.setFocus(Qt.OtherFocusReason)
        self.started = time.monotonic()
        self.timer.start()
        if self.sound_enabled:
            self.audio = StartupSound(self, self.started)

    def tick(self):
        if self.started is None or self.done:
            return
        self.elapsed = time.monotonic()-self.started
        if self.elapsed >= DURATION:
            self.finish()
        else:
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        paint_intro(p, self.width(), self.height(), self.elapsed, self.theme,
                    core_destination(self.target(), self))
        p.end()

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and not self.done:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.finish()
        event.accept()

    def mousePressEvent(self, event):
        self.finish()
        event.accept()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Resize:
            self.setGeometry(watched.rect())
            self.raise_()
        return super().eventFilter(watched, event)

    def finish(self, *, notify=True):
        if self.done:
            return
        self.done = True
        self.timer.stop()
        if self.audio is not None:
            self.audio.stop()
            self.audio = None
        if self.parentWidget():
            self.parentWidget().removeEventFilter(self)
        self.hide()
        try:
            if self.previous_focus is not None and self.previous_focus.isVisible():
                self.previous_focus.setFocus(Qt.OtherFocusReason)
        except RuntimeError:
            pass
        if notify:
            self.finished.emit()
        self.deleteLater()
