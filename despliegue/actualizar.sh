#!/usr/bin/env bash
# Publica lo último de agente-ventas (repositorio privado, con llave de solo lectura).
# Si algo falla (pruebas o arranque), restaura la versión anterior.
set -euo pipefail
REPO="${AGENTE_REPO:-git@github.com:larzekao9/agente-ventas-digitales.git}"
B=/srv/agente-ventas
E=/var/lib/agente-ventas-deploy
FORZAR=0; [[ ${1:-} == --forzar ]] && FORZAR=1
exec 9>/run/actualizar-agente-ventas.lock; flock -n 9 || exit 0

como() { runuser -u agente-deploy -- env HOME="$E" "$@"; }
log() { echo "[agente-ventas] $*"; }

nuevo=$(timeout 30 como git ls-remote "$REPO" refs/heads/main | cut -f1)
[[ $nuevo =~ ^[0-9a-f]{40}$ ]] || { log "no se pudo consultar GitHub"; exit 0; }
if (( ! FORZAR )); then
  [[ -L $B/app && $nuevo == "$(cat "$B/app/.version" 2>/dev/null || true)" ]] && exit 0
  [[ $nuevo == "$(cat "$E/rechazado" 2>/dev/null || true)" ]] && exit 0
fi

dir=$B/releases/$(date +%Y%m%d-%H%M%S)-${nuevo:0:7}
activada=0
limpiar() { (( activada )) || rm -rf -- "$dir"; }
trap limpiar EXIT
rechazar() { log "$1"; echo "$nuevo" > "$E/rechazado"; exit 1; }

log "preparando ${nuevo:0:7}"
umask 027
como git clone -q "$REPO" "$dir" || { log "falló la descarga, se reintenta"; exit 1; }
como git -C "$dir" checkout -q --detach "$nuevo"
como bash -c "cd '$dir' && timeout 600 uv sync --frozen --no-dev" || rechazar "falló uv sync"
como bash -c "echo $nuevo > '$dir/.version'"
chgrp -R agente-ventas "$dir"; chmod -R g+rX,o-rwx "$dir"

activar() { ln -sfn "$1" "$B/app.nuevo" && mv -T "$B/app.nuevo" "$B/app" && systemctl restart agente-ventas; }
sano() {
  local i
  for i in $(seq 1 20); do curl -fsS -m 2 -o /dev/null http://127.0.0.1:8100/health 2>/dev/null && break; sleep 1; done
  sleep 3
  curl -fsS -m 3 -o /dev/null http://127.0.0.1:8100/health && [[ $(systemctl show agente-ventas -p NRestarts --value) == 0 ]]
}

anterior=$(readlink -f "$B/app" || true)
activada=1
systemctl reset-failed agente-ventas 2>/dev/null || true
if activar "$dir" && sano; then
  rm -f "$E/rechazado"; log "publicado ${nuevo:0:7}"
else
  log "la versión nueva no responde"
  journalctl -u agente-ventas -n 10 --no-pager || true
  if [[ -n $anterior && -d $anterior ]]; then
    log "vuelvo a la anterior"; systemctl reset-failed agente-ventas 2>/dev/null || true
    activar "$anterior" && sano && log "versión anterior restaurada" || log "ATENCIÓN: la anterior tampoco responde"
    activada=0
  fi
  echo "$nuevo" > "$E/rechazado"; exit 1
fi

ls -1d "$B/releases/2"* | sort -r | tail -n +4 | while read -r v; do [[ $v == "$(readlink -f "$B/app")" ]] || rm -rf -- "$v"; done
