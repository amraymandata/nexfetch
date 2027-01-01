#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FRONTEND_DIR="${REPO_ROOT}/frontend"
BACKEND_DIR="${REPO_ROOT}/backend"
DIST_DIR="${REPO_ROOT}/dist/social-dx-macos"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Error: package_macos.sh must be executed on macOS with Xcode and CocoaPods." >&2
  exit 1
fi

command -v flutter >/dev/null 2>&1 || { echo "Flutter SDK not found in PATH." >&2; exit 1; }
command -v xcodebuild >/dev/null 2>&1 || { echo "Xcode command line tools not found." >&2; exit 1; }

mkdir -p "${DIST_DIR}"
cd "${FRONTEND_DIR}"
flutter pub get
flutter build macos --release

cp -R "${FRONTEND_DIR}/build/macos/Build/Products/Release/social_dx.app" "${DIST_DIR}/Social DX.app"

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
open -W "${HERE}/Social DX.app"
EOF
chmod +x "${DIST_DIR}/launch-socialdx.sh"
echo "Packaged macOS bundle ready at: ${DIST_DIR}"
