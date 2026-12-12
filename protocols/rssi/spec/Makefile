#-----------------------------------------------------------------------------
# This file is part of the 'SLAC Firmware Standard Library'. It is subject to
# the license terms in the LICENSE.txt file found in the top-level directory
# of this distribution and at:
#    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
# No part of the 'SLAC Firmware Standard Library', including this file, may be
# copied, modified, propagated, or distributed except according to the terms
# contained in the LICENSE.txt file.
#-----------------------------------------------------------------------------
ROOT_DIR := $(abspath $(CURDIR)/../../..)
SPEC_MD := $(CURDIR)/rssi-v1.md
STYLE_CSS := $(ROOT_DIR)/docs/protocol-specs/protocol-spec.css
RENDER_SCRIPT := $(ROOT_DIR)/scripts/render_protocol_spec.sh
PDF_RENDER_SCRIPT := $(ROOT_DIR)/scripts/render_protocol_pdf.sh
OUT_DIR := $(ROOT_DIR)/build/specs/protocols/rssi
OUT_HTML := $(OUT_DIR)/rssi-v1.html
OUT_PDF := $(OUT_DIR)/rssi-v1.pdf
RENDER_FILTER := $(ROOT_DIR)/scripts/protocol_spec.lua
COMPANIONS := $(OUT_DIR)/open-questions.html $(OUT_DIR)/STYLE.html
ASSETS := $(wildcard $(CURDIR)/assets/*.svg)

.PHONY: html pdf clean
html: $(OUT_HTML) $(COMPANIONS)
pdf: html $(OUT_PDF)

$(OUT_HTML): $(SPEC_MD) $(STYLE_CSS) $(RENDER_SCRIPT) $(ASSETS) $(RENDER_FILTER)
	mkdir -p "$(OUT_DIR)"
	"$(RENDER_SCRIPT)" "$(SPEC_MD)" "$@" "$(STYLE_CSS)"

$(OUT_PDF): $(SPEC_MD) $(STYLE_CSS) $(PDF_RENDER_SCRIPT) $(RENDER_SCRIPT) $(CURDIR)/open-questions.md $(ASSETS) $(RENDER_FILTER)
	mkdir -p "$(OUT_DIR)"
	"$(PDF_RENDER_SCRIPT)" "$(SPEC_MD)" "$@" "$(STYLE_CSS)"

$(OUT_DIR)/open-questions.html: $(CURDIR)/open-questions.md $(STYLE_CSS) $(RENDER_SCRIPT) $(RENDER_FILTER)
	mkdir -p "$(OUT_DIR)"
	"$(RENDER_SCRIPT)" "$<" "$@" "$(STYLE_CSS)"

$(OUT_DIR)/STYLE.html: $(ROOT_DIR)/docs/protocol-specs/STYLE.md $(STYLE_CSS) $(RENDER_SCRIPT) $(RENDER_FILTER)
	mkdir -p "$(OUT_DIR)"
	"$(RENDER_SCRIPT)" "$<" "$@" "$(STYLE_CSS)"

clean:
	rm -f "$(OUT_HTML)" "$(OUT_PDF)" $(COMPANIONS)
