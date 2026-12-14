# I2C register-table regression

Follow [test methodology](../../README.md),
[protocol guidance](../README.md) and the [shared runner](../../common/README.md).
After `make import`, run from the SURF root:

```sh
python -m pytest tests/protocols/i2c/test_I2cRegTable.py -q
```

`I2cRegTableTb` exposes AXI and wired-AND I2C pins around the production core.
An independent pin peer checks START/repeated-START/STOP, address/pointer bytes,
payload lengths/order and the final master NACK. Coverage includes 1–4 byte
reads/writes, command-only transfers, both PAC addresses, fixed-width LTC-style
access, long-to-short reads, rejected registers/permissions/strobes, concurrent
read/write requests, response backpressure, address/data NACK, held-low SCL
timeout, reset during a transfer and recovery. A synthetic register at `0x70`
on device three covers four-byte writes; it is not in the production PAC table.

Additional parameter cases cover single-device maps with 8/16-bit legacy
pointers and 8-bit table-enabled pointers. Reads and writes at zero and nonzero
bases check wire addressing, response backpressure and reset recovery. A
three-device map checks that index 3 returns DECERR without wire activity and
that subsequent valid accesses recover. Each parameter case explicitly selects
its applicable cocotb scenario.

This does not model analog behavior, sensor conversion, Xilinx I/O buffers,
arbitration between physical masters or hardware timing. Driver checks in
[`test_Pac1954Tmp451.py`](../../devices/test_Pac1954Tmp451.py) require actual
Rogue/PyRogue and cover refresh/byte-pair sequencing, engineering conversion,
and SLOW write verification with changing read-only status bits. They run in
the CI Rogue job; simulator-only environments skip them.
