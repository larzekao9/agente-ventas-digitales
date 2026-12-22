#!/usr/bin/env bash
# Cambia la clave de Claude por una oficial de Anthropic. Uso: ssh -t nextjs-server sudo agente-poner-clave
# La clave no se muestra ni queda en el historial, y solo se guarda si responde.
set -euo pipefail; umask 077
F=/etc/agente-ventas/agente.env
read -rsp "Pega la clave de Claude (no se verá) y pulsa Enter: " K; echo
[[ $K =~ ^sk-ant-[A-Za-z0-9_-]{20,}$ ]] || { echo "Eso no parece una clave oficial de Anthropic (empieza con sk-ant-)."; exit 1; }
M=$(sed -n 's/^ANTHROPIC_MODEL=//p' "$F" | tail -1 | tr -d "\"'"); M=${M:-claude-sonnet-4-6}
C=$(printf 'header = "x-api-key: %s"\n' "$K" | curl -s -m 40 -K - -o /tmp/claude.$$ -w '%{http_code}' https://api.anthropic.com/v1/messages \
  -H 'anthropic-version: 2023-06-01' -H 'content-type: application/json' \
  -d "{\"model\":\"$M\",\"max_tokens\":10,\"messages\":[{\"role\":\"user\",\"content\":\"di ok\"}]}") || true
if [[ $C != 200 ]]; then echo "Claude respondió $C: $(head -c 300 /tmp/claude.$$ 2>/dev/null)"; rm -f /tmp/claude.$$; echo "No cambié nada."; exit 1; fi
rm -f /tmp/claude.$$; cp -p "$F" "$F.anterior"
sed -i '/^ANTHROPIC_API_KEY=/d; /^ANTHROPIC_BASE_URL=/d' "$F"
printf 'ANTHROPIC_API_KEY=%s\nANTHROPIC_BASE_URL=\n' "$K" >> "$F"
systemctl restart agente-ventas; sleep 5
curl -fsS -m 5 -o /dev/null http://127.0.0.1:8100/health && echo "Listo: el agente ya usa tu clave." || { cp -p "$F.anterior" "$F"; systemctl restart agente-ventas; echo "No arrancó; volví a la anterior."; exit 1; }
