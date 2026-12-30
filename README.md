# Local AI Apps (Ollama + PyQt6)



🌐 Site en ligne : https://matthiasmaj.github.io/IA-Local/

Deux applications de bureau natives sous Linux / Ubuntu utilisant **Ollama** en local (100 % hors ligne pour les modèles, zéro compte, zéro abonnement) :

1. **`cogitator-mk4/`** — Interface inspirée des *Cogitators* Warhammer 40K (cadre acier & laiton riveté, écran CRT vert phosphore avec entrelacement, sceau de pureté animé par physique pendulaire, colonne `AUSPEX` rétractable avec vraies données système).
2. **`ia-junior/`** — Assistant éducatif et sécurisé pour enfants/ados avec barrières de comportement écrites en dur, drag & drop (texte, PDF, images), SafeSearch STRICT et **mode Compagnon** (petit robot animé façon *Trombi/Shimeji* intégré).

---

## Prérequis

- Linux (Ubuntu recommandé) avec **Python 3.10+**
- **[Ollama](https://ollama.com/)** installé et démarré avec au moins un modèle (ex. `ollama pull gemma4:e4b`)
- Paquets Python :
  ```bash
  pip install -r requirements.txt
  ```
  *(Optionnel sous Ubuntu pour l'analyse de PDF et la capture d'écran Wayland dans IA Junior : `poppler-utils` et `python3-dbus`.)*

---

## 1. COGITATOR MK-IV (`cogitator-mk4/`)

```bash
python3 cogitator-mk4/mon_ia_app.py
```

### Fonctionnalités
- **Détection automatique des modèles Ollama** : le menu déroulant s’adapte dynamiquement au nombre de modèles installés sur la machine (0, 1, 2, 10+), s’ajuste aux capacités (`tools` / `thinking`) de chaque modèle via `/api/show`, et **décharge automatiquement l’ancien modèle de la RAM** (`keep_alive=0`).
- **Bouton `DÉCHARGER`** et déchargement automatique de tous les modèles à la fermeture.
- **Éditeur `PROMPT`** par modèle (`cogitator-mk4/prompts/<modele>.txt`).
- **Boutons `JOINDRE` / `SAUVER`** pour injecter une fiche `.txt`/`.md` ou sauvegarder la dernière réponse sans écraser.
- **Colonne droite rétractable `AUSPEX`** (CPU, température `k10temp`/`coretemp`, RAM, disque, réseau, uptime, statut Ollama).
- **Sceau de pureté interactif** : bouge quand on déplace la fenêtre ; clic (ou `F11`) pour basculer en plein écran.
- **Zone de saisie redimensionnable** (3 lignes par défaut) avec cadenas de verrouillage.

---

## 2. IA Junior & Mode Compagnon (`ia-junior/`)

```bash
python3 ia-junior/ia_junior.py
```

### Barrières de sécurité écrites en dur
- Modèle verrouillé sur **`gemma4:e4b`** (aucun sélecteur de modèle).
- **Aucun accès libre** aux fichiers locaux ni aux informations système.
- Règles de comportement non modifiables dans `HARDCODED_SYSTEM_PROMPT` (mode tuteur bienveillant, refus des sujets inappropriés, rappel vie privée).
- Filtre déterministe Python avant l’envoi et sur les résultats web.
- Recherche web **DuckDuckGo SafeSearch STRICT** (`kp=1`), sans publicités ni domaines bloqués.
- Journal parental local horodaté : `~/.local/share/ia-junior/historique_parental.log`.
- Déchargement automatique du modèle à la fermeture.

### Fonctionnalités
- **Drag & drop** (texte, PDF via `pdftotext`, images via la vision native de `gemma4:e4b`).
- **Option `💭 Voir mes idées`** pour afficher/cacher le raisonnement.
- **Mode Compagnon intégré** : bouton **`🚶 Mode Compagnon`** qui transforme la fenêtre en petit robot animé se promenant en bas de l’écran, avec bulle rapide et **`📸 Aide-moi à l’écran`** (portail de capture Ubuntu).

---

## Licence

MIT — voir [LICENSE](LICENSE).
