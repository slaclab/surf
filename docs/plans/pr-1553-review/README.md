# PR 1553 second-pass review

## Scope and status

Analyze the seven unresolved comments on [PR 1553](https://github.com/slaclab/surf/pull/1553)
at head `f7cdcb6fada13e84af0b24db71127598303aed52`, as of 2026-12-04.
The eight first-round threads are resolved. Analysis initially used existing
Git objects from an unrelated branch. At the user's request, switched to
`i2c-register-tables` and implemented items 1-6 below. Item 7 (splitting tests by
vendor) is explicitly excluded. The user subsequently requested committing and
pushing the completed changes. No GitHub replies were posted.

## Findings and recommended disposition

1. [Single-device decode](https://github.com/slaclab/surf/pull/1553#discussion_r4790781878):
   accept as a blocking functional issue. The bridge reserves one device-index
   bit even for a one-entry map. With eight-bit pointers, address `0x400`
   selects index 1; with sixteen-bit pointers, `0x40000` does the same.
   A zero-based one-entry map consequently returns DECERR without issuing I2C.
   `AxiLiteCrossbar` preserves the configured base bits on both address channels,
   so the reviewer describes a real integration scenario. Select the sole entry
   explicitly when map length is one, retaining bounds checks for larger maps.
   The base revision also indexes the array using the extra bit; it does not
   explicitly alias index 1 to index 0. Historical Vivado optimization is
   unverified and must not be presented as established VHDL behavior.
   The suggested use of `DEVICE_MAP_G'low` does not establish general nonzero-based
   map support: `i2cSelectOut` remains indexed from zero through length minus one.
2. [Stale plan](https://github.com/slaclab/surf/pull/1553#discussion_r4790781899):
   accept. The plan still says eight driver cases and omits completed OOC
   synthesis reported in the PR. There are twelve parameter-expanded cases in
   the source. Retain a current hardware-validation handoff only if it has an
   owner/use; otherwise remove the completed plan after preserving durable notes.
   Keep OOC synthesis separate from outstanding full-board implementation/timing.
3. [TI imports](https://github.com/slaclab/surf/pull/1553#discussion_r4790781932):
   accept the ordering/alignment cleanup; no intended behavior change.
4. [Deprecated Rogue call](https://github.com/slaclab/surf/pull/1553#discussion_r4790781966):
   accept both replacements. Local Rogue `_Device.py` confirms
   `readAndCheckBlocks` warns and forwards directly to `readAndWaitBlocks`.
5. [Power vectors](https://github.com/slaclab/surf/pull/1553#discussion_r4790781988):
   accept as test strengthening, not evidence of a production conversion bug.
   Four existing rows have power twice the product of their voltage and current.
   The suggested raw power `0xE0000000` produces -80/-40/-80/-40 W under the
   current conversion formula, consistent with the proposed voltage/current pairs.
   Add the product assertion for these deliberately consistent synthetic samples.
   Existing fixed power expectations already detect a simple factor-of-two
   implementation mutation; the stronger benefit is an independent physical
   consistency check against a mistaken expected-value derivation.
6. [Node descriptions](https://github.com/slaclab/surf/pull/1553#discussion_r4790782004):
   accept. TMP451 link nodes and commands in both drivers still lack descriptions.
   Explain units, write aliases and refresh/conversion side effects without
   changing their names or access behavior.
7. [Vendor test directories](https://github.com/slaclab/surf/pull/1553#discussion_r4790782032):
   optional organization improvement; reasonable to defer to limit this revision.
   If taken, update CI paths and README links. Keep shared fixtures from requiring
   Rogue at collection time for unrelated simulator-only device tests.

## Implementation and validation

The bridge selects the sole map entry without interpreting the crossbar base as
a device index. The existing testbench is parameterized; four added cases cover
single-device 8/16-bit legacy maps, an 8-bit table map, and a three-device map.
Reads/writes exercise high base bits, response backpressure, invalid-index
rejection without wire activity, and reset recovery. The original full wire
scenario remains selected independently. Production interfaces are unchanged.

Driver changes add missing descriptions, align/order the TMP451 import, replace
both deprecated Rogue calls, and use consistent power vectors with a product
assertion. The original task plan and permanent transport/test READMEs are
updated. The combined driver suite and its CI path remain intact.

Validation on 2026-12-04:

- Negative control: `single-legacy-8` fails on the unmodified PR bridge at
  address `0x480`, returning DECERR instead of OKAY. Log:
  `/tmp/pr1553-negative.log` (temporary local evidence).
- `.venv/bin/python -m pytest -n 0 -vv tests/protocols/i2c/test_I2cRegTable.py`:
  **5 passed**, GHDL 6.0.0 and cocotb 2.1.0.
- Actual Rogue driver suite: **12 passed**, using
  `/Users/bareese/miniforge3/envs/rogue_build/bin/python`,
  `PYTHONPATH="$PWD/python:/Users/bareese/rogue/python"`,
  `DYLD_LIBRARY_PATH=/Users/bareese/rogue/lib`, and
  `-m pytest --confcutdir=tests/devices -q tests/devices/test_Pac1954Tmp451.py`.
  Rogue version `v6.15.0-70-g07abf8187`; the injected transaction-error message
  is expected negative-path coverage. Process exited successfully.
- `make MODULES="$PWD" import`: passed outside the filesystem sandbox after
  Tcl could not create command temporary files inside it.
- VSG **3.36.0**, bridge and testbench: zero violations. Upgraded the local
  `.venv` from 3.35.0 to the branch's required version.
- Flake8 on all edited Python files, I2C compliance-baseline check, and
  `git diff --check`: passed.

No new Vivado synthesis, implementation/timing or hardware validation was run.
The original task plan distinguishes previous OOC synthesis from this revision.
Historical Vivado handling of the invalid array index remains unverified.
Before publishing, update PR release-note wording to clarify that invalid-device
DECERR applies to multi-device maps; no PR metadata was changed in this task.
