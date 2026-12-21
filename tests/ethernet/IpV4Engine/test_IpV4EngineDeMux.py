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
# - Sweep: Drive the de-mux through ARP forwarding, IPv4 forwarding, accepted
#   broadcast handling, IPv4 multicast handling, and two drop paths for
#   foreign and malformed traffic, with IGMP_G both disabled and enabled.
# - Stimulus: Feed the de-mux with full Ethernet frames that exercise the ARP,
#   IPv4, broadcast, multicast, foreign-destination, and bad-version cases.
# - Checks: ARP and IPv4 frames for the local or broadcast MAC must be
#   forwarded unchanged to the correct output, IPv4 frames to a multicast MAC
#   must be forwarded only when IGMP_G is true, while foreign or malformed IPv4
#   headers must be dropped silently.
# - Timing: The test waits on visible AXIS transfers instead of fixed cycle
#   counts because the wrapper exposes real ready/valid behavior.

from __future__ import annotations

import cocotb
import pytest

from tests.common.regression_utils import env_flag, run_surf_vhdl_test
from tests.ethernet.EthMacCore.ethmac_test_utils import (
    FlatEmacEndpoint,
    expect_no_output,
    frame_beats_from_bytes,
    mac_config_word_from_wire,
    payload_from_beats,
    recv_frame,
    send_contiguous_frame,
    setup_flat_emac_testbench,
)
from tests.ethernet.IpV4Engine.ipv4_test_utils import (
    ARP_BROADCAST_MAC,
    IP_PROTOCOL_UDP,
    IPV4_VERSION_IHL,
    IPV4_RTL_SOURCES,
    build_arp_frame,
    build_ipv4_frame,
)


WRAPPER_PATH = "ethernet/IpV4Engine/wrappers/IpV4EngineDeMuxWrapper.vhd"

LOCAL_MAC_WIRE = 0x001122334455
LOCAL_MAC_CFG = mac_config_word_from_wire(LOCAL_MAC_WIRE)
REMOTE_MAC_WIRE = 0x665544332211
# 01:00:5E:01:02:03, the RFC 1112 MAC for group 239.1.2.3
MULTICAST_MAC_WIRE = 0x01005E010203


@cocotb.test()
async def ipv4_demux_routes_and_drops_test(dut):
    bench = await setup_flat_emac_testbench(
        dut,
        clk_name="clk",
        rst_name="rst",
        source_prefix="sMac",
        initial_values={
            "localMac": LOCAL_MAC_CFG,
            "mArpTReady": 0,
            "mIpv4TReady": 0,
        },
    )
    source = bench.source
    assert source is not None

    arp_sink = FlatEmacEndpoint(dut, prefix="mArp")
    ipv4_sink = FlatEmacEndpoint(dut, prefix="mIpv4")

    arp_frame = build_arp_frame(
        opcode=1,
        sender_mac=REMOTE_MAC_WIRE,
        sender_ip="192.168.10.10",
        target_mac=ARP_BROADCAST_MAC,
        target_ip="192.168.10.20",
    )
    arp_send = cocotb.start_soon(
        send_contiguous_frame(source, frame_beats_from_bytes(arp_frame), clk=bench.clk)
    )
    arp_observed = await recv_frame(
        arp_sink,
        clk=bench.clk,
        ready_signal=dut.mArpTReady,
        timeout_cycles=128,
    )
    await arp_send
    assert payload_from_beats(arp_observed) == arp_frame
    await expect_no_output(ipv4_sink, clk=bench.clk, cycles=8)

    broadcast_ipv4 = build_ipv4_frame(
        dst_mac=ARP_BROADCAST_MAC,
        src_mac=REMOTE_MAC_WIRE,
        src_ip="192.168.10.10",
        dst_ip="192.168.10.20",
        protocol=IP_PROTOCOL_UDP,
        payload=b"demux-broadcast-ipv4-payload",
    )
    ipv4_send = cocotb.start_soon(
        send_contiguous_frame(source, frame_beats_from_bytes(broadcast_ipv4), clk=bench.clk)
    )
    ipv4_observed = await recv_frame(
        ipv4_sink,
        clk=bench.clk,
        ready_signal=dut.mIpv4TReady,
        timeout_cycles=128,
    )
    await ipv4_send
    assert payload_from_beats(ipv4_observed) == broadcast_ipv4
    await expect_no_output(arp_sink, clk=bench.clk, cycles=8)

    foreign_ipv4 = build_ipv4_frame(
        dst_mac=0x0A0B0C0D0E0F,
        src_mac=REMOTE_MAC_WIRE,
        src_ip="192.168.10.10",
        dst_ip="192.168.10.20",
        protocol=IP_PROTOCOL_UDP,
        payload=b"foreign-destination-drop",
    )
    await send_contiguous_frame(source, frame_beats_from_bytes(foreign_ipv4), clk=bench.clk)
    await expect_no_output(arp_sink, clk=bench.clk, cycles=12)
    await expect_no_output(ipv4_sink, clk=bench.clk, cycles=12)

    bad_version_ipv4 = bytearray(
        build_ipv4_frame(
            dst_mac=LOCAL_MAC_WIRE,
            src_mac=REMOTE_MAC_WIRE,
            src_ip="192.168.10.10",
            dst_ip="192.168.10.20",
            protocol=IP_PROTOCOL_UDP,
            payload=b"bad-version-drop",
        )
    )
    # The de-mux only accepts IPv4 version/header-length byte 0x45.
    bad_version_ipv4[14] = IPV4_VERSION_IHL + 1
    await send_contiguous_frame(source, frame_beats_from_bytes(bytes(bad_version_ipv4)), clk=bench.clk)
    await expect_no_output(arp_sink, clk=bench.clk, cycles=12)
    await expect_no_output(ipv4_sink, clk=bench.clk, cycles=12)

    # IPv4 multicast (group traffic and IGMP queries) is only accepted when
    # the IGMP engine is built in; otherwise the de-mux keeps dropping it.
    multicast_ipv4 = build_ipv4_frame(
        dst_mac=MULTICAST_MAC_WIRE,
        src_mac=REMOTE_MAC_WIRE,
        src_ip="192.168.10.10",
        dst_ip="239.1.2.3",
        protocol=IP_PROTOCOL_UDP,
        payload=b"demux-multicast-ipv4-payload",
    )
    if env_flag("IGMP_G", default=False):
        multicast_send = cocotb.start_soon(
            send_contiguous_frame(source, frame_beats_from_bytes(multicast_ipv4), clk=bench.clk)
        )
        multicast_observed = await recv_frame(
            ipv4_sink,
            clk=bench.clk,
            ready_signal=dut.mIpv4TReady,
            timeout_cycles=128,
        )
        await multicast_send
        assert payload_from_beats(multicast_observed) == multicast_ipv4
    else:
        await send_contiguous_frame(source, frame_beats_from_bytes(multicast_ipv4), clk=bench.clk)
        await expect_no_output(ipv4_sink, clk=bench.clk, cycles=12)
    await expect_no_output(arp_sink, clk=bench.clk, cycles=8)


@pytest.mark.parametrize(
    "parameters",
    [
        pytest.param({"IGMP_G": "false"}, id="ipv4_demux_wrapper"),
        pytest.param({"IGMP_G": "true"}, id="ipv4_demux_wrapper_igmp"),
    ],
)
def test_IpV4EngineDeMux(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.ipv4enginedemuxwrapper",
        parameters=parameters,
        extra_env=parameters,
        extra_vhdl_sources={"surf": IPV4_RTL_SOURCES + [WRAPPER_PATH]},
    )
