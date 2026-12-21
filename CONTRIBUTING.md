# Contribuer à Brother Center

Les contributions (corrections, support de nouveaux modèles Brother, traductions, améliorations UI) sont les bienvenues !

## Environnement de développement

Installez les dépendances système sur Ubuntu / Debian :

```bash
sudo apt install python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 \
  python3-cups python3-pil cups-ipp-utils sane-utils sane-airscan desktop-file-utils
```

## Vérifications avant une Pull Request

```bash
python3 -m compileall -q brother_center bin/brother-center tests
python3 -m unittest discover -s tests -v
desktop-file-validate data/brother-center.desktop
./build-deb.sh
```

## Publier une nouvelle version

1. Mettre à jour `__version__` dans `brother_center/__init__.py`.
2. Créer et pousser un tag Git (ex. `v1.1.0`) :
   ```bash
   git tag -a v1.1.0 -m "Release v1.1.0"
   git push origin v1.1.0
   ```
   Le workflow GitHub Actions construira automatiquement le paquet `.deb` et créera la GitHub Release.
