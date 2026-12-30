"""A short, skippable, theme-aware Apollo interface reveal.

The intro is presentation only: it does not start a model, a microphone, a
speech worker, or report that any background capability has finished loading.
"""
from array import array
from dataclasses import dataclass
import math
import sys
import tempfile
import time
import wave
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from apollo_theme import Theme
from apollo_startup_audio import available_custom_sound
from apollo_core_render import CoreMotion, paint_core

DURATION = 4.4
REVEAL_START = 3.45
CHIME_DURATION = 3.95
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
    duration = CHIME_DURATION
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
            d = t-(.52+j*.22)
            if 0 <= d < .42:
                env = ease(d/.025)*math.exp(-d*10)*ease((.42-d)/.08)
                signal += env*(.09*math.sin(math.tau*f*d)+.025*math.sin(math.tau*f*2*d))
        d = t-3.02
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
            path = available_custom_sound()
            if path is None:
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
    """Get the exact live renderer's centre and radius in overlay coordinates."""
    if canvas is None or not canvas.isVisible() or canvas.width() < 1 or canvas.height() < 1:
        return None
    x, y, r = canvas.core_geometry()
    pt = overlay.mapFromGlobal(canvas.mapToGlobal(canvas.rect().topLeft()))
    return (pt.x()+x, pt.y()+y, r)


@dataclass(frozen=True)
class Handoff:
    geometry: tuple
    rect: QRectF
    motion: CoreMotion
    galaxy: QPixmap
    opacity: float
    wallpaper: bool


def live_handoff(canvas, overlay):
    geometry = core_destination(canvas, overlay)
    if geometry is None:
        return None
    pt = overlay.mapFromGlobal(canvas.mapToGlobal(canvas.rect().topLeft()))
    effect = canvas.graphicsEffect()
    opacity = effect.opacity() if effect is not None and hasattr(effect, "opacity") else 1.
    return Handoff(geometry, QRectF(pt.x(), pt.y(), canvas.width(), canvas.height()),
                   canvas.core_motion(), canvas._galaxy(), opacity, canvas.wallpaper)


def orbit_glyph(index, t):
    """Roll clockwise around a fixed-radius orbit. The leading glyph leaves first."""
    arrival = ease((t-.52-index*.22)/.33)
    depart = ease((t-2.12-(len(LETTERS)-1-index)*.075)/.72)
    angle = -math.pi*.84+index*math.pi*.136-.38*(1-arrival)+1.20*depart
    return angle, arrival*(1-depart)


def wordmark_path(letter):
    """Original, chamfered instrument lettering; no downloaded/system font."""
    strokes = {
        "A": (((-.49,.50),(-.13,-.50),(.13,-.50),(.49,.50)), ((-.35,.12),(.35,.12))),
        "P": (((-.44,.50),(-.44,-.50),(.26,-.50),(.46,-.30),(.46,-.07),(.26,.12),(-.44,.12)),),
        "O": (((-.27,-.50),(.27,-.50),(.48,-.29),(.48,.29),(.27,.50),(-.27,.50),(-.48,.29),(-.48,-.29),(-.27,-.50)),),
        "L": (((-.44,-.50),(-.44,.50),(.46,.50)),),
    }
    path = QPainterPath()
    for stroke in strokes[letter]:
        path.moveTo(*stroke[0])
        for point in stroke[1:]:
            path.lineTo(*point)
    return path


WORDMARK = {letter: wordmark_path(letter) for letter in set(LETTERS)}


def draw_wordmark(p, x, y, r, t, theme):
    size = max(10., r*.17)
    orbit = r*1.17
    for index, letter in enumerate(LETTERS):
        angle, visible = orbit_glyph(index, t)
        if visible <= 0:
            continue
        p.save()
        p.translate(x+math.cos(angle)*orbit, y+math.sin(angle)*orbit)
        p.rotate(math.degrees(angle+math.pi/2))
        p.scale(size, size)
        p.setBrush(Qt.NoBrush)
        for width, alpha in ((.19, 16), (.115, 44), (.061, 255)):
            pen = QPen(colour(theme, "#d5ffe3", visible*alpha, "text"), width)
            pen.setCapStyle(Qt.FlatCap)
            pen.setJoinStyle(Qt.BevelJoin)
            p.setPen(pen)
            p.drawPath(WORDMARK[letter])
        p.restore()


def handoff_pose(width, height, t, destination=None):
    """Finish all translation, resizing and motion matching BEFORE revealing apps."""
    glide = ease((t-2.48)/(REVEAL_START-2.48))
    geometry = (width*.5, height*.48, min(width*.205, height*.285, 260.))
    motion = CoreMotion(t*.42, t, t*17, 0., "idle")
    if destination is None:
        return geometry, motion, glide
    target = destination.geometry if isinstance(destination, Handoff) else destination
    geometry = tuple(mix(a,b,glide) for a,b in zip(geometry,target))
    if isinstance(destination, Handoff):
        real = destination.motion
        # Match the actual renderer's phase and ring angle, not an imitation.
        if glide >= 1.:
            motion = real
        else:
            delta = (real.ring_angle-motion.ring_angle+180.)%360.-180.
            motion = CoreMotion(mix(motion.phase, real.phase, glide),
                                mix(motion.elapsed, real.elapsed, glide),
                                motion.ring_angle+delta*glide, real.level*glide,
                                real.state if glide > 0 else "idle", False)
    return geometry, motion, glide


class FrameBuffers:
    """Reuse two device-pixel-aware buffers for the short sequence."""
    def __init__(self):
        self.key = None
        self.plate = self.art = None

    def ensure(self, width, height, dpr):
        key = (width, height, dpr)
        if key != self.key:
            self.key = key
            self.plate = QPixmap(max(1, round(width*dpr)), max(1, round(height*dpr)))
            self.art = QPixmap(self.plate.size())
            self.plate.setDevicePixelRatio(dpr)
            self.art.setDevicePixelRatio(dpr)


def paint_intro(p, width, height, elapsed, theme, destination=None, buffers=None):
    """The real core powers up, aligns, then the complete plate gently dissolves."""
    t = min(DURATION, max(0., elapsed))
    reveal = ease((t-REVEAL_START)/(DURATION-REVEAL_START))
    if reveal >= 1 or width <= 0 or height <= 0:
        return
    (x,y,r), motion, glide = handoff_pose(width,height,t,destination)
    power = ease(t/.78)
    # Gentle local power fluctuations, not a full-screen flash.
    power *= 1.-.24*(1-ease(t/.78))*(.5+.5*math.cos(t*math.tau*1.6))
    detail = ease((t-.42)/1.25)

    buffers = buffers or FrameBuffers()
    buffers.ensure(width,height,p.device().devicePixelRatioF())
    plate, art = buffers.plate, buffers.art
    art.fill(Qt.transparent)
    a = QPainter(art)
    a.setRenderHint(QPainter.Antialiasing)
    opacity = 1.
    backdrop = colour(theme, "#020605")
    if isinstance(destination, Handoff):
        # Glide the clip bounds to the live viewport, particularly important for
        # the small Chat core. Reproduce its cached galaxy and wallpaper opacity.
        dest = destination.rect
        a.setClipRect(QRectF(mix(0.,dest.x(),glide),mix(0.,dest.y(),glide),
                            mix(width,dest.width(),glide),mix(height,dest.height(),glide)))
        if glide > 0:
            a.save()
            a.setOpacity(glide)
            a.drawPixmap(dest.topLeft(), destination.galaxy)
            a.restore()
        opacity = mix(1., destination.opacity, glide)
        if destination.wallpaper:
            target_bg = colour(theme, "#061617")
            backdrop = QColor(round(mix(backdrop.red(),target_bg.red(),glide)),
                              round(mix(backdrop.green(),target_bg.green(),glide)),
                              round(mix(backdrop.blue(),target_bg.blue(),glide)))
    paint_core(a, theme, x,y,r,motion,power=power,detail=detail)
    a.end()

    plate.fill(backdrop)
    q = QPainter(plate)
    q.setRenderHint(QPainter.Antialiasing)
    q.setOpacity(opacity)
    q.drawPixmap(0,0,art)
    q.setOpacity(1.)
    # Every glyph has left the orbit before the live UI is revealed.
    draw_wordmark(q,x,y,r,t,theme)
    q.setFont(QFont("Segoe UI", 10))
    q.setPen(colour(theme, "#a3cdb0", 190*(1-glide), "text"))
    q.drawText(QRectF(16,height-40,width-32,26), Qt.AlignRight|Qt.AlignVCenter, "Esc or click to skip")
    q.end()

    # Composite the whole plate once. Per-primitive fades create double rings,
    # brightness jumps and letters that visibly bleed over the desktop widgets.
    p.save()
    p.setOpacity(p.opacity()*(1-reveal))
    p.drawPixmap(0,0,plate)
    p.restore()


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
        self.buffers = FrameBuffers()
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
                    live_handoff(self.target(), self), self.buffers)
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

