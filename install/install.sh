#!/usr/bin/env bash
# Install HW Lifecycle Tracker on Linux, macOS or Raspberry Pi.
#   Online:   ./install/install.sh
#   Offline:  put the offline bundle's wheels/ folder next to this repo, then ./install/install.sh --offline
#   Service:  sudo ./install/install.sh --service      (Linux systemd: starts on boot)
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
OFFLINE=0; SERVICE=0
for arg in "$@"; do
  case "$arg" in
    --offline) OFFLINE=1 ;;
    --service) SERVICE=1 ;;
    *) echo "Unknown option $arg"; exit 1 ;;
  esac
done
[ -d "$ROOT/wheels" ] && [ "$OFFLINE" = 0 ] && echo "Found wheels/ - installing offline" && OFFLINE=1

PY="$(command -v python3 || true)"
if [ -z "$PY" ]; then
  echo "Python 3.10+ is needed. Install it first:"
  echo "  Ubuntu/Debian: sudo apt install python3 python3-venv     macOS: brew install python   (or python.org)"
  exit 1
fi
"$PY" - <<'EOF' || { echo "Python 3.10 or newer is required"; exit 1; }
import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)
EOF

echo "Creating virtual environment in .venv"
"$PY" -m venv .venv
PIP=".venv/bin/pip"
if [ "$OFFLINE" = 1 ]; then
  "$PIP" install --no-index --find-links "$ROOT/wheels" -r requirements.txt
  "$PIP" install --no-index --find-links "$ROOT/wheels" -r requirements-optional.txt || echo "(OCR extras not in bundle - skipped)"
else
  "$PIP" install --upgrade pip >/dev/null
  "$PIP" install -r requirements.txt
  "$PIP" install -r requirements-optional.txt || echo "(OCR extras skipped)"
fi

if [ ! -f .env ]; then
  cp .env.example .env
  SECRET="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
  APIKEY="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(24))')"
  PASS="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(9))')"
  sed -i.bak -e "s|^SECRET_KEY=.*|SECRET_KEY=$SECRET|" -e "s|^API_KEY=.*|API_KEY=$APIKEY|" \
             -e "s|^ADMIN_PASSWORD=.*|ADMIN_PASSWORD=$PASS|" .env && rm -f .env.bak
  echo "Created .env - admin password: $PASS  (change it in .env)"
fi

if [ "$SERVICE" = 1 ]; then
  if ! command -v systemctl >/dev/null; then echo "systemd not found - run ./start.sh instead"; exit 1; fi
  sed -e "s|@ROOT@|$ROOT|g" -e "s|@USER@|${SUDO_USER:-$USER}|g" install/hwtrack.service > /etc/systemd/system/hwtrack.service
  systemctl daemon-reload && systemctl enable --now hwtrack
  echo "Service installed: systemctl status hwtrack"
fi

cat > start.sh <<EOF
#!/usr/bin/env bash
cd "$ROOT" && exec .venv/bin/python run.py "\$@"
EOF
chmod +x start.sh
echo
echo "Done. Start with:  ./start.sh        (first time with demo data: ./start.sh --seed)"
