#!/usr/bin/env bash
# Устанавливает скрипты окна локально и создаёт команды s, win, inv. Повторный запуск обновляет их.
#   curl -fsSL https://raw.githubusercontent.com/Kovcheg-Systems/ops/main/setup.sh | bash
set -euo pipefail

main() {
  local raw="${RAW:-https://raw.githubusercontent.com/Kovcheg-Systems/ops/main}"
  local dir="${DIR:-/opt/kovcheg-ops}" bin="${BIN:-/usr/local/bin}" tmp f pair
  tmp="$(mktemp -d)"
  trap "rm -rf '$tmp'" EXIT
  for f in s.sh w.sh inv.sh; do   # сначала скачать и проверить всё, потом менять установленное
    curl -fsSL -m 30 "$raw/$f" -o "$tmp/$f"
    bash -n "$tmp/$f"
  done
  mkdir -p "$dir"
  cp "$tmp"/*.sh "$dir/"
  for pair in s:s.sh win:w.sh inv:inv.sh; do
    rm -f "$bin/${pair%:*}"
    printf '#!/bin/sh\nexec bash "%s/%s" "$@"\n' "$dir" "${pair#*:}" > "$bin/${pair%:*}"
    chmod 755 "$bin/${pair%:*}"
  done
  echo "ГОТОВО. Команды: s (состояние окна), win (настройка окна), inv (инвентаризация)."
}
main
