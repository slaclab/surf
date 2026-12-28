#!/bin/sh
#-----------------------------------------------------------------------------
# This file is part of the 'SLAC Firmware Standard Library'. It is subject to
# the license terms in the LICENSE.txt file found in the top-level directory
# of this distribution and at:
#    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
# No part of the 'SLAC Firmware Standard Library', including this file, may be
# copied, modified, propagated, or distributed except according to the terms
# contained in the LICENSE.txt file.
#-----------------------------------------------------------------------------
set -eu

if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
  echo "usage: $0 SPEC_MD OUTPUT_PDF [CSS_FILE]" >&2
  exit 1
fi

if ! command -v pandoc >/dev/null 2>&1; then
  echo "pandoc is required to render protocol specs" >&2
  exit 1
fi

PROTOCOL_SPEC_PDF=1
export PROTOCOL_SPEC_PDF
SPEC_MD=$1
OUTPUT_PDF=$2
CSS_FILE=${3:-}
RESOURCE_PATH=$(dirname "$SPEC_MD")
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PROTOCOL_SPEC_SOURCE_DIR=$RESOURCE_PATH
PROTOCOL_SPEC_SOURCE_NAME=$(basename "$SPEC_MD")
export PROTOCOL_SPEC_SOURCE_DIR PROTOCOL_SPEC_SOURCE_NAME
HEADER_FILE=
TEMP_HTML=
TEMP_DIR=

cleanup() {
  if [ -n "${TEMP_DIR:-}" ] && [ -d "$TEMP_DIR" ]; then
    rm -rf "$TEMP_DIR"
  fi
  if [ -n "${HEADER_FILE:-}" ] && [ -f "$HEADER_FILE" ]; then
    rm -f "$HEADER_FILE"
  fi
  if [ -n "${TEMP_HTML:-}" ] && [ -f "$TEMP_HTML" ]; then
    rm -f "$TEMP_HTML"
  fi
}

trap cleanup EXIT

PDF_ENGINE=${PDF_ENGINE:-}
CHROME_BIN=${CHROME_BIN:-}

find_chrome() {
  for candidate in \
    "$CHROME_BIN" \
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
    "/Applications/Chromium.app/Contents/MacOS/Chromium" \
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge" \
    google-chrome \
    chromium \
    chromium-browser \
    microsoft-edge; do
    if [ -n "$candidate" ] && command -v "$candidate" >/dev/null 2>&1; then
      printf '%s\n' "$candidate"
      return 0
    fi
    if [ -n "$candidate" ] && [ -x "$candidate" ]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

if [ -z "$PDF_ENGINE" ]; then
  if CHROME_BIN=$(find_chrome); then
    PDF_ENGINE=chrome
  else
    for candidate in weasyprint wkhtmltopdf pagedjs-cli; do
      if command -v "$candidate" >/dev/null 2>&1; then
        PDF_ENGINE=$candidate
        break
      fi
    done
  fi
elif [ "$PDF_ENGINE" = "chrome" ] || [ "$PDF_ENGINE" = "chromium" ]; then
  if ! CHROME_BIN=$(find_chrome); then
    echo "PDF_ENGINE=$PDF_ENGINE was requested, but no Chrome-compatible browser was found" >&2
    exit 1
  fi
elif ! command -v "$PDF_ENGINE" >/dev/null 2>&1; then
  echo "PDF_ENGINE=$PDF_ENGINE was requested, but it is not in PATH" >&2
  exit 1
fi

render_html() {
  "$SCRIPT_DIR/render_protocol_spec.sh" "$SPEC_MD" "$1" "$CSS_FILE"
}

if [ "$PDF_ENGINE" = "chrome" ] || [ "$PDF_ENGINE" = "chromium" ]; then
  TEMP_DIR=$(mktemp -d)
  TEMP_HTML="$TEMP_DIR/spec.html"
  render_html "$TEMP_HTML"
  "$CHROME_BIN" \
    --headless \
    --disable-gpu \
    --user-data-dir="$TEMP_DIR/browser-profile" \
    --no-pdf-header-footer \
    --print-to-pdf="$OUTPUT_PDF" \
    "file://$TEMP_HTML"
  exit 0
fi

if [ -z "$PDF_ENGINE" ]; then
  echo "No supported PDF engine found." >&2
  echo "Install Google Chrome, Chromium, weasyprint, wkhtmltopdf, or pagedjs-cli." >&2
  echo "Or set PDF_ENGINE or CHROME_BIN to a supported renderer." >&2
  exit 1
fi

if ! command -v "$PDF_ENGINE" >/dev/null 2>&1; then
  echo "PDF_ENGINE=$PDF_ENGINE was requested, but it is not in PATH" >&2
  exit 1
fi

if [ -z "${XDG_CACHE_HOME:-}" ]; then
  XDG_CACHE_HOME=${TMPDIR:-/tmp}/protocol-spec-cache
  export XDG_CACHE_HOME
fi
mkdir -p "$XDG_CACHE_HOME/fontconfig"

if [ -n "$CSS_FILE" ]; then
  HEADER_FILE=$(mktemp)
  {
    printf '<style>\n'
    cat "$CSS_FILE"
    printf '\n</style>\n'
  } >"$HEADER_FILE"

  pandoc \
    --from gfm+yaml_metadata_block \
    --lua-filter="$SCRIPT_DIR/protocol_spec.lua" \
    --to html5 \
    --standalone \
    --embed-resources \
    --toc \
    --resource-path="$RESOURCE_PATH" \
    --include-in-header="$HEADER_FILE" \
    --pdf-engine="$PDF_ENGINE" \
    --output "$OUTPUT_PDF" \
    "$SPEC_MD"
else
  pandoc \
    --from gfm+yaml_metadata_block \
    --lua-filter="$SCRIPT_DIR/protocol_spec.lua" \
    --to html5 \
    --standalone \
    --embed-resources \
    --toc \
    --resource-path="$RESOURCE_PATH" \
    --pdf-engine="$PDF_ENGINE" \
    --output "$OUTPUT_PDF" \
    "$SPEC_MD"
fi
