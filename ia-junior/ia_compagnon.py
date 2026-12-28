#!/usr/bin/env python3
"""
IA Junior Compagnon — Petit avatar flottant façon « Trombi » (PyQt6 + Ollama).
Réutilise toutes les barrières de sécurité écrites en dur de ia_junior.py :
- Modèle verrouillé : gemma4:e4b (impossible d'accéder à dolphin3)
- Zéro accès libre aux fichiers locaux ni aux infos système
- Recherche web DuckDuckGo SafeSearch STRICT + blocage domaines/pubs
- Filtre parental déterministe + journal parental local
- Aide visuelle sur clic explicite (« 📸 Aide-moi à l'écran » via portail Ubuntu Wayland)
- Déchargement automatique de la RAM à la fermeture (keep_alive=0)
"""

import base64
import io
import math
import os
import random
import sys
import urllib.parse
from pathlib import Path

from PIL import Image
from PyQt6.QtCore import QPoint, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
    QTextCharFormat,
    QTextCursor,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

# Réutilise le moteur sécurisé d'IA Junior
APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import ia_junior as jr  # noqa: E402

COMPANION_SYSTEM_PROMPT = (
    jr.HARDCODED_SYSTEM_PROMPT
    + "\nMODE COMPAGNON BUREAU :\n"
    "Tu es un petit robot compagnon posé sur le bureau de l'ordinateur. "
    "Tes réponses sont COURTES, chaleureuses et faciles à lire dans une petite bulle (3 à 6 lignes max "
    "sauf si on te demande plus). "
    "Quand l'enfant te montre une capture d'écran, décris brièvement ce que tu vois et indique "
    "clairement étape par étape où cliquer (ex: 'en haut à droite', 'le bouton vert...')."
)

ICON_PATH = APP_DIR / "ia_junior_icon.png"


# ===========================================================================
# 1. CAPTURE D'ÉCRAN SÉCURISÉE VIA LE PORTAIL UBUNTU (Wayland + X11)
# ===========================================================================

class ScreenshotWorker(QThread):
    done_sig = pyqtSignal(str, str)  # (b64_jpeg, error_msg)

    def run(self) -> None:
        try:
            import dbus
            from gi.repository import GLib
            import dbus.mainloop.glib

            dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
            bus = dbus.SessionBus()
            portal = bus.get_object(
                "org.freedesktop.portal.Desktop",
                "/org/freedesktop/portal/desktop",
            )
            iface = dbus.Interface(portal, "org.freedesktop.portal.Screenshot")

            token = f"ia_junior_{os.getpid()}"
            result: dict = {"uri": None, "response": None}
            loop = GLib.MainLoop()

            def on_response(response, results):
                result["response"] = int(response)
                if "uri" in results:
                    result["uri"] = str(results["uri"])
                loop.quit()

            req_path = str(iface.Screenshot("", {"interactive": True, "handle_token": token}))
            bus.add_signal_receiver(
                on_response,
                signal_name="Response",
                dbus_interface="org.freedesktop.portal.Request",
                path=req_path,
            )

            GLib.timeout_add_seconds(30, loop.quit)
            loop.run()

            if result["response"] != 0 or not result["uri"]:
                self.done_sig.emit("", "Capture annulée.")
                return

            parsed = urllib.parse.urlparse(result["uri"])
            img_path = Path(urllib.parse.unquote(parsed.path))
            if not img_path.exists():
                self.done_sig.emit("", "Fichier de capture introuvable.")
                return

            with Image.open(img_path) as im:
                im = im.convert("RGB")
                im.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=84)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")

            # Nettoyage du fichier temporaire si dans /tmp ou ~/Pictures/Screenshot*
            try:
                if str(img_path).startswith("/tmp"):
                    img_path.unlink(missing_ok=True)
            except OSError:
                pass

            self.done_sig.emit(b64, "")
        except Exception as exc:
            self.done_sig.emit("", str(exc))


# ===========================================================================
# 2. BULLE DE DIALOGUE COMPACTE
# ===========================================================================

class MiniInput(QPlainTextEdit):
    submit = pyqtSignal()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.submit.emit()
            return
        super().keyPressEvent(event)


class BubbleWindow(QWidget):
    request_screenshot = pyqtSignal()
    request_quit = pyqtSignal()
    request_open_main = pyqtSignal()

    def __init__(self, avatar: "AvatarWindow", shared_messages: list[dict] | None = None) -> None:
        super().__init__()
        self.avatar = avatar
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(355, 430)

        self.messages: list[dict] = (
            shared_messages
            if shared_messages is not None
            else [{"role": "system", "content": COMPANION_SYSTEM_PROMPT}]
        )
        self.worker: jr.JuniorWorker | None = None
        self.shot_worker: ScreenshotWorker | None = None
        self._autoscroll = True

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)

        card = QFrame()
        card.setObjectName("bubbleCard")
        outer.addWidget(card)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        # En-tête
        hdr = QHBoxLayout()
        title = QLabel("🤖 IA Junior Compagnon")
        title.setStyleSheet("font-weight: bold; font-size: 13px; color: #1e293b; border: none;")
        hdr.addWidget(title)
        hdr.addStretch()

        open_main_btn = QPushButton("🗖")
        open_main_btn.setFixedSize(24, 24)
        open_main_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_main_btn.setToolTip("Ouvrir la grande fenêtre IA Junior")
        open_main_btn.setObjectName("miniIconBtn")
        open_main_btn.clicked.connect(self.request_open_main.emit)
        hdr.addWidget(open_main_btn)

        hide_btn = QPushButton("—")
        hide_btn.setFixedSize(24, 24)
        hide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        hide_btn.setToolTip("Cacher la bulle")
        hide_btn.setObjectName("miniIconBtn")
        hide_btn.clicked.connect(self.hide)
        hdr.addWidget(hide_btn)

        quit_btn = QPushButton("✕")
        quit_btn.setFixedSize(24, 24)
        quit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        quit_btn.setToolTip("Quitter le compagnon (libère la RAM)")
        quit_btn.setObjectName("miniCloseBtn")
        quit_btn.clicked.connect(self.request_quit.emit)
        hdr.addWidget(quit_btn)
        layout.addLayout(hdr)

        # Bandeau de statut compact
        self.status_lbl = QLabel("⏳ Réveil du robot…")
        self.status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_lbl.setStyleSheet(
            "background: #fef3c7; color: #92400e; border-radius: 8px; "
            "padding: 3px 8px; font-size: 11px; font-weight: bold; border: none;"
        )
        layout.addWidget(self.status_lbl)

        # Zone de chat
        self.chat = QTextEdit()
        self.chat.setObjectName("miniChat")
        self.chat.setReadOnly(True)
        self._sb = self.chat.verticalScrollBar()
        self._sb.valueChanged.connect(
            lambda v: setattr(self, "_autoscroll", v >= (self._sb.maximum() - 14))
        )
        layout.addWidget(self.chat, 1)

        # Barre d'actions rapides
        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.shot_btn = QPushButton("📸 Aide-moi à l’écran")
        self.shot_btn.setObjectName("shotBtn")
        self.shot_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shot_btn.clicked.connect(self._on_screenshot_click)
        actions.addWidget(self.shot_btn, 1)

        reset_btn = QPushButton("↺")
        reset_btn.setFixedWidth(30)
        reset_btn.setToolTip("Nouvelle discussion")
        reset_btn.setObjectName("miniIconBtn")
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.clicked.connect(self._reset)
        actions.addWidget(reset_btn)
        layout.addLayout(actions)

        # Zone de saisie
        in_row = QHBoxLayout()
        in_row.setSpacing(6)
        self.input_box = MiniInput()
        self.input_box.setObjectName("miniInput")
        self.input_box.setPlaceholderText("Pose ta question…")
        self.input_box.setFixedHeight(52)
        self.input_box.submit.connect(self._send)
        in_row.addWidget(self.input_box, 1)

        self.send_btn = QPushButton("OK")
        self.send_btn.setObjectName("sendBtn")
        self.send_btn.setFixedSize(46, 52)
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.clicked.connect(self._on_send_or_stop)
        in_row.addWidget(self.send_btn)
        layout.addLayout(in_row)

        self.setStyleSheet(
            """
            QFrame#bubbleCard {
                background: #ffffff;
                border: 2px solid #6366f1;
                border-radius: 18px;
            }
            QTextEdit#miniChat {
                background: #f8fafc;
                color: #1e293b;
                border: 1px solid #dbe4f0;
                border-radius: 10px;
                padding: 8px;
                font-size: 12px;
            }
            QPlainTextEdit#miniInput {
                background: #f8fafc;
                color: #0f172a;
                border: 1px solid #cbd5e1;
                border-radius: 10px;
                padding: 5px 8px;
                font-size: 12px;
            }
            QPushButton#shotBtn {
                background: #e0e7ff;
                color: #3730a3;
                border: 1px solid #818cf8;
                border-radius: 10px;
                padding: 5px 10px;
                font-size: 11px;
                font-weight: bold;
            }
            QPushButton#shotBtn:hover { background: #c7d2fe; }
            QPushButton#sendBtn {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 #6366f1, stop:1 #0d9488);
                color: #ffffff;
                border: none;
                border-radius: 10px;
                font-size: 12px;
                font-weight: bold;
            }
            QPushButton#stopBtn {
                background: #ef4444;
                color: #ffffff;
                border: none;
                border-radius: 10px;
                font-size: 11px;
                font-weight: bold;
            }
            QPushButton#miniIconBtn {
                background: #f1f5f9;
                color: #475569;
                border: 1px solid #cbd5e1;
                border-radius: 8px;
                font-weight: bold;
            }
            QPushButton#miniCloseBtn {
                background: #fee2e2;
                color: #b91c1c;
                border: 1px solid #fca5a5;
                border-radius: 8px;
                font-weight: bold;
            }
            """
        )

        self._welcome()

    def _welcome(self) -> None:
        self._append("Salut ! Clique sur 📸 si tu veux que je t’aide à voir où cliquer sur ton écran, ou pose-moi une question.\n", "#475569")

    def _reset(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        self.messages = [{"role": "system", "content": COMPANION_SYSTEM_PROMPT}]
        self.chat.clear()
        self._autoscroll = True
        self._welcome()

    def _append(self, text: str, color: str, bold: bool = False, italic: bool = False) -> None:
        cur = QTextCursor(self.chat.document())
        cur.movePosition(QTextCursor.MoveOperation.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        font = QFont("Sans Serif", 10)
        font.setBold(bold)
        font.setItalic(italic)
        fmt.setFont(font)
        stick = self._autoscroll
        cur.insertText(text, fmt)
        if stick:
            self._sb.setValue(self._sb.maximum())

    def set_status(self, phase: str, text: str) -> None:
        styles = {
            "boot": ("#fef3c7", "#92400e", "⏳"),
            "think": ("#e0e7ff", "#3730a3", "🧠"),
            "web": ("#e0f2fe", "#0369a1", "🌐"),
            "write": ("#f0fdf4", "#166534", "✍️"),
            "idle": ("#dcfce7", "#166534", "🟢"),
            "error": ("#fee2e2", "#991b1b", "⚠️"),
        }
        bg, fg, icon = styles.get(phase, styles["idle"])
        self.status_lbl.setText(f"{icon} {text}")
        self.status_lbl.setStyleSheet(
            f"background: {bg}; color: {fg}; border-radius: 8px; "
            f"padding: 3px 8px; font-size: 11px; font-weight: bold; border: none;"
        )
        self.avatar.set_phase(phase)

    def _on_screenshot_click(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        self.show()
        self.set_status("boot", "Choisis l’écran ou la fenêtre…")
        self.shot_btn.setEnabled(False)
        self.shot_worker = ScreenshotWorker()
        self.shot_worker.done_sig.connect(self._on_screenshot_ready)
        self.shot_worker.start()

    def _on_screenshot_ready(self, b64: str, err: str) -> None:
        self.shot_btn.setEnabled(True)
        if err or not b64:
            self.set_status("idle", "Prêt à t’aider !")
            if err and err != "Capture annulée.":
                # Fallback : choisir une image manuellement
                self._append(f"\n⚠️ Capture portail : {err}\n", "#b45309", italic=True)
                path_str, _ = QFileDialog.getOpenFileName(
                    self, "Ou choisis une capture d'écran", str(Path.home()), "Images (*.png *.jpg *.jpeg *.webp)"
                )
                if path_str:
                    try:
                        _, name, _, img_b64 = jr._load_attachment(Path(path_str))
                        if img_b64:
                            self._send_with_image(img_b64, name)
                    except Exception:
                        pass
            return
        self._send_with_image(b64, "capture d’écran")

    def _send_with_image(self, b64: str, label: str) -> None:
        q = self.input_box.toPlainText().strip() or (
            "Regarde cette capture d'écran et explique-moi simplement ce que je vois "
            "et où je peux cliquer pour avancer."
        )
        self.input_box.clear()
        self._append(f"\n📸 [{label}]\n", "#0284c7", italic=True)
        self._append(f"Toi : {q}\n", "#0f766e", bold=True)
        jr._log_parent("COMPANION_USER", f"[{label}] {q}")

        if jr._is_blocked_text(q):
            self._append(f"\n🤖 {jr.REFUSAL_MESSAGE}\n", "#b45309")
            return

        self.messages.append({"role": "user", "content": q, "images": [b64]})
        self._start_worker()

    def _on_send_or_stop(self) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.set_status("boot", "Arrêt en cours…")
        else:
            self._send()

    def _send(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        text = self.input_box.toPlainText().strip()
        if not text:
            return
        self.input_box.clear()
        self._autoscroll = True
        self._append(f"\nToi : {text}\n", "#0f766e", bold=True)
        jr._log_parent("COMPANION_USER", text)

        if jr._is_blocked_text(text):
            self._append(f"\n🤖 {jr.REFUSAL_MESSAGE}\n", "#b45309")
            jr._log_parent("COMPANION_BLOCKED", jr.REFUSAL_MESSAGE)
            return

        self.messages.append({"role": "user", "content": text})
        self._start_worker()

    def _start_worker(self) -> None:
        self.send_btn.setText("Stop")
        self.send_btn.setObjectName("stopBtn")
        self.send_btn.style().polish(self.send_btn)

        self.worker = jr.JuniorWorker(self.messages, show_thinking=False)
        self.worker.status_sig.connect(self.set_status)
        self.worker.tool_sig.connect(
            lambda q: self._append(f"🌐 Recherche : « {q} »\n", "#0284c7", italic=True)
        )
        self.worker.answer_start.connect(
            lambda: self._append("🤖 ", "#4f46e5", bold=True)
        )
        self.worker.answer_chunk.connect(
            lambda s: self._append(s, "#1e293b")
        )
        self.worker.error_sig.connect(
            lambda err: self._append(f"\n⚠️ {err}\n", "#dc2626", bold=True)
        )
        self.worker.finished_turn.connect(self._on_done)
        self.worker.start()

    def _on_done(self, final_text: str) -> None:
        self._append("\n", "#1e293b")
        if final_text:
            jr._log_parent("COMPANION_IA", final_text)
        self.send_btn.setText("OK")
        self.send_btn.setObjectName("sendBtn")
        self.send_btn.style().polish(self.send_btn)
        self.input_box.setFocus()


# ===========================================================================
# 3. AVATAR FLOTTANT FAÇON « TROMBI »
# ===========================================================================

class AvatarWindow(QWidget):
    """Petit robot animé qui marche et se balade en bas de l'écran (style Shimeji/Trombi)."""

    def __init__(self, main_window=None, shared_messages: list[dict] | None = None, start_warmup: bool = True) -> None:
        super().__init__()
        self.main_window = main_window
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(104, 128)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        self._phase = "boot"
        self._time = 0.0
        self._walk_phase = 0.0
        self._facing = -1  # -1 = gauche, 1 = droite
        self._walking = False
        self._target_x: int | None = None
        self._idle_countdown = 2.0
        self._blink_timer = 3.2
        self._blinking = False
        self._roam_enabled = True
        self._drag_offset: QPoint | None = None
        self._drag_moved = False

        self.bubble = BubbleWindow(self, shared_messages=shared_messages)
        self.bubble.request_quit.connect(self._quit_app)
        self.bubble.request_open_main.connect(self._open_main_window)

        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - self.width() - 40, screen.bottom() - self.height() - 6)

        # Animation fluide (~30 FPS)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

        # Préchauffage du modèle au lancement (uniquement si lancé seul)
        self.warmup = None
        if start_warmup:
            self.warmup = jr.WarmupWorker()
            self.warmup.ready_sig.connect(self._on_warmup)
            self.warmup.start()

    def _open_main_window(self) -> None:
        if self.main_window is not None:
            self.main_window._return_from_companion()
        else:
            self.toggle_bubble()

    def set_phase(self, phase: str) -> None:
        self._phase = phase
        if phase in ("think", "web", "write"):
            self._walking = False
            self._target_x = None
        self.update()

    def _on_warmup(self, ok: bool, msg: str) -> None:
        if ok:
            self.bubble.set_status("idle", "Prêt à t’aider !")
        else:
            self.bubble.set_status("error", msg)

    def _tick(self) -> None:
        dt = 0.033
        self._time += dt

        # Clignement naturel des yeux
        self._blink_timer -= dt
        if self._blink_timer <= 0:
            if self._blinking:
                self._blinking = False
                self._blink_timer = random.uniform(2.6, 5.2)
            else:
                self._blinking = True
                self._blink_timer = 0.14

        # Déplacement autonome (s'arrête si bulle ouverte, drag ou réflexion)
        can_roam = (
            self._roam_enabled
            and not self.bubble.isVisible()
            and self._drag_offset is None
            and self._phase in ("idle", "boot")
        )
        if can_roam:
            screen = QApplication.primaryScreen().availableGeometry()
            ground_y = screen.bottom() - self.height() - 6
            if self._walking and self._target_x is not None:
                dx = self._target_x - self.x()
                step = 2.2
                if abs(dx) <= step:
                    self.move(self._target_x, ground_y)
                    self._walking = False
                    self._target_x = None
                    self._idle_countdown = random.uniform(2.5, 6.0)
                else:
                    direction = 1 if dx > 0 else -1
                    self._facing = direction
                    self.move(self.x() + int(direction * step), ground_y)
                    self._walk_phase += dt * 9.5
            else:
                self._idle_countdown -= dt
                if self._idle_countdown <= 0:
                    min_x = screen.left() + 40
                    max_x = screen.right() - self.width() - 40
                    if max_x > min_x:
                        self._target_x = random.randint(min_x, max_x)
                        if abs(self._target_x - self.x()) > 40:
                            self._walking = True
                            self._facing = 1 if self._target_x > self.x() else -1
                        else:
                            self._idle_countdown = random.uniform(2.0, 4.0)
        else:
            self._walking = False

        self.update()

    def _position_bubble(self) -> None:
        screen = QApplication.primaryScreen().availableGeometry()
        bw, bh = self.bubble.width(), self.bubble.height()
        bx = self.x() - bw - 8
        if bx < screen.left() + 8:
            bx = self.x() + self.width() + 8
        by = max(screen.top() + 8, min(screen.bottom() - bh - 8, self.y() + self.height() - bh))
        self.bubble.move(bx, by)

    def toggle_bubble(self) -> None:
        if self.bubble.isVisible():
            self.bubble.hide()
            self._idle_countdown = 2.5
        else:
            self._walking = False
            self._target_x = None
            self._position_bubble()
            self.bubble.show()
            self.bubble.raise_()
            self.bubble.input_box.setFocus()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.pos()
            self._drag_moved = False
            self._walking = False
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif event.button() == Qt.MouseButton.RightButton:
            menu = QMenu(self)
            menu.setStyleSheet(
                "QMenu { background: #ffffff; color: #1e293b; border: 1px solid #cbd5e1; padding: 4px; } "
                "QMenu::item:selected { background: #e0e7ff; color: #3730a3; }"
            )
            a1 = menu.addAction("💬 Ouvrir / Fermer la bulle")
            a2 = menu.addAction("📸 Aide-moi à l’écran")
            a_main = menu.addAction("🗖 Ouvrir la grande fenêtre") if self.main_window is not None else None
            roam_label = "⏸ Rester posé ici" if self._roam_enabled else "🚶 Se balader sur l’écran"
            a_roam = menu.addAction(roam_label)
            menu.addSeparator()
            a3 = menu.addAction("✕ Quitter (libérer la RAM)")
            chosen = menu.exec(event.globalPosition().toPoint())
            if chosen == a1:
                self.toggle_bubble()
            elif chosen == a2:
                if not self.bubble.isVisible():
                    self.toggle_bubble()
                self.bubble._on_screenshot_click()
            elif a_main is not None and chosen == a_main:
                self._open_main_window()
            elif chosen == a_roam:
                self._roam_enabled = not self._roam_enabled
                self._walking = False
                self._idle_countdown = 1.0
            elif chosen == a3:
                self._quit_app()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None:
            new_pos = event.globalPosition().toPoint() - self._drag_offset
            if (new_pos - self.pos()).manhattanLength() > 3:
                self._drag_moved = True
            self.move(new_pos)
            if self.bubble.isVisible():
                self._position_bubble()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            was_click = not self._drag_moved
            self._drag_offset = None
            if was_click:
                self.toggle_bubble()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        cx = self.width() / 2.0
        walking = self._walking
        busy = self._phase in ("think", "web", "write")

        # Oscillation de marche / respiration
        bob = abs(math.sin(self._walk_phase)) * -4.0 if walking else math.sin(self._time * 2.6) * 2.2
        leg_swing = math.sin(self._walk_phase) * 7.0 if walking else 0.0
        arm_swing = -math.sin(self._walk_phase) * 14.0 if walking else (
            math.sin(self._time * 6.0) * 12.0 if busy else math.sin(self._time * 2.2) * 5.0
        )

        # Ombre douce au sol
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 23, 42, 60))
        p.drawEllipse(int(cx - 26), 112, 52, 10)

        p.save()
        p.translate(cx, 62 + bob)
        if self._facing < 0:
            p.scale(-1.0, 1.0)

        # Dégradé coque blanche glossy
        shell_grad = QLinearGradient(-22, -36, 22, 36)
        shell_grad.setColorAt(0.0, QColor("#ffffff"))
        shell_grad.setColorAt(0.65, QColor("#eef2ff"))
        shell_grad.setColorAt(1.0, QColor("#cbd5e1"))

        outline = QPen(QColor("#475569"), 1.6)

        # --- JAMBES / PIEDS ---
        p.setPen(outline)
        p.setBrush(QColor("#6366f1"))
        # Jambe arrière
        p.save()
        p.translate(-10 - leg_swing * 0.4, 34)
        p.rotate(leg_swing * 2.2)
        p.drawRoundedRect(-5, 0, 10, 17, 5, 5)
        p.setBrush(QColor("#334155"))
        p.drawRoundedRect(-6, 12, 14, 7, 3.5, 3.5)
        p.restore()
        # Jambe avant
        p.save()
        p.setBrush(QColor("#0d9488"))
        p.translate(10 + leg_swing * 0.4, 34)
        p.rotate(-leg_swing * 2.2)
        p.drawRoundedRect(-5, 0, 10, 17, 5, 5)
        p.setBrush(QColor("#334155"))
        p.drawRoundedRect(-6, 12, 14, 7, 3.5, 3.5)
        p.restore()

        # --- BRAS ---
        p.setPen(outline)
        # Bras gauche
        p.save()
        p.translate(-22, 12)
        p.rotate(arm_swing)
        p.setBrush(shell_grad)
        p.drawRoundedRect(-5, -2, 10, 22, 5, 5)
        p.restore()
        # Bras droit
        p.save()
        p.translate(22, 12)
        p.rotate(-arm_swing - (18 if busy else 0))
        p.setBrush(shell_grad)
        p.drawRoundedRect(-5, -2, 10, 22, 5, 5)
        p.restore()

        # --- CORPS ---
        p.setPen(outline)
        p.setBrush(shell_grad)
        p.drawRoundedRect(-19, 6, 38, 30, 12, 12)

        # Petit bouclier menthe sur le torse
        shield = QPainterPath()
        shield.moveTo(0, 14)
        shield.lineTo(7, 17)
        shield.lineTo(6, 25)
        shield.lineTo(0, 29)
        shield.lineTo(-6, 25)
        shield.lineTo(-7, 17)
        shield.closeSubpath()
        p.setBrush(QColor("#34d399"))
        p.setPen(QPen(QColor("#059669"), 1.2))
        p.drawPath(shield)

        # --- ANTENNE ---
        p.setPen(QPen(QColor("#64748b"), 2.4))
        p.drawLine(0, -34, 0, -47)
        orb_colors = {
            "boot": "#f59e0b",
            "think": "#818cf8",
            "web": "#38bdf8",
            "write": "#34d399",
            "idle": "#facc15",
            "error": "#ef4444",
        }
        orb_col = QColor(orb_colors.get(self._phase, "#facc15"))
        glow = QRadialGradient(0, -50, 11)
        glow.setColorAt(0.0, orb_col)
        glow.setColorAt(1.0, QColor(orb_col.red(), orb_col.green(), orb_col.blue(), 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(-11, -61, 22, 22)
        p.setBrush(orb_col)
        p.setPen(QPen(QColor("#ffffff"), 1.2))
        p.drawEllipse(-5, -55, 10, 10)

        # --- TÊTE ---
        p.setPen(outline)
        p.setBrush(shell_grad)
        p.drawRoundedRect(-27, -34, 54, 42, 16, 16)
        # Petites oreilles / écouteurs
        p.setBrush(QColor("#6366f1"))
        p.drawRoundedRect(-32, -20, 6, 16, 3, 3)
        p.drawRoundedRect(26, -20, 6, 16, 3, 3)

        # Écran visage sombre
        visor_grad = QLinearGradient(-20, -28, 20, 4)
        visor_grad.setColorAt(0.0, QColor("#0f172a"))
        visor_grad.setColorAt(1.0, QColor("#1e293b"))
        p.setBrush(visor_grad)
        p.setPen(QPen(QColor("#334155"), 1.2))
        p.drawRoundedRect(-21, -27, 42, 28, 10, 10)

        # Yeux & sourire lumineux cyan
        eye_col = QColor("#fbbf24") if self._phase == "boot" else (
            QColor("#a5b4fc") if self._phase == "think" else QColor("#67e8f9")
        )
        p.setPen(QPen(eye_col, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)

        if self._blinking:
            p.drawLine(-13, -15, -6, -15)
            p.drawLine(6, -15, 13, -15)
        elif self._phase in ("think", "web"):
            # Yeux curieux / scan
            scan = math.sin(self._time * 6.0) * 3.0
            p.setBrush(eye_col)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(int(-11 + scan), -18, 6, 6)
            p.drawEllipse(int(5 + scan), -18, 6, 6)
        else:
            # Yeux souriants ^ ^
            p.drawArc(-14, -19, 9, 9, 20 * 16, 140 * 16)
            p.drawArc(5, -19, 9, 9, 20 * 16, 140 * 16)

        # Sourire
        p.setPen(QPen(eye_col, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(-6, -13, 12, 8, 200 * 16, 140 * 16)

        p.restore()
        p.end()

    def _quit_app(self) -> None:
        if self.warmup is not None and self.warmup.isRunning():
            self.warmup.wait(500)
        if self.bubble.worker and self.bubble.worker.isRunning():
            self.bubble.worker.stop()
            self.bubble.worker.wait(1500)
        jr._unload_model()
        QApplication.quit()


def main() -> None:
    # Sous Ubuntu Wayland, utiliser XWayland (xcb) permet au robot de vraiment se déplacer sur l'écran
    if os.environ.get("DISPLAY") and "QT_QPA_PLATFORM" not in os.environ:
        os.environ["QT_QPA_PLATFORM"] = "xcb"
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    if ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_PATH)))
    avatar = AvatarWindow()
    avatar.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
