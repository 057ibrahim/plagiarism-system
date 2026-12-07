# Plagiarism engine evaluation

Dataset: built-in dataset (seed 1). 100 documents, 4850 labelled pairs (200 plagiarised, 4650 independent). Flag threshold 40%.

## 1. Detection accuracy at 40%

| Score method | Precision | Recall | F1 | Accuracy | TP | FP | FN | TN |
|---|---|---|---|---|---|---|---|---|
| fingerprint | 100.0% | 80.5% | 0.892 | 99.2% | 161 | 0 | 39 | 4650 |
| cosine | 100.0% | 96.0% | 0.980 | 99.8% | 192 | 0 | 8 | 4650 |
| combined | 100.0% | 91.0% | 0.953 | 99.6% | 182 | 0 | 18 | 4650 |
| highest | 100.0% | 97.5% | 0.987 | 99.9% | 195 | 0 | 5 | 4650 |

Precision = flagged pairs that really were copies. Recall = copies that were flagged. The app's default method is `combined`.

## 2. Share of copies detected, by type of copying

| Type of copy | Pairs | fingerprint | cosine | combined | highest |
|---|---|---|---|---|---|
| copy | 20 | 100% | 100% | 100% | 100% |
| light edit | 20 | 85% | 100% | 90% | 100% |
| partial | 20 | 85% | 95% | 100% | 100% |
| restructure | 20 | 100% | 100% | 100% | 100% |
| variant vs variant | 120 | 72% | 94% | 87% | 96% |

## 3. F1 score at different thresholds

| Threshold % | fingerprint | cosine | combined | highest |
|---|---|---|---|---|
| 10 | 0.997 | 0.231 | 0.488 | 0.231 |
| 20 | 0.980 | 0.573 | 0.997 | 0.573 |
| 30 | 0.945 | 0.959 | 0.990 | 0.959 |
| 40 | 0.892 | 0.980 | 0.953 | 0.987 |
| 50 | 0.795 | 0.907 | 0.873 | 0.922 |
| 60 | 0.658 | 0.792 | 0.780 | 0.813 |
| 70 | 0.582 | 0.714 | 0.680 | 0.730 |
| 80 | 0.535 | 0.701 | 0.556 | 0.718 |
| 90 | 0.444 | 0.689 | 0.513 | 0.689 |

Best threshold per method: fingerprint: 10% (F1 0.997), cosine: 40% (F1 0.980), combined: 20% (F1 0.997), highest: 40% (F1 0.987)

## 4. Processing speed

| Measure | Value |
|---|---|
| Documents scanned | 100 |
| Total time | 0.8 s |
| Mean time per document | 8 ms |
| Median time per document | 5 ms |
| Slowest document | 31 ms |
| Throughput | 131.1 documents/second |

Each scan includes text extraction, fingerprinting, TF-IDF, and comparison with every document already stored, so later documents take longer than earlier ones.

## 5. Reliability with awkward files

| Test file | Result | Message | Handled without crashing |
|---|---|---|---|
| empty file | done | No comparable text found (file too short, empty, or a scanne | yes |
| spaces only | done | No comparable text found (file too short, empty, or a scanne | yes |
| random binary | done |  | yes |
| corrupt PDF | failed | Stream has ended unexpectedly | yes |
| corrupt Word file | failed | Package not found at '/tmp/plag_eval_0olwlg2m/files/0104_bad | yes |
| 3 words only | done | No comparable text found (file too short, empty, or a scanne | yes |
| 2 MB text | done |  | yes |
| Latin-1 text | done |  | yes |
| Unicode text | done |  | yes |

9 of 9 awkward files were handled cleanly (scanned, or marked failed with a message). A normal file scanned afterwards finished with status `done`.

## Not measured here

Usability needs real users (for example a short questionnaire after a class trial). Detection accuracy on real student work depends on your own labelled data; use `--dataset` to test it.
