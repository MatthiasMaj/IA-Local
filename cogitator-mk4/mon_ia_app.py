#!/usr/bin/env python3
"""
++ COGITATOR MK-IV ++ — Application de bureau native Warhammer 40K (PyQt6 + Ollama).
Design fidèle au bezel acier & laiton riveté + écran CRT phosphore vert + sceau de pureté animé.
- Zéro console, zéro navigateur, zéro serveur web.
- Outils lecture seule : infos système, fichiers (sandboxés), recherche DuckDuckGo, lecture web.
"""

import argparse
import datetime
import html
import json
import math
import os
import platform
import random
import re
import shutil
import socket
import sys
import threading
import urllib.parse
from pathlib import Path

import requests
from PyQt6.QtCore import QEvent, QPointF, QRect, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QIcon,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QRadialGradient,
    QShortcut,
    QTextCharFormat,
    QTextCursor,
)
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

# ===========================================================================
# 1. THÈME COGITATOR (Acier & Laiton Riveté + Phosphore Vert CRT)
# ===========================================================================

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

THEME = {
    "crt_bg": "#061009",
    "crt_edge": "#030804",
    "metal_dark": "#1b1f1a",
    "metal_mid": "#2b3029",
    "brass": "#8d7649",
    "brass_dim": "#584a2d",
    "brass_bright": "#c2a569",
    "text": "#5ce884",
    "text_bright": "#8cf5a8",
    "thought": "#a8bca9",
    "muted": "#4b7b59",
    "user": "#c4f7d4",
    "tool": "#f59e0b",
    "danger": "#ef4444",
    "font_mono": "Monospace",
}

OLLAMA_BASE = os.environ.get("OLLAMA_BASE", "http://localhost:11434").rstrip("/")
OLLAMA_URL = os.environ.get("OLLAMA_URL", f"{OLLAMA_BASE}/api/chat")
MAX_FILE_CHARS = 12_000
MAX_WEB_CHARS = 8_000
MAX_MEMORY_CHARS = 4_000
MAX_TOOL_ROUNDS = 6

ALLOWED_DIR: Path = Path.home() / "Documents"

SYSTEM_PROMPT = (
    "Tu es un assistant personnel francophone tournant en local sur Ubuntu. "
    "Tu es clair, concis et honnête. "
    "Tu disposes d'outils en lecture seule pour consulter : les caractéristiques de la machine "
    "(infos_systeme), les fichiers du dossier autorisé (lister_dossier, lire_fichier), "
    "et le web (chercher_web, lire_page_web). "
    "Utilise ces outils dès que la question porte sur la machine, les fichiers de l'utilisateur "
    "ou une information récente du web. Ne devine jamais ce que tu peux vérifier."
)

WRITING_PROMPT = (
    "Tu es un écrivain et co-auteur francophone spécialisé en fiction et romans. "
    "Privilégie une prose fluide, immersive et vivante, des dialogues naturels et des "
    "descriptions sensorielles précises. Respecte strictement le ton, l'univers et les "
    "consignes de style donnés par l'utilisateur."
)


def _prompt_file_for_model(model: str) -> Path:
    PROMPTS_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", model.strip())
    return PROMPTS_DIR / f"{safe}.txt"


def _default_prompt_for_model(model: str) -> str:
    if "dolphin" in model.lower():
        return WRITING_PROMPT
    return SYSTEM_PROMPT


def _load_model_prompt(model: str) -> tuple[str, Path]:
    path = _prompt_file_for_model(model)
    if not path.exists():
        default = _default_prompt_for_model(model)
        path.write_text(default, encoding="utf-8")
        return default, path
    return path.read_text(encoding="utf-8").strip(), path


def _save_model_prompt(model: str, text: str) -> Path:
    path = _prompt_file_for_model(model)
    path.write_text(text.strip() + "\n", encoding="utf-8")
    return path


def _memory_file_for_model(model: str) -> Path:
    PROMPTS_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", model.strip())
    return PROMPTS_DIR / f"contexte_{safe}.md"


def _load_model_memory(model: str) -> tuple[str, Path]:
    path = _memory_file_for_model(model)
    if not path.exists():
        return "", path
    return path.read_text(encoding="utf-8", errors="replace").strip(), path


def _save_model_memory(model: str, text: str) -> Path:
    path = _memory_file_for_model(model)
    if path.exists() and path.stat().st_size > 0:
        bak = path.with_suffix(path.suffix + ".bak")
        shutil.copy2(path, bak)
    clean = text.strip()
    if len(clean) > MAX_MEMORY_CHARS:
        clean = clean[:MAX_MEMORY_CHARS].rstrip()
    path.write_text(clean + ("\n" if clean else ""), encoding="utf-8")
    return path


def _compose_system_prompt(base_prompt: str, memory_text: str) -> str:
    mem = (memory_text or "").strip()
    if not mem:
        return base_prompt
    if len(mem) > MAX_MEMORY_CHARS:
        mem = mem[:MAX_MEMORY_CHARS].rstrip() + "\n[...]"
    return f"{base_prompt}\n\n## CONTEXTE PERSISTANT (.md)\n{mem}"


# ===========================================================================
# 2. OUTILS LECTURE SEULE (sandbox fichiers + système + web DuckDuckGo)
# ===========================================================================

def _safe_path(user_path: str) -> Path:
    raw = (user_path or ".").strip()
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = ALLOWED_DIR / candidate
    resolved = candidate.resolve()
    if not resolved.is_relative_to(ALLOWED_DIR.resolve()):
        raise PermissionError(
            f"Accès refusé hors du dossier autorisé ({ALLOWED_DIR})."
        )
    return resolved


def infos_systeme() -> str:
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    os_info = f"{platform.system()} {platform.release()} ({platform.machine()})"
    pretty_name = ""
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("PRETTY_NAME="):
                pretty_name = line.split("=", 1)[1].strip('"')
                break
    except OSError:
        pass

    cpu_model = platform.processor() or "inconnu"
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    cpu_cores = os.cpu_count() or 0

    mem_total_gb = mem_avail_gb = None
    try:
        meminfo = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            key, val = line.split(":", 1)
            meminfo[key.strip()] = int(val.strip().split()[0])
        mem_total_gb = meminfo.get("MemTotal", 0) / (1024 * 1024)
        mem_avail_gb = meminfo.get("MemAvailable", 0) / (1024 * 1024)
    except (OSError, ValueError):
        pass

    usage = shutil.disk_usage("/")
    disk_total_gb = usage.total / (1024**3)
    disk_free_gb = usage.free / (1024**3)

    lines = [
        f"Date/heure : {now}",
        f"OS : {pretty_name or os_info} | Kernel : {platform.release()}",
        f"Hôte : {platform.node()}",
        f"CPU : {cpu_model} ({cpu_cores} threads)",
    ]
    if mem_total_gb is not None:
        lines.append(f"RAM : {mem_avail_gb:.1f} Go libres / {mem_total_gb:.1f} Go total")
    lines.append(f"Disque (/) : {disk_free_gb:.1f} Go libres / {disk_total_gb:.1f} Go total")
    lines.append(f"Dossier fichiers autorisé : {ALLOWED_DIR}")
    return "\n".join(lines)


def lister_dossier(chemin: str = ".") -> str:
    try:
        target = _safe_path(chemin)
        if not target.exists():
            return f"Erreur : chemin introuvable : {target}"
        if not target.is_dir():
            return f"Erreur : ce n'est pas un dossier : {target}"
        entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        if not entries:
            return f"(Dossier vide : {target})"
        lines = [f"Contenu de {target} :"]
        for entry in entries[:200]:
            rel = entry.relative_to(ALLOWED_DIR.resolve())
            if entry.is_dir():
                lines.append(f"[DIR]  {rel}/")
            else:
                try:
                    size = entry.stat().st_size
                except OSError:
                    size = 0
                lines.append(f"[FILE] {rel} ({size} o)")
        if len(entries) > 200:
            lines.append(f"... ({len(entries) - 200} éléments supplémentaires masqués)")
        return "\n".join(lines)
    except Exception as exc:
        return f"Erreur : {exc}"


def lire_fichier(chemin: str) -> str:
    try:
        target = _safe_path(chemin)
        if not target.exists():
            return f"Erreur : fichier introuvable : {target}"
        if not target.is_file():
            return f"Erreur : ce n'est pas un fichier : {target}"
        data = target.read_bytes()
        if b"\x00" in data[:4096]:
            return f"Erreur : '{target.name}' semble être un fichier binaire ({len(data)} octets)."
        text = data.decode("utf-8", errors="replace")
        if len(text) > MAX_FILE_CHARS:
            text = text[:MAX_FILE_CHARS] + f"\n\n[... tronqué à {MAX_FILE_CHARS} caractères ...]"
        return f"--- {target.relative_to(ALLOWED_DIR.resolve())} ---\n{text}"
    except Exception as exc:
        return f"Erreur : {exc}"


def _strip_html(raw_html: str) -> str:
    cleaned = re.sub(r"(?is)<(script|style|noscript|svg).*?>.*?</\1>", " ", raw_html)
    cleaned = re.sub(r"(?s)<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = re.sub(r"[ \t\r\f\v]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def chercher_web(requete: str, max_resultats: int = 5) -> str:
    if not requete or not requete.strip():
        return "Erreur : requête vide."
    try:
        n = max(1, min(int(max_resultats), 10))
    except (TypeError, ValueError):
        n = 5
    try:
        resp = requests.post(
            "https://html.duckduckgo.com/html/",
            data={"q": requete.strip()},
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) cogitator/1.0"},
            timeout=15,
        )
        resp.raise_for_status()
        body = resp.text

        links = re.findall(
            r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            body,
            flags=re.S,
        )
        snippets = re.findall(
            r'<a[^>]*class="result__snippet"[^>]*>(.*?)</a>|<div[^>]*class="result__snippet"[^>]*>(.*?)</div>',
            body,
            flags=re.S,
        )
        if not links:
            return "Aucun résultat trouvé (ou réponse DuckDuckGo vide)."

        out = [f"Résultats web pour « {requete.strip()} » :"]
        for idx, (href, raw_title) in enumerate(links[:n]):
            parsed = urllib.parse.urlparse(href)
            qs = urllib.parse.parse_qs(parsed.query)
            real_url = qs.get("uddg", [href])[0]
            title = _strip_html(raw_title)
            snippet = ""
            if idx < len(snippets):
                snippet = _strip_html(snippets[idx][0] or snippets[idx][1])
            out.append(f"{idx + 1}. {title}\n   URL : {real_url}\n   {snippet}")
        return "\n".join(out)
    except requests.RequestException as exc:
        return f"Erreur réseau (hors ligne ?) : {exc}"


def lire_page_web(url: str) -> str:
    if not url or not url.startswith(("http://", "https://")):
        return "Erreur : l'URL doit commencer par http:// ou https://."
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) cogitator/1.0"},
            timeout=15,
        )
        resp.raise_for_status()
        content_type = resp.headers.get("Content-Type", "")
        if "html" in content_type or "<html" in resp.text[:500].lower():
            text = _strip_html(resp.text)
        else:
            text = resp.text
        if len(text) > MAX_WEB_CHARS:
            text = text[:MAX_WEB_CHARS] + f"\n\n[... tronqué à {MAX_WEB_CHARS} caractères ...]"
        return f"--- {url} ---\n{text}"
    except requests.RequestException as exc:
        return f"Erreur réseau lors de la lecture de {url} : {exc}"


TOOL_FUNCTIONS = {
    "infos_systeme": infos_systeme,
    "lister_dossier": lister_dossier,
    "lire_fichier": lire_fichier,
    "chercher_web": chercher_web,
    "lire_page_web": lire_page_web,
}

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "infos_systeme",
            "description": "Retourne les informations de la machine (OS, CPU, RAM libre/totale, disque libre/total, date/heure).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lister_dossier",
            "description": "Liste les fichiers et dossiers dans le dossier autorisé.",
            "parameters": {
                "type": "object",
                "properties": {
                    "chemin": {
                        "type": "string",
                        "description": "Chemin relatif au dossier autorisé ('.' pour la racine).",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lire_fichier",
            "description": "Lit le contenu d'un fichier texte dans le dossier autorisé (lecture seule).",
            "parameters": {
                "type": "object",
                "properties": {
                    "chemin": {
                        "type": "string",
                        "description": "Chemin relatif ou absolu du fichier à lire.",
                    }
                },
                "required": ["chemin"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "chercher_web",
            "description": "Effectue une recherche sur le web (DuckDuckGo) pour trouver des infos récentes ou des URLs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "requete": {"type": "string", "description": "La requête de recherche."},
                    "max_resultats": {"type": "integer", "description": "Nombre max de résultats (défaut 5)."},
                },
                "required": ["requete"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lire_page_web",
            "description": "Télécharge une page web (http/https) et extrait son texte brut.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL complète de la page à lire."}
                },
                "required": ["url"],
            },
        },
    },
]


# ===========================================================================
# 3. THREAD WORKER OLLAMA
# ===========================================================================

class OllamaWorker(QThread):
    status_sig = pyqtSignal(str)
    thinking_start = pyqtSignal()
    thinking_chunk = pyqtSignal(str)
    thinking_end = pyqtSignal()
    tool_sig = pyqtSignal(str, dict)
    answer_start = pyqtSignal()
    answer_chunk = pyqtSignal(str)
    error_sig = pyqtSignal(str)
    finished_turn = pyqtSignal()

    def __init__(self, messages: list[dict], model: str, num_ctx: int, think: bool) -> None:
        super().__init__()
        self.messages = messages
        self.model = model
        self.num_ctx = num_ctx
        self.think = think
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        try:
            caps = _get_model_capabilities(self.model)
            supports_tools = "tools" in caps
            supports_think = "thinking" in caps

            for _ in range(MAX_TOOL_ROUNDS):
                if self._stop:
                    break

                self.status_sig.emit("ANALYSE EN COURS")
                payload: dict = {
                    "model": self.model,
                    "messages": self.messages,
                    "stream": True,
                    "options": {"num_ctx": self.num_ctx},
                }
                if supports_tools:
                    payload["tools"] = TOOLS_SCHEMA
                if supports_think:
                    payload["think"] = self.think

                content_parts: list[str] = []
                tool_calls: list[dict] = []
                in_thinking = False
                in_answer = False

                with requests.post(OLLAMA_URL, json=payload, stream=True, timeout=300) as resp:
                    resp.raise_for_status()
                    for line in resp.iter_lines(decode_unicode=True):
                        if self._stop:
                            break
                        if not line:
                            continue
                        chunk = json.loads(line)
                        msg = chunk.get("message", {})

                        if msg.get("tool_calls"):
                            tool_calls.extend(msg["tool_calls"])

                        thought = msg.get("thinking", "")
                        if thought:
                            if not in_thinking:
                                self.thinking_start.emit()
                                in_thinking = True
                                self.status_sig.emit("EN COGITATION")
                            self.thinking_chunk.emit(thought)

                        token = msg.get("content", "")
                        if token:
                            if in_thinking:
                                self.thinking_end.emit()
                                in_thinking = False
                            if not in_answer:
                                self.answer_start.emit()
                                in_answer = True
                                self.status_sig.emit("TRANSMISSION")
                            content_parts.append(token)
                            self.answer_chunk.emit(token)

                        if chunk.get("done"):
                            break

                if in_thinking:
                    self.thinking_end.emit()

                if self._stop:
                    break

                full_content = "".join(content_parts).strip()
                assistant_msg: dict = {"role": "assistant", "content": full_content}
                if tool_calls:
                    assistant_msg["tool_calls"] = tool_calls
                self.messages.append(assistant_msg)

                if not tool_calls:
                    break

                for tc in tool_calls:
                    if self._stop:
                        break
                    fn_info = tc.get("function", {})
                    fn_name = fn_info.get("name", "")
                    fn_args = fn_info.get("arguments") or {}
                    if isinstance(fn_args, str):
                        try:
                            fn_args = json.loads(fn_args)
                        except json.JSONDecodeError:
                            fn_args = {}

                    tag = "NOOSPHERE" if "web" in fn_name else "AUSPEX"
                    self.status_sig.emit(f"REQUÊTE {tag}")
                    self.tool_sig.emit(fn_name, fn_args)

                    func = TOOL_FUNCTIONS.get(fn_name)
                    if func is None:
                        result = f"Erreur : outil inconnu '{fn_name}'."
                    else:
                        try:
                            result = func(**fn_args)
                        except TypeError as exc:
                            result = f"Erreur d'arguments pour {fn_name} : {exc}"
                        except Exception as exc:
                            result = f"Erreur d'exécution pour {fn_name} : {exc}"

                    self.messages.append({"role": "tool", "name": fn_name, "content": str(result)})

        except requests.ConnectionError:
            self.error_sig.emit("LIEN OLLAMA ROMPU (localhost:11434 injoignable).")
        except Exception as exc:
            self.error_sig.emit(str(exc))
        finally:
            self.status_sig.emit("ACTIF")
            self.finished_turn.emit()


# ===========================================================================
# 4. COMPOSANTS VISUELS RÉALISTES (9-slice laiton, barre CTX, CRT, Sceau)
# ===========================================================================

class BrassFrameWidget(QWidget):
    """Cadre réel en acier & laiton riveté rendu en 9-slice."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.frame_pix = QPixmap(str(ASSETS_DIR / "frame_9slice.png"))
        self.src_bx = 59
        self.src_by = 51
        self.dst_bx = 40
        self.dst_by = 34
        self._bg_cache: QPixmap | None = None
        self._bg_cache_size: tuple[int, int] = (0, 0)

    def _build_bg_cache(self, w: int, h: int) -> QPixmap:
        pix = QPixmap(w, h)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        # Fond intérieur CRT sombre (avec léger vignettage)
        grad = QRadialGradient(w * 0.5, h * 0.5, max(w, h) * 0.65)
        grad.setColorAt(0.0, QColor("#0a190e"))
        grad.setColorAt(0.65, QColor("#061109"))
        grad.setColorAt(1.0, QColor("#020603"))
        painter.fillRect(0, 0, w, h, grad)

        # Rendu 9-slice de la vraie texture laiton riveté
        if not self.frame_pix.isNull():
            pw, ph = self.frame_pix.width(), self.frame_pix.height()
            sbx, sby = self.src_bx, self.src_by
            dbx, dby = self.dst_bx, self.dst_by

            # 4 coins
            painter.drawPixmap(QRect(0, 0, dbx, dby), self.frame_pix, QRect(0, 0, sbx, sby))
            painter.drawPixmap(QRect(w - dbx, 0, dbx, dby), self.frame_pix, QRect(pw - sbx, 0, sbx, sby))
            painter.drawPixmap(QRect(0, h - dby, dbx, dby), self.frame_pix, QRect(0, ph - sby, sbx, sby))
            painter.drawPixmap(QRect(w - dbx, h - dby, dbx, dby), self.frame_pix, QRect(pw - sbx, ph - sby, sbx, sby))

            # 4 bords étirés
            painter.drawPixmap(QRect(dbx, 0, w - 2 * dbx, dby), self.frame_pix, QRect(sbx, 0, pw - 2 * sbx, sby))
            painter.drawPixmap(QRect(dbx, h - dby, w - 2 * dbx, dby), self.frame_pix, QRect(sbx, ph - sby, pw - 2 * sbx, sby))
            painter.drawPixmap(QRect(0, dby, dbx, h - 2 * dby), self.frame_pix, QRect(0, sby, sbx, ph - 2 * sby))
            painter.drawPixmap(QRect(w - dbx, dby, dbx, h - 2 * dby), self.frame_pix, QRect(pw - sbx, sby, sbx, ph - 2 * sby))

        painter.end()
        self._bg_cache_size = (w, h)
        self._bg_cache = pix
        return pix

    def paintEvent(self, event) -> None:
        w, h = self.width(), self.height()
        if self._bg_cache is None or self._bg_cache_size != (w, h):
            self._build_bg_cache(w, h)
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._bg_cache)
        painter.end()


class MetalStripWidget(QFrame):
    """Barre métallique brossée (toolbar & barre de saisie)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.metal_pix = QPixmap(str(ASSETS_DIR / "metal_bar.png"))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        w, h = self.width(), self.height()
        if not self.metal_pix.isNull():
            painter.drawTiledPixmap(0, 0, w, h, self.metal_pix)
            painter.fillRect(0, 0, w, h, QColor(0, 0, 0, 45))
        else:
            grad = QLinearGradient(0, 0, 0, h)
            grad.setColorAt(0.0, QColor("#2a2f28"))
            grad.setColorAt(1.0, QColor("#181c17"))
            painter.fillRect(0, 0, w, h, grad)
        # Filets laiton haut/bas
        painter.setPen(QPen(QColor("#6d5b37"), 1))
        painter.drawLine(0, 0, w, 0)
        painter.drawLine(0, h - 1, w, h - 1)
        painter.end()


class SegmentedCtxGauge(QWidget):
    """Jauge segmentée verte façon CRT pour l'occupation du contexte."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(210, 24)
        self.percent = 0

    def set_percent(self, pct: float) -> None:
        self.percent = max(0, min(100, int(round(pct))))
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Label "CTX"
        painter.setFont(QFont(THEME["font_mono"], 9, QFont.Weight.Bold))
        painter.setPen(QColor("#9aa392"))
        painter.drawText(QRect(0, 0, 30, self.height()), Qt.AlignmentFlag.AlignVCenter, "CTX")

        # Cadre de la jauge
        gx, gy, gw, gh = 34, 4, 134, 16
        painter.setPen(QPen(QColor("#6b5a36"), 1))
        painter.setBrush(QColor("#0a140c"))
        painter.drawRect(gx, gy, gw, gh)

        # 16 segments verts
        segs = 16
        filled = int(round((self.percent / 100.0) * segs))
        sw = (gw - 4) / segs
        for i in range(segs):
            sx = gx + 2 + i * sw
            if i < filled:
                col = QColor("#f59e0b") if self.percent >= 85 else QColor("#4ade80")
            else:
                col = QColor("#183020")
            painter.fillRect(int(sx + 1), gy + 2, max(2, int(sw - 2)), gh - 4, col)

        # Pourcentage
        painter.setPen(QColor("#9de8b2"))
        painter.drawText(
            QRect(gx + gw + 6, 0, 38, self.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            f"{self.percent}%",
        )
        painter.end()


class PuritySealWidget(QWidget):
    """Sceau de pureté 40K réaliste (textures PNG transparentes + physique pendulaire)."""

    clicked = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(112, 156)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self.seal_pix = QPixmap(str(ASSETS_DIR / "seal.png"))
        self.ribbon_pix = QPixmap(str(ASSETS_DIR / "ribbon.png"))
        self._seal_size = 56
        self._seal_scaled = (
            self.seal_pix.scaled(
                self._seal_size,
                self._seal_size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            if not self.seal_pix.isNull()
            else QPixmap()
        )
        self._ribbon_left_scaled = self._prepare_ribbon(23, 100, tint_dark=0.04)
        self._ribbon_right_scaled = self._prepare_ribbon(20, 84, tint_dark=0.14)

        self.angle1 = 0.05
        self.vel1 = 0.0
        self.angle2 = -0.07
        self.vel2 = 0.0
        self.time = 0.0

    def _prepare_ribbon(self, target_w: int, target_h: int, tint_dark: float = 0.0) -> QPixmap:
        if self.ribbon_pix.isNull():
            return QPixmap()
        scaled = self.ribbon_pix.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        if tint_dark > 0:
            p = QPainter(scaled)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
            p.fillRect(0, 0, scaled.width(), scaled.height(), QColor(20, 14, 8, int(255 * tint_dark)))
            p.end()
        return scaled

    def apply_impulse(self, force: float) -> None:
        clamped = max(-0.35, min(0.35, force))
        self.vel1 += clamped
        self.vel2 += clamped * 0.72

    def step_physics(self, dt: float) -> None:
        self.time += dt
        breeze = math.sin(self.time * 1.35) * 0.012
        acc1 = -16.0 * (self.angle1 - breeze) - 2.7 * self.vel1
        acc2 = -12.5 * (self.angle2 + breeze * 0.6) - 2.3 * self.vel2
        self.vel1 += acc1 * dt
        self.vel2 += acc2 * dt
        self.angle1 = max(-0.6, min(0.6, self.angle1 + self.vel1 * dt))
        self.angle2 = max(-0.6, min(0.6, self.angle2 + self.vel2 * dt))
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.apply_impulse(random.choice([-0.25, 0.25]))
            self.clicked.emit()
        super().mousePressEvent(event)

    def _draw_ribbon_pix(
        self, painter: QPainter, ox: float, oy: float, target_w: int, target_h: int, angle: float, scaled: QPixmap
    ) -> None:
        if scaled.isNull():
            return
        painter.save()
        painter.translate(ox, oy)
        painter.rotate(math.degrees(angle))

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 80))
        painter.drawRect(int(-target_w / 2 + 2), 4, target_w, target_h - 4)

        painter.drawPixmap(int(-scaled.width() / 2), 0, scaled)
        painter.restore()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        cx, cy = 62.0, 29.0
        self._draw_ribbon_pix(painter, cx - 9, cy + 12, 23, 100, self.angle1, self._ribbon_left_scaled)
        self._draw_ribbon_pix(painter, cx + 10, cy + 12, 20, 84, self.angle2, self._ribbon_right_scaled)

        seal_size = self._seal_size
        if not self._seal_scaled.isNull():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 115))
            painter.drawEllipse(QPointF(cx + 2, cy + 3), seal_size * 0.45, seal_size * 0.45)

            painter.drawPixmap(
                int(cx - self._seal_scaled.width() / 2),
                int(cy - self._seal_scaled.height() / 2),
                self._seal_scaled,
            )
        painter.end()


class CRTTerminal(QTextEdit):
    """Écran CRT phosphore vert avec entrelacement, vignettage, balayage et artefacts subtils."""

    def __init__(self) -> None:
        super().__init__()
        self.setReadOnly(True)
        self.setFont(QFont(THEME["font_mono"], 10))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self._sweep_y = 0
        self._hum_y = 0
        self._field = 0  # trame paire (0) / impaire (1)
        self._busy = False
        self._ticks = 0
        self._glitch_y = -1
        self._glitch_frames = 0
        self._noise_pts: list[tuple[int, int, int, int]] = []
        self._overlay_size: tuple[int, int] = (0, 0)
        self._overlay_even: QPixmap | None = None
        self._overlay_odd: QPixmap | None = None

    def _build_overlays(self, w: int, h: int) -> None:
        for field in (0, 1):
            pix = QPixmap(w, h)
            pix.fill(Qt.GlobalColor.transparent)
            p = QPainter(pix)

            # 1. Entrelacement (trame paire/impaire alternée)
            p.setPen(QColor(0, 0, 0, 38))
            for y in range(field, h, 2):
                p.drawLine(0, y, w, y)

            # 2. Scanlines structurelles plus marquées
            p.setPen(QColor(0, 0, 0, 22))
            for y in range(0, h, 4):
                p.drawLine(0, y, w, y)

            # 3. Vignettage de tube bombé + léger reflet de vitre en haut à gauche
            vig = QRadialGradient(w * 0.5, h * 0.5, max(w, h) * 0.70)
            vig.setColorAt(0.62, QColor(0, 0, 0, 0))
            vig.setColorAt(1.0, QColor(0, 0, 0, 125))
            p.fillRect(0, 0, w, h, QBrush(vig))

            glare = QRadialGradient(w * 0.14, h * 0.08, max(w, h) * 0.35)
            glare.setColorAt(0.0, QColor(180, 255, 200, 12))
            glare.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(0, 0, w, h, QBrush(glare))

            p.end()
            if field == 0:
                self._overlay_even = pix
            else:
                self._overlay_odd = pix
        self._overlay_size = (w, h)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy

    def advance_sweep(self) -> None:
        self._ticks += 1
        h = max(1, self.viewport().height())
        w = max(1, self.viewport().width())
        step = 3 if self._busy else 6
        self._sweep_y = (self._sweep_y + step) % h
        self._hum_y = (self._hum_y + (1 if self._busy else 2)) % h
        # Alternance trame paire / impaire (entrelacement)
        if self._ticks % 2 == 0:
            self._field ^= 1

        # Grains de phosphore / neige légère (régénérés tous les 2 ticks)
        if self._ticks % 2 == 0:
            count = 24 if self._busy else 8
            self._noise_pts = [
                (
                    random.randint(0, w - 1),
                    random.randint(0, h - 1),
                    random.randint(1, 5),
                    random.randint(18, 55 if self._busy else 32),
                )
                for _ in range(count)
            ]

        # Micro-glitch de ligne horizontal occasionnel
        if self._glitch_frames > 0:
            self._glitch_frames -= 1
        else:
            chance = 0.08 if self._busy else 0.018
            if random.random() < chance:
                self._glitch_y = random.randint(20, max(21, h - 20))
                self._glitch_frames = random.randint(1, 3)

        self.viewport().update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        w, h = self.viewport().width(), self.viewport().height()
        if w <= 0 or h <= 0:
            return
        if self._overlay_even is None or self._overlay_size != (w, h):
            self._build_overlays(w, h)

        painter = QPainter(self.viewport())

        # Bande de synchronisation (rolling hum bar 50 Hz)
        hum = QLinearGradient(0, self._hum_y - 45, 0, self._hum_y + 45)
        hum.setColorAt(0.0, QColor(0, 0, 0, 0))
        hum.setColorAt(0.5, QColor(92, 232, 132, 14 if self._busy else 8))
        hum.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(0, self._hum_y - 45, w, 90, hum)

        # Faisceau de balayage lent
        beam = QLinearGradient(0, self._sweep_y - 24, 0, self._sweep_y + 6)
        beam.setColorAt(0.0, QColor(92, 232, 132, 0))
        beam.setColorAt(0.75, QColor(92, 232, 132, 18))
        beam.setColorAt(1.0, QColor(92, 232, 132, 0))
        painter.fillRect(0, self._sweep_y - 24, w, 30, beam)

        # Neige / grains de phosphore rares
        for nx, ny, nw, alpha in self._noise_pts:
            painter.fillRect(nx, ny, nw, 1, QColor(140, 245, 168, alpha))

        # Micro-artefact de ligne horizontale (glitch de vieille relique)
        if self._glitch_frames > 0 and self._glitch_y >= 0:
            col = QColor(245, 158, 11, 26) if self._busy else QColor(140, 245, 168, 26)
            painter.fillRect(0, self._glitch_y, w, 2, col)
            painter.fillRect(0, self._glitch_y + 4, w, 1, QColor(0, 0, 0, 80))

        # Micro-scintillement global (flicker subtil)
        flicker_a = random.randint(0, 9 if self._busy else 5)
        if flicker_a > 0:
            painter.fillRect(0, 0, w, h, QColor(0, 0, 0, flicker_a))

        # Calque pré-calculé : entrelacement + scanlines + vignettage + reflet
        overlay = self._overlay_even if self._field == 0 else self._overlay_odd
        if overlay is not None:
            painter.drawPixmap(0, 0, overlay)
        painter.end()


def _ascii_bar(percent: float, width: int = 8) -> str:
    clamped = max(0.0, min(100.0, percent))
    filled = int(round((clamped / 100.0) * width))
    return "[" + ("|" * filled) + ("." * (width - filled)) + "]"


def _read_cpu_times() -> tuple[int, int]:
    try:
        parts = Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0].split()
        vals = [int(x) for x in parts[1:]]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        total = sum(vals)
        return idle, total
    except (OSError, ValueError, IndexError):
        return 0, 0


def _read_cpu_temp_c() -> float | None:
    """Lit la température CPU réelle (priorité k10temp / coretemp / acpitz)."""
    hwmon_root = Path("/sys/class/hwmon")
    candidates: list[tuple[int, float]] = []
    if hwmon_root.exists():
        for d in hwmon_root.iterdir():
            try:
                name = (d / "name").read_text(encoding="utf-8").strip().lower()
            except OSError:
                continue
            prio = 1 if "k10temp" in name or "coretemp" in name else (2 if "amdgpu" in name else 3)
            for t in sorted(d.glob("temp*_input")):
                try:
                    val = int(t.read_text(encoding="utf-8").strip()) / 1000.0
                    if 5.0 < val < 120.0:
                        candidates.append((prio, val))
                        break
                except (OSError, ValueError):
                    pass
    if candidates:
        candidates.sort(key=lambda item: item[0])
        return candidates[0][1]
    for z in sorted(Path("/sys/class/thermal").glob("thermal_zone*/temp")):
        try:
            val = int(z.read_text(encoding="utf-8").strip()) / 1000.0
            if 5.0 < val < 120.0:
                return val
        except (OSError, ValueError):
            pass
    return None


def _read_net_bytes() -> int:
    total = 0
    try:
        lines = Path("/proc/net/dev").read_text(encoding="utf-8").splitlines()[2:]
        for line in lines:
            if ":" not in line:
                continue
            iface, data = line.split(":", 1)
            if iface.strip() == "lo":
                continue
            cols = data.split()
            if len(cols) >= 9:
                total += int(cols[0]) + int(cols[8])
    except (OSError, ValueError):
        pass
    return total


def _read_uptime_str() -> str:
    try:
        secs = int(float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0]))
        h, rem = divmod(secs, 3600)
        m = rem // 60
        return f"{h:02d}h{m:02d}m"
    except (OSError, ValueError):
        return "--h--m"


_CAPS_CACHE: dict[str, set[str]] = {}


def _get_model_capabilities(model_name: str) -> set[str]:
    if model_name in _CAPS_CACHE:
        return _CAPS_CACHE[model_name]
    try:
        resp = requests.post(
            f"{OLLAMA_BASE}/api/show",
            json={"model": model_name},
            timeout=3.0,
        )
        resp.raise_for_status()
        caps = set(resp.json().get("capabilities") or [])
    except requests.RequestException:
        caps = {"completion"}
    _CAPS_CACHE[model_name] = caps
    return caps


def _list_ollama_models() -> list[str]:
    try:
        resp = requests.get(f"{OLLAMA_BASE}/api/tags", timeout=2.0)
        resp.raise_for_status()
        models = [m.get("name", "") for m in resp.json().get("models", []) if m.get("name")]
        return models
    except requests.RequestException:
        return []


def _unload_ollama_model(model_name: str) -> tuple[bool, str]:
    """Décharge immédiatement un modèle Ollama de la RAM (keep_alive=0)."""
    if not model_name:
        return False, "Aucun modèle spécifié."
    try:
        resp = requests.post(
            f"{OLLAMA_BASE}/api/generate",
            json={"model": model_name, "keep_alive": 0, "stream": False},
            timeout=10.0,
        )
        resp.raise_for_status()
        return True, f"Modèle '{model_name}' déchargé de la RAM."
    except requests.RequestException as exc:
        return False, f"Échec du déchargement de '{model_name}' : {exc}"


def _unload_all_ollama_models() -> list[str]:
    """Décharge tous les modèles Ollama actuellement chargés en RAM (/api/ps -> keep_alive=0)."""
    unloaded: list[str] = []
    try:
        resp = requests.get(f"{OLLAMA_BASE}/api/ps", timeout=2.0)
        resp.raise_for_status()
        models = [m.get("name", "") for m in resp.json().get("models", []) if m.get("name")]
    except requests.RequestException:
        return unloaded
    for name in models:
        ok, _ = _unload_ollama_model(name)
        if ok:
            unloaded.append(name)
    return unloaded


def _ollama_alive() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 11434), timeout=0.25):
            return True
    except OSError:
        return False


def _fmt_rate(bps: float) -> str:
    if bps >= 1024 * 1024:
        return f"{bps / (1024 * 1024):.1f} MB/s"
    if bps >= 1024:
        return f"{bps / 1024:.0f} KB/s"
    return f"{bps:.0f} B/s"


class AuspexPanelWidget(QWidget):
    """Colonne droite Auspex Compact ASCII qui remplit toute la hauteur (fenêtré & plein écran)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedWidth(236)
        self.data: dict = {
            "cpu_pct": 0.0,
            "temp_c": None,
            "ram_pct": 0.0,
            "dsk_pct": 0.0,
            "net_str": "0 B/s",
            "up_str": "--h--m",
            "ollama_ok": True,
            "arch_name": "Documents",
            "ram_detail": "",
            "dsk_detail": "",
        }

    def set_data(self, data: dict) -> None:
        self.data = data
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        # Fond CRT sombre
        painter.fillRect(0, 0, w, h, QColor(4, 12, 6, 215))

        # Cadre double-ligne style ASCII sur toute la hauteur
        pad = 6
        outer_r = QRect(pad, pad, w - 2 * pad, h - 2 * pad)
        inner_r = QRect(pad + 3, pad + 3, w - 2 * (pad + 3), h - 2 * (pad + 3))
        painter.setPen(QPen(QColor("#2b8f4d"), 1))
        painter.drawRect(outer_r)
        painter.setPen(QPen(QColor("#1c6635"), 1))
        painter.drawRect(inner_r)

        # Titre incrusté dans la bordure haute
        title_font = QFont(THEME["font_mono"], 10, QFont.Weight.Bold)
        painter.setFont(title_font)
        painter.fillRect(pad + 14, pad - 5, 92, 16, QColor(4, 12, 6, 245))
        painter.setPen(QColor(THEME["text_bright"]))
        painter.drawText(QRect(pad + 16, pad - 5, 88, 16), Qt.AlignmentFlag.AlignCenter, "AUSPEX")

        # Police adaptative selon la hauteur (plein écran = légèrement plus grand)
        font_sz = 9 if h < 620 else (10 if h < 820 else 11)
        font = QFont(THEME["font_mono"], font_sz)
        font_bold = QFont(THEME["font_mono"], font_sz, QFont.Weight.Bold)
        painter.setFont(font)

        left_x = pad + 14
        right_x = w - pad - 14
        content_w = right_x - left_x
        top_y = pad + 26
        bottom_y = h - pad - 16
        avail_h = max(120, bottom_y - top_y)

        # 11 lignes de contenu réparties sur toute la hauteur disponible
        rows = 11
        step = avail_h / rows

        def draw_sep(idx: float) -> None:
            y = int(top_y + idx * step)
            painter.setPen(QPen(QColor("#216b3a"), 1))
            painter.drawLine(pad + 4, y - 2, w - pad - 4, y - 2)
            painter.drawLine(pad + 4, y + 1, w - pad - 4, y + 1)

        def draw_metric(idx: float, label: str, val_text: str, pct: float, sub: str = "") -> None:
            y = int(top_y + idx * step)
            row_h = max(18, int(step * 0.72))
            painter.setFont(font_bold)
            painter.setPen(QColor(THEME["text_bright"]))
            painter.drawText(QRect(left_x, y - 6, content_w // 2, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)

            painter.setFont(font)
            val_col = QColor(THEME["tool"]) if pct >= 82 else QColor(THEME["text"])
            painter.setPen(val_col)
            painter.drawText(QRect(left_x, y - 6, content_w, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, val_text)

            # Barre segmentée pleine largeur
            bar_y = y + 14
            bar_h = min(14, max(7, int(row_h * 0.28)))
            painter.setPen(QPen(QColor("#1e5b33"), 1))
            painter.setBrush(QColor("#07140b"))
            painter.drawRect(left_x, bar_y, content_w, bar_h)

            segs = 14
            filled = int(round((max(0.0, min(100.0, pct)) / 100.0) * segs))
            sw = (content_w - 4) / segs
            for i in range(segs):
                sx = left_x + 2 + i * sw
                if i < filled:
                    col = QColor(THEME["tool"]) if (i >= 11 or pct >= 82) else QColor(THEME["text"])
                else:
                    col = QColor("#122618")
                painter.fillRect(int(sx + 1), bar_y + 2, max(2, int(sw - 2)), bar_h - 4, col)

            if sub and step >= 50:
                painter.setFont(QFont(THEME["font_mono"], max(8, font_sz - 1)))
                painter.setPen(QColor(THEME["muted"]))
                painter.drawText(QRect(left_x, bar_y + bar_h + 2, content_w, 14), Qt.AlignmentFlag.AlignRight, sub)

        def draw_kv(idx: float, key: str, val: str) -> None:
            y = int(top_y + idx * step)
            painter.setFont(font_bold)
            painter.setPen(QColor(THEME["muted"]))
            painter.drawText(QRect(left_x, y - 6, 56, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, key)
            painter.setFont(font)
            painter.setPen(QColor(THEME["text_bright"]))
            painter.drawText(QRect(left_x + 52, y - 6, content_w - 52, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, val)

        def draw_status(idx: float, name: str, ok: bool) -> None:
            y = int(top_y + idx * step)
            painter.setFont(font)
            painter.setPen(QColor(THEME["text"] if ok else THEME["danger"]))
            dot = "●" if ok else "○"
            painter.drawText(QRect(left_x, y - 6, content_w, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{dot} {name}")

        d = self.data
        draw_metric(0.15, "CPU", f"{d['cpu_pct']:3.0f}%", d["cpu_pct"])
        if d["temp_c"] is not None:
            t_pct = min(100.0, (d["temp_c"] / 95.0) * 100.0)
            draw_metric(1.35, "TEMP", f"{d['temp_c']:2.0f}°C", t_pct)
        else:
            draw_metric(1.35, "TEMP", "--°C", 0.0)
        draw_metric(2.55, "RAM", f"{d['ram_pct']:3.0f}%", d["ram_pct"], d.get("ram_detail", ""))
        draw_metric(3.75, "DISQUE", f"{d['dsk_pct']:3.0f}%", d["dsk_pct"], d.get("dsk_detail", ""))

        draw_sep(5.15)
        draw_kv(5.75, "NET", d["net_str"])
        draw_kv(6.75, "UP", d["up_str"])
        draw_sep(7.75)

        draw_status(8.35, "OLLAMA", d["ollama_ok"])
        draw_status(9.25, "WEB / NOOSPHERE", True)
        draw_status(10.15, f"ARCH: {d['arch_name']}", True)
        painter.end()


class SummarizeWorker(QThread):
    """Condense la conversation en puces Markdown compactes pour contexte_<modele>.md."""

    progress_sig = pyqtSignal(str)
    done_sig = pyqtSignal(str, str)  # (summary_md, error_msg)

    def __init__(self, model: str, existing_mem: str, messages: list[dict], num_ctx: int) -> None:
        super().__init__()
        self.model = model
        self.existing_mem = existing_mem
        self.messages = messages
        self.num_ctx = num_ctx

    def run(self) -> None:
        convo_lines: list[str] = []
        for m in self.messages[-10:]:
            role = m.get("role", "")
            if role not in ("user", "assistant"):
                continue
            txt = (m.get("content") or "").strip()
            if not txt:
                continue
            label = "Utilisateur" if role == "user" else "IA"
            convo_lines.append(f"{label}: {txt[:450]}")
        if not convo_lines:
            self.done_sig.emit("", "Aucun échange à résumer pour l'instant.")
            return

        transcript = "\n".join(convo_lines)[-2800:]
        mem_in = (self.existing_mem or "")[:2000]
        instr = (
            "Mets à jour ce fichier Markdown de mémoire persistante (en français, puces courtes, sous 2000 caractères). "
            "Si une section `## FIXE` est présente dans la mémoire actuelle, RECOPIE-LA À L'IDENTIQUE sans rien effacer. "
            "Mets à jour uniquement les faits durables (préférences, projets, personnages, lieux, décisions, avancement) "
            "dans `## EN COURS`. Réponds UNIQUEMENT avec le Markdown final.\n\n"
            f"### Mémoire actuelle :\n{mem_in or '(vide)'}\n\n"
            f"### Derniers échanges :\n{transcript}"
        )
        payload: dict = {
            "model": self.model,
            "messages": [{"role": "user", "content": instr}],
            "stream": True,
            "options": {"num_ctx": min(self.num_ctx, 4096), "num_predict": 450, "temperature": 0.2},
        }
        if "thinking" in _get_model_capabilities(self.model):
            payload["think"] = False
        try:
            parts: list[str] = []
            with requests.post(OLLAMA_URL, json=payload, stream=True, timeout=(10, 600)) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines(decode_unicode=True):
                    if not line:
                        continue
                    chunk = json.loads(line)
                    tok = chunk.get("message", {}).get("content", "")
                    if tok:
                        parts.append(tok)
                        if len(parts) % 8 == 0:
                            self.progress_sig.emit(
                                f"Condensation en cours… ({sum(len(x) for x in parts)} car.)"
                            )
                    if chunk.get("done"):
                        break
            summary = "".join(parts).strip()
            if not summary:
                self.done_sig.emit("", "Réponse vide du modèle.")
                return
            self.done_sig.emit(summary[:MAX_MEMORY_CHARS], "")
        except Exception as exc:
            self.done_sig.emit("", str(exc))


class MemoryEditorDialog(QDialog):
    """Éditeur du fichier Markdown de mémoire persistante du modèle actif."""

    def __init__(self, model: str, messages: list[dict], num_ctx: int, parent=None) -> None:
        super().__init__(parent)
        self.model = model
        self.messages = messages
        self.num_ctx = num_ctx
        self.memory_text, self.memory_path = _load_model_memory(model)
        self.sum_worker: SummarizeWorker | None = None

        self.setWindowTitle(f"MÉMOIRE .MD // {model.upper()}")
        self.resize(680, 460)
        self.setStyleSheet(
            f"""
            QDialog {{
                background: #0b110d;
                color: {THEME['text']};
                font-family: "{THEME['font_mono']}";
                border: 2px solid {THEME['brass']};
            }}
            QLabel {{ color: {THEME['text_bright']}; font-family: "{THEME['font_mono']}"; }}
            QPlainTextEdit {{
                background: #050c07;
                color: {THEME['text_bright']};
                border: 1px solid #2b6b3f;
                border-radius: 3px;
                padding: 8px;
                font-family: "{THEME['font_mono']}";
                font-size: 11px;
            }}
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #3a3f35, stop:1 #1b1f19);
                color: #dfd4b8;
                border: 2px solid #75623d;
                border-radius: 4px;
                padding: 6px 12px;
                font-family: "{THEME['font_mono']}";
                font-size: 11px;
                font-weight: bold;
            }}
            QPushButton:hover {{ border-color: {THEME['brass_bright']}; color: #fff3d1; }}
            QPushButton:disabled {{ opacity: 0.5; }}
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        hdr = QLabel(f"++ MÉMOIRE PERSISTANTE (.md) : {model} ++")
        hdr.setStyleSheet(f"color: {THEME['text_bright']}; font-weight: bold; font-size: 12px;")
        layout.addWidget(hdr)

        path_lbl = QLabel(f"Fichier : {self.memory_path}  (limite : {MAX_MEMORY_CHARS} car. pour rester rapide)")
        path_lbl.setStyleSheet(f"color: {THEME['muted']}; font-size: 10px;")
        layout.addWidget(path_lbl)

        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("- Préférences, personnages, lieux, résumé de projet...\n- Garde ça court (10-15 puces max) !")
        self.editor.setPlainText(self.memory_text)
        layout.addWidget(self.editor, 1)

        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet(f"color: {THEME['tool']}; font-size: 10px;")
        layout.addWidget(self.status_lbl)

        btns = QHBoxLayout()
        self.condense_btn = QPushButton("CONDENSER LA SESSION")
        self.condense_btn.clicked.connect(self._condense)
        btns.addWidget(self.condense_btn)

        clear_btn = QPushButton("EFFACER")
        clear_btn.clicked.connect(lambda: self.editor.setPlainText(""))
        btns.addWidget(clear_btn)

        bak_path = self.memory_path.with_suffix(self.memory_path.suffix + ".bak")
        self.restore_btn = QPushButton("RESTAURER .BAK")
        self.restore_btn.setEnabled(bak_path.exists())
        self.restore_btn.setToolTip("Revenir à la version précédente sauvegardée automatiquement")
        self.restore_btn.clicked.connect(lambda: self._restore_bak(bak_path))
        btns.addWidget(self.restore_btn)

        btns.addStretch()

        cancel_btn = QPushButton("ANNULER")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        save_btn = QPushButton("ENREGISTRER")
        save_btn.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 #203c28, stop:1 #112217); color: #8cf5a8; border: 2px solid #3f8a55; }"
        )
        save_btn.clicked.connect(self._save)
        btns.addWidget(save_btn)
        layout.addLayout(btns)

    def _condense(self) -> None:
        self.condense_btn.setEnabled(False)
        self.status_lbl.setText("Condensation en cours via le modèle actif…")
        self.sum_worker = SummarizeWorker(
            self.model, self.editor.toPlainText().strip(), self.messages, self.num_ctx
        )
        self.sum_worker.progress_sig.connect(self.status_lbl.setText)
        self.sum_worker.done_sig.connect(self._on_condensed)
        self.sum_worker.start()

    def _on_condensed(self, summary: str, err: str) -> None:
        self.condense_btn.setEnabled(True)
        if err:
            self.status_lbl.setText(f"Erreur : {err}")
            return
        self.editor.setPlainText(summary)
        self.status_lbl.setText("Résumé prêt ! Vérifie puis clique sur ENREGISTRER.")

    def _restore_bak(self, bak_path: Path) -> None:
        if bak_path.exists():
            self.editor.setPlainText(bak_path.read_text(encoding="utf-8", errors="replace").strip())
            self.status_lbl.setText("Sauvegarde précédente chargée — clique sur ENREGISTRER pour confirmer.")

    def _save(self) -> None:
        self.memory_text = self.editor.toPlainText().strip()[:MAX_MEMORY_CHARS]
        _save_model_memory(self.model, self.memory_text)
        self.accept()


class PromptEditorDialog(QDialog):
    """Éditeur intégré du fichier de comportement (system prompt) du modèle actif."""

    def __init__(self, model: str, parent=None) -> None:
        super().__init__(parent)
        self.model = model
        self.prompt_text, self.prompt_path = _load_model_prompt(model)

        self.setWindowTitle(f"COMPORTEMENT // {model.upper()}")
        self.resize(680, 420)
        self.setStyleSheet(
            f"""
            QDialog {{
                background: #0b110d;
                color: {THEME['text']};
                font-family: "{THEME['font_mono']}";
                border: 2px solid {THEME['brass']};
            }}
            QLabel {{ color: {THEME['text_bright']}; font-family: "{THEME['font_mono']}"; }}
            QPlainTextEdit {{
                background: #050c07;
                color: {THEME['text_bright']};
                border: 1px solid #2b6b3f;
                border-radius: 3px;
                padding: 8px;
                font-family: "{THEME['font_mono']}";
                font-size: 11px;
            }}
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #3a3f35, stop:1 #1b1f19);
                color: #dfd4b8;
                border: 2px solid #75623d;
                border-radius: 4px;
                padding: 6px 12px;
                font-family: "{THEME['font_mono']}";
                font-size: 11px;
                font-weight: bold;
            }}
            QPushButton:hover {{ border-color: {THEME['brass_bright']}; color: #fff3d1; }}
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        hdr = QLabel(f"++ COMPORTEMENT DU MODÈLE : {model} ++")
        hdr.setStyleSheet(f"color: {THEME['text_bright']}; font-weight: bold; font-size: 12px;")
        layout.addWidget(hdr)

        path_lbl = QLabel(f"Fichier : {self.prompt_path}")
        path_lbl.setStyleSheet(f"color: {THEME['muted']}; font-size: 10px;")
        layout.addWidget(path_lbl)

        self.editor = QPlainTextEdit()
        self.editor.setPlainText(self.prompt_text)
        layout.addWidget(self.editor, 1)

        btns = QHBoxLayout()
        open_dir_btn = QPushButton("OUVRIR DOSSIER")
        open_dir_btn.clicked.connect(lambda: os.system(f'xdg-open "{PROMPTS_DIR}" >/dev/null 2>&1 &'))
        btns.addWidget(open_dir_btn)

        reset_btn = QPushButton("PAR DÉFAUT")
        reset_btn.clicked.connect(lambda: self.editor.setPlainText(_default_prompt_for_model(self.model)))
        btns.addWidget(reset_btn)

        btns.addStretch()

        cancel_btn = QPushButton("ANNULER")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        save_btn = QPushButton("ENREGISTRER")
        save_btn.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 #203c28, stop:1 #112217); color: #8cf5a8; border: 2px solid #3f8a55; }"
        )
        save_btn.clicked.connect(self._save)
        btns.addWidget(save_btn)

        layout.addLayout(btns)

    def _restore_bak(self, bak_path: Path) -> None:
        if bak_path.exists():
            self.editor.setPlainText(bak_path.read_text(encoding="utf-8", errors="replace").strip())
            self.status_lbl.setText("Sauvegarde précédente chargée — clique sur ENREGISTRER pour confirmer.")

    def _save(self) -> None:
        self.prompt_text = self.editor.toPlainText().strip()
        _save_model_prompt(self.model, self.prompt_text)
        self.accept()


class InputResizeHandle(QWidget):
    """Fine poignée horizontale pour agrandir/rétrécir la zone de saisie."""

    dragged = pyqtSignal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(8)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self._dragging = False
        self._locked = False
        self._start_y = 0

    def set_locked(self, locked: bool) -> None:
        self._locked = locked
        self.setCursor(
            Qt.CursorShape.ArrowCursor if locked else Qt.CursorShape.SizeVerCursor
        )
        self.update()

    def mousePressEvent(self, event) -> None:
        if not self._locked and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._start_y = event.globalPosition().y()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging and not self._locked:
            cur_y = event.globalPosition().y()
            dy = int(self._start_y - cur_y)  # tirer vers le haut = agrandir
            if dy != 0:
                self._start_y = cur_y
                self.dragged.emit(dy)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._dragging = False
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        w, h = self.width(), self.height()
        painter.fillRect(0, 0, w, h, QColor("#0d150f"))
        line_col = QColor("#4d3f26") if self._locked else QColor("#2a6a3e")
        painter.setPen(QPen(line_col, 1))
        painter.drawLine(0, h // 2, w, h // 2)
        if not self._locked:
            # Trois micro-traits de prise au centre
            cx = w // 2
            painter.setPen(QPen(QColor("#5ce884"), 1))
            painter.drawLine(cx - 22, h // 2 - 2, cx + 22, h // 2 - 2)
            painter.drawLine(cx - 22, h // 2 + 2, cx + 22, h // 2 + 2)
        painter.end()


class InputBox(QPlainTextEdit):
    submit = pyqtSignal()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.submit.emit()
            return
        super().keyPressEvent(event)


# ===========================================================================
# 5. FENÊTRE PRINCIPALE COGITATOR
# ===========================================================================

class MainWindow(QMainWindow):
    def __init__(self, model: str, num_ctx: int, think: bool) -> None:
        super().__init__()
        self.model = model
        self.num_ctx = num_ctx
        self.think = think
        self.system_prompt, _ = _load_model_prompt(model)
        self.memory_text, _ = _load_model_memory(model)
        self.messages: list[dict] = [
            {"role": "system", "content": _compose_system_prompt(self.system_prompt, self.memory_text)}
        ]
        self.worker: OllamaWorker | None = None
        self._last_save_path: Path | None = None
        self._last_pos = self.pos()
        self._led_on = True
        self._busy = False
        self._status_text = "ACTIF"

        self.setWindowTitle(f"++ COGITATOR MK-IV // {model.upper()} ++")
        icon_path = ASSETS_DIR / "cogitator_icon.png"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(1120, 680)
        self._apply_stylesheet()

        outer = BrassFrameWidget()
        self.setCentralWidget(outer)
        outer_layout = QVBoxLayout(outer)
        outer_layout.setContentsMargins(42, 36, 42, 36)
        outer_layout.setSpacing(0)

        # --- EN-TÊTE CRT ---
        header_box = QWidget()
        header_box.setStyleSheet("background: transparent;")
        header = QHBoxLayout(header_box)
        header.setContentsMargins(14, 10, 14, 8)
        header.setSpacing(10)

        cog_pix = QPixmap(str(ASSETS_DIR / "cog_skull.png"))
        if not cog_pix.isNull():
            icon_lbl = QLabel()
            icon_lbl.setPixmap(
                cog_pix.scaled(
                    26, 26,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            header.addWidget(icon_lbl)

        self.title_lbl = QLabel(f"++ COGITATOR MK-IV // {model.upper()} ++")
        self.title_lbl.setStyleSheet(
            f"color: {THEME['text_bright']}; font-family: {THEME['font_mono']}; "
            f"font-weight: bold; font-size: 16px; letter-spacing: 1px;"
        )
        header.addWidget(self.title_lbl)
        header.addStretch()

        self.status_lbl = QLabel("● ESPRIT-MACHINE : ACTIF")
        self.status_lbl.setStyleSheet(
            f"font-family: {THEME['font_mono']}; "
            f"font-weight: bold; font-size: 12px; letter-spacing: 0.8px;"
        )
        self._set_led_color(THEME["text"])
        header.addWidget(self.status_lbl)

        # Espace pour le sceau de pureté
        seal_space = QLabel()
        seal_space.setFixedWidth(48)
        header.addWidget(seal_space)
        outer_layout.addWidget(header_box)

        # Ligne lumineuse émeraude sous l'en-tête
        glow_line = QFrame()
        glow_line.setFixedHeight(2)
        glow_line.setStyleSheet("background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1d6b38, stop:0.5 #4ade80, stop:1 #1d6b38);")
        outer_layout.addWidget(glow_line)

        # --- BARRE D'OUTILS BISEAUTÉE ---
        toolbar = MetalStripWidget()
        toolbar.setFixedHeight(48)
        t_layout = QHBoxLayout(toolbar)
        t_layout.setContentsMargins(14, 6, 64, 6)
        t_layout.setSpacing(10)

        self.think_btn = QPushButton("● THINKING")
        self.think_btn.setCheckable(True)
        self.think_btn.setChecked(self.think)
        self.think_btn.setObjectName("thinkBtn")
        self.think_btn.clicked.connect(self._toggle_think)
        t_layout.addWidget(self.think_btn)

        self.ctx_btn = QPushButton(f"CTX {self.num_ctx}")
        self.ctx_btn.setToolTip("Cliquer pour basculer entre 4096 et 8192")
        self.ctx_btn.clicked.connect(self._toggle_ctx)
        t_layout.addWidget(self.ctx_btn)

        self.dir_btn = QPushButton("ARCHIVES…")
        self.dir_btn.setToolTip("Choisir le dossier autorisé en lecture seule")
        self.dir_btn.clicked.connect(self._choose_dir)
        t_layout.addWidget(self.dir_btn)

        self.prompt_btn = QPushButton("PROMPT")
        self.prompt_btn.setToolTip("Ouvrir et modifier le fichier de comportement du modèle actif")
        self.prompt_btn.clicked.connect(self._edit_prompt)
        t_layout.addWidget(self.prompt_btn)

        self.memory_btn = QPushButton("MÉMOIRE")
        self.memory_btn.setToolTip("Ouvrir ou condenser le fichier contexte .md du modèle actif")
        self.memory_btn.clicked.connect(self._edit_memory)
        t_layout.addWidget(self.memory_btn)

        self.reset_btn = QPushButton("PURGER")
        self.reset_btn.clicked.connect(self._reset_chat)
        t_layout.addWidget(self.reset_btn)

        # Sélecteur de modèle Ollama (bouton + menu opaque 100% fiable sous Wayland/X11)
        self.model_btn = QPushButton(f"{model} ▾")
        self.model_btn.setMinimumWidth(174)
        self.model_btn.setToolTip("Changer de modèle (décharge l'ancien de la RAM)")
        self.model_btn.clicked.connect(self._open_model_menu)
        t_layout.addWidget(self.model_btn)

        self.unload_btn = QPushButton("DÉCHARGER")
        self.unload_btn.setToolTip("Quitter / décharger le modèle actif de la RAM")
        self.unload_btn.clicked.connect(self._unload_current_model)
        t_layout.addWidget(self.unload_btn)

        t_layout.addStretch()

        self.ctx_gauge = SegmentedCtxGauge()
        t_layout.addWidget(self.ctx_gauge)
        outer_layout.addWidget(toolbar)

        # --- ÉCRAN CRT PRINCIPAL + COLONNE DROITE AUSPEX RÉTRACTABLE (Template C) ---
        center_row = QHBoxLayout()
        center_row.setContentsMargins(0, 0, 0, 0)
        center_row.setSpacing(0)

        self.output = CRTTerminal()
        self._autoscroll = True
        self._sb = self.output.verticalScrollBar()
        self._sb.valueChanged.connect(self._on_scroll_changed)
        self.output.setStyleSheet(
            f"background: transparent; color: {THEME['text']}; "
            f"padding: 14px 18px; font-family: {THEME['font_mono']}; "
            f"selection-background-color: #2f7d4a; selection-color: #020602;"
        )
        center_row.addWidget(self.output, 1)

        # Languette verticale de rétractation
        self.auspex_toggle = QPushButton("▶")
        self.auspex_toggle.setFixedWidth(18)
        self.auspex_toggle.setToolTip("Afficher / replier la colonne Auspex")
        self.auspex_toggle.setStyleSheet(
            "QPushButton { background: #0c170f; color: #5ce884; "
            "border: 1px solid #2b5d3b; border-right: none; border-radius: 0px; "
            "padding: 0px; font-family: Monospace; font-size: 10px; font-weight: bold; } "
            "QPushButton:hover { background: #142819; color: #8cf5a8; }"
        )
        self.auspex_toggle.clicked.connect(self._toggle_auspex)
        center_row.addWidget(self.auspex_toggle)

        # Panneau compact ASCII monospace (Template C) — remplit toute la hauteur
        self.auspex_panel = AuspexPanelWidget()
        center_row.addWidget(self.auspex_panel)

        outer_layout.addLayout(center_row, 1)

        # État capteurs télémétrie Auspex
        self._last_cpu = _read_cpu_times()
        self._last_net = _read_net_bytes()
        self._last_net_tick = datetime.datetime.now().timestamp()
        self._auspex_visible = True

        # --- POIGNÉE DE REDIMENSIONNEMENT DE LA ZONE DE SAISIE ---
        self.input_handle = InputResizeHandle()
        self.input_handle.dragged.connect(self._resize_input_area)
        outer_layout.addWidget(self.input_handle)

        # --- BARRE DE SAISIE BISEAUTÉE ---
        self._input_height = 96
        self._input_locked = False
        self.bottom_bar = MetalStripWidget()
        self.bottom_bar.setFixedHeight(self._input_height)
        b_layout = QHBoxLayout(self.bottom_bar)
        b_layout.setContentsMargins(14, 9, 14, 9)
        b_layout.setSpacing(10)

        input_wrap = QFrame()
        input_wrap.setObjectName("inputWrap")
        iw_layout = QHBoxLayout(input_wrap)
        iw_layout.setContentsMargins(10, 4, 6, 4)
        iw_layout.setSpacing(6)

        prompt_lbl = QLabel(">")
        prompt_lbl.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        prompt_lbl.setStyleSheet(
            f"color: {THEME['text']}; font-family: {THEME['font_mono']}; "
            f"font-weight: bold; font-size: 14px; padding-top: 2px;"
        )
        iw_layout.addWidget(prompt_lbl)

        self.input_box = InputBox()
        self.input_box.setPlaceholderText("Requête au Cogitator… (Entrée = envoyer, Maj+Entrée = ligne)")
        self.input_box.setFrameShape(QFrame.Shape.NoFrame)
        self.input_box.setFont(QFont(THEME["font_mono"], 11))
        self.input_box.setStyleSheet(f"background: transparent; color: {THEME['text_bright']};")
        self.input_box.submit.connect(self._send)
        iw_layout.addWidget(self.input_box, 1)

        # Cadenas très discret pour verrouiller la hauteur de la zone de saisie
        self.lock_btn = QPushButton("🔓")
        self.lock_btn.setCheckable(True)
        self.lock_btn.setFixedSize(22, 22)
        self.lock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lock_btn.setToolTip("Verrouiller / déverrouiller la hauteur de saisie")
        self.lock_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #546e59; border: none; "
            "font-size: 11px; padding: 0px; } "
            "QPushButton:hover { color: #8cf5a8; } "
            "QPushButton:checked { color: #c2a569; }"
        )
        self.lock_btn.clicked.connect(self._toggle_input_lock)
        iw_layout.addWidget(self.lock_btn, 0, Qt.AlignmentFlag.AlignTop)

        b_layout.addWidget(input_wrap, 1)

        self.attach_btn = QPushButton("JOINDRE")
        self.attach_btn.setToolTip("Insérer un fichier .txt / .md dans la requête (contexte léger)")
        self.attach_btn.setMinimumHeight(38)
        self.attach_btn.clicked.connect(self._attach_file)
        b_layout.addWidget(self.attach_btn, 0, Qt.AlignmentFlag.AlignBottom)

        self.save_btn = QPushButton("SAUVER")
        self.save_btn.setToolTip("Ajouter la dernière réponse de l'IA à la fin d'un fichier texte")
        self.save_btn.setMinimumHeight(38)
        self.save_btn.clicked.connect(self._save_last_reply)
        b_layout.addWidget(self.save_btn, 0, Qt.AlignmentFlag.AlignBottom)

        self.send_btn = QPushButton("ENVOYER")
        self.send_btn.setObjectName("sendBtn")
        self.send_btn.setMinimumSize(116, 38)
        self.send_btn.clicked.connect(self._on_send_or_stop)
        b_layout.addWidget(self.send_btn, 0, Qt.AlignmentFlag.AlignBottom)

        outer_layout.addWidget(self.bottom_bar)

        # Sceau de pureté animé par-dessus le coin haut-droit
        self.seal = PuritySealWidget(self)
        self.seal.clicked.connect(self._on_seal_clicked)
        self.seal.raise_()
        self._position_seal()

        self._update_think_style()
        self._print_boot_sequence()
        self._update_ctx_gauge()

        # Raccourcis plein écran : F11 (basculer) et Échap (sortir)
        QShortcut(QKeySequence("F11"), self).activated.connect(self._toggle_fullscreen)
        QShortcut(QKeySequence("Escape"), self).activated.connect(self._exit_fullscreen)

        # Timer animation adaptatif (~12.5 FPS au repos, ~30 FPS actif)
        self._anim_ticks = 0
        self._anim_interval_ms = 80
        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._tick_animations)
        self.anim_timer.start(self._anim_interval_ms)

        # Timer télémétrie réelle Auspex (toutes les 2 s)
        self.auspex_timer = QTimer(self)
        self.auspex_timer.timeout.connect(self._update_auspex)
        self.auspex_timer.start(2000)
        self._update_auspex()

    def _apply_stylesheet(self) -> None:
        self.setStyleSheet(
            f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #3a3f35, stop:0.5 #262b23, stop:1 #1b1f19);
                color: #dfd4b8;
                border: 2px solid #75623d;
                border-radius: 4px;
                padding: 5px 14px;
                font-family: "{THEME['font_mono']}";
                font-size: 11px;
                font-weight: bold;
                letter-spacing: 0.6px;
            }}
            QPushButton:hover {{
                border-color: {THEME['brass_bright']};
                color: #fff3d1;
            }}
            QPushButton:pressed {{
                background: #1a1e18;
            }}
            QComboBox {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #3a3f35, stop:0.5 #262b23, stop:1 #1b1f19);
                color: #dfd4b8;
                border: 2px solid #75623d;
                border-radius: 4px;
                padding: 4px 10px;
                font-family: "{THEME['font_mono']}";
                font-size: 11px;
                font-weight: bold;
            }}
            QComboBox:hover {{
                border-color: {THEME['brass_bright']};
                color: #fff3d1;
            }}
            QComboBox QAbstractItemView {{
                background-color: #141a15;
                color: #e8dec2;
                selection-background-color: #204a2f;
                selection-color: #8cf5a8;
                border: 2px solid #8d7649;
                outline: 0;
            }}
            QComboBox QAbstractItemView::item {{
                background-color: #141a15;
                color: #e8dec2;
                padding: 6px 10px;
            }}
            QComboBox QAbstractItemView::item:hover,
            QComboBox QAbstractItemView::item:selected {{
                background-color: #204a2f;
                color: #8cf5a8;
            }}
            QPushButton#sendBtn {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #4a4533, stop:0.5 #312e22, stop:1 #222017);
                border: 2px solid {THEME['brass']};
                color: #f3e6c0;
                font-size: 12px;
                letter-spacing: 1px;
            }}
            QPushButton#sendBtn:hover {{
                border-color: {THEME['brass_bright']};
                color: #ffffff;
            }}
            QPushButton#stopBtn {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #7f1d1d, stop:1 #450a0a);
                border: 2px solid #ef4444;
                color: #fecaca;
                font-size: 12px;
                letter-spacing: 1px;
            }}
            QFrame#inputWrap {{
                background: #0a140c;
                border: 2px solid #485443;
                border-radius: 3px;
            }}
            """
        )

    def _update_think_style(self) -> None:
        if self.think:
            self.think_btn.setText("● THINKING")
            self.think_btn.setStyleSheet(
                "QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                "stop:0 #203c28, stop:1 #112217); color: #7ef2a2; "
                "border: 2px solid #3f8a55; border-radius: 4px; padding: 5px 14px; "
                "font-family: Monospace; font-size: 11px; font-weight: bold; }"
            )
        else:
            self.think_btn.setText("○ THINKING")
            self.think_btn.setStyleSheet("")

    def _toggle_think(self) -> None:
        self.think = self.think_btn.isChecked()
        self._update_think_style()

    def _toggle_auspex(self) -> None:
        self._auspex_visible = not self._auspex_visible
        self.auspex_panel.setVisible(self._auspex_visible)
        self.auspex_toggle.setText("▶" if self._auspex_visible else "◀")

    def _update_auspex(self) -> None:
        # CPU %
        idle1, total1 = self._last_cpu
        idle2, total2 = _read_cpu_times()
        self._last_cpu = (idle2, total2)
        dt = total2 - total1
        cpu_pct = (100.0 * (dt - (idle2 - idle1)) / dt) if dt > 0 else 0.0

        # Température CPU
        temp_c = _read_cpu_temp_c()

        # RAM %
        ram_detail = ""
        try:
            mem = {}
            for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                k, v = line.split(":", 1)
                mem[k.strip()] = int(v.strip().split()[0])
            tot = mem.get("MemTotal", 1)
            avail = mem.get("MemAvailable", 0)
            used = tot - avail
            ram_pct = (used / tot) * 100.0 if tot > 0 else 0.0
            ram_detail = f"{used / (1024*1024):.1f}/{tot / (1024*1024):.0f} Go"
        except (OSError, ValueError):
            ram_pct = 0.0

        # Disque %
        dsk_detail = ""
        try:
            u = shutil.disk_usage("/")
            dsk_pct = ((u.total - u.free) / u.total) * 100.0 if u.total > 0 else 0.0
            dsk_detail = f"{u.free / (1024**3):.0f} Go lib."
        except OSError:
            dsk_pct = 0.0

        # Réseau (débit)
        now_ts = datetime.datetime.now().timestamp()
        net_now = _read_net_bytes()
        dt_net = max(0.2, now_ts - self._last_net_tick)
        rate = max(0.0, (net_now - self._last_net) / dt_net)
        self._last_net = net_now
        self._last_net_tick = now_ts

        # Uptime & statut Ollama
        up = _read_uptime_str()
        ollama_ok = _ollama_alive()
        arch_name = ALLOWED_DIR.name[:13]

        self.auspex_panel.set_data(
            {
                "cpu_pct": cpu_pct,
                "temp_c": temp_c,
                "ram_pct": ram_pct,
                "dsk_pct": dsk_pct,
                "net_str": _fmt_rate(rate),
                "up_str": up,
                "ollama_ok": ollama_ok,
                "arch_name": arch_name,
                "ram_detail": ram_detail,
                "dsk_detail": dsk_detail,
            }
        )

    def _open_model_menu(self) -> None:
        menu = QMenu(self)
        menu.setAutoFillBackground(True)
        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        menu.setStyleSheet(
            "QMenu { background-color: #0e1410; color: #f0e6c8; "
            "border: 2px solid #a0844e; padding: 4px; "
            "font-family: Monospace; font-size: 11px; font-weight: bold; } "
            "QMenu::item { background-color: #0e1410; color: #f0e6c8; "
            "padding: 7px 18px; border-radius: 2px; } "
            "QMenu::item:selected { background-color: #204a2f; color: #8cf5a8; }"
        )
        installed = _list_ollama_models()
        if not installed:
            empty_act = menu.addAction("(Aucun modèle détecté — lance: ollama pull <modèle>)")
            empty_act.setEnabled(False)
        else:
            for name in installed:
                prefix = "● " if name == self.model else "  "
                action = menu.addAction(f"{prefix}{name}")
                action.triggered.connect(lambda _chk=False, m=name: self._on_model_changed(m))
            menu.addSeparator()
            s = "s" if len(installed) > 1 else ""
            count_act = menu.addAction(f"  {len(installed)} modèle{s} installé{s}")
            count_act.setEnabled(False)
        pos = self.model_btn.mapToGlobal(self.model_btn.rect().bottomLeft())
        menu.exec(pos)

    def _on_model_changed(self, new_model: str) -> None:
        new_model = new_model.strip()
        if not new_model or new_model == self.model:
            return
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(1000)

        old_model = self.model
        self.model = new_model
        self.model_btn.setText(f"{new_model} ▾")
        self.setWindowTitle(f"++ COGITATOR MK-IV // {new_model.upper()} ++")
        self.title_lbl.setText(f"++ COGITATOR MK-IV // {new_model.upper()} ++")

        # Adapte automatiquement THINKING selon les vraies capacités du modèle
        caps = _get_model_capabilities(new_model)
        if "thinking" in caps:
            self.think = True
            self.think_btn.setEnabled(True)
            self.think_btn.setChecked(True)
        else:
            self.think = False
            self.think_btn.setChecked(False)
            self.think_btn.setEnabled(False)
        self._update_think_style()

        # Charge le fichier de comportement + mémoire .md propre à ce modèle
        self.system_prompt, prompt_path = _load_model_prompt(new_model)
        self.memory_text, mem_path = _load_model_memory(new_model)
        composed = _compose_system_prompt(self.system_prompt, self.memory_text)
        if self.messages and self.messages[0].get("role") == "system":
            self.messages[0]["content"] = composed
        else:
            self.messages.insert(0, {"role": "system", "content": composed})

        mode_txt = "outils + thinking" if ("tools" in caps and "thinking" in caps) else "texte pur (sans outils ni thinking)"
        mem_info = f" | Mémoire : {len(self.memory_text)} car." if self.memory_text else ""
        self._append_styled(
            f"\n[SYSTÈME] Déchargement de '{old_model}' → modèle actif : '{new_model}'.\n"
            f"[SYSTÈME] Mode : {mode_txt} | Comportement : {prompt_path.name}{mem_info}\n",
            THEME["tool"],
        )

        # Décharge l'ancien modèle en arrière-plan pour libérer la RAM immédiatement
        def _do_unload() -> None:
            _unload_ollama_model(old_model)

        threading.Thread(target=_do_unload, daemon=True).start()

    def _unload_current_model(self) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(1000)
        target = self.model
        ok, msg = _unload_ollama_model(target)
        color = THEME["tool"] if ok else THEME["danger"]
        self._append_styled(f"\n[SYSTÈME] {msg}\n", color)
        self._set_status("MODÈLE DÉCHARGÉ" if ok else "ACTIF")

    def _attach_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Joindre un fichier texte comme contexte",
            str(ALLOWED_DIR),
            "Fichiers texte (*.txt *.md *.csv *.json *.py *.log);;Tous les fichiers (*)",
        )
        if not file_path:
            return
        p = Path(file_path)
        try:
            raw = p.read_bytes()
            if b"\x00" in raw[:4096]:
                self._append_styled(
                    f"\n[SYSTÈME] '{p.name}' est un fichier binaire (ignoré).\n", THEME["danger"]
                )
                return
            text = raw.decode("utf-8", errors="replace").strip()
        except OSError as exc:
            self._append_styled(f"\n[ERREUR] Impossible de lire {p.name} : {exc}\n", THEME["danger"])
            return

        # Limite douce adaptée au contexte actuel pour ne pas surcharger le CPU
        max_chars = 6000 if self.num_ctx <= 4096 else 12000
        truncated = ""
        if len(text) > max_chars:
            text = text[:max_chars]
            truncated = f"\n[... tronqué à {max_chars} caractères ...]"

        snippet = f"\n[CONTEXTE : {p.name}]\n{text}{truncated}\n[/CONTEXTE]\n"
        current = self.input_box.toPlainText()
        if current and not current.endswith("\n"):
            snippet = "\n" + snippet
        self.input_box.setPlainText(current + snippet)
        self.input_box.setFocus()
        self._append_styled(
            f"\n[SYSTÈME] Contexte joint : '{p.name}' ({len(text)} car.).\n", THEME["tool"]
        )

    def _save_last_reply(self) -> None:
        last_reply = ""
        for msg in reversed(self.messages):
            if msg.get("role") == "assistant" and (msg.get("content") or "").strip():
                last_reply = msg["content"].strip()
                break
        if not last_reply:
            self._append_styled(
                "\n[SYSTÈME] Aucune réponse de l'IA à sauvegarder pour l'instant.\n", THEME["tool"]
            )
            return

        default_path = (
            str(self._last_save_path)
            if self._last_save_path
            else str(ALLOWED_DIR / "notes_cogitator.txt")
        )
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Ajouter la dernière réponse à un fichier texte (sans écraser)",
            default_path,
            "Fichiers texte (*.txt *.md);;Tous les fichiers (*)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not file_path:
            return
        target = Path(file_path)
        self._last_save_path = target
        try:
            prefix = "\n\n" if target.exists() and target.stat().st_size > 0 else ""
            with target.open("a", encoding="utf-8") as fh:
                fh.write(f"{prefix}{last_reply}\n")
            self._append_styled(
                f"\n[SYSTÈME] Réponse ajoutée à : {target}\n", THEME["tool"]
            )
        except OSError as exc:
            self._append_styled(f"\n[ERREUR] Écriture impossible : {exc}\n", THEME["danger"])

    def _resize_input_area(self, dy: int) -> None:
        if self._input_locked:
            return
        max_h = max(180, int(self.height() * 0.48))
        new_h = max(56, min(max_h, self._input_height + dy))
        if new_h != self._input_height:
            self._input_height = new_h
            self.bottom_bar.setFixedHeight(new_h)

    def _toggle_input_lock(self) -> None:
        self._input_locked = self.lock_btn.isChecked()
        self.lock_btn.setText("🔒" if self._input_locked else "🔓")
        self.input_handle.set_locked(self._input_locked)

    def _toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def _exit_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()

    def _toggle_ctx(self) -> None:
        self.num_ctx = 8192 if self.num_ctx == 4096 else 4096
        self.ctx_btn.setText(f"CTX {self.num_ctx}")
        self._update_ctx_gauge()

    def _update_ctx_gauge(self) -> None:
        total_chars = sum(len(str(m.get("content", ""))) for m in self.messages)
        est_tokens = total_chars / 3.5
        pct = min(100.0, (est_tokens / self.num_ctx) * 100.0)
        self.ctx_gauge.set_percent(pct)

    def _print_boot_sequence(self) -> None:
        self._append_styled(
            f">> ARCHIVES : {ALLOWED_DIR}\n"
            f">> NOOSPHERE : PRÊT   //   AUSPEX : PRÊT\n\n",
            THEME["muted"],
        )

    def _position_seal(self) -> None:
        self.seal.move(self.width() - self.seal.width() + 8, -2)
        self.seal.raise_()

    def _on_seal_clicked(self) -> None:
        self._toggle_fullscreen()

    def _set_led_color(self, hex_color: str) -> None:
        pal = self.status_lbl.palette()
        pal.setColor(QPalette.ColorRole.WindowText, QColor(hex_color))
        self.status_lbl.setPalette(pal)

    def _sync_anim_rate(self) -> None:
        target = 33 if self._busy else 80
        if target != self._anim_interval_ms:
            self._anim_interval_ms = target
            if self.anim_timer.isActive():
                self.anim_timer.setInterval(target)

    def _tick_animations(self) -> None:
        self._anim_ticks += 1
        dt = self._anim_interval_ms / 1000.0
        self.seal.step_physics(dt)
        self.output.advance_sweep()

        if self._anim_ticks % (5 if self._busy else 6) == 0:
            self._led_on = not self._led_on
            if self._busy:
                dot_col = THEME["tool"] if self._led_on else "#6b4408"
            else:
                dot_col = THEME["text"] if self._led_on else "#256139"
            self._set_led_color(dot_col)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            if self.isMinimized():
                self.anim_timer.stop()
            elif not self.anim_timer.isActive():
                self.anim_timer.start(self._anim_interval_ms)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.anim_timer.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self.isMinimized() and not self.anim_timer.isActive():
            self.anim_timer.start(self._anim_interval_ms)

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        cur = self.pos()
        dx = cur.x() - self._last_pos.x()
        self._last_pos = cur
        if dx != 0:
            self.seal.apply_impulse(-dx * 0.008)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_seal()

    def _set_status(self, text: str) -> None:
        self._status_text = text
        self.status_lbl.setText(f"● ESPRIT-MACHINE : {text}")
        self._busy = text != "ACTIF"
        self.output.set_busy(self._busy)
        self._sync_anim_rate()

    def _on_scroll_changed(self, value: int) -> None:
        self._autoscroll = value >= (self._sb.maximum() - 16)

    def _append_styled(
        self, text: str, color: str, bold: bool = False, italic: bool = False
    ) -> None:
        # Utilise un curseur indépendant pour ne pas perturber le défilement ni la sélection
        doc_cursor = QTextCursor(self.output.document())
        doc_cursor.movePosition(QTextCursor.MoveOperation.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        font = QFont(THEME["font_mono"], 10)
        font.setBold(bold)
        font.setItalic(italic)
        fmt.setFont(font)

        stick = self._autoscroll
        doc_cursor.insertText(text, fmt)
        if stick:
            self._sb.setValue(self._sb.maximum())

    def _choose_dir(self) -> None:
        global ALLOWED_DIR
        chosen = QFileDialog.getExistingDirectory(
            self, "Choisir le dossier d'archives (lecture seule)", str(ALLOWED_DIR)
        )
        if chosen:
            ALLOWED_DIR = Path(chosen).resolve()
            self._append_styled(
                f"\n[AUSPEX] Archives redirigées → {ALLOWED_DIR}\n", THEME["tool"]
            )

    def _edit_prompt(self) -> None:
        dlg = PromptEditorDialog(self.model, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.system_prompt = dlg.prompt_text
            composed = _compose_system_prompt(self.system_prompt, self.memory_text)
            if self.messages and self.messages[0].get("role") == "system":
                self.messages[0]["content"] = composed
            else:
                self.messages.insert(0, {"role": "system", "content": composed})
            self._update_ctx_gauge()
            self._append_styled(
                f"\n[SYSTÈME] Comportement mis à jour pour '{self.model}' ({dlg.prompt_path.name}).\n",
                THEME["tool"],
            )

    def _edit_memory(self) -> None:
        dlg = MemoryEditorDialog(self.model, self.messages, self.num_ctx, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.memory_text = dlg.memory_text
            composed = _compose_system_prompt(self.system_prompt, self.memory_text)
            if self.messages and self.messages[0].get("role") == "system":
                self.messages[0]["content"] = composed
            else:
                self.messages.insert(0, {"role": "system", "content": composed})
            self._update_ctx_gauge()
            info = f"{len(self.memory_text)} car." if self.memory_text else "vide"
            self._append_styled(
                f"\n[SYSTÈME] Mémoire .md mise à jour ({dlg.memory_path.name} — {info}).\n",
                THEME["tool"],
            )

    def _reset_chat(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        composed = _compose_system_prompt(self.system_prompt, self.memory_text)
        self.messages = [{"role": "system", "content": composed}]
        self.output.clear()
        self._autoscroll = True
        self._print_boot_sequence()
        self._update_ctx_gauge()

    def _on_send_or_stop(self) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self._set_status("INTERRUPTION")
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

        now = datetime.datetime.now().strftime("%H:%M:%S")
        self._append_styled(f"\n[{now}] User > ", THEME["user"], bold=True)
        self._append_styled(text + "\n", THEME["text_bright"])

        self.messages.append({"role": "user", "content": text})
        self._update_ctx_gauge()

        self.send_btn.setText("STOP")
        self.send_btn.setObjectName("stopBtn")
        self.send_btn.style().polish(self.send_btn)
        self.reset_btn.setEnabled(False)
        self.dir_btn.setEnabled(False)

        self.worker = OllamaWorker(
            self.messages,
            model=self.model,
            num_ctx=self.num_ctx,
            think=self.think,
        )
        self.worker.status_sig.connect(self._set_status)
        self.worker.thinking_start.connect(
            lambda: self._append_styled("\n▼ ++ COGITATION ++\n", THEME["muted"], bold=True)
        )
        self.worker.thinking_chunk.connect(
            lambda s: self._append_styled(s, THEME["thought"], italic=True)
        )
        self.worker.thinking_end.connect(
            lambda: self._append_styled("\n", THEME["thought"])
        )
        self.worker.tool_sig.connect(self._on_tool)
        self.worker.answer_start.connect(
            lambda: self._append_styled("\n++ RAPPORT COGITATOR ++\n>> ", THEME["text_bright"], bold=True)
        )
        self.worker.answer_chunk.connect(
            lambda s: self._append_styled(s, THEME["text"])
        )
        self.worker.error_sig.connect(
            lambda err: self._append_styled(f"\n[ERREUR] {err}\n", THEME["danger"], bold=True)
        )
        self.worker.finished_turn.connect(self._on_turn_done)
        self.worker.start()

    def _on_tool(self, name: str, args: dict) -> None:
        tag = "NOOSPHERE" if "web" in name else "AUSPEX"
        self._append_styled(
            f"\n[{tag}] {name}({json.dumps(args, ensure_ascii=False)})\n",
            THEME["tool"],
            bold=True,
        )

    def _on_turn_done(self) -> None:
        self._append_styled("\n", THEME["text"])
        self._update_ctx_gauge()
        self.send_btn.setText("ENVOYER")
        self.send_btn.setObjectName("sendBtn")
        self.send_btn.style().polish(self.send_btn)
        self.reset_btn.setEnabled(True)
        self.dir_btn.setEnabled(True)
        self.input_box.setFocus()

    def closeEvent(self, event) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(1500)
        # Décharge automatiquement tous les modèles actifs de la RAM à la fermeture
        _unload_all_ollama_models()
        event.accept()


def main() -> None:
    global ALLOWED_DIR

    parser = argparse.ArgumentParser(description="COGITATOR MK-IV — App native Warhammer 40K.")
    parser.add_argument("--model", default="", help="Modèle Ollama (défaut: auto-détection du 1er modèle installé)")
    parser.add_argument("--ctx", type=int, default=4096, help="Taille num_ctx (défaut: 4096)")
    parser.add_argument("--no-think", action="store_true", help="Désactiver le mode cogitation par défaut")
    parser.add_argument("--fullscreen", action="store_true", help="Démarrer directement en plein écran")
    parser.add_argument(
        "--dir",
        dest="allowed_dir",
        default=str(Path.home() / "Documents"),
        help="Dossier d'archives autorisé en lecture seule (défaut: ~/Documents)",
    )
    args = parser.parse_args()

    # Auto-détection dynamique des modèles Ollama installés sur la machine
    installed = _list_ollama_models()
    chosen_model = args.model.strip()
    if not chosen_model:
        chosen_model = installed[0] if installed else "aucun modèle"
    elif installed and chosen_model not in installed:
        chosen_model = installed[0]

    allowed = Path(args.allowed_dir).expanduser().resolve()
    if not allowed.exists():
        allowed = Path.cwd().resolve()
    ALLOWED_DIR = allowed

    app = QApplication(sys.argv)
    icon_path = ASSETS_DIR / "cogitator_icon.png"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    win = MainWindow(model=chosen_model, num_ctx=args.ctx, think=not args.no_think)
    if args.fullscreen:
        win.showFullScreen()
    else:
        win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
