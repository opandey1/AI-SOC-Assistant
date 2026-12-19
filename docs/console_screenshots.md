# Console Screenshots

The six `console_*.png` images in this folder are real renders of the Streamlit console at
commit `ed3183f`, taken in Chromium at 1440 px in one session on a synthetic demonstration
workspace. They illustrate the workflow; they are not measured results.

- **Data.** 311 synthetic training rows and 52 synthetic test rows in the NSL-KDD format, not
  the NSL-KDD files. Source addresses come from the 192.0.2.0/24 documentation range, and the
  analysts are `analyst-a` and `analyst-b`.
- **Staged.** The console saved analyst-a's review of ticket #17. The capture script wrote
  analyst-b's agreeing review of #17 directly to the review store, plus one review from each
  analyst on each of tickets #12-#16, so all six tickets had two distinct reviewers. The
  queue-health ages come from ticket and review times moved into the last six hours, with
  ticket #5 marked as needing investigation.
- **Candidate figures.** Candidate `9994a673`'s 95.05% macro F1 (+6.49 pp over the baseline),
  and the 6 of 6 corrected rows it classifies as corrected (the baseline: 0 of 6), are
  measured on the synthetic test file, which contains those six rows (test rows 0-5). They
  show the workflow, not an independent improvement.
- **Protocol tiles.** The evaluation protocol figures (58.89%, 74.40% and 99.88%) are the
  app's published baseline results, separate from this workspace and from the candidate.

| Image | What it shows | SHA-256, first 12 |
|---|---|---|
| `console_triage.png` | A SYN flood flagged as DoS: RF class, SHAP drivers and ticket #1 | `9c362a7a31b9` |
| `console_cleared.png` | Web traffic cleared, with no ticket | `e8670f362bdf` |
| `console_replay.png` | A delayed replay of test rows 40-51: ten alerts stored, two rows cleared | `6a24663194b0` |
| `console_review.png` | Ticket #17 drafted as a false positive, corrected to NORMAL | `6fe2f35401d8` |
| `console_model_ops.png` | Candidate `9994a673` saved and compared; nothing promoted | `46fad8608395` |
| `console_queue_health.png` | Ten unreviewed tickets by class and age, with staged times | `13b85a1f6ddd` |
| `console_walkthrough.gif` | Five captioned frames from a later session (see below) | `0b5abf9ba4e7` |

## Walkthrough Animation

`console_walkthrough.gif` comes from a later run of the same capture script, at commit
`425dbb5`, whose application code is the same. It used the same kind of synthetic workspace
and the same staging, so its figures match the still images, but its random IDs differ.

| Frame | Shows | SHA-256 of the frame, first 12 |
|---|---|---|
| 1 | Ticket #17: a scheduled monitoring ping flagged as DoS | `76e8f7de8f62` |
| 2 | Ticket #17 drafted as a false positive, corrected to NORMAL | `3ee8de8768a1` |
| 3 | The review saved | `7d5601b1c5fa` |
| 4 | Six tickets with two agreeing analysts, ready to train | `027f98f58352` |
| 5 | Candidate `8c45c75b`: 95.05% macro F1 (+6.49 pp) on the synthetic test file; nothing promoted | `019e1f325928` |

`scripts/generate_readme_assets.py --walkthrough <frames>` scales the frames to 960 px, adds
each caption and the note that the data is synthetic and the second analyst's reviews were
staged, and assembles the animation.

The capture script and its manifest are local working files, kept outside this repository.
