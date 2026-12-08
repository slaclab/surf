# RSSI 2026 change report work record

## Goal and scope

Prepare a management report comparing production RSSI RTL on current GitHub
`main` with `main` at the start of January 1, 2026, with layered component
detail and current open GitHub issues and pull requests.

## Status

Complete. The [management report](report.md) contains an executive summary,
component overview, implementation details, regression-evidence limits, current
PR/issue status, and release chronology. Retain this directory as the intentional
record of the December 8, 2026 comparison.

## Snapshot and decisions

- Report date: December 8, 2026, America/Los_Angeles.
- Baseline: `fc56630d4caedd8ecd16bd11ed3287ab5406aca7`, the last first-parent
  commit before January 1, 2026 at 00:00 Pacific.
- Current main: `6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc`, verified against the
  GitHub branch API; local `origin/main` matches.
- Primary scope is `protocols/rssi/v1/rtl`; simulation wrappers, tests and
  adjacent SSI changes are supporting context, separately identified.
- Existing local edits and branch-only changes are excluded from released work.
- No staging, commits, source changes or new regression runs are needed.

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
  references found. Report contains 46 unique GitHub links and about 3,200 words.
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
