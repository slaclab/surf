# I2C register tables: hardware-validation handoff

[PR #1553](https://github.com/slaclab/surf/pull/1553) adds per-register I2C
access tables and PAC1954/TMP451 drivers and simulation models. Simulation and
driver regressions pass; the maintainer has also confirmed passing Vivado
synthesis. Review discussion and validation results are recorded on the PR.

Permanent documentation: [transport contract](../../../protocols/i2c/README.md),
[PAC1954](../../../devices/Microchip/pac1954/README.md) and
[TMP451](../../../devices/Ti/tmp451/README.md).

Remaining hardware checks:

- Full-board Vivado implementation and timing closure.
- Bench addressing, timing and error handling.
- Fitted shunt/range confirmation and temperature calibration.

Remove this handoff once the remaining checks are complete or tracked in an
owning hardware-validation issue.
