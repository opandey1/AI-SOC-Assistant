# H1 Feasibility: Data for the E3 Confirmatory Run

**Status:** Feasibility check, for the owner's decision. Nothing here changes the
protocol, the model or rule v1.
**Date:** 29 November 2026
**Scope:** desk research, published dataset counts, and the label and input counts of
the local `KDDTest+` file. No candidate dataset was downloaded (the dataset host
returned HTTP 403 to this environment, and the gureKddcup documentation could not be
fetched), no model was scored, and the E3 hold-out H was not read.

## What the Confirmatory Data Must Provide

The approved protocol ([§8.3](e3_protocol.md)) calls this dataset N. It must be:

- **unused:** not used in the policy's selection or fitting;
- **mapped to the model's inputs:** all 41 NSL-KDD inputs, with each row labelled with
  one of the five families (normal, DoS, probe, R2L, U2R);
- **disjoint from the training and test files:** a row is removed if its 41 inputs
  equal a row of KDDTrain+ (which contains H), KDDTest+, the live model L's base
  training file or L's feedback rows, whatever either row's label. Rows used to design
  or check the mapping are removed too;
- **large enough, with U2R evidence:** at least 30 rows each of normal, DoS, probe and
  R2L, and at least one U2R row that the fresh baseline B(42) or L catches in the
  confirmatory run. Without this the stage cannot pass;
- **fixed before scoring:** before any model is scored on N, a reviewed plan records
  the source files, the mapping, the exclusions and the resulting N, and a ledger
  accounts for every source row.

The 41 inputs include 13 content features (columns 10-22, such as `hot`,
`num_failed_logins` and `root_shell`) that the original KDD tools computed from packet
payloads, and 19 time- and host-based traffic features with KDD-specific windows
([SIGKDD's definitions](https://kdd.org/kdd-cup/view/kdd-cup-1999/Tasks)).

## Short Answer

I found no downloadable dataset that meets §8.3 as written.

- Every modern dataset reviewed fails the 41-input mapping. None has the KDD content
  features, and the public KDD feature extractor I found does not compute them.
- The only data known to have the same 41 inputs and families is the KDD Cup 1999 data
  that NSL-KDD was built from. Its unused rows come from the same 1998 simulation.
  Under this repository's label map, published counts allow at most 3 U2R rows in
  them, all in the test weeks. That is an upper bound, not a count.
- A screening count from the files could rule this source out by finding no U2R row
  left. A positive count would not show that one survives every §8.3 exclusion, and
  whether B(42) or L catches a U2R row is known only from the confirmatory run, after
  the plan is fixed.

## Candidates

| Candidate | Unused here? | 41 inputs, same definitions? | Five families? | U2R evidence | Verdict |
|---|---|---|---|---|---|
| UNSW-NB15 test file (local) | No: it produced the published transfer benchmark | No: 7 harmonized fields, two of them approximate | Yes, by this repository's map (Generic excluded) | 378 Shellcode rows | Not N. Usable for exploring mapping only |
| UNSW-NB15 training file | Yes | No: same 7 fields | As above | Shellcode rows (count not checked) | Not N |
| CIC-IDS2017 | Yes | No: more than 80 CICFlowMeter flow features, no KDD content features | Partly: DoS/DDoS, port scan, brute force; no clear U2R counterpart | None identified | Not N |
| Kyoto 2006+ | Yes | No: 14 KDD-derived features of 24, some redefined | No: labels are normal, known attack and unknown attack | None | Not N |
| gureKddcup | Yes | Unverified: 41 fields named like KDD's and built by the same method, encoded differently in places | Unverified: its labels would need a reviewed map | Unknown after mapping and exclusions | Not N as it stands: same traffic as KDDTrain+, mapping unchecked |
| KDD Cup 1999 rows not in NSL-KDD | Yes | Yes: NSL-KDD's own source | Yes, same attack labels | At most 3 rows, all in the test weeks (an upper bound from published counts) | Mapping passes; U2R support at best marginal; same simulation as the training and test data |
| DARPA 1999 traffic, re-extracted | Yes | Only with a full extractor; the public KDD extractor skips columns 10-22 | Needs a reviewed map for about 56 attack types | Unknown after extraction, mapping and exclusions | Possible, but a substantial project whose feature fidelity must be validated first |

- **Kyoto 2006+:** the authors extracted 14 of KDD's 41 features from their own
  traffic and added 10 more. Some changed meaning: Kyoto's `Count` counts connections
  with the same source and destination address in the past two seconds, where KDD's
  counts connections to the same host.
- **gureKddcup:** its authors rebuilt KDD-style records from the DARPA 1998 training
  weeks, the traffic KDDTrain+ comes from. Its rows may be the same connections as
  KDDTrain+ rows with slightly different values, which exact-match removal would not
  catch. That is a risk, not a measured overlap. In the example records COMIDDS shows,
  `service` is a number (`8` for an ICMP sweep, `80`, `161`) where KDD uses names
  (`eco_i`, `http`, `private`). Codex's review of this note reports that the authors'
  documentation defines `num_shells` as normal-user logins, where SIGKDD defines shell
  prompts, and that its fine labels differ from KDD's; the documentation could not be
  fetched here to confirm this.
- **DARPA 1999:** MIT Lincoln Laboratory counts 201 attack instances of about 56 types,
  of all kinds, in the two test weeks. That is not a count of U2R connection rows, and
  some U2R instances were made stealthy to network sniffers. This repository's map
  names 39 attack types.

## KDD Cup 1999 Remainder: The Numbers

The removal step drops every source row whose 41 inputs equal a KDDTrain+ or KDDTest+
row, whatever either row's label. NSL-KDD kept one copy of each record it selected
(Tavallaee et al.), so each NSL-KDD row removes at least one source row of its own
family. Per family, then, at most the source count minus the NSL-KDD count can remain.
These are conditional upper bounds on raw rows, not measured remainders. Removal takes
more where a selected record has further copies, where one input carries two labels
(54 KDDTest+ inputs appear once as normal and once as `snmpgetattack`), and where a row
equals one of L's training or feedback rows.

| Family | Test weeks (`corrected`) | KDDTest+ | At most left | Training weeks (full set) | KDDTrain+ | At most left |
|---|---:|---:|---:|---:|---:|---:|
| normal | 60,593 | 9,711 | 50,882 | 972,780 | 67,343 | 905,437 |
| DoS | 229,853 | 7,460 | 222,393 | 3,883,370 | 45,927 | 3,837,443 |
| probe | 4,166 | 2,421 | 1,745 | 41,102 | 11,656 | 29,446 |
| R2L | 16,347 | 2,885 | 13,462 | 1,126 | 995 | 131 |
| U2R | 70 | 67 | **3** | 52 | 52 | **0** |

- **Sources:** the KDD Cup 1999 counts are published (Kukiełka and Kotulski, Table 1;
  Protić, Table 3, gives the same test-set counts). The KDDTest+ counts are from the
  local file; the KDDTrain+ counts are the published file totals already used in
  ADR-002.
- **Release:** the bounds assume the published counts describe the release NSL-KDD was
  built from, and that NSL-KDD kept each record's values and label. Sources disagree by
  a row or two: Tavallaee et al. count 311,027 test rows with 60,591 normal (they
  dropped two records with an invalid `service`) and 972,781 normal training rows. The
  UCI archive also corrected one training row in 2007. The attack totals agree, so
  none of this touches U2R.
- **Label map:** the bounds hold under this repository's map. Like the published counts,
  it puts `httptunnel` in R2L; the counts may differ by two `worm` rows, which this
  repository maps to DoS. A map that put `httptunnel` (158 test-week rows, 133 in
  KDDTest+) in U2R would give a U2R bound of 28, but the model's families come from
  this repository's map.
- **U2R detail:** `ps` leaves at most 1 row (16 against 15), `xterm` and `sqlattack`
  none, and the four training-type U2R attacks at most 2 between them. The 67 KDDTest+
  U2R inputs are distinct and carry no other label.
- **R2L detail:** most of the R2L rows left would be `snmpgetattack` (at most 7,563)
  and `snmpguess` (at most 2,075).
- **Labels:** the archive offers its larger test file only unlabelled. The labelled
  test file, `corrected.gz`, holds the 311,029 rows these counts describe.

The test-week remainder shares KDDTest+'s two weeks and its source. It is unused, but a
confirmation on it is close to in-distribution, and it is what NSL-KDD chose to leave
out: 53,774 of the 54,745 distinct test-week records it did not select (98%) were
labelled correctly by all 21 of Tavallaee et al.'s classifiers (their Table IV).

## Options

1. **Screen the KDD Cup 1999 remainder first.** Download `corrected.gz` from the
   [UCI KDD archive](https://kdd.ics.uci.edu/databases/kddcup99/kddcup99.html)
   (CC BY 4.0) into a folder outside the repository. The training weeks have no U2R
   row left by the published counts, so the screen does not need them. Count by family
   the rows left after removing every row whose 41 inputs equal a KDDTest+ row or a row
   of D (KDDTrain+ without H), whatever the labels. This skips H's rows when reading
   KDDTrain+ and scores nothing.
   - The result is an upper bound, not N. Rows equal to H, to L's base training file
     (which today's legacy artifact does not record) or to L's feedback rows are still
     in it, and so are any mapping-design rows.
   - No U2R row left rules this source out. A positive count does not show that a U2R
     row survives §8.3.
   - If you go ahead, every exclusion, the ledger and the reviewed plan must be fixed
     before any model is scored on N. Whether B(42) or L catches a U2R row is then
     tested in the confirmatory run; it is not a screen for choosing N.
   - You would also need to decide whether same-simulation data counts as the "new
     data" the switch-on requires.
2. **Build N from the DARPA 1999 traffic.** Write or adopt an extractor for all 41
   inputs and validate it by reproducing KDD Cup 1999 records from the DARPA 1998
   traffic. Then extract the 1999 test weeks and label them through a reviewed map of
   the 1999 attack types to the five families. This is the only route I found to
   independent data with the model's inputs and U2R attacks, but how many U2R rows
   would survive extraction, mapping and the exclusions is unknown. It is a project in
   its own right.
3. **Change §8.3 by a reviewed protocol amendment.** For example, confirm on N without
   its U2R requirement and keep the U2R row rule on KDDTest+. This weakens the
   confirmation for the rarest family, and it is a design change the owner would make.
   - It would not make a modern dataset usable: the 41-input mapping still fails.
   - It would have to define N's metrics and evidence for a family N lacks. Today N's
     metrics assume all five families are present, and under §5 a family with no rows
     blocks promotion.
4. **Defer.** Keep rule v1 until suitable data exists; E3's switch-on stays blocked.

The original H1 aim, a modern-dataset evaluation, remains possible on reduced
features, as the UNSW-NB15 transfer benchmark did. Such data cannot serve as N for the
41-input model.

## Sources

- KDD Cup 1999 files, licence and 2007 correction: [UCI KDD archive](https://kdd.ics.uci.edu/databases/kddcup99/kddcup99.html)
  and its [correction note](https://kdd.ics.uci.edu/databases/kddcup99/typo-correction.txt);
  [UCI ML Repository entry](https://archive.ics.uci.edu/dataset/130/kdd+cup+1999+data).
- KDD Cup 1999 features: [SIGKDD task page](https://kdd.org/kdd-cup/view/kdd-cup-1999/Tasks).
- KDD Cup 1999 family and new-attack counts: Kukiełka and Kotulski,
  [arXiv:1009.2406](https://arxiv.org/pdf/1009.2406), Tables 1 and 2; Protić, "Review of
  KDD Cup '99, NSL-KDD and Kyoto 2006+ datasets" (2018),
  [Redalyc](https://www.redalyc.org/pdf/6617/661770389006.pdf), Table 3.
- NSL-KDD construction: Tavallaee, Bagheri, Lu and Ghorbani, "A Detailed Analysis of
  the KDD CUP 99 Data Set" (CISDA 2009,
  [doi:10.1109/CISDA.2009.5356528](https://doi.org/10.1109/CISDA.2009.5356528);
  [author copy](https://www.ee.torontomu.ca/~bagheri/papers/cisda.pdf)), Tables I-IV.
- gureKddcup provenance and example records: [COMIDDS gureKDDCup](https://fkie-cad.github.io/COMIDDS/content/datasets/gure_kddcup).
  The authors' [documentation](https://addi.ehu.es/bitstream/handle/10810/20608/20160601_Txostena_gurekddcup_InigoPeronaBalda.pdf?sequence=1)
  was not reachable from here.
- DARPA 1999 data: [MIT Lincoln Laboratory](https://www.ll.mit.edu/r-d/datasets/1999-darpa-intrusion-detection-evaluation-dataset).
- CIC-IDS2017 attacks and features: [Canadian Institute for Cybersecurity](https://www.unb.ca/cic/datasets/ids-2017.html).
- Public KDD feature extractor: [AI-IDS/kdd99_feature_extractor](https://github.com/AI-IDS/kdd99_feature_extractor)
  README ("Content features (columns 10-22 of KDD) are not included"; some features
  "might not be calculated exactly same way as in KDD").
- Kyoto 2006+ features and labels: Song, Takakura and Okabe,
  [Description of Kyoto University Benchmark Data](https://www.takakura.com/Kyoto_data/BenchmarkData-Description-v5.pdf).
- UNSW-NB15 mapping: this repository's [transfer record](evaluation/unsw_transfer/metrics.md).
