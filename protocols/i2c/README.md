# I2C register access

See [protocols](../README.md) for the surrounding protocol library.
`AxiI2cRegMaster` wraps `AxiI2cRegMasterCore`, `I2cRegMasterAxiBridge` and the
existing `I2cRegMaster`/OpenCores wire engine. `DEVICE_MAP_G` describes each
device's address, register/data width, byte order and repeated-START behavior.

Optional `REG_TABLE_EN_G` and `REG_TABLE_G` add per-device, per-register access
policy. Defaults disable tables and retain fixed-width access. Enabled entries
require an 8-bit register address and a 32-bit data size in `DEVICE_MAP_G`.
Each 256-entry table specifies read/write permission, 1–4 payload bytes, and
`sendByte` for command-only writes. Disabled entries return DECERR. Tables are
compile-time generics; there is no runtime table-loading interface.
The table generics depend on `DEVICE_MAP_G`, so the bridge, core and wrapper
require VHDL-2008. They live in `axi/`, where the I2C ruckus manifest selects
that file type. The mixed-language `rtl/` and simulation directories retain
their default file types.

Pass `REG_TABLE_EN_G` and `REG_TABLE_G` as constants with an explicit range
matching `DEVICE_MAP_G`. Vivado 2024.1 rejects `others` aggregates written
directly in the generic map for these dependent array generics. For example:

```vhdl
constant REG_TABLE_EN_C : BooleanArray(DEVICE_MAP_C'range) := (others => true);
constant REG_TABLE_C : I2cAxiLiteRegTableArray(DEVICE_MAP_C'range) :=
   (others => PAC1954_REG_TABLE_C);
```

Map those constants to `REG_TABLE_EN_G` and `REG_TABLE_G`, respectively, and
map `DEVICE_MAP_C` to `DEVICE_MAP_G`. This example enables PAC1954 policy for
every device; use per-device entries for a mixed bus.

Each device occupies 256 AXI words when all register addresses are 8 bits:
register `r` is at `device_base + 4*r`. Mixed wider-address fixed-width devices
increase the device stride according to the largest address size. Data is right
justified in AXI; unused read lanes are zero, including after a longer read.
Use zero-based device maps. A single-device map ignores address bits above its
register span, allowing any suitably aligned crossbar base. Multi-device maps
return DECERR without I2C activity when the decoded index is outside the map.
Wire byte order follows the device map. Table writes require every low-byte
WSTRB lane corresponding to their payload; upper lanes are ignored. Missing
required strobes return SLVERR; no physical read-modify-write occurs.

`sendByte` entries must be write-only with `dataBytes=1`. The bridge emits the
register pointer as the only byte following the I2C device address and ignores
the AXI data. Normal reads use the configured register-pointer transaction and
selected payload length. Unsupported directions and unaligned table accesses
return DECERR without I2C activity. Simultaneous AXI reads/writes serialize on
the existing single wire engine; writes win initial arbitration. NACK/timeout
retain the engine's SLVERR/error-code behavior. Reset aborts pending activity.

[Pac1954Pkg](../../devices/Microchip/pac1954/rtl/Pac1954Pkg.vhd) is a device-table
example. Its seven-byte accumulators and general-call refresh are disabled;
SMBus BYTE_COUNT and I2C_HISPEED modes are outside this transport contract.
See the [wire regression](../../tests/protocols/i2c/README.md).
