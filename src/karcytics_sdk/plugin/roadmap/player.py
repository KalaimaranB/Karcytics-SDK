"""Playing a roadmap video: its QML scene, driven by its narration, with captions.

A video is a scene that is a pure function of ``t`` (see ``karcytics_sdk.academy.videos``). The
player plays the narration and sets the scene's ``t`` from where the narration is, so pausing,
seeking and the end all follow the sound. Captions are drawn under the scene and can be hidden.

The scene comes from a module's package, so it is held to its own folder: anything it loads must
sit there (or be one of Qt's own QML modules), and it gets no network.

Sound needs QtMultimedia, which the Hub has and a module's own process may not (``can_play``).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QLibraryInfo, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QResizeEvent, QShowEvent
from PySide6.QtQml import QQmlAbstractUrlInterceptor, QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QSlider,
    QVBoxLayout,
    QWidget,
)

try:  # QtMultimedia comes with the Hub's PySide6, not with a module's PySide6-Essentials
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
except ImportError:  # pragma: no cover - depends on what is installed
    QAudioOutput = QMediaPlayer = None  # type: ignore[assignment,misc]  # no sound in this process

from ...academy.videos import Caption, Video, VideoFiles, caption_at, read_captions
from ..components import PrimaryButton, SecondaryButton
from ..plugin_theme import Colors, Fonts, theme_manager

logger = logging.getLogger(__name__)

SCENE_W, SCENE_H = 1920, 1080
TICK_MS = 33
SEEK_SLACK_MS = 1500  # a position report this close to a seek's target means it landed
WATCHED_AT = 0.95  # the share of a video that counts as watched


def can_play() -> bool:
    """Whether this process can play a video's sound (QtMultimedia is installed)."""
    return QMediaPlayer is not None


class FolderOnly(QQmlAbstractUrlInterceptor):
    """Lets a scene load only its own folder's files and Qt's own QML modules."""

    def __init__(self, folder: Path) -> None:
        super().__init__()
        self._allowed = [folder.resolve(), Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.QmlImportsPath)).resolve()]

    def allows(self, url: QUrl) -> bool:
        """Whether the scene may load ``url``."""
        if url.scheme() == "qrc":
            return True
        if not url.isLocalFile():
            return False
        path = Path(url.toLocalFile()).resolve()
        return any(path == root or root in path.parents for root in self._allowed)

    def intercept(self, url: QUrl | str, kind: QQmlAbstractUrlInterceptor.DataType) -> QUrl:
        """Qt asks before every load: an empty URL refuses it."""
        url = QUrl(url)
        if self.allows(url):
            return url
        logger.debug("A roadmap video may not load %s; refused.", url.toString())  # also Qt's own probes
        return QUrl()


def _time(seconds: float) -> str:
    whole = max(0, int(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


class VideoPlayer(QDialog):
    """A video in its own window: the scene, captions, play/pause, a seek bar and a captions switch.

    ``on_watched`` is called once, when the learner gets near the end.
    """

    def __init__(
        self,
        video: Video,
        files: VideoFiles,
        parent: QWidget | None = None,
        on_watched: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.video = video
        self.setWindowTitle(video.title)
        self.resize(1120, 720)
        self._on_watched = on_watched
        self._watched_said = False
        self._captions: list[Caption] = read_captions(files.captions)
        self._duration = 0.0
        self._anchor = 0.0  # the narration's position at the last report, in seconds
        self._pending: int | None = None  # a seek on its way, in ms
        self._since = QElapsedTimer()
        self.scene: QQuickItem | None = None
        self._build()
        self._load_scene(files)
        self._load_sound(files)
        self._tick = QTimer(self)
        self._tick.setInterval(TICK_MS)
        self._tick.timeout.connect(self._on_tick)
        theme_manager.theme_changed.connect(self.apply_styles)
        self.apply_styles()

    # ── Building ──────────────────────────────────────────────────────────

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 12)
        layout.setSpacing(8)
        self.view = QQuickWidget(self)
        self.view.setClearColor(Qt.GlobalColor.black)
        self.view.setMinimumSize(480, 270)
        layout.addWidget(self.view, 1)
        self.caption = QLabel("")
        self.caption.setWordWrap(True)
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption.setMinimumHeight(48)
        layout.addWidget(self.caption)
        controls = QHBoxLayout()
        controls.setContentsMargins(16, 0, 16, 0)
        self.play_button = PrimaryButton("▶ Play")
        self.play_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_button.clicked.connect(self.toggle)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.setPageStep(10_000)
        self.seek.sliderMoved.connect(self._show_ms)  # dragging previews; letting go seeks
        self.seek.sliderReleased.connect(lambda: self._seek_to(self.seek.value()))
        self.seek.actionTriggered.connect(lambda *_: QTimer.singleShot(0, lambda: self._seek_to(self.seek.value())))
        self.clock = QLabel("0:00 / 0:00")
        self.captions_box = QCheckBox("Captions")
        self.captions_box.setChecked(True)
        self.captions_box.toggled.connect(self.caption.setVisible)
        self.close_button = SecondaryButton("Close")
        self.close_button.clicked.connect(self.reject)
        for widget in (self.play_button, self.seek, self.clock, self.captions_box, self.close_button):
            controls.addWidget(widget, 1 if widget is self.seek else 0)
        layout.addLayout(controls)

    def _load_scene(self, files: VideoFiles) -> None:
        """Make the scene, held to its folder, and put it in the view."""
        engine = self.view.engine()
        self._guard = FolderOnly(files.scene.parent)  # kept: the engine doesn't own it
        engine.addUrlInterceptor(self._guard)
        try:
            timeline = json.loads(files.timeline.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            timeline = {}
        self._duration = float(timeline.get("duration", 0) or 0)
        component = QQmlComponent(engine, QUrl.fromLocalFile(str(files.scene)))
        made = component.createWithInitialProperties({"tl": timeline}) if component.isReady() else None
        if not isinstance(made, QQuickItem):
            errors = "; ".join(e.toString() for e in component.errors())
            logger.error("Can't load the video scene %s: %s", files.scene, errors)
            self.caption.setText("This video can't be shown.")
            return
        self._component = component
        root = self.view.quickWindow().contentItem()
        QQmlEngine.setObjectOwnership(made, QQmlEngine.ObjectOwnership.CppOwnership)
        made.setParent(root)  # owned by the view, so the engine never collects it
        made.setParentItem(root)
        self.scene = made
        self._fit()

    def _load_sound(self, files: VideoFiles) -> None:
        self.audio = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.durationChanged.connect(self._on_duration)
        self.player.positionChanged.connect(self._on_position)
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.mediaStatusChanged.connect(self._on_status)
        self.player.setSource(QUrl.fromLocalFile(str(files.audio)))

    # ── Playing ───────────────────────────────────────────────────────────

    @property
    def t(self) -> float:
        """Where the video is, in seconds: the narration's last report plus the time since."""
        if self._tick.isActive() and self._since.isValid():
            return self._anchor + min(self._since.elapsed(), 250) / 1000
        return self._anchor

    def toggle(self) -> None:
        """Play, or pause."""
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _show_ms(self, ms: int) -> None:
        self._show(ms / 1000)

    def _seek_to(self, ms: int) -> None:
        self.player.setPosition(ms)
        self._pending = None
        self._on_position(ms)
        self._pending = ms  # until the narration gets there, its old position is stale

    def _on_duration(self, ms: int) -> None:
        self.seek.setRange(0, ms)
        self._duration = self._duration or ms / 1000

    def _on_position(self, ms: int) -> None:
        if self._pending is not None:
            if abs(ms - self._pending) > SEEK_SLACK_MS:
                return  # a report from before the seek landed
            self._pending = None
        self._anchor = ms / 1000
        self._since.restart()
        if not self.seek.isSliderDown():
            self.seek.setValue(ms)
        self._show(self._anchor)
        if self._duration and self._anchor >= WATCHED_AT * self._duration:
            self._mark_watched()

    def _on_state(self, state: object) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.play_button.setText("❚❚ Pause" if playing else "▶ Play")
        if playing:
            self._since.restart()
            self._tick.start()
        else:
            self._tick.stop()

    def _on_status(self, status: object) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._mark_watched()
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self.caption.setText("This video's narration can't be played.")

    def _on_tick(self) -> None:
        self._show(self.t)

    def _show(self, t: float) -> None:
        if self.scene is not None:
            self.scene.setProperty("t", t)
        if self._captions:
            self.caption.setText(caption_at(self._captions, t))
        self.clock.setText(f"{_time(t)} / {_time(self._duration)}")

    def _mark_watched(self) -> None:
        if not self._watched_said and self._on_watched is not None:
            self._watched_said = True
            self._on_watched(self.video.id)

    # ── Window ────────────────────────────────────────────────────────────

    def _fit(self) -> None:
        """Scale the scene to the view, centred, keeping its shape."""
        if self.scene is None:
            return
        w, h = self.view.width(), self.view.height()
        scale = min(w / SCENE_W, h / SCENE_H)
        self.scene.setTransformOrigin(QQuickItem.TransformOrigin.TopLeft)
        self.scene.setScale(scale)
        self.scene.setPosition(QPointF((w - SCENE_W * scale) / 2, (h - SCENE_H * scale) / 2))

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Keep the scene fitted."""
        super().resizeEvent(event)
        QTimer.singleShot(0, self._fit)

    def showEvent(self, event: QShowEvent) -> None:
        """Fit, then start playing."""
        super().showEvent(event)
        QTimer.singleShot(0, self._fit)
        QTimer.singleShot(150, self.player.play)

    def done(self, result: int) -> None:
        """Stop the sound when the window closes."""
        self.player.stop()
        self._tick.stop()
        super().done(result)

    def apply_styles(self) -> None:
        """Follow the theme."""
        theme_manager.apply_style(self, f"QDialog {{ background: {Colors.BG_DARKEST}; }}")
        theme_manager.apply_style(
            self.caption, f"color: {Colors.FG_PRIMARY}; font-size: {Fonts.SIZE_NORMAL + 2}pt; padding: 0 40px;"
        )
        theme_manager.apply_style(self.clock, f"color: {Colors.FG_SECONDARY};")
        theme_manager.apply_style(self.captions_box, f"color: {Colors.FG_SECONDARY};")
