##############################################################################
## This file is part of 'SLAC Firmware Standard Library'.
## It is subject to the license terms in the LICENSE.txt file found in the
## top-level directory of this distribution and at:
##    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
## No part of 'SLAC Firmware Standard Library', including this file,
## may be copied, modified, propagated, or distributed except according to
## the terms contained in the LICENSE.txt file.
##############################################################################

# Test methodology:
# - Sweep: Exercise the wrapper-specific AXI-Lite register bank plus inbound
#   server and client routing through the integrated MAC/IPv4/UDP stack.
# - Stimulus: Program the client configuration and soft-IP registers through
#   AXI-Lite, then inject one server-targeted and one client-targeted
#   UDP/IP/Ethernet frame addressed to the local host.
# - Checks: AXI-Lite writes and reads must reflect the programmed values, the
#   wrapper must route server and client traffic to the matching outputs, and
#   the server debug readbacks must report the remote endpoint that sent the
#   server packet.
# - Timing: The test uses the wrapper's real AXI-Lite and AXIS interfaces so
#   register-bank behavior is verified in the same integration topology as RTL.

from __future__ import annotations

import cocotb
import pytest
from cocotbext.axi import AxiResp

from tests.axi.utils import axil_read_u32, axil_write_u32
from tests.common.regression_utils import env_flag, hdl_parameters_from, parameter_case, run_surf_vhdl_test
from tests.ethernet.EthMacCore.ethmac_test_utils import (
    build_ipv4_udp_frame,
    frame_beats_from_bytes,
    payload_from_beats,
    recv_frame,
    send_contiguous_frame,
)
from tests.ethernet.IpV4Engine.ipv4_test_utils import IPV4_RTL_SOURCES, build_arp_frame
from tests.ethernet.UdpEngine.udp_test_utils import (
    LEGACY_IPS,
    LEGACY_MAC_WIRES,
    UDP_RTL_SOURCES,
    UDP_CLIENT_PORT,
    UDP_SERVER_PORT,
    port_config_word,
    ipv4_config_word,
    setup_udp_wrapper_bench,
)


WRAPPER_PATH = "ethernet/UdpEngine/wrappers/UdpEngineWrapperFlatWrapper.vhd"
CLIENT_REMOTE_PORT_ADDR = 0x000
CLIENT_REMOTE_IP_ADDR = 0x004
SOFT_IP_ADDR = 0xFE4
SERVER_REMOTE_PORT_STATUS = 0x800
SERVER_REMOTE_IP_STATUS = 0x804

@cocotb.test()
async def udp_engine_wrapper_axil_and_server_path_test(dut):
    bench = await setup_udp_wrapper_bench(dut)

    # Start with the wrapper-local AXI-Lite register bank, since that behavior
    # is unique to `UdpEngineWrapper` rather than the underlying UDP core.
    # `0x000`/`0x004` are the client remote port/IP registers, while `0xFE4`
    # is the wrapper-specific soft-IP override register.
    await axil_write_u32(bench.axil, CLIENT_REMOTE_PORT_ADDR, 0x0020)
    await axil_write_u32(bench.axil, CLIENT_REMOTE_IP_ADDR, ipv4_config_word(LEGACY_IPS[1]))
    await axil_write_u32(bench.axil, SOFT_IP_ADDR, ipv4_config_word("192.168.2.99"))

    assert await axil_read_u32(bench.axil, CLIENT_REMOTE_PORT_ADDR) == 0x0020
    assert await axil_read_u32(bench.axil, CLIENT_REMOTE_IP_ADDR) == ipv4_config_word(LEGACY_IPS[1])
    assert await axil_read_u32(bench.axil, SOFT_IP_ADDR) == ipv4_config_word("192.168.2.99")
    assert int(dut.softIp.value) == ipv4_config_word("192.168.2.99")

    # Then prove one real inbound server-routing path through the integrated
    # MAC/IPv4/UDP stack and check the exported debug readbacks.
    inbound_frame = build_ipv4_udp_frame(
        dst_mac=LEGACY_MAC_WIRES[0],
        src_mac=LEGACY_MAC_WIRES[1],
        src_ip=LEGACY_IPS[1],
        dst_ip=LEGACY_IPS[0],
        src_port=0x4567,
        dst_port=UDP_SERVER_PORT,
        payload=b"udp-wrapper-server-path",
    )
    inbound_send = cocotb.start_soon(
        send_contiguous_frame(bench.mac_source, frame_beats_from_bytes(inbound_frame), clk=bench.clk)
    )
    server_observed = await recv_frame(
        bench.server_sink,
        clk=bench.clk,
        ready_signal=dut.mServerTReady,
        timeout_cycles=128,
    )
    await inbound_send

    assert payload_from_beats(server_observed) == b"udp-wrapper-server-path"
    # `0x800`/`0x804` are the exported debug readbacks for the last remote
    # server tuple learned by the integrated stack.
    assert await axil_read_u32(bench.axil, SERVER_REMOTE_PORT_STATUS) == port_config_word(0x4567)
    assert await axil_read_u32(bench.axil, SERVER_REMOTE_IP_STATUS) == ipv4_config_word(LEGACY_IPS[1])

    client_inbound = build_ipv4_udp_frame(
        dst_mac=LEGACY_MAC_WIRES[0],
        src_mac=LEGACY_MAC_WIRES[1],
        src_ip=LEGACY_IPS[1],
        dst_ip=LEGACY_IPS[0],
        src_port=0x6789,
        dst_port=UDP_CLIENT_PORT,
        payload=b"udp-wrapper-client-rx",
    )
    client_inbound_send = cocotb.start_soon(
        send_contiguous_frame(bench.mac_source, frame_beats_from_bytes(client_inbound), clk=bench.clk)
    )
    client_observed = await recv_frame(
        bench.client_sink,
        clk=bench.clk,
        ready_signal=dut.mClientTReady,
        timeout_cycles=128,
    )
    await client_inbound_send
    assert payload_from_beats(client_observed) == b"udp-wrapper-client-rx"


ARP_CMD_ADDR = 0xF80           # ARP_PROBE_EN_G registers
ARP_STATUS_ADDR = 0xF84
ARP_PROBE_MS_ADDR = 0xF88
ARP_PROBE_NUM_ADDR = 0xF8C
ARP_CONFLICT_CNT_ADDR = 0xF90
ARP_CONFLICT_MAC_ADDR = 0xF98   # 64-bit aligned
OTHER_MAC_WIRE = 0x0A1B2C3D4E5F


ARP_PROBE_EN = env_flag("ARP_PROBE_EN_G", default=False)


@cocotb.test(skip=ARP_PROBE_EN)
async def udp_engine_wrapper_arp_probe_off_test(dut):
    """Default build: the ARP probe registers are not decoded."""
    bench = await setup_udp_wrapper_bench(dut)
    for addr in (ARP_CMD_ADDR, ARP_STATUS_ADDR, ARP_CONFLICT_CNT_ADDR):
        assert (await bench.axil.read(addr, 4)).resp == AxiResp.DECERR, f"{addr:#x} decoded"


@cocotb.test(skip=not ARP_PROBE_EN)
async def udp_engine_wrapper_arp_probe_registers_test(dut):
    bench = await setup_udp_wrapper_bench(dut)
    assert await axil_read_u32(bench.axil, ARP_STATUS_ADDR) == 0
    assert await axil_read_u32(bench.axil, ARP_PROBE_NUM_ADDR) == 3

    # Probe command: an ARP probe for our IP on the MAC side
    await axil_write_u32(bench.axil, ARP_PROBE_NUM_ADDR, 1)
    await axil_write_u32(bench.axil, ARP_PROBE_MS_ADDR, 1)  # busy clears right after the probe
    await axil_write_u32(bench.axil, ARP_CMD_ADDR, 0x1)
    probe = build_arp_frame(opcode=1, sender_mac=LEGACY_MAC_WIRES[0], sender_ip="0.0.0.0",
                            target_mac=0, target_ip=LEGACY_IPS[0])
    observed = await recv_frame(bench.mac_sink, clk=bench.clk, ready_signal=dut.mMacTReady, timeout_cycles=256)
    assert payload_from_beats(observed)[:len(probe)] == probe

    # A probe for our IP from another MAC: probed, not a conflict
    foreign_probe = build_arp_frame(opcode=1, sender_mac=OTHER_MAC_WIRE, sender_ip="0.0.0.0",
                                    target_mac=0, target_ip=LEGACY_IPS[0])
    send = cocotb.start_soon(send_contiguous_frame(bench.mac_source, frame_beats_from_bytes(foreign_probe),
                                                   clk=bench.clk))
    await recv_frame(bench.mac_sink, clk=bench.clk, ready_signal=dut.mMacTReady, timeout_cycles=256)  # its reply
    await send
    assert await axil_read_u32(bench.axil, ARP_STATUS_ADDR) == 0x4
    assert await axil_read_u32(bench.axil, ARP_CONFLICT_CNT_ADDR) == 0

    # A gratuitous ARP from another MAC claiming our IP: conflict in the registers
    gratuitous = build_arp_frame(opcode=1, sender_mac=OTHER_MAC_WIRE, sender_ip=LEGACY_IPS[0],
                                 target_mac=0, target_ip=LEGACY_IPS[0])
    send = cocotb.start_soon(send_contiguous_frame(bench.mac_source, frame_beats_from_bytes(gratuitous), clk=bench.clk))
    await recv_frame(bench.mac_sink, clk=bench.clk, ready_signal=dut.mMacTReady, timeout_cycles=256)  # its reply
    await send
    assert await axil_read_u32(bench.axil, ARP_STATUS_ADDR) == 0x6
    assert await axil_read_u32(bench.axil, ARP_CONFLICT_CNT_ADDR) == 1
    mac = (await axil_read_u32(bench.axil, ARP_CONFLICT_MAC_ADDR)) | \
        ((await axil_read_u32(bench.axil, ARP_CONFLICT_MAC_ADDR + 4)) & 0xFFFF) << 32
    assert mac.to_bytes(6, "little") == OTHER_MAC_WIRE.to_bytes(6, "big")

    # Clear command
    await axil_write_u32(bench.axil, ARP_CMD_ADDR, 0x4)
    assert await axil_read_u32(bench.axil, ARP_STATUS_ADDR) == 0
    assert await axil_read_u32(bench.axil, ARP_CONFLICT_CNT_ADDR) == 1


@pytest.mark.parametrize("parameters", [
    pytest.param({}, id="udp_engine_wrapper_flat_wrapper"),
    parameter_case("arp_probe", ARP_PROBE_EN_G=True),
])
def test_UdpEngineWrapper(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.udpenginewrapperflatwrapper",
        parameters=hdl_parameters_from(parameters),
        extra_env=parameters,
        extra_vhdl_sources={"surf": IPV4_RTL_SOURCES + UDP_RTL_SOURCES + [WRAPPER_PATH]},
    )
