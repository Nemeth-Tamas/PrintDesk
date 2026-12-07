# Physical calibration evidence — 2026-12-07

## M5.2a — A4 printing: accepted

Operator supplied the actual read-only 29-counter before/after differences from echo1.
Raw snapshots were saved on echo1 at /tmp/printdesk-calibration-ttaee30q.
These observations are from the physical Xerox VersaLink C7025, not the mock backend.
No live customer billing has been enabled.

| Job | Total impressions | B/W | Color | Sheets | Duplex | A4 equivalent | Result |
|---|---:|---:|---:|---:|---:|---:|---:|
| 01_a4_bw_simplex | 1 | 1 | 0 | 1 | 0 | 1 | PASS |
| 02_a4_bw_duplex | 2 | 2 | 0 | 1 | 1 | 2 | PASS |
| 03_a4_color_simplex | 1 | 0 | 1 | 1 | 0 | 1 | PASS |

All large impression and large sheet differences were zero in all three tests.
All ten copying counters remained unchanged in all three tests.
Printing groups:
- 01: bw_impressions=1, bw_sheets=1, bw_duplex=0, sheets=1, duplex=0; color counters all zero.
- 02: bw_impressions=2, bw_sheets=1, bw_duplex=1, sheets=1, duplex=1; color counters all zero.
- 03: color_impressions=1, color_sheets=1, color_duplex=0, sheets=1, duplex=0; bw counters all zero.

The three observed deltas reconcile exactly with the existing sheet model. Physical paper used: three A4 sheets, four impressions. This validates only the three specific jobs above, not mixed-color duplex, odd duplex, A3 or copying. No proof of hardware idle detection yet. M5.1 87-test deployment acceptance output has not been supplied.

## Next: M5.2b

Use tests/calibrate_physical.py from the host, with the existing running PrintDesk container. It reads snapshots only and prompts the operator before each physical job. Save output and report actual observed paper/sides if different from the intended job. Minimal text and reuse of previous originals for copying. No physical jobs are submitted by the script. Mixed-color and odd-duplex expectations are hypotheses; inspect the actual classifications rather than forcing them to pass.

## M5.2b — Advanced A4 and copying (2026-12-07)

Second-round operator evidence: /home/notmikee/printdesk-calibration-20261207-161947-637907.

| Job | Sheets | Impressions | Duplex | B/W impressions | Color impressions | Group |
|---|---:|---:|---:|---:|---:|---|
| 04 color duplex | 1 | 2 | 1 | 0 | 2 | printing color |
| 05 intended B/W odd duplex | 2 | 3 | 1 | 0 | 3 | printing color |
| 06 mixed duplex | 1 | 2 | 1 | 0 | 2 | printing color |
| 11 B/W copy simplex | 1 | 1 | 0 | 1 | 0 | copying B/W |
| 12 B/W copy duplex | 1 | 2 | 1 | 2 | 0 | copying B/W |

All relevant group counters reconciled; other group and large counters remained zero. Total across both rounds: 9 sheets, 14 impressions, eight successful sheet/side/duplex comparisons. Four A3 jobs explicitly skipped. Operator clarified color billing follows actual Xerox meter classification because that is how CELLNET is charged; do not override the color classification based on document appearance. Normal reconciled A4 jobs require no extra confirmation. Ambiguous allocations still require manual quantities and a reason; A3 and color copying require a reason until calibrated. No further physical test prints requested today. No assumption about why the odd duplex job was classified as color.
