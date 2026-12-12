# RSSI 2026 change report work record

## Goal and scope

Prepare a management report comparing SURF RSSI RTL and Rogue RSSI software on
each repository's current GitHub `main` with `main` at the start of January 1,
2026. Include layered component detail, the SURF issue inventory, and relevant
pending fixes in both repositories.

## Status

Complete. The [management report](report.md) contains an executive summary,
component overview, implementation details, regression-evidence limits, current
PR/issue status, and release chronology. Retain this directory as the intentional
record of the December 8, 2026 comparison.

## Snapshot and decisions

- Report date: December 8, 2026, America/Los_Angeles.
- SURF baseline: `fc56630d4caedd8ecd16bd11ed3287ab5406aca7`, the last first-parent
  commit before January 1, 2026 at 00:00 Pacific.
- SURF current main: `6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc`, verified against the
  GitHub branch API; local `origin/main` matches.
- Rogue baseline: `0e675adc5402334008b1268ed2a55f15650521bd` (v6.8.0).
- Rogue current main and pre-release at the audit:
  `7d472a45f8cbbec1c08d61b2cb34ae2648abacf4` (v6.17.0), verified with GitHub.
- Primary scope is SURF `protocols/rssi/v1/rtl` and Rogue C++ RSSI plus
  `UdpRssiPack`. Shared depacketizer/SRP changes are identified separately.
- Existing local edits and branch-only changes are excluded from released work.
- This is documentation work; no implementation changes or new regressions.

## Findings and validation

- Reviewed the complete production RTL diff and all contributing non-merge
  commits. Seven files changed, with functional/implementation changes in four.
- Confirmed comment-only changes in the RX FSM, register interface, and header
  encoder by comparing source after removing comments and whitespace.
- Mapped production commits and the regression foundation to their first
  first-parent main release and verified the release tags.
- Queried all open SURF issues and all 24 open SURF PRs. Checked every open PR's
  changed-file list: only #1456 and #1551 contain direct RSSI RTL changes.
- Inspected live metadata and production patches for those two PRs. #1456's
  pushed RX head is `0ffae9708029e6f08a0a180ed467f8fc740bef17`; its description's
  local cadence/test follow-up is explicitly not yet pushed. Release #1551's
  head is `e4f7b2b1438978c041fe5a8e78e56dd2273078ff` and carries #1543's TX fix.
- Confirmed #1543 is merged to pre-release, while #1458 and #1427 are closed
  without merging. Historical draft descriptions are not treated as merge facts.
- Report identifies five RSSI-specific open issues and two related depacketizer
  follow-ups. Broader shared-library/Ethernet defect auditing is outside scope.
- Checked Git-backed source references and heading/line anchors; no invalid
  references found in the original RTL report.
- No RTL changes, regression runs, synthesis, staging, or commits. Existing local
  changes were preserved. Test and hardware outcomes in the report are attributed
  to historical sources, with their scope and limitations.

## Publication in the specification worktree

At the user's request, moved this report and its work record into the
`/Users/bareese/surf-rssi-spec` worktree on branch `rssi-spec` for commit and
publication with PR #1581. The report preserves its original December 8
comparison and issue/PR snapshot. This publication does not refresh that audit
or change the protocol specification. Earlier statements about staging and
committing describe preparation of the original report.

## Future update

Refresh main and PR/issue snapshots before using the report after subsequent
merges. In particular, track release #1551, RX PR #1456, and issues #1490,
#1493, #1494, #1542, #1578, #1579, and #1580. No required report work remains.

## Combined SURF and Rogue report (2026-12-08)

The user requested capturing the Rogue investigation. Kept one management
report because ACK ordering, keepalive and backpressure findings span endpoints.
Renamed the document, expanded the executive bullets and snapshot table, added
a separate Rogue section, and added an endpoint comparison and Rogue chronology.
Repository names disambiguate overlapping issue/PR numbers.

Rogue review covered the full core/header/wrapper diff, functional commits,
first-main release ancestry, delivered tests, and live PR metadata/patches.
Recorded open #1558/#1559/#1560/#1613 and excluded closed-unmerged
#1155/#1204/#1246. The software review is not an exhaustive Rogue issue audit.
Historical test/hardware results remain attributed; no tests were rerun.

The original SURF audit snapshot is preserved. Its 24-PR count now explicitly
predates documentation PR #1581. The user requested committing and publishing
the combined report as a follow-up to the original RTL report in `36668de97`,
with the PR description updated to cover both implementations.

Documentation validation passed for relative links, code fences, whitespace,
consecutive report sections, and 32 Git-backed source references across SURF
and Rogue. No implementation files or generated specification editions changed.
