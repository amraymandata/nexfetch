#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FRONTEND_DIR="${REPO_ROOT}/frontend"
BACKEND_DIR="${REPO_ROOT}/backend"
DIST_DIR="${REPO_ROOT}/dist/social-dx-linux"

if [[ "$(uname -s)" != "Linux" ]]; then
  echo "Error: package_linux.sh must be executed on Linux (GTK3/Ninja/Clang toolchain)." >&2
  exit 1
fi

command -v flutter >/dev/null 2>&1 || { echo "Flutter SDK not found in PATH." >&2; exit 1; }
pkg-config --exists gtk+-3.0 || {
  echo "Missing Linux GTK development packages (libgtk-3-dev clang cmake ninja-build pkg-config)." >&2
  exit 1
}

mkdir -p "${DIST_DIR}"
cd "${FRONTEND_DIR}"
flutter pub get
flutter build linux --release

ARCH_DIR="x64"
if [[ "$(uname -m)" == "aarch64" ]]; then
  ARCH_DIR="arm64"
fi
cp -a "${FRONTEND_DIR}/build/linux/${ARCH_DIR}/release/bundle/." "${DIST_DIR}/"

PYTHON_BIN="${BACKEND_DIR}/.venv/bin/python"
if [[ -x "${PYTHON_BIN}" ]] && "${PYTHON_BIN}" -c "import PyInstaller" >/dev/null 2>&1; then
  (
    cd "${BACKEND_DIR}/packaging"
    "${PYTHON_BIN}" -m PyInstaller --clean --noconfirm --distpath "${DIST_DIR}/backend" socialdx_backend.spec
  )
fi

cat > "${DIST_DIR}/launch-socialdx.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_PID=""
cleanup() {
  if [[ -n "${BACKEND_PID}" ]] && kill -0 "${BACKEND_PID}" >/dev/null 2>&1; then
    kill "${BACKEND_PID}" || true
  fi
}
trap cleanup EXIT

if [[ -x "${HERE}/backend/social-dx-backend" ]]; then
  "${HERE}/backend/social-dx-backend" --host 127.0.0.1 --port 8000 &
  BACKEND_PID=$!
  sleep 2
fi
"${HERE}/social_dx"
EOF
chmod +x "${DIST_DIR}/launch-socialdx.sh"
echo "Packaged Linux bundle ready at: ${DIST_DIR}"
