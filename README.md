# Brother Center

Utilitaire graphique tout-en-un en **GTK 4 / Libadwaita** pour gérer les imprimantes multifonctions réseau **Brother** sous **Ubuntu (24.04 / 26.04 LTS)** et distributions basées sur Debian — une alternative Linux légère et native à *Brother iPrint&Scan*.

## Fonctionnalités

* **Tableau de bord temps réel** : état de l'imprimante (message LCD, état Veille / Prête / Impression, temps de fonctionnement), niveaux précis des consommables (toners CMJN ou monochrome, cartouches d'encre) via IPP direct, file d'attente CUPS (annulation de travaux, pause/reprise), génération de page de test et accès en un clic à l'interface Web intégrée de l'imprimante.
* **Impression complète** : sélection multiple ou glisser-déposer (PDF, PNG, JPEG, TXT), nombre de copies, plage de pages, couleur / niveaux de gris, recto-verso (bord long / court), format et type de support, mise à l'échelle et orientation. Les options s'adaptent automatiquement aux capacités réelles de votre imprimante (monochrome, recto-verso).
* **Numérisation & Photocopie** : prise en charge **AirScan / eSCL** (sans pilote) et des pilotes officiels Brother (**brscan3 / brscan4 / brscan5**, réseau et USB), vitre ou **chargeur automatique ADF (multi-pages)**, aperçu intégré, rotation ±90°, suppression de page, export **PDF multi-pages / PNG / JPEG** et **photocopie directe**.
* **Paramètres & Diagnostics** : auto-détection réseau ou configuration manuelle (imprimante CUPS, IP fixe, scanner), actualisation automatique des niveaux et vérification des dépendances système.

## Compatibilité

* **Systèmes** : Ubuntu 24.04 LTS, Ubuntu 26.04 LTS, Debian 12/13, Linux Mint 22+ et dérivés Debian/GNOME.
* **Imprimantes** : conçu et testé pour les multifonctions réseau Brother récents (séries `DCP-L`, `MFC-L`, `HL-L`, `DCP-J`, `MFC-J` compatibles **IPP Everywhere** / **AirPrint** / **eSCL**), et compatible avec les modèles plus anciens via CUPS et `brscan4`/`brscan5`.

## Installation

### 1. Depuis les Releases GitHub (recommandé)

Téléchargez le dernier fichier `.deb` depuis la page [Releases](https://github.com/airoine/brother-center/releases), puis installez-le :

```bash
sudo apt install ./brother-center_*_all.deb
```

L'application apparaît ensuite dans votre menu d'applications sous le nom **Brother Center** (ou se lance en ligne de commande via `brother-center`).

### 2. Depuis les sources

```bash
git clone https://github.com/airoine/brother-center.git
cd brother-center
./build-deb.sh
sudo apt install ./dist/brother-center_*_all.deb
```

Ou lancer directement sans installer le paquet :

```bash
./bin/brother-center
```

## Dépendances système

Installées automatiquement lors de l'installation du `.deb` :

`python3`, `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `python3-cups`, `python3-pil`, `cups-ipp-utils`, `sane-utils`, `sane-airscan`.

## Tests & Développement

Exécuter la suite de tests unitaires (hors-ligne, sans imprimante physique requise) :

```bash
python3 -m unittest discover -s tests -v
```

Valider le fichier `.desktop` et construire le paquet `.deb` :

```bash
desktop-file-validate data/brother-center.desktop
./build-deb.sh
```

Consultez [CONTRIBUTING.md](CONTRIBUTING.md) pour contribuer au projet.

## Licence

Distribué sous licence [GNU GPL v3.0](LICENSE).

> *Brother Center est un projet indépendant open-source et n'est ni affilié ni approuvé par Brother Industries, Ltd.*
