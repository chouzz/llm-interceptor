#!/usr/bin/env bash
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)/plugin"
DST="$HOME/.hermes/plugins/llm-interceptor"

case "${1:-link}" in
  link)
    mkdir -p "$HOME/.hermes/plugins"
    [ -L "$DST" ] && unlink "$DST"
    ln -s "$SRC" "$DST"
    echo "linked: $DST -> $SRC"
    echo "next: hermes plugins enable llm-interceptor"
    echo "next: Desktop -> Capabilities -> Plugins -> enable llm-interceptor"
    ;;
  unlink)
    unlink "$DST" 2>/dev/null || rm -rf "$DST"
    echo "unlinked: $DST"
    ;;
  status)
    ls -l "$DST" 2>/dev/null || echo "not installed"
    ;;
  *)
    echo "usage: $0 [link|unlink|status]"
    exit 1
    ;;
esac
