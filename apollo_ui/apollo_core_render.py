"""Shared Apollo core renderer: identical geometry for live and startup views."""
from dataclasses import dataclass
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen, QRadialGradient

GREEN = "#65ff9c"


@dataclass(frozen=True)
class CoreMotion:
    phase: float = 0.
    elapsed: float = 0.
    ring_angle: float = 0.
    level: float = 0.
    state: str = "idle"
    reduced_motion: bool = False


def paint_core(p, theme, x, y, r, motion=CoreMotion(), *, power=1., detail=1.):
    """Draw the halo, orbit, globe, and signal at one coherent position.

    At power=detail=1, this is the original live-core rendering. Startup can
    reveal the same components in stages without inventing a second sphere.
    """
    if r <= 0:
        return
    def c(value, channel="accent"):
        return QColor(theme.color(value, channel))

    def rgba(red, green, blue, alpha, channel="accent"):
        return QColor(*theme.rgb(red, green, blue, channel), alpha)

    def circle(radius, color, width=1):
        p.setPen(QPen(c(color), width))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0, 0), radius, radius)

    t, elapsed, state = motion.phase, motion.elapsed, motion.state
    speaking = state == "speaking"
    breath = .5 + .5 * math.sin(elapsed * math.tau / 5.6)
    voice_level = motion.level if speaking else 0.0
    energy = .06 + .10 * breath + .65 * voice_level
    p.save()
    p.translate(x, y)
    inherited_opacity = p.opacity()
    p.setOpacity(inherited_opacity * power)
    halo_r = r * (1.82 + .18 * breath)
    halo = QRadialGradient(QPointF(0, 0), halo_r)
    halo.setColorAt(0, rgba(39, 255, 120, 22 + int(20 * breath), "glow"))
    halo.setColorAt(.5, rgba(37, 255, 123, 12 + int(16 * breath + voice_level * 25), "glow"))
    halo.setColorAt(1, rgba(0, 0, 0, 0))
    p.setPen(Qt.NoPen); p.setBrush(halo)
    p.drawEllipse(QPointF(0, 0), halo_r, halo_r)

    for radius in (1.18, 1.38, 1.57):
        circle(r * radius, "#17432a", .8)
    for i in range(72):
        angle = i * math.tau / 72
        inner, outer = r * 1.45, r * (1.51 if i % 6 == 0 else 1.48)
        p.setPen(QPen(c("#44845a"), 1 if i % 6 == 0 else .5))
        p.drawLine(QPointF(math.cos(angle) * inner, math.sin(angle) * inner),
                   QPointF(math.cos(angle) * outer, math.sin(angle) * outer))
    for ring, direction in ((1.2, 1), (1.38, -1)):
        p.setPen(QPen(c(GREEN), 2 if ring == 1.2 else 1.1))
        for offset, length in ((0, 62), (125, 24), (224, 42)):
            angle = (motion.ring_angle * direction + offset) % 360
            p.drawArc(QRectF(-r * ring, -r * ring, r * ring * 2, r * ring * 2), int(angle * 16), length * 16)

    if state == "listening":
        for offset in (0, .5):
            progress = (t * .8 + offset) % 1
            p.setPen(QPen(rgba(101, 255, 156, int((1 - progress) * 100)), 1))
            radius = r * (1.05 + progress * .7)
            p.drawEllipse(QPointF(0, 0), radius, radius)

    # During startup alone, reveal the interior after the outer rings.
    p.setOpacity(inherited_opacity * power * detail)
    sphere_r = r * (.975 + .05 * breath + .025 * voice_level)
    sphere = QRadialGradient(QPointF(-r * .3, -r * .35), r * 1.5)
    sphere.setColorAt(0, c("#1a5633"))
    sphere.setColorAt(.5, c("#062519"))
    sphere.setColorAt(.72, c("#0a4326"))
    sphere.setColorAt(1, c("#020906"))
    p.setBrush(sphere); p.setPen(QPen(c("#56ff94"), 1.4))
    p.drawEllipse(QPointF(0, 0), sphere_r, sphere_r)
    p.save()
    clip = QPainterPath(); clip.addEllipse(QPointF(0, 0), sphere_r, sphere_r)
    p.setClipPath(clip, Qt.IntersectClip)
    # Rotating spherical filaments, projected directly into 2D.
    for band in range(9):
        latitude = -.95 + band * .235
        path = QPainterPath()
        for j in range(85):
            longitude = j / 84 * math.tau
            tilt = latitude + .19 * math.sin(longitude * 2 + t * 2 + band * .4)
            tilt = max(-.99, min(.99, tilt))
            rr = math.sqrt(1 - tilt * tilt)
            x = math.cos(longitude + t * .6) * rr * sphere_r
            z = math.sin(longitude + t * .6) * rr
            y = (tilt * .87 + z * .36) * sphere_r
            if j == 0: path.moveTo(x, y)
            else: path.lineTo(x, y)
        p.setPen(QPen(rgba(95, 255, 151, 40 + band * 8 + int(energy * 45)), .8))
        p.drawPath(path)
    # Opposing energy waves open like abstract lips. Measured silence closes
    # them; this is an amplitude response, not a phoneme/viseme prediction.
    for side in (-1, 1):
        path = QPainterPath()
        for j in range(110):
            u = j / 109 * 2 - 1
            x = u * sphere_r * .9
            profile = max(0, 1 - u * u) ** .7
            opening = sphere_r * (.014 + .34 * voice_level)
            shape = .86 + .12 * math.cos(u * math.tau) if side < 0 else 1.1
            ripple = math.sin(u * 8 + elapsed * 15) * sphere_r * .022 * voice_level * profile
            resting_wave = math.sin(u * 3 + t * .5) * sphere_r * .018 * profile
            y = side * opening * profile * shape + ripple + resting_wave
            if j == 0: path.moveTo(x, y)
            else: path.lineTo(x, y)
        for width, alpha in ((14, 12), (7, 25), (3, 65), (1.5, 225)):
            p.setPen(QPen(rgba(105, 255, 160, alpha, "wave"), width)); p.drawPath(path)
    for i in range(58):
        a = i * 2.39996 + t * .3
        distance = math.sqrt((i + .5) / 58) * sphere_r * .94
        p.setPen(Qt.NoPen); p.setBrush(rgba(176, 255, 203, 65 + i % 4 * 25))
        p.drawEllipse(QPointF(math.cos(a) * distance, math.sin(a) * distance), .8, .8)
    p.restore()
    circle(sphere_r + 3, "#277f45", .7)

    # A restrained signal trace below the globe. It animates only for voice.
    p.setPen(QPen(c(GREEN, "wave"), 1.4))
    for i in range(35):
        x = (i - 17) * 3.5
        height = 1.2
        if speaking and not motion.reduced_motion:
            height += voice_level * 22 * (.3 + .7 * abs(math.sin(i * 1.7 + elapsed * 18))) * (1 - abs(i - 17) / 20)
        p.drawLine(QPointF(x, r * 1.72 - height), QPointF(x, r * 1.72 + height))
    p.restore()
