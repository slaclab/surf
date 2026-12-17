#!/usr/bin/env python3
#-----------------------------------------------------------------------------
# This file is part of 'SLAC Firmware Standard Library'.
# It is subject to the license terms in the LICENSE.txt file found in the
# top-level directory of this distribution and at:
#    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
# No part of 'SLAC Firmware Standard Library', including this file,
# may be copied, modified, propagated, or distributed except according to
# the terms contained in the LICENSE.txt file.
#-----------------------------------------------------------------------------

"""Rogue Packetizer V2 echo tests for RSSI servers with local loopback."""

import argparse
import json
import struct
import threading
import time

# RssiAxiLiteRegItf status through sequence numbers.
STATUS_OFFSET = 0x40
STATUS = struct.Struct('<13I')
FLAGS = ('active', 'maxRetrans', 'nullTimeout', 'ackError', 'lengthError',
         'peerTimeout', 'paramReject', 'localBusySeen', 'remoteBusySeen')


def emit(event, **fields):
    print(json.dumps(dict(event=event, epoch=time.time(), **fields)), flush=True)


def fpga_status(mem, base):
    """Read consecutive AXI-Lite registers in one SRPv3 transaction (non-atomic)."""
    import rogue.interfaces.memory as rim

    buf = bytearray(STATUS.size)
    mem._clearError()
    tid = mem._reqTransaction(base + STATUS_OFFSET, buf, len(buf), 0, rim.Read)
    mem._waitTransaction(tid)
    if mem._getError():
        raise RuntimeError(mem._getError())
    return decode_status(buf)


def decode_status(buf):
    """Decode the little-endian status block. Only bit zero is live."""
    words = STATUS.unpack(buf)
    flags = [name for bit, name in enumerate(FLAGS) if words[0] & (1 << bit)]
    return dict(flags=flags, valid=words[1], drop=words[2], resend=words[3],
                connects=words[4], states=words[11], seq=words[12])


def host_status(link):
    rssi = link._rssi
    return dict(open=rssi.getOpen(), down=rssi.getDownCount(), drop=rssi.getDropCount(),
                packetizer_drop=link._pack.getDropCount(),
                retrans=rssi.getRetranCount(), localBusy=rssi.getLocBusy(),
                remoteBusy=rssi.getRemBusy(), localBusyCount=rssi.getLocBusyCnt(),
                remoteBusyCount=rssi.getRemBusyCnt())


def lost_connection(initial, sample, control=False):
    host_key, fpga_key = ('control', 'srp_fpga') if control else ('host', 'fpga')
    if control and host_key not in initial:
        return False
    host, fpga = sample[host_key], sample.get(fpga_key)
    if not host['open'] or host['down'] != initial[host_key]['down']:
        return True
    return fpga is not None and ('active' not in fpga['flags'] or
                                 fpga['connects'] != initial[fpga_key]['connects'])


def echo_sink(args):
    import rogue.interfaces.stream as stream

    class Sink(stream.Slave):
        def __init__(self):
            super().__init__()
            self.rx = self.errors = 0
            self.expected = 0

        def _acceptFrame(self, frame):
            if args.pause_ms and self.rx % 64 == 0:
                time.sleep(args.pause_ms / 1000)
            if frame.getPayload() != args.size or frame.getError():
                self.errors += 1
            else:
                seq, = struct.unpack('<Q', frame.getBa(0, 8))
                if seq != self.expected:
                    self.errors += 1
                self.expected = seq + 1
            self.rx += 1

    return Sink()


def expected_segments(size, segment, allow_fragmentation):
    """Rogue reserves 8 bytes each for RSSI, Packetizer V2 header and trailer."""
    capacity = (segment - 24) // 8 * 8
    if capacity < 8:
        raise ValueError(f'No aligned payload fits in a {segment}-byte segment')
    if size > capacity and not allow_fragmentation:
        raise ValueError(f'Frame exceeds {capacity} bytes. Use --allow-fragmentation')
    return (size + capacity - 1) // capacity


class Echo:
    def __init__(self, args, link, dest):
        import rogue.interfaces.stream as stream

        self.src = stream.Master()
        self.sink = echo_sink(args)
        self.src >> link.application(dest=dest) >> self.sink
        self.tx = 0

    def send(self, payload):
        frame = self.src._reqFrame(len(payload), True)
        frame.write(payload)
        self.src._sendFrame(frame)
        self.tx += 1

    def counts(self):
        return dict(tx=self.tx, rx=self.sink.rx, echo_errors=self.sink.errors)


def negotiated(args, link):
    rssi = link._rssi
    segment = rssi.curMaxSegment()
    parts = expected_segments(args.size, segment, args.allow_fragmentation)
    return dict(segment=segment, window=rssi.curMaxBuffers(),
                expected_tx_segments_per_frame=parts,
                retry_ms=rssi.curRetranTout(), max_retries=rssi.curMaxRetran())


def exercise(args, data, control, mem, data_echo, srp_echo):
    interval = args.sample_ms / 1000
    paths = [data_echo]
    settings = negotiated(args, data)
    if srp_echo:
        paths.insert(0, srp_echo)
        settings['srp'] = negotiated(args, control)
    emit('negotiated', **settings)
    stop = threading.Event()
    stop_reads = threading.Event()
    errors = []
    read_errors = []

    def send():
        # Alternate ports within each burst, then drain both before continuing.
        payload = bytearray(args.size)
        try:
            for seq in range(args.frames):
                struct.pack_into('<Q', payload, 0, seq)
                for path in paths:
                    if stop.is_set():
                        return
                    path.send(payload)
                if (seq + 1) % args.burst == 0:
                    while any(p.sink.rx < p.tx for p in paths):
                        if stop.wait(0.0001):
                            return
        except Exception as exc:
            errors.append(str(exc))

    def registers():
        start = time.monotonic()
        record = {}
        if args.data_rssi_base is not None:
            record['fpga'] = fpga_status(mem, args.data_rssi_base)
        if args.srp_rssi_base is not None:
            record['srp_fpga'] = fpga_status(mem, args.srp_rssi_base)
        record['read_ms'] = round(1000 * (time.monotonic() - start), 3)
        record['read_epoch'] = time.time()
        return record

    # A failed SRP connection can block a register transaction. In dual mode
    # publish the last completed pair while the host sampler keeps running.
    latest = registers() if mem is not None else {}

    def read_once():
        nonlocal latest
        try:
            latest = registers()
        except Exception as exc:
            read_errors.append(str(exc))
            emit('read_error', error=str(exc))

    def poll_registers():
        while not stop_reads.wait(interval) and not read_errors:
            read_once()

    def sample(record):
        state = dict(host=host_status(data), **record, **data_echo.counts())
        if control is not None:
            state['control'] = host_status(control)
        if srp_echo:
            state['srp_echo'] = srp_echo.counts()
        emit('sample', **state)
        return state

    initial = sample(latest)
    if lost_connection(initial, initial) or lost_connection(initial, initial, control=True):
        raise RuntimeError('Links must be active before the test')
    reader = threading.Thread(target=poll_registers, daemon=True)
    background = mem is not None and srp_echo is not None
    if background:
        reader.start()
    sender = threading.Thread(target=send, daemon=True)
    sender.start()
    last_progress = time.monotonic()
    last_counts = ()
    down = monitor_down = stalled = False
    end = None
    now = last_progress
    try:
        # Bounded: stops after drain, a 3 s stall, a disconnect, or errors.
        while end is None or now < end:
            time.sleep(interval)
            if mem is not None and not background and not read_errors:
                read_once()
            state = sample(latest)
            now = time.monotonic()
            down |= lost_connection(initial, state)
            monitor_down |= lost_connection(initial, state, control=True)
            counts = tuple((p.tx, p.sink.rx) for p in paths)
            if counts != last_counts:
                last_counts, last_progress = counts, now
            if end is None:
                stalled = now - last_progress >= 3
                drained = all(min(pair) >= args.frames for pair in counts)
                if down or monitor_down or stalled or errors or read_errors or drained:
                    stop.set()
                    end = now + 0.25  # Observe delayed downs before intentional teardown.
    finally:
        stop.set()
        stop_reads.set()
        sender.join(timeout=1)
        if background:
            reader.join(timeout=1.5)
    extra = {}
    final = sample(latest)
    down |= lost_connection(initial, final)
    monitor_down |= lost_connection(initial, final, control=True)
    if srp_echo:
        extra['srp_echo'] = srp_echo.counts()
    incomplete = any(p.tx != args.frames or p.sink.rx != args.frames for p in paths)
    blocked = sender.is_alive() or reader.is_alive()
    emit('result', down=down, monitor_down=monitor_down, stalled=stalled,
         incomplete=incomplete, sender_errors=errors, read_errors=read_errors,
         blocked=blocked, **data_echo.counts(), **extra)
    return int(any((down, monitor_down, stalled, incomplete, errors, read_errors,
                    blocked, any(p.sink.errors for p in paths))))


COUNTERS = ('rssiOpen', 'rssiDownCount', 'rssiDropCount', 'rssiRetranCount',
            'locBusyCnt', 'remBusyCnt', 'curMaxSegment', 'curMaxBuffers',
            'curRetranTout', 'curNullTout')


def delayed_sink(pause_ms):
    """Briefly stop consuming completed echoes without altering RSSI timers."""
    import rogue.interfaces.stream as stream

    class Delay(stream.Slave, stream.Master):
        def __init__(self):
            stream.Slave.__init__(self)
            stream.Master.__init__(self)
            self.count = 0

        def _acceptFrame(self, frame):
            if self.count % 64 == 0:
                time.sleep(pause_ms / 1000)
            self.count += 1
            self._sendFrame(frame)

    return Delay()


class PrbsEcho:
    def __init__(self, link, port, dest, pause_ms):
        import rogue.utilities

        self.port = port
        self.link = link
        self.tx = rogue.utilities.Prbs()
        self.rx = rogue.utilities.Prbs()
        self.rx.checkPayload(True)
        stream = self.link.application(dest=dest)
        self.tx >> stream
        if pause_ms:
            self.delay = delayed_sink(pause_ms)
            stream >> self.delay >> self.rx
        else:
            stream >> self.rx

    def snapshot(self):
        return dict(port=self.port, tx=self.tx.getTxCount(), rx=self.rx.getRxCount(),
                    tx_bytes=self.tx.getTxBytes(), rx_bytes=self.rx.getRxBytes(),
                    tx_errors=self.tx.getTxErrors(), rx_errors=self.rx.getRxErrors(),
                    **{name: getattr(self.link, name).get() for name in COUNTERS})


def check(state, expected, total_bytes):
    if not state['rssiOpen'] or state['rssiDownCount']:
        raise RuntimeError(f"RSSI down on {state['port']}")
    if state['tx_errors'] or state['rx_errors']:
        raise RuntimeError(f"PRBS error on {state['port']}")
    if (state['tx'], state['rx'], state['tx_bytes'], state['rx_bytes']) != (
            expected, expected, total_bytes, total_bytes):
        raise RuntimeError(f"Frame or byte count mismatch on {state['port']}")


def exercise_prbs(links, sizes, frames, burst):
    expected = total_bytes = 0
    for link in links:
        state = link.snapshot()
        emit('open', **state)
        check(state, 0, 0)
    for size in sizes:
        emit('start', size=size, frames_per_port=frames, burst=burst)
        max_drain = 0.0
        start = time.monotonic()
        for offset in range(0, frames, burst):
            count = min(burst, frames - offset)
            for _ in range(count):
                for link in links:
                    link.tx.genFrame(size)
            expected += count
            total_bytes += count * size
            submitted = time.monotonic()
            deadline = submitted + 5
            for link in links:
                while link.rx.getRxCount() < expected:
                    if link.rx.getRxErrors():
                        raise RuntimeError(f'PRBS error on {link.port}')
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f'Timed out draining {link.port} at size {size}, '
                                           f'expected {expected} cumulative echoes')
                    time.sleep(0.0001)
            max_drain = max(max_drain, time.monotonic() - submitted)
            for link in links:
                check(link.snapshot(), expected, total_bytes)
        elapsed = time.monotonic() - start
        # Keep the same receivers attached to catch late or duplicate echoes.
        time.sleep(0.25)
        for link in links:
            state = link.snapshot()
            check(state, expected, total_bytes)
            emit('complete', size=size, seconds=elapsed, max_drain_ms=max_drain * 1000,
                 payload_mbps=frames * size * 8 / elapsed / 1e6, **state)


def parse_args(argv=None, *, profile=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    conn = modes.add_parser('connection', help='Check echo sequence and monitor connection state')
    prbs = modes.add_parser('prbs', help='Check PRBS contents over a sweep of frame sizes')
    for mode in (conn, prbs):
        mode.add_argument('--ip', required=True)
        if profile is None:
            mode.add_argument('--data-port', type=int, default=8193)
            mode.add_argument('--srp-port', type=int, default=8192)
            mode.add_argument('--dest', type=lambda s: int(s, 0), required=True,
                              help='Local echo TDEST (decimal or hex)')
            mode.add_argument('--srp-dest', type=lambda s: int(s, 0), help='Override echo TDEST on SRP port')
            mode.add_argument('--jumbo', action='store_true', help='Use jumbo UDP on data port')
            mode.add_argument('--srp-jumbo', action='store_true', help='Use jumbo UDP on SRP port')
        else:
            # A board launcher already supplied the subcommand and routes.
            mode.prog = parser.prog
            mode.set_defaults(**profile)
        mode.add_argument('--frames', type=int, default=16384 if mode is conn else 1024,
                          help='Frames per size per port')
        mode.add_argument('--burst', type=int, default=64 if mode is conn else 32,
                          help='Frames per port before drain')
        mode.add_argument('--pause-ms', type=int, default=0, choices=range(11),
                          help='Pause on the first echo and every 64 thereafter')
    prbs.add_argument('--port', choices=('srp', 'data', 'both'), default='data')
    prbs.add_argument('--sizes', nargs='+', type=int, default=[12, 64, 996, 1000, 1004, 4096, 16384])
    prbs.add_argument('--srp-rx-buffers', type=int, help='Override SRP socket receive count after negotiation')
    conn.add_argument('--dual', action='store_true', help='Echo on both ports with matched receive buffers')
    conn.add_argument('--size', type=int, default=1000)
    conn.add_argument('--allow-fragmentation', action='store_true',
                      help='Permit Packetizer V2 to split a frame across RSSI segments')
    conn.add_argument('--sample-ms', type=int, default=5)
    if profile is None:
        conn.add_argument('--register-dest', type=lambda s: int(s, 0), default=0, help='SRPv3 TDEST')
        for name in ('data', 'srp'):
            conn.add_argument(f'--{name}-rssi-base', type=lambda s: int(s, 0),
                              help=f'Read {name} RSSI status via SRPv3 at this core base + 0x40')
    else:
        conn.add_argument('--no-monitor', action='store_true', help='Disable SRPv3 register reads')

    args = parser.parse_args(argv)
    if profile is not None:
        parser = conn if args.mode == 'connection' else prbs
    if args.srp_dest is None:
        args.srp_dest = args.dest
    if min(args.frames, args.burst) < 1:
        parser.error('Positive frame and burst counts required')
    if not all(1 <= port <= 65535 for port in (args.data_port, args.srp_port)):
        parser.error('UDP ports must be in 1..65535')
    if not all(0 <= dest <= 255 for dest in (args.dest, args.srp_dest)):
        parser.error('Echo TDEST must fit in one byte')
    if args.mode == 'prbs':
        if any(n < 12 or n % 4 for n in args.sizes):
            parser.error('PRBS sizes must be multiples of four and at least 12 bytes')
        if args.srp_rx_buffers is not None and (args.srp_rx_buffers < 1 or args.port == 'data'):
            parser.error('--srp-rx-buffers needs a positive count and --port srp or both')
        both_ports = args.port == 'both'
    else:
        if args.size < 8 or args.sample_ms < 1:
            parser.error('Need at least 8 payload bytes and a positive sample period')
        if profile is not None:
            if not args.dual or args.no_monitor:
                args.srp_rssi_base = None
            if args.no_monitor:
                args.data_rssi_base = None
        bases = [base for base in (args.data_rssi_base, args.srp_rssi_base) if base is not None]
        if any(base % 4 or not 0 <= base <= 2**32 - STATUS_OFFSET - STATUS.size for base in bases):
            parser.error('RSSI status blocks must be word aligned within the 32-bit address space')
        if not 0 <= args.register_dest <= 255:
            parser.error('Register TDEST must fit in one byte')
        if bases and args.dual and args.srp_dest == args.register_dest:
            parser.error('SRP echo and register TDEST must differ')
        both_ports = args.dual or bool(bases)
    if both_ports and args.data_port == args.srp_port:
        parser.error('Two active UDP endpoints need distinct ports')
    return args


def match_buffers(args, data, control):
    # Rogue sizes SO_RCVBUF in interface MTUs. Round up to a common multiple
    # so neither socket shrinks when the two windows or UDP modes differ.
    units = (9000 if args.jumbo else 1500, 9000 if args.srp_jumbo else 1500)
    links = (data, control)
    sizes = [unit * link._rssi.curMaxBuffers() for unit, link in zip(units, links)]
    step = max(units)
    target = (max(sizes) + step - 1) // step * step
    for unit, link, size in zip(units, links, sizes):
        if size < target and not link._udp.setRxBufferCount(target // unit):
            raise RuntimeError('Cannot match UDP receive buffers')


def run_connection(args, root, make_link):
    import rogue.interfaces.memory as rim
    import rogue.protocols.srp

    monitor = args.data_rssi_base is not None or args.srp_rssi_base is not None
    control = make_link(args.srp_port, args.srp_jumbo) if args.dual or monitor else None
    data = make_link(args.data_port, args.jumbo)
    mem = None
    if monitor:
        srp = rogue.protocols.srp.SrpV3()
        srp == control.application(dest=args.register_dest)
        mem = rim.Master()
        mem._setSlave(srp)
        if args.dual:
            mem._setTimeout(1_000_000)  # microseconds
    data_echo = Echo(args, data, args.dest)
    srp_echo = Echo(args, control, args.srp_dest) if args.dual else None
    with root:
        try:
            if args.dual:
                match_buffers(args, data, control)
            return exercise(args, data, control, mem, data_echo, srp_echo)
        except Exception as exc:
            emit('error', error=str(exc), host=host_status(data),
                 control=host_status(control) if control is not None else None)
            raise


def main(argv=None, *, profile=None):
    args = parse_args(argv, profile=profile)
    import pyrogue as pr
    import pyrogue.protocols
    import rogue

    if args.mode == 'connection':
        rogue.Logging.setFilter('rssi.controller', rogue.Logging.Warning)
        rogue.Logging.setEmitStdout(True)
    emit('configuration', rogue=rogue.Version.current(), **vars(args))
    root = pr.Root(initRead=False, initWrite=False, pollEn=False)

    def make_link(port, jumbo):
        link = pr.protocols.UdpRssiPack(name=f'Link{port}', host=args.ip, port=port,
                                      packVer=2, enSsi=True, jumbo=jumbo)
        root.add(link)
        return link

    if args.mode == 'connection':
        return run_connection(args, root, make_link)

    links = []
    if args.port in ('srp', 'both'):
        control = make_link(args.srp_port, args.srp_jumbo)
        links.append(PrbsEcho(control, args.srp_port, args.srp_dest, args.pause_ms))
    if args.port in ('data', 'both'):
        data = make_link(args.data_port, args.jumbo)
        links.append(PrbsEcho(data, args.data_port, args.dest, args.pause_ms))
    with root:
        try:
            if args.srp_rx_buffers and not control._udp.setRxBufferCount(args.srp_rx_buffers):
                raise RuntimeError('Cannot set the SRP receive buffer')
            exercise_prbs(links, args.sizes, args.frames, args.burst)
        except Exception as exc:
            emit('failure', error=str(exc), links=[link.snapshot() for link in links])
            raise
    emit('done')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
