#!/usr/bin/env python3
"""Assistant d'installation multi-OS pour IA Junior (Ollama + modèle « For Kidz »).

1. Vérifie qu'Ollama est installé et démarré.
2. Vérifie si le modèle `ia-junior-kidz:latest` est déjà présent.
3. Sinon, télécharge `ia-junior-kidz-q4_k_m.gguf` depuis Hugging Face (avec reprise)
   et crée automatiquement le modèle dans Ollama.
"""

import json
import os
import shutil
import subprocess
import sys
import urllib.request
import webbrowser
from pathlib import Path

MODEL_NAME = os.environ.get("IA_JUNIOR_MODEL", "ia-junior-kidz:latest")
GGUF_FILENAME = "ia-junior-kidz-q4_k_m.gguf"
HF_URL = os.environ.get(
    "IA_JUNIOR_HF_URL",
    f"https://huggingface.co/kifpaddle/ia-junior-kidz-gguf/resolve/main/{GGUF_FILENAME}",
)
OLLAMA_TAGS_URL = os.environ.get("OLLAMA_BASE", "http://localhost:11434").rstrip("/") + "/api/tags"


def get_data_dir() -> Path:
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "IA-Junior"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "IA-Junior"
    return Path.home() / ".local" / "share" / "ia-junior"


def has_ollama_model() -> bool:
    try:
        with urllib.request.urlopen(OLLAMA_TAGS_URL, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        names = {m.get("name", "") for m in data.get("models", [])}
        return MODEL_NAME in names or MODEL_NAME.split(":")[0] in {n.split(":")[0] for n in names}
    except Exception:
        return False


def download_gguf(dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    existing = dest.stat().st_size if dest.exists() else 0
    headers = {"Range": f"bytes={existing}-"} if existing > 0 else {}
    req = urllib.request.Request(HF_URL, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            if existing > 0 and resp.status == 206:
                mode = "ab"
                total = existing + int(resp.headers.get("Content-Length", "0"))
            else:
                mode = "wb"
                existing = 0
                total = int(resp.headers.get("Content-Length", "0"))
            done = existing
            with dest.open(mode) as fh:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if total > 0:
                        pct = done / total * 100
                        print(
                            f"\rTéléchargement : {done/1e9:.2f} / {total/1e9:.2f} Go ({pct:5.1f}%)",
                            end="",
                            flush=True,
                        )
                    else:
                        print(f"\rTéléchargement : {done/1e9:.2f} Go", end="", flush=True)
            print("\nTéléchargement terminé !")
    except urllib.error.HTTPError as exc:
        if exc.code == 416:
            print("Le fichier GGUF semble déjà complet.")
            return
        raise


def main() -> int:
    print("=== Installation IA Junior (modèle « For Kidz ») ===")
    if not shutil.which("ollama"):
        print("Ollama n'est pas encore installé.")
        print("Télécharge-le sur : https://ollama.com/download")
        try:
            webbrowser.open("https://ollama.com/download")
        except Exception:
            pass
        return 1

    if has_ollama_model():
        print(f"OK : le modèle {MODEL_NAME} est déjà installé dans Ollama.")
        return 0

    data_dir = get_data_dir()
    gguf_path = data_dir / GGUF_FILENAME
    modelfile_path = data_dir / "Modelfile"

    if not gguf_path.exists() or gguf_path.stat().st_size < 1_000_000_000:
        print(f"Téléchargement du modèle depuis Hugging Face :\n  {HF_URL}")
        download_gguf(gguf_path)

    modelfile_path.write_text(
        f'FROM "{gguf_path}"\n'
        "PARAMETER temperature 0.4\n"
        "PARAMETER top_p 0.9\n"
        "PARAMETER repeat_penalty 1.1\n"
        "PARAMETER num_ctx 4096\n"
        'SYSTEM "Tu es IA Junior, un assistant éducatif français pour les enfants et collégiens (du CP à la 3e)."\n',
        encoding="utf-8",
    )

    print(f"Import dans Ollama ({MODEL_NAME})…")
    res = subprocess.run(["ollama", "create", MODEL_NAME, "-f", str(modelfile_path)], check=False)
    if res.returncode != 0:
        print("Erreur lors de `ollama create`. Vérifie qu'Ollama est bien démarré.")
        return res.returncode

    print(f"\nTerminé ! {MODEL_NAME} est prêt. Tu peux lancer IA Junior.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
