# RSSI PR split and hardware qualification

This is the shared delivery plan for SURF and Rogue. Keep it with the
[repair sequence](repair-plan.md); the repository-specific plans retain the
implementation and test details. The user requested a balance between review
size and repeated hardware campaigns. Planning does not publish or merge PRs.

## Default split: four repair PRs, two already open

Use two dependent PRs per repository: foundation, then recovery. Preserve the
existing foundation PRs rather than expanding them to contain every subsequent
fix. Group the coupled recovery mechanisms into one follow-up per repository;
use separate commits and directed regressions within each PR for diagnosis.

The count excludes existing prerequisite work: SURF #1456 is merged, and Rogue
#1559 remains a separate prerequisite. Status below was checked on GitHub on
2026-12-17 and must be refreshed before creating or retargeting a PR.

| PR | Branch and base | Included scope | Boundary |
| --- | --- | --- | --- |
| S1: [SURF #1596](https://github.com/slaclab/surf/pull/1596), open draft | `rssi-drop-investigation` -> `pre-release` | Occupied-slot NULL guard, transmitted ACK snapshot accounting, validated ACK-only keepalive admission | Foundation for recovery; no claim of lost-release recovery by itself. |
| R1: [Rogue #1646](https://github.com/slaclab/rogue/pull/1646), open draft | `rssi-null-window-credit` -> `fix-rssi-send-order` ([#1559](https://github.com/slaclab/rogue/pull/1559)) | Atomic timer NULL credit check and ACK-only fallback, preserving #1559 DATA admission and send ordering | Keep the focused credit fix separate from new recovery policy and broader concurrency changes. |
| S2: SURF recovery, proposed draft | `rssi-ack-busy-recovery` -> S1 while S1 is open | Fully accepted BUSY, per-slot retry budgets, retained replacement ACK requests, timed status/silence, blocked-client ACK fallback, malformed-frame checks and committed-retry RAM ownership | Recovery is committed at `db673a1c0` above `cb2ec772d`; local follow-up adds the small RAM-slot guard and ownership/scheduling/duplex regressions. |
| R2: Rogue recovery, implemented locally | `rssi-ack-busy-recovery` in main `~/rogue`, based on R1 `fa36e8f17` -> R1 while R1 is open | Validated ACK/BUSY admission, retained duplicate responses, timed status/silence, transition-only retry resumption, additional-retry counts, timer rounding and local Python-owned retry-frame cleanup | One coherent counterpart to S2, preserving #1559 ordering and R1 credit safety. Native Python/no-Python checks pass; paired RTL and hardware remain unqualified. |

Retarget a child to `pre-release` after its prerequisite merges, updating its
history as needed so prerequisite changes do not reappear in the review. Before
starting R2, synchronize against the current #1559/R1 heads; historical local
development branches and old native test results are not current-head evidence.
Do not make a new PR for each timer, ACK, BUSY or regression file.

R2 began on 2026-12-17 after checking the open PR heads. The RSSI source in
current #1559 (`056abce8a`) and R1 differs only by R1's NULL-credit guard and
test target. The new branch started at the published R1 head, initially without
upstream tracking. This check does not qualify unrelated upstream changes or
replace final integration testing. The user authorized committing and pushing
the recovery checkpoint before starting the next qualification slice.

S2/R2 share the [Q-06 contract](../rssi-ack-busy-recovery/q06-contract.md).
Periodic status, silence handling and retry accounting belong together:
keepalive traffic must neither strand credit nor erase the retry budget.
Each PR must describe its own behavior with older peers and its companion
dependency; they need not be merged simultaneously if mixed-version behavior
is qualified and any unsupported combinations are explicit.

## Remaining investigations and limits on growth

Do these investigations before freezing S2/R2 for the hardware campaign. They
do not prevent opening drafts now. Passing tests belong with the behavior they
qualify; a test alone does not require another PR.

| Work | Default home | When to split |
| --- | --- | --- |
| SURF stalled retry, ACK retirement and immediate RAM-slot reuse | S2 directed test; include a local ownership fix if needed | A substantial change to buffer ownership or the TX pipeline becomes one focused S3 follow-up. |
| SURF older DATA retry under sustained newer traffic | S2 test and a bounded local scheduling correction if needed | A scheduler redesign or per-entry deadline architecture belongs in S3, not an expanding recovery PR. |
| Simultaneous pressure, repeated/reordered status loss, reset and silence | S2/R2 regressions and paired endpoint qualification | Split only if they expose a distinct subsystem defect. |
| Timer conversion and FPGA service/resource/timing checks | S2/R2 qualification and small corrections | A broad timer architecture change needs its own review boundary. |
| Rogue retransmit-frame lifetime/GIL release and waiting-producer reset/stop behavior | R2 includes a local final-reference cleanup with a failing/passing embedded-Python retry-ACK test; Linux and broader lifecycle coverage remain | A broader locking, frame-ownership or connection-generation redesign becomes one focused R3 follow-up. Do not revive the deferred CV/generation prototype wholesale. |
| Remaining gated AXI-Lite/core/wrapper/multi-stream cases | Audit and classify; promote passing cases with the relevant repair | Independently reproduced defects outside RSSI recovery get separate follow-ups, not speculative PRs for every skipped test. |

S3/R3 are conditional, not additional planned PRs to open automatically. Group
related findings by the state/ownership contract being changed, not by discovery
order. If a confirmed defect can corrupt payload or prevent bounded progress in
the intended deployment, it remains a release blocker even if its fix needs a
separate PR. Avoid both hiding it in a large PR and deferring it merely to keep
the PR count at four.

Older-sequence classification, packet lifetime across wrap/reconnect, handshake
confirmation, asymmetric negotiation, and a general wire-format revision are
outside S2/R2. They require their own design decisions. Unexplained PRBS or
fragmentation errors remain separate investigations unless evidence ties them
to one of these repairs.

## Review and non-hardware evidence

Each PR carries its own defect-catching regression and applicable reset, wrap,
backpressure and malformed-input controls. Keep useful commits separable for
bisecting; do not require a separate board run per commit or per reproducer.

- S1/S2: relevant cocotb targets and VSG, plus the default RSSI suite on the
  final integrated candidate. Account explicitly for gated tests and skipped
  parameter cases; zero selected cocotb tests are not a passing result.
- R1/R2: native RSSI/SRP tests in Python-enabled and no-Python builds, real
  Rogue wire-peer tests, and applicable Linux send-order/GIL/lifecycle cases.
  A macOS platform skip does not qualify the Linux behavior.
- The paired candidate: real Rogue against RTL under controlled DATA/ACK/status
  loss, reordering, full windows and simultaneous pressure. Separate endpoint
  models alone do not establish interoperability.

Opening or reviewing drafts need not wait for hardware. Record remaining gaps
in each PR's Details. Current local SURF follow-up validation covers 60 passing
default targets across the integrated run and separate duplex run, including
the arithmetic correction and RAM-slot guard; 14 gates remain skipped.
Rogue's Python/no-Python native matrices pass. Final prerequisite integration
and actual paired/hardware qualification are still outstanding; rerun affected
checks if synchronizing the candidate changes tested behavior.

## One main hardware campaign for the combined stacks

The target is one coordinated board campaign for S1+S2 and R1+R2, including
their prerequisite revisions. PR boundaries are review boundaries, not a
requirement to rebuild firmware and repeat a full hardware matrix per PR.

Pin two firmware images and two software builds:

- F0/R0: declared baselines before this repair stack, with prerequisite fixes
  identified explicitly. Choose them to isolate these repairs where practical.
  Keep the historical BICEP image/library identities separately if different.
- F2/R2: complete candidate stacks, with exact source SHAs and firmware image,
  build settings, installed library identity and host environment recorded.

| Combination | Hardware purpose |
| --- | --- |
| F0 + R0 | Bounded baseline reproduction/control, reusing suitable pinned evidence where valid. |
| F2 + R0 | Short firmware-only compatibility and regression check. |
| F0 + R2 | Short software-only compatibility and regression check. |
| F2 + R2 | Full acceptance matrix, loss/pressure recovery, integrity and longer soak. |

Mixed-version runs diagnose dependencies; they are not required to pass behavior
that the baseline is known not to implement. Declare supported combinations
and record expected failures before evaluating them. This uses two firmware
images, not one image per SURF PR. Do not run the full soak on every combination.
The four combinations also belong in automated endpoint qualification where
the harness supports them.

An S1+R1 foundation-only hardware checkpoint is optional if already available,
useful for diagnosis, or needed to ship that stage early. It is not a second
mandatory full campaign. If separate releases are necessary, each release
candidate needs qualification appropriate to its changed behavior.

Use the [BICEP acceptance matrix](repair-plan.md#hardware-acceptance): matched
socket capacities, dual-port paused and unpaused echoes, the original window
and retry settings, then fragmentation, PRBS and longer runs. Capture wire and
independent status evidence; connection survival or fewer drops is insufficient.

Link one durable campaign report from all included PRs, naming the exact tested
combination. A combined-stack pass is evidence for that stack, not proof that
every intermediate head was hardware-tested alone. Include synthesis/timing
results for the final FPGA configuration.

After a material RTL or Rogue behavior change, rebuild the affected candidate,
rerun the relevant automated tests and hardware scenarios, then the final
integrity/soak check. Expand the hardware matrix for changed wire behavior,
buffer ownership or transport timing; a documentation-only edit needs no rerun.
If a bundle fails, use per-fix reproducers and selected intermediate builds to
isolate it before repeating the entire campaign.

## Execution order

1. Keep S1/R1 focused; synchronize their prerequisite heads and scope notes.
2. Review the local S2/R2 changes and open their recovery drafts on the dedicated branches.
3. Resolve or explicitly isolate the concrete ownership/scheduling questions
   above, without adding unrelated protocol redesigns to the recovery PRs.
4. Qualify each repository and mixed endpoint combinations; freeze candidate
   SHAs, run the shared hardware campaign, and record its evidence in each PR.
5. Merge each repository in dependency order, retarget children and verify the
   final combined revisions if integration changes the tested code.
