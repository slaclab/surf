# NULL at a full RSSI receive window

Determine whether a sequence-consuming NULL can overwrite a pending RX
slot and prevent forward progress on retry. The RX fixes in
[#1456](https://github.com/slaclab/surf/pull/1456) leave this stall open.

The [independent peer regression](../../../tests/protocols/rssi/README.md#full-window-null-recovery)
uses a four-slot server with a stalled sink. DATA 56 reaches the application
FIFO. DATA 57–60 fill the window. On the BICEP test branch, both before and
after merging these RX fixes, NULL 61 sent while full leaves delivery stuck at 60 after drain and replay of NULL
61 and DATA 62–64. Waiting to send the first NULL until drain succeeds.
Ready-sink NULL/DATA at gaps 0/1 failed on the original and passed on the
reviewed revision. Both passed at gaps 2/8 with 127-word payloads.

In [RssiRxFsm](../../../protocols/rssi/v1/rtl/RssiRxFsm.vhd) inspect the
non-DATA transition to `VALID_S` and the write of in-order NULL metadata.
A simulation-only experiment on the reviewed receiver rejected an in-order
NULL targeting an occupied slot. The gated test then passed. No production
change or hardware validation of that guard has occurred.

The 16 December 2026 BICEP test saw five disconnects during concurrent
paused echoes. Three retained FPGA visibility. Last delivered SEQ stopped
one before the repeated NULL, with 14 valid and 42 dropped segments during
14 rounds of NULL plus three DATA. This is consistent with the reproducer.
Initial slot occupancy was unobserved. The run is summarized in #1456 and
#1580; the raw measurement log is kept outside this repository.

Next, check the Rogue timer's outstanding-window accounting independently
of RX handling. Verify duplicate NULL, BUSY, wrap and ACK behavior before
promoting the gated case. Compare the [dual hardware workload](../../../tests/protocols/rssi/README.md#hardware-loopback)
with and without the change and observe sender window depth and FPGA slot
occupancy at first NULL.
