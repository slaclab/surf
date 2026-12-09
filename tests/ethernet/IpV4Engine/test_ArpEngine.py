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
# - Sweep: Exercise the ARP engine across localhost resolution, remote lookup
#   plus reply handling, and inbound request-to-reply generation, with one
#   client and with two clients (CLIENT_SIZE_G = 2).
# - Stimulus: Exercise the ARP engine with a localhost lookup, a remote lookup
#   that requires an outbound request and inbound reply, and an inbound ARP
#   request addressed to the local host. With two clients, a localhost lookup
#   on the second client.
# - Checks: The localhost lookup must acknowledge immediately, the remote
#   lookup must emit the expected ARP request then acknowledge with the reply
#   MAC address, and an inbound request must generate a valid reply frame.
#   A localhost lookup on the second client must be answered on that client
#   only (none on the first, no ARP frame sent). Address conflict detection
#   and probing (RFC 5227): probeReq sends probeNum probes (sender IP 0,
#   target our IP) probeMs apart whatever the prescaler phase, probeBusy
#   until probeMs after the last one, announceReq one announcement (sender
#   and target IP ours); a gratuitous request or
#   a reply from another MAC using our IP is a conflict (flag, MAC,
#   counter), a probe for our IP from another MAC sets probed only, our own
#   frames and normal requests neither; conflictClr and probeReq clear both
#   flags; without an IP address probe and announce requests send nothing;
#   a probe request at any phase of a probe launch sends a full new round.
#   With PROBE_EN_G false, requests send nothing and nothing is flagged.
# - Timing: The test uses real ready/valid handshakes for both client and MAC
#   sides so request/ack routing remains visible.

from __future__ import annotations

import cocotb
import pytest
from cocotb.triggers import ReadOnly, RisingEdge
from cocotb.utils import get_sim_time

from tests.common.regression_utils import (
    env_flag,
    env_int,
    hdl_parameters_from,
    parameter_case,
    run_surf_vhdl_test,
)
from tests.ethernet.EthMacCore.ethmac_test_utils import (
    FlatEmacEndpoint,
    expect_no_output,
    frame_beats_from_bytes,
    mac_config_word_from_wire,
    payload_from_beat,
    payload_from_beats,
    recv_frame,
    send_contiguous_frame,
    setup_flat_emac_testbench,
)
from tests.ethernet.IpV4Engine.ipv4_test_utils import (
    ARP_BROADCAST_MAC,
    IPV4_RTL_SOURCES,
    build_arp_frame,
    ipv4_config_word,
    ipv4_to_bytes,
)


WRAPPER_PATH = "ethernet/IpV4Engine/wrappers/ArpEngineWrapper.vhd"

LOCAL_MAC_WIRE = 0x001122334455
LOCAL_MAC_CFG = mac_config_word_from_wire(LOCAL_MAC_WIRE)
REMOTE_MAC_WIRE = 0x665544332211
LOCAL_IP = "192.168.50.10"
OTHER_MAC_WIRE = 0x0A1B2C3D4E5F
CLK_HZ = env_int("CLK_HZ_G", default=100_000_000)  # wrapper clock: 1 ms = CLK_HZ // 1000 cycles
BENCH_PERIOD_NS = 5.0  # clock of setup_flat_emac_testbench
LOCAL_IP_CFG = ipv4_config_word(LOCAL_IP)
REMOTE_IP = "192.168.50.11"


async def setup_arp_bench(dut):
    bench = await setup_flat_emac_testbench(
        dut,
        clk_name="clk",
        rst_name="rst",
        source_prefix="sArp",
        sink_prefix="mArp",
        initial_values={
            "localMac": LOCAL_MAC_CFG,
            "localIp": LOCAL_IP_CFG,
            "mArpTReady": 0,
            "ackTReady": 0,
        },
    )
    s_arp_source = bench.source
    m_arp_sink = bench.sink
    assert s_arp_source is not None
    assert m_arp_sink is not None

    req_source = FlatEmacEndpoint(dut, prefix="req")
    ack_sink = FlatEmacEndpoint(dut, prefix="ack")
    req_source.set_idle()
    return bench, s_arp_source, m_arp_sink, req_source, ack_sink


@cocotb.test()
async def arp_engine_localhost_lookup_test(dut):
    bench, _, _, req_source, ack_sink = await setup_arp_bench(dut)

    localhost_lookup = frame_beats_from_bytes(ipv4_to_bytes(LOCAL_IP))[0]
    req_source.drive(localhost_lookup)
    localhost_ack = await ack_sink.recv(
        clk=bench.clk,
        ready_signal=dut.ackTReady,
    )
    req_source.set_idle()
    assert payload_from_beat(localhost_ack)[:6] == LOCAL_MAC_WIRE.to_bytes(6, byteorder="big")


@cocotb.test()
async def arp_engine_remote_lookup_ack_test(dut):
    bench, s_arp_source, m_arp_sink, req_source, ack_sink = await setup_arp_bench(dut)

    remote_lookup = frame_beats_from_bytes(ipv4_to_bytes(REMOTE_IP))[0]
    # The ARP client request is level-sensitive until the engine resolves the
    # lookup, so hold it asserted across both the outbound request and reply.
    req_source.drive(remote_lookup)
    request_observed = await recv_frame(
        m_arp_sink,
        clk=bench.clk,
        ready_signal=dut.mArpTReady,
        timeout_cycles=256,
    )
    request_expected = build_arp_frame(
        opcode=1,
        sender_mac=LOCAL_MAC_WIRE,
        sender_ip=LOCAL_IP,
        target_mac=ARP_BROADCAST_MAC,
        target_ip=REMOTE_IP,
    )
    assert payload_from_beats(request_observed) == request_expected

    arp_reply = build_arp_frame(
        opcode=2,
        sender_mac=REMOTE_MAC_WIRE,
        sender_ip=REMOTE_IP,
        target_mac=LOCAL_MAC_WIRE,
        target_ip=LOCAL_IP,
        dst_mac=LOCAL_MAC_WIRE,
        src_mac=REMOTE_MAC_WIRE,
    )
    reply_send = cocotb.start_soon(
        send_contiguous_frame(s_arp_source, frame_beats_from_bytes(arp_reply), clk=bench.clk)
    )
    remote_ack = await ack_sink.recv(
        clk=bench.clk,
        ready_signal=dut.ackTReady,
    )
    req_source.set_idle()
    await reply_send
    assert payload_from_beat(remote_ack)[:6] == REMOTE_MAC_WIRE.to_bytes(6, byteorder="big")


@cocotb.test()
async def arp_engine_inbound_request_reply_test(dut):
    bench, s_arp_source, m_arp_sink, _, _ = await setup_arp_bench(dut)

    inbound_request = build_arp_frame(
        opcode=1,
        sender_mac=REMOTE_MAC_WIRE,
        sender_ip=REMOTE_IP,
        target_mac=ARP_BROADCAST_MAC,
        target_ip=LOCAL_IP,
    )
    request_send = cocotb.start_soon(
        send_contiguous_frame(s_arp_source, frame_beats_from_bytes(inbound_request), clk=bench.clk)
    )
    reply_observed = await recv_frame(
        m_arp_sink,
        clk=bench.clk,
        ready_signal=dut.mArpTReady,
        timeout_cycles=256,
    )
    await request_send
    reply_expected = build_arp_frame(
        opcode=2,
        sender_mac=LOCAL_MAC_WIRE,
        sender_ip=LOCAL_IP,
        target_mac=REMOTE_MAC_WIRE,
        target_ip=REMOTE_IP,
        dst_mac=REMOTE_MAC_WIRE,
        src_mac=LOCAL_MAC_WIRE,
    )
    assert payload_from_beats(reply_observed) == reply_expected


@cocotb.test(skip=env_int("CLIENT_SIZE_G", default=1) < 2)
async def arp_engine_second_client_localhost_test(dut):
    bench, _, m_arp_sink, _, ack_sink = await setup_arp_bench(dut)
    dut.ack1TReady.value = 0

    # The second client asks for our own IP: answered at once, on its port
    dut.req1TData.value = int.from_bytes(ipv4_to_bytes(LOCAL_IP), byteorder="little")
    dut.req1TValid.value = 1
    for _ in range(64):
        await RisingEdge(bench.clk)
        await ReadOnly()
        assert int(dut.ackTValid.value) == 0, "localhost lookup of client 1 answered on client 0"
        assert int(m_arp_sink._sig("TValid").value) == 0, "ARP request sent for our own IP"
        if int(dut.ack1TValid.value) == 1:
            break
    else:
        raise AssertionError("no answer on client 1")
    mac = int(dut.ack1TData.value) & ((1 << 48) - 1)
    assert mac.to_bytes(6, byteorder="little") == LOCAL_MAC_WIRE.to_bytes(6, byteorder="big")
    await RisingEdge(bench.clk)
    dut.req1TValid.value = 0
    dut.ack1TReady.value = 1
    await RisingEdge(bench.clk)


async def pulse(dut, name, clk):
    getattr(dut, name).value = 1
    await RisingEdge(clk)
    getattr(dut, name).value = 0


async def wait_cycles(clk, n):
    for _ in range(n):
        await RisingEdge(clk)


PROBE_EN = env_flag("PROBE_EN_G", default=True)


@cocotb.test(skip=not PROBE_EN)
async def arp_engine_probe_announce_test(dut):
    bench, _, m_arp_sink, _, _ = await setup_arp_bench(dut)
    for name in ("probeReq", "announceReq", "conflictClr"):
        getattr(dut, name).value = 0
    dut.probeNum.value = 2
    dut.probeMs.value = 1

    # Two probes: sender IP 0.0.0.0, target MAC zero, target our IP; the first
    # right away, the second 1 ms later
    probe = build_arp_frame(opcode=1, sender_mac=LOCAL_MAC_WIRE, sender_ip="0.0.0.0",
                            target_mac=0, target_ip=LOCAL_IP)
    await wait_cycles(bench.clk, 12345)  # arbitrary phase of the ms prescaler
    await pulse(dut, "probeReq", bench.clk)
    first = await recv_frame(m_arp_sink, clk=bench.clk, ready_signal=dut.mArpTReady, timeout_cycles=64)
    t0 = get_sim_time("ns")
    assert payload_from_beats(first) == probe
    assert int(dut.probeBusy.value) == 1
    second = await recv_frame(m_arp_sink, clk=bench.clk, ready_signal=dut.mArpTReady,
                              timeout_cycles=CLK_HZ // 1000 + 64)
    gap = (get_sim_time("ns") - t0) / BENCH_PERIOD_NS  # cycles between the two probes
    assert payload_from_beats(second) == probe
    await wait_cycles(bench.clk, 2)
    assert int(dut.probeBusy.value) == 1  # still listening for a reply to the last probe
    await wait_cycles(bench.clk, CLK_HZ // 1000 + 16)
    assert int(dut.probeBusy.value) == 0
    assert abs(gap - CLK_HZ // 1000) <= 16, f"probes {gap:.0f} cycles apart, expected {CLK_HZ // 1000}"
    await expect_no_output(m_arp_sink, clk=bench.clk, cycles=64)

    # Announcement: sender and target IP ours
    await pulse(dut, "announceReq", bench.clk)
    ann = await recv_frame(m_arp_sink, clk=bench.clk, ready_signal=dut.mArpTReady, timeout_cycles=64)
    assert payload_from_beats(ann) == build_arp_frame(opcode=1, sender_mac=LOCAL_MAC_WIRE, sender_ip=LOCAL_IP,
                                                      target_mac=0, target_ip=LOCAL_IP)
    await expect_no_output(m_arp_sink, clk=bench.clk, cycles=64)


async def send_arp(bench, s_arp_source, m_arp_sink, dut, frame, reply):
    """Send an ARP frame; drain the reply the engine sends for a request to our IP."""
    send = cocotb.start_soon(send_contiguous_frame(s_arp_source, frame_beats_from_bytes(frame), clk=bench.clk))
    if reply:
        await recv_frame(m_arp_sink, clk=bench.clk, ready_signal=dut.mArpTReady, timeout_cycles=256)
    await send
    await wait_cycles(bench.clk, 8)
    if not reply:
        await expect_no_output(m_arp_sink, clk=bench.clk, cycles=16)


def conflict_state(dut):
    return (int(dut.conflict.value), int(dut.conflictCnt.value),
            int(dut.conflictMac.value).to_bytes(6, "little"))


@cocotb.test(skip=not PROBE_EN)
async def arp_engine_conflict_test(dut):
    bench, s_arp_source, m_arp_sink, _, _ = await setup_arp_bench(dut)
    for name in ("probeReq", "announceReq", "conflictClr"):
        getattr(dut, name).value = 0
    other = OTHER_MAC_WIRE.to_bytes(6, "big")
    assert conflict_state(dut)[:2] == (0, 0)

    # Not conflicts: a normal request for our IP, our own announcement
    await send_arp(bench, s_arp_source, m_arp_sink, dut,
                   build_arp_frame(opcode=1, sender_mac=REMOTE_MAC_WIRE, sender_ip=REMOTE_IP,
                                   target_mac=0, target_ip=LOCAL_IP), reply=True)
    await send_arp(bench, s_arp_source, m_arp_sink, dut,
                   build_arp_frame(opcode=1, sender_mac=LOCAL_MAC_WIRE, sender_ip=LOCAL_IP,
                                   target_mac=0, target_ip=LOCAL_IP), reply=True)
    assert conflict_state(dut)[:2] == (0, 0), "conflict from our own or a normal frame"

    # Gratuitous request from another MAC claiming our IP
    await send_arp(bench, s_arp_source, m_arp_sink, dut,
                   build_arp_frame(opcode=1, sender_mac=OTHER_MAC_WIRE, sender_ip=LOCAL_IP,
                                   target_mac=0, target_ip=LOCAL_IP), reply=True)
    assert conflict_state(dut) == (1, 1, other)

    # Clear: flag down, counter kept
    await pulse(dut, "conflictClr", bench.clk)
    await wait_cycles(bench.clk, 2)
    assert conflict_state(dut)[:2] == (0, 1)

    # Probe for our IP from another MAC: answered, probed, not a conflict
    foreign_probe = build_arp_frame(opcode=1, sender_mac=OTHER_MAC_WIRE, sender_ip="0.0.0.0",
                                    target_mac=0, target_ip=LOCAL_IP)
    await send_arp(bench, s_arp_source, m_arp_sink, dut, foreign_probe, reply=True)
    assert conflict_state(dut)[:2] == (0, 1)
    assert int(dut.probed.value) == 1

    # Clear: probed down too
    await pulse(dut, "conflictClr", bench.clk)
    await wait_cycles(bench.clk, 2)
    assert int(dut.probed.value) == 0

    # Our own probe is not probed
    await send_arp(bench, s_arp_source, m_arp_sink, dut,
                   build_arp_frame(opcode=1, sender_mac=LOCAL_MAC_WIRE, sender_ip="0.0.0.0",
                                   target_mac=0, target_ip=LOCAL_IP), reply=True)
    assert int(dut.probed.value) == 0

    # Probed again, then a reply to us from another MAC using our IP: both flags
    await send_arp(bench, s_arp_source, m_arp_sink, dut, foreign_probe, reply=True)
    await send_arp(bench, s_arp_source, m_arp_sink, dut,
                   build_arp_frame(opcode=2, sender_mac=OTHER_MAC_WIRE, sender_ip=LOCAL_IP,
                                   target_mac=LOCAL_MAC_WIRE, target_ip=LOCAL_IP), reply=False)
    assert conflict_state(dut) == (1, 2, other)
    assert int(dut.probed.value) == 1

    # A probe request clears both flags (counter kept)
    dut.probeNum.value = 1
    await pulse(dut, "probeReq", bench.clk)
    await recv_frame(m_arp_sink, clk=bench.clk, ready_signal=dut.mArpTReady, timeout_cycles=64)
    assert conflict_state(dut)[:2] == (0, 2)
    assert int(dut.probed.value) == 0


@cocotb.test(skip=not PROBE_EN)
async def arp_engine_probe_no_ip_test(dut):
    """Without an IP address, probe and announce requests send nothing."""
    bench, _, m_arp_sink, _, _ = await setup_arp_bench(dut)
    for name in ("probeReq", "announceReq", "conflictClr"):
        getattr(dut, name).value = 0
    dut.probeNum.value = 1
    dut.probeMs.value = 1
    dut.localIp.value = 0
    await wait_cycles(bench.clk, 2)
    await pulse(dut, "probeReq", bench.clk)
    await pulse(dut, "announceReq", bench.clk)
    await wait_cycles(bench.clk, 2)
    assert int(dut.probeBusy.value) == 0
    await expect_no_output(m_arp_sink, clk=bench.clk, cycles=CLK_HZ // 1000 + 64)

    # With the address back, a probe goes out
    dut.localIp.value = LOCAL_IP_CFG
    await pulse(dut, "probeReq", bench.clk)
    probe = await recv_frame(m_arp_sink, clk=bench.clk, ready_signal=dut.mArpTReady, timeout_cycles=64)
    assert payload_from_beats(probe) == build_arp_frame(opcode=1, sender_mac=LOCAL_MAC_WIRE, sender_ip="0.0.0.0",
                                                        target_mac=0, target_ip=LOCAL_IP)


@cocotb.test(skip=not PROBE_EN or CLK_HZ > 1_000_000)
async def arp_engine_probe_retrigger_test(dut):
    """A probe request in a round, at any phase of the probe launch, sends a full new round."""
    bench, _, _, _, _ = await setup_arp_bench(dut)
    for name in ("probeReq", "announceReq", "conflictClr"):
        getattr(dut, name).value = 0
    dut.probeMs.value = 1
    dut.mArpTReady.value = 1

    async def run(cycles, probe_req=0):
        """Clock cycles with probeReq driven, frames sent counted."""
        dut.probeReq.value = probe_req
        n = 0
        for _ in range(cycles):
            await RisingEdge(bench.clk)  # the beat transferred on this edge
            n += int(dut.mArpTValid.value) & int(dut.mArpTReady.value) & int(dut.mArpTLast.value)
        dut.probeReq.value = 0
        return n

    period = CLK_HZ // 1000
    for offset in range(period - 8, period + 9):  # across the launch of the second probe
        dut.probeNum.value = 2
        n = await run(1, probe_req=1)
        n += await run(offset - 1)
        dut.probeNum.value = 3
        n += await run(1, probe_req=1)
        n += await run(5 * period)
        assert int(dut.probeBusy.value) == 0
        assert 4 <= n <= 5, f"second request {offset} cycles after the first: {n} probes sent, expected 4 or 5"


@cocotb.test(skip=PROBE_EN)
async def arp_engine_probe_off_test(dut):
    """PROBE_EN_G false: requests ignored, a conflicting frame not flagged."""
    bench, s_arp_source, m_arp_sink, _, _ = await setup_arp_bench(dut)
    for name in ("probeReq", "announceReq", "conflictClr"):
        getattr(dut, name).value = 0
    await pulse(dut, "probeReq", bench.clk)
    await pulse(dut, "announceReq", bench.clk)
    await expect_no_output(m_arp_sink, clk=bench.clk, cycles=CLK_HZ // 1000 + 64)
    await send_arp(bench, s_arp_source, m_arp_sink, dut,
                   build_arp_frame(opcode=1, sender_mac=OTHER_MAC_WIRE, sender_ip=LOCAL_IP,
                                   target_mac=0, target_ip=LOCAL_IP), reply=True)
    await send_arp(bench, s_arp_source, m_arp_sink, dut,
                   build_arp_frame(opcode=1, sender_mac=OTHER_MAC_WIRE, sender_ip="0.0.0.0",
                                   target_mac=0, target_ip=LOCAL_IP), reply=True)
    assert int(dut.probeBusy.value) == 0
    assert int(dut.probed.value) == 0
    assert conflict_state(dut) == (0, 0, bytes(6))


@pytest.mark.parametrize("parameters", [
    pytest.param({}, id="arp_engine_wrapper"),
    parameter_case("two_clients", CLIENT_SIZE_G=2),
    parameter_case("probe_off", PROBE_EN_G=False),
    parameter_case("fast_ms", CLK_HZ_G=100_000),  # 100 cycles per ms: probe retrigger sweep
])
def test_ArpEngine(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.arpenginewrapper",
        parameters=hdl_parameters_from(parameters),
        extra_env=parameters,
        extra_vhdl_sources={"surf": IPV4_RTL_SOURCES + [WRAPPER_PATH]},
    )
