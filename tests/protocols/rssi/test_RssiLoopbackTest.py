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
# - Purpose: Check the hardware tester without importing Rogue or opening sockets.
# - Stimulus: Synthetic snapshots and valid and conflicting port configurations.
# - Checks: Independent disconnect criteria, fragmentation and buffer requests.
# - Timing: No real-time or simulator dependencies.

from contextlib import redirect_stderr
import importlib.util
import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

SCRIPT = Path(__file__).resolve().parents[3] / 'python/surf/protocols/rssi/_RssiLoopbackTest.py'
spec = importlib.util.spec_from_file_location('_RssiLoopbackTest', SCRIPT)
test = importlib.util.module_from_spec(spec)
spec.loader.exec_module(test)


def sample():
    return dict(host=dict(open=True, down=2), fpga=dict(flags=['active'], connects=17))


class TestConnection(unittest.TestCase):
    def test_dual_port_disconnects_are_independent(self):
        def dual():
            return dict(**sample(), control=dict(open=True, down=0),
                        srp_fpga=dict(flags=['active'], connects=3))

        for endpoint, key, value in [('control', 'open', False), ('control', 'down', 1),
                                     ('srp_fpga', 'flags', []), ('srp_fpga', 'connects', 4)]:
            with self.subTest(endpoint=endpoint, key=key):
                current = dual()
                current[endpoint][key] = value
                self.assertTrue(test.lost_connection(dual(), current, control=True))
                self.assertFalse(test.lost_connection(dual(), current))

        current = dual()
        current['host']['down'] += 1
        self.assertTrue(test.lost_connection(dual(), current))
        self.assertFalse(test.lost_connection(dual(), current, control=True))

    def test_srp_only_monitor_uses_host_counter(self):
        initial = dict(**sample(), control=dict(open=True, down=0))
        current = dict(**sample(), control=dict(open=True, down=1))
        self.assertTrue(test.lost_connection(initial, current, control=True))

    def test_fragmentation_is_opt_in(self):
        self.assertEqual(test.expected_segments(1000, 1024, False), 1)
        with self.assertRaisesRegex(ValueError, '--allow-fragmentation'):
            test.expected_segments(1001, 1024, False)
        self.assertEqual(test.expected_segments(1001, 1024, True), 2)
        self.assertEqual(test.expected_segments(4000, 1024, True), 4)
        self.assertEqual(test.expected_segments(4096, 1024, True), 5)

    def test_segment_alignment(self):
        self.assertEqual(test.expected_segments(1001, 1025, True), 2)
        with self.assertRaises(ValueError):
            test.expected_segments(8, 31, True)

    def test_independent_disconnect_indicators(self):
        for endpoint, key, value in [('host', 'open', False), ('host', 'down', 3),
                                     ('fpga', 'flags', ['localBusySeen']),
                                     ('fpga', 'connects', 18)]:
            with self.subTest(endpoint=endpoint, key=key):
                current = sample()
                current[endpoint][key] = value
                self.assertTrue(test.lost_connection(sample(), current))

    def test_rejections_and_echo_errors_do_not_imply_disconnect(self):
        current = sample()
        current['fpga']['flags'].extend(['localBusySeen', 'remoteBusySeen'])
        current['fpga']['drop'] = 10
        current['host']['retrans'] = 4
        current['echo_errors'] = 1
        current['control'] = dict(open=False, down=1)
        self.assertFalse(test.lost_connection(sample(), current))

    def test_status_block(self):
        buf = test.STATUS.pack(0x181, *range(1, 13))
        self.assertEqual(test.decode_status(buf), dict(
            flags=['active', 'localBusySeen', 'remoteBusySeen'],
            valid=1, drop=2, resend=3, connects=4, states=11, seq=12))

    def test_host_only(self):
        state = dict(host=dict(open=True, down=0))
        self.assertFalse(test.lost_connection(state, state))
        self.assertFalse(test.lost_connection(state, state, control=True))
        self.assertTrue(test.lost_connection(state, dict(host=dict(open=True, down=1))))

    def test_custom_ports_and_routes(self):
        args = test.parse_args(['connection', '--ip', 'localhost', '--dual', '--dest', '0x21',
                                '--srp-dest', '18', '--register-dest', '3', '--jumbo',
                                '--data-port', '1234', '--srp-port', '5678', '--data-rssi-base', '0'])
        self.assertEqual((args.dest, args.srp_dest, args.register_dest), (33, 18, 3))
        self.assertEqual((args.data_port, args.srp_port), (1234, 5678))
        self.assertEqual(args.data_rssi_base, 0)
        self.assertIsNone(args.srp_rssi_base)

    def test_invalid_routes_and_sizes(self):
        for mode, options in [
            ('connection', ['--dual', '--srp-port', '8193']),
            ('connection', ['--dual', '--data-rssi-base', '0', '--srp-dest', '0']),
            ('connection', ['--srp-rssi-base', '5']),
            ('connection', ['--size', '7']),
            ('connection', ['--sample-ms', '0']),
            ('prbs', ['--port', 'both', '--sizes', '13']),
            ('prbs', ['--srp-rx-buffers', '24']),
        ]:
            with self.subTest(options=options), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                test.parse_args([mode, '--ip', 'localhost', '--dest', '16', *options])

    def test_match_buffers(self):
        data, control = Mock(), Mock()
        data._rssi.curMaxBuffers.return_value = 4
        control._rssi.curMaxBuffers.return_value = 4
        args = SimpleNamespace(jumbo=True, srp_jumbo=False)
        test.match_buffers(args, data, control)
        control._udp.setRxBufferCount.assert_called_once_with(24)
        data._udp.setRxBufferCount.assert_not_called()

    def test_prbs_failure_is_separate_from_connection_loss(self):
        state = dict(port=1234, rssiOpen=True, rssiDownCount=0, tx_errors=0, rx_errors=1)
        with self.assertRaisesRegex(RuntimeError, 'PRBS error'):
            test.check(state, 1, 64)
        state['rx_errors'] = 0
        state.update(tx=1, rx=1, tx_bytes=64, rx_bytes=64)
        test.check(state, 1, 64)
        with self.assertRaisesRegex(RuntimeError, 'count mismatch'):
            test.check(state, 2, 128)
