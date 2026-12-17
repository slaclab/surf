# Transmit retry RAM ownership

## Finding and local repair

A cumulative ACK retires sequence credit before a retry already constructing a
header or emitting its payload finishes. With all four physical slots used,
retirement can free the slot at the application write pointer while the retry
still reads its RAM and final-word metadata. New application DATA then replaces
the original retry payload under transport backpressure.

`RssiTxFsm.vhd` now treats the application write slot as full whenever it is the
slot used by `RESEND_H_S` or `RESEND_DATA_S`, even after ACK retirement clears
`occupied`. This preserves independent ACK/sequence progress without adding a
new register, public interface, buffer, or protocol rule. Existing selection
checks skip a retired slot before committing a retry header.

The last `RESEND_DATA_S` cycle still holds this ownership condition. That cycle
copies RAM data and the saved final keep into the registered transport output
and transitions to `RESEND_PP_S`. Only the following cycle releases application
admission; the app FSM first moves from idle to waiting for SOF. The original
final beat therefore no longer depends on RAM/metadata when reuse can begin.
Connection closure and reset use the existing TX/window initialization; no
persistent ownership flag can survive reconnection.

## Verification

- Unchanged baseline `263b48f1d`: the new held-header regression failed its
  exact original-payload assertion for both ordinary sequence 18 and wrap at
  254. This was run before editing RTL; concurrent production sources were
  never swapped to create a baseline.
- Fixed TX leaf: 43 actual cocotb cases passed, checked in result XML. Eight
  ownership cases cover ordinary/wrapped sequence, held retry header and
  multibeat payload, exact payload/framing/partial final keep, then either
  completion and new-slot reuse, disconnect, or reset with fresh DATA afterward.
- VSG: zero violations for edited TX RTL. Flake8 passed for both edited/new
  Python regressions.
- Real-core/FIFO overlap: one actual cocotb case passed with production RAM,
  checksum, and transport/application FIFOs. Replacement ACKs fill the real
  FIFO to `prog_full`; the test confirms the first retry header is held and
  all old credits retire before new DATA arrives. It checks original retry
  payload/framing, new DATA sequence/payload, and stable stalled wire beats.

Leaf tests use the existing wrapper's synchronous behavioral RAM and SSI
pause boundary. They count every valid output pulse, including the allowed
pipeline tail after pause, rather than treating SSI pause as AXI ready.

## Remaining integration

The shared recovery plan records the passing integrated run and PR grouping.
Hardware timing/resource results remain
unverified; the guard adds slot comparison/control logic but no storage.
