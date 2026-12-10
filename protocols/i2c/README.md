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


## Register slave

[`rtl/I2cRegSlave.vhd`](rtl/I2cRegSlave.vhd) translates I2C transactions into
fixed-width RAM-style accesses. `ADDR_SIZE_G` and `DATA_SIZE_G` select address
and data widths, `ENDIANNESS_G` selects byte order, and `ADDR_AUTO_INC_G` selects
address advancement after each complete word. Its optional trailing ports are:

- `enable`, default `'1'`: controls acknowledgment of subsequent device
  addresses; it does not abort an already selected transfer.
- `addrValid`: a one-clock pulse with the completed register pointer on `addr`,
  including pointer-only writes and repeated writes of the same pointer.
  It does not pulse for incomplete pointers or when `ADDR_SIZE_G=0`.
- `txnStart`: a one-clock pulse when selected for either a read or a write,
  including the read phase following a repeated START.
- `byteIndex`: the zero-based payload-byte index within that transfer. It
  excludes pointer bytes, continues across word boundaries, and wraps after
  `BYTE_INDEX_MAX_G` (default 7). It resets on each addressed transfer,
  including repeated START. On `wrEn` or `rdEn`, it identifies the last byte
  of the completed word and advances on the following clock.

Existing direct entity instantiations can omit these ports. Their default
behavior, word strobes, byte order, automatic address increment and reset timing
are retained. Older component declarations still bind in GHDL, but produce
unbound-port warnings for the additions; update those declarations to match.

The [PAC1954](../../devices/Microchip/pac1954/README.md) and
[TMP451](../../devices/Ti/tmp451/README.md) models instantiate this core directly
with one-byte addresses and data, `FILTER_G=2` and `ADDR_AUTO_INC_G=false`.
They supply combinational `rdData` and own register widths, byte ordering,
side effects and open-drain pin assignments. `addrValid` handles command-only
writes; `wrEn`/`rdEn` identify individual bytes in this configuration, and
PAC1954 uses `byteIndex` to select bytes within its variable-width registers.
The models map `not nack` to `enable` for address-NACK injection. Their
[standalone regressions](../../tests/devices/README.md) exercise the core through
the resolved bus.
