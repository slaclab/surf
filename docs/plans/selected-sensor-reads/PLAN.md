# Selected sensor reads

Pac1954 and Tmp451 use the [Rogue PR #1635](https://github.com/slaclab/rogue/pull/1635)
`pollWithReadBlocks` decorator. Explicit reads, selected reads, polling and
bulk operations share ordered register access.

With Rogue `6f68bd670`, all 41 emulated sensor and BoardMonitor tests passed,
including the check that recursive board reads acquire each sensor once.
With the v6.15.0 Python sources and local native library, eight targeted
compatibility checks passed. The two sensors fail at construction with
an upgrade message. Other vendor devices remain importable and Rev1 starts.
Update the constructor messages and docs with the first supporting Rogue
release when it ships. Physical hardware validation remains open.
