#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_NAME="brother-center"

VERSION="$(python3 -c "import sys; sys.path.insert(0, '${ROOT_DIR}'); import brother_center; print(brother_center.__version__)")"
APP_ID="$(python3 -c "import sys; sys.path.insert(0, '${ROOT_DIR}'); import brother_center; print(brother_center.APP_ID)")"

RPM_TOPDIR="${ROOT_DIR}/build/rpmbuild"
STAGE_DIR="${ROOT_DIR}/build/${PKG_NAME}-${VERSION}"
DIST_DIR="${ROOT_DIR}/dist"

rm -rf "${RPM_TOPDIR}" "${STAGE_DIR}"
mkdir -p \
  "${RPM_TOPDIR}/BUILD" \
  "${RPM_TOPDIR}/RPMS" \
  "${RPM_TOPDIR}/SOURCES" \
  "${RPM_TOPDIR}/SPECS" \
  "${RPM_TOPDIR}/SRPMS" \
  "${STAGE_DIR}" \
  "${DIST_DIR}"

cp -r "${ROOT_DIR}/brother_center" "${ROOT_DIR}/bin" "${ROOT_DIR}/data" "${ROOT_DIR}/LICENSE" "${ROOT_DIR}/README.md" "${STAGE_DIR}/"
find "${STAGE_DIR}" -name "__pycache__" -type d -exec rm -rf {} +

tar -C "${ROOT_DIR}/build" -czf "${RPM_TOPDIR}/SOURCES/${PKG_NAME}-${VERSION}.tar.gz" "${PKG_NAME}-${VERSION}"
cp "${ROOT_DIR}/packaging/${PKG_NAME}.spec" "${RPM_TOPDIR}/SPECS/${PKG_NAME}.spec"

rpmbuild \
  --define "_topdir ${RPM_TOPDIR}" \
  --define "pkg_version ${VERSION}" \
  --define "app_id ${APP_ID}" \
  -bb "${RPM_TOPDIR}/SPECS/${PKG_NAME}.spec"

BUILT_RPM="$(find "${RPM_TOPDIR}/RPMS/noarch" -name "${PKG_NAME}-${VERSION}-*.noarch.rpm" | head -n 1)"
if [[ -z "${BUILT_RPM}" ]]; then
  echo "Error: RPM file was not produced." >&2
  exit 1
fi

OUT_RPM="${DIST_DIR}/$(basename "${BUILT_RPM}")"
cp "${BUILT_RPM}" "${OUT_RPM}"
echo "RPM package built: ${OUT_RPM}"
