#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_NAME="brother-center"
ARCH="all"

# Lire APP_ID et VERSION directement depuis brother_center/__init__.py (source unique de vérité)
VERSION="$(python3 -c "import sys; sys.path.insert(0, '${ROOT_DIR}'); import brother_center; print(brother_center.__version__)")"
APP_ID="$(python3 -c "import sys; sys.path.insert(0, '${ROOT_DIR}'); import brother_center; print(brother_center.APP_ID)")"

BUILD_DIR="${ROOT_DIR}/build/${PKG_NAME}_${VERSION}_${ARCH}"
DIST_DIR="${ROOT_DIR}/dist"
OUT_DEB="${DIST_DIR}/${PKG_NAME}_${VERSION}_${ARCH}.deb"

rm -rf "${BUILD_DIR}"
mkdir -p \
  "${BUILD_DIR}/DEBIAN" \
  "${BUILD_DIR}/usr/bin" \
  "${BUILD_DIR}/usr/lib/${PKG_NAME}" \
  "${BUILD_DIR}/usr/share/applications" \
  "${BUILD_DIR}/usr/share/icons/hicolor/scalable/apps" \
  "${DIST_DIR}"

# Copier le code Python (sans __pycache__)
cp -r "${ROOT_DIR}/brother_center" "${BUILD_DIR}/usr/lib/${PKG_NAME}/"
find "${BUILD_DIR}/usr/lib/${PKG_NAME}" -name "__pycache__" -type d -exec rm -rf {} +

# Copier le lanceur, le .desktop (nommé selon APP_ID pour Wayland/GNOME) et l'icône SVG
install -m 0755 "${ROOT_DIR}/bin/brother-center" "${BUILD_DIR}/usr/bin/brother-center"
install -m 0644 "${ROOT_DIR}/data/brother-center.desktop" "${BUILD_DIR}/usr/share/applications/${APP_ID}.desktop"
install -m 0644 "${ROOT_DIR}/data/brother-center.svg" "${BUILD_DIR}/usr/share/icons/hicolor/scalable/apps/${APP_ID}.svg"

# Normaliser les permissions des dossiers (conformité Debian policy)
find "${BUILD_DIR}/usr" -type d -exec chmod 0755 {} +
find "${BUILD_DIR}/usr/lib/${PKG_NAME}" -type f -exec chmod 0644 {} +

INSTALLED_SIZE="$(du -sk "${BUILD_DIR}/usr" | awk '{print $1}')"

cat > "${BUILD_DIR}/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: ${ARCH}
Installed-Size: ${INSTALLED_SIZE}
Maintainer: airoine <airoine@users.noreply.github.com>
Homepage: https://github.com/airoine/brother-center
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, python3-cups, python3-pil, cups-ipp-utils, sane-utils, sane-airscan
Recommends: cups
Description: Utilitaire tout-en-un pour imprimantes réseau Brother sur Linux
 Brother Center regroupe dans une interface native GTK 4 / Libadwaita :
  - le suivi en temps réel des niveaux de toner/encre et de l'état imprimante ;
  - l'impression de documents (PDF, images, texte) avec détection automatique
    des capacités matérielles (couleur/monochrome, recto-verso) ;
  - la numérisation Vitre et Chargeur automatique (ADF) multi-pages avec
    aperçu, rotation, export PDF/PNG/JPEG et photocopie directe ;
  - la gestion de la file d'impression CUPS et l'accès rapide à l'interface Web.
EOF

cat > "${BUILD_DIR}/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
exit 0
EOF
chmod 0755 "${BUILD_DIR}/DEBIAN/postinst"

dpkg-deb --build --root-owner-group "${BUILD_DIR}" "${OUT_DEB}"
echo "Paquet construit : ${OUT_DEB}"
