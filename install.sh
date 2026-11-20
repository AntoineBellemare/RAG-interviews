#!/usr/bin/env bash
# Install Interview Explorer on macOS or Linux.
#
# On a Mac, double-click "Install Interview Explorer.command", which runs this script. It installs
# uv and Ollama when they are missing, sets up Python, creates a launcher, then opens the app on its
# Setup page, where the models for this computer are chosen, downloaded and tested.
#
# With any option, the models are set up in the terminal instead, for scripted installs:
#
#   ./install.sh [--dry-run] [--yes] [--reset] [--answer-model NAME] [--in-console]
#
# Running it again is safe. Finished steps and downloads are reused.
set -euo pipefail
cd "$(dirname "$0")"
HERE="$(pwd)"
MIN_FREE_GB=10

DRY=0
YES=0
SCRIPTED=0
PYARGS=()
for arg in "$@"; do
  SCRIPTED=1
  case "$arg" in
    --dry-run) DRY=1 ;;
    --yes) YES=1 ;;
    --in-console) continue ;;
  esac
  PYARGS+=("$arg")
done

step() { printf '\n== %s\n' "$1"; }
ask() {
  { [ "$YES" = 1 ] || [ "$SCRIPTED" = 0 ]; } && return 0  # a double-click run asked once, at the start
  read -r -p "$1 [Y/n] " answer
  [[ -z "$answer" || "$answer" =~ ^([yY]|yes|o|oui)$ ]]
}

echo "Interview Explorer setup"
[ "$DRY" = 1 ] && echo "Dry run. Nothing will be installed, downloaded or changed."
if [ "$SCRIPTED" = 0 ]; then
  echo
  echo "This sets up Interview Explorer for your account. When they are missing, it installs uv"
  echo "(it manages Python) and Ollama (it runs the answer model), both free. Then it downloads about"
  echo "2 GB of Python packages, which takes 5 to 20 minutes. The models come next, in your browser."
  echo
  read -r -p "Press Enter to start, or close this window to cancel. " _
fi

step "Checking this computer"
free_gb=$(df -Pk "$HOME" | awk 'NR==2 {printf "%d", $4 / 1048576}')
echo "$free_gb GB free on the drive that holds your home folder"
if [ "$free_gb" -lt "$MIN_FREE_GB" ] && [ "$DRY" = 0 ]; then
  echo "The setup needs at least $MIN_FREE_GB GB free there, and the models 10 to 25 GB more."
  echo "Free some space (empty the Trash, remove large files you no longer need), then run the setup again."
  exit 1
fi
if [ "$(uname)" = "Darwin" ] && [ "$(uname -m)" != "arm64" ]; then
  echo "This Mac has an Intel processor. The models run on the processor there, at minutes per answer."
fi

step "Checking tools"
OLLAMA_PATHS="/Applications/Ollama.app/Contents/Resources:$HOME/Applications/Ollama.app/Contents/Resources"
export PATH="$HOME/.local/bin:$PATH:$OLLAMA_PATHS"
if ! command -v uv >/dev/null 2>&1; then
  echo "uv (the Python package manager) is not installed."
  if [ "$DRY" = 1 ]; then echo "Would install uv from astral.sh."
  elif ask "Install uv now?"; then
    echo "Installing uv"
    curl -LsSf https://astral.sh/uv/install.sh | sh
    command -v uv >/dev/null 2>&1 || { echo "uv did not install. Check the internet connection and run the setup again."; exit 1; }
  else echo "The setup needs uv. Stopping."; exit 1; fi
fi
command -v uv >/dev/null 2>&1 && echo "uv        $(uv --version)"

if ! command -v ollama >/dev/null 2>&1; then
  echo "Ollama (it runs the answer model) is not installed."
  if [ "$DRY" = 1 ]; then echo "Would install Ollama."
  elif ask "Install Ollama now?"; then
    if [ "$(uname)" = "Darwin" ]; then
      echo "Downloading Ollama for macOS"
      zip="$(mktemp -d)/Ollama-darwin.zip"
      curl -fL --progress-bar -o "$zip" https://ollama.com/download/Ollama-darwin.zip
      apps=/Applications
      [ -w "$apps" ] || { apps="$HOME/Applications"; mkdir -p "$apps"; }
      ditto -x -k "$zip" "$apps"
      rm -f "$zip"
      echo "Installed Ollama in $apps. Starting it."
      open -g "$apps/Ollama.app" || true
    else
      curl -fsSL https://ollama.com/install.sh | sh
    fi
    command -v ollama >/dev/null 2>&1 || { echo "Ollama did not install. Install it from https://ollama.com/download, then run this setup again."; exit 1; }
  else echo "The setup needs Ollama. Stopping."; exit 1; fi
fi
command -v ollama >/dev/null 2>&1 && echo "Ollama    $(ollama --version 2>/dev/null | tail -1)"

# Ollama's model server keeps copies of recent prompts in memory, up to 8 GB, which can fill the
# computer during long tasks. LLAMA_ARG_CACHE_RAM=0 turns the copies off.
step "Ollama memory setting"
if [ "$(uname)" = "Darwin" ]; then
  agent="$HOME/Library/LaunchAgents/org.interview-explorer.ollama-memory.plist"
  if [ "$DRY" = 1 ]; then
    echo "Would set LLAMA_ARG_CACHE_RAM=0 for Ollama at each login ($agent)."
  else
    mkdir -p "$HOME/Library/LaunchAgents"
    cat > "$agent" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>org.interview-explorer.ollama-memory</string>
  <key>ProgramArguments</key>
  <array><string>/bin/launchctl</string><string>setenv</string><string>LLAMA_ARG_CACHE_RAM</string><string>0</string></array>
  <key>RunAtLoad</key><true/>
</dict>
</plist>
PLIST
    launchctl setenv LLAMA_ARG_CACHE_RAM 0 || true
    echo "Set LLAMA_ARG_CACHE_RAM=0 for Ollama, now and at each login. Ollama keeps no copies of recent prompts in memory."
    if pgrep -xq Ollama; then
      echo "Restarting Ollama so it uses the setting"
      osascript -e 'quit app "Ollama"' >/dev/null 2>&1 || true
      sleep 2
      open -g -a Ollama || true
    fi
  fi
else
  echo "On Linux, add Environment=LLAMA_ARG_CACHE_RAM=0 to the ollama service (sudo systemctl edit ollama)."
fi
export LLAMA_ARG_CACHE_RAM="${LLAMA_ARG_CACHE_RAM:-0}"  # an Ollama started from here inherits it

step "Setting up Python (the first run downloads about 2 GB, mostly PyTorch)"
if [ "$DRY" = 1 ]; then echo "Would run: uv sync --no-dev"
else
  uv sync --no-dev || { echo "Python setup failed. Check the internet connection and run the setup again."; exit 1; }
fi
[ -f frontend/dist/index.html ] || echo "The web interface (frontend/dist) is missing from this folder. Use the full release zip."

step "Launcher"
launcher="Start Interview Explorer.command"
if [ "$DRY" = 1 ]; then
  echo "Would create $launcher"
else
  cat > "$launcher" <<EOF
#!/usr/bin/env bash
# Starts Interview Explorer. Keep the window open while you use the app, and close it to stop the app.
cd "$HERE" || { echo "The Interview Explorer folder moved. Run Install Interview Explorer again from its new place."; read -r _; exit 1; }
export PATH="\$HOME/.local/bin:\$PATH:$OLLAMA_PATHS"
echo "Starting Interview Explorer. The app opens in your browser."
echo "Keep this window open while you use the app. Close it to stop the app."
uv run --no-dev python -m backend --open
EOF
  chmod +x "$launcher"
  echo "Created $launcher"
  if [ "$(uname)" = "Darwin" ] && [ -d "$HOME/Desktop" ]; then
    cp "$launcher" "$HOME/Desktop/Interview Explorer.command"
    chmod +x "$HOME/Desktop/Interview Explorer.command"
    echo "Created Interview Explorer on the desktop"
  fi
fi

if [ "$SCRIPTED" = 1 ]; then
  step "Choosing models for this computer"
  if [ "$DRY" = 1 ] && [ ! -d .venv ]; then
    echo "The model plan appears once Python is set up."
  else
    PYTHONIOENCODING=utf-8 uv run --no-dev python -m backend.install ${PYARGS[@]+"${PYARGS[@]}"} || { [ "$DRY" = 1 ] || exit 1; }
  fi
  echo
  if [ "$DRY" = 1 ]; then echo "Dry run finished."; else echo "Done. Start the app with $launcher."; fi
  exit 0
fi

step "Opening the app"
echo "The first part is done. The app starts now, and the browser opens on the Setup page, where the"
echo "models for this computer download. Keep the app window open while you use the app."
echo "Next time, start the app with Interview Explorer on the desktop."
if [ "$(uname)" = "Darwin" ]; then
  open "$launcher"
else
  exec "./$launcher"
fi
