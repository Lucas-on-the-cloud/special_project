# EXP-007 — Early DCT WGN with paired degradation

Does the early DCT branch improve generalization when WGN already uses the
paired degradation recipe from EXP-003? Early DCT without degradation gained
0.70 percentage points over EXP-002. The published EXP-003 degradation control
gained 6.43 points on matching cohorts. This experiment measures the combination
and its gain over the degradation control.
[EXP-003 results](../EXP-003-IMPROVEMENT-WGN/results/RESULTS.md)
· [Early DCT setup](../EXP-006-DCT-WGN/README.md#follow-up-with-earlier-backbone-features)

## Design

The candidate uses the EXP-006 early frequency architecture. The branch takes
the 32 × 32 feature map from MobileViT-S `stages.2`, computes local DCT band
energy, and pools it to 8 × 8 before fusion with the regular backbone features
and the WGSA output. The two training views share the same architecture and
label. The existing EXP-003 pairing applies crop jitter, downscaling, JPEG
compression, blur, and color jitter according to its saved settings. The loss
is BCE on the clean view plus BCE on the degraded view, with
`consistency_lambda: 0.0` as in `degradation_control`.

Training uses FF++ c23, ImageNet initialization, seed 1024, batch size 32,
and 25 epochs. Checkpoint selection uses clean FF++ c23 validation accuracy.
Each locked evaluation uses clean images.
[Candidate config](code/configs/early_dct_degradation.yaml)

## Comparison

| Model | Early DCT | Paired degradation | Role |
|---|---|---|---|
| EXP-002 frozen WGN | | | Primary comparison for the 3–5 point project goal |
| EXP-003 `degradation_control` | | Yes | Comparator for the additional contribution of DCT |
| EXP-006 early DCT | Yes | | Comparator for the additional contribution of degradation |
| EXP-007 combined | Yes | Yes | Candidate |

Report the unweighted mean video AUC across official-direct Celeb-DF v2,
DFDC, and WildDeepfake, each dataset's AUC, and FF++ c23 frame AUC. The
project target is 73.45–75.45% mean external video AUC, or +3–5 points
over EXP-002. A gain over the degradation control answers the additional
architecture question. Report both deltas. Re-evaluate the published EXP-003
checkpoint on the same cohorts as the candidate. The archived checkpoint was
trained on RTX 5060 Ti, while the combined run uses RTX 4080 SUPER.

## Results

The seed-1024 run reached 79.25% mean external video AUC, gaining 8.80
percentage points over EXP-002 and 2.37 points over degradation alone on
the same cohorts. The report gives the original WGN and EXP-007 results
for Tables 1–3. It also shows the DCT and WGSA branches in one diagram.
[English PDF report](results/exp007-report.pdf) · [LaTeX source](results/exp007-report.tex)
· [Checkpoint and run records](artifacts/)

## Run

From this experiment directory, pass a new runtime directory, the completed
EXP-006 early runtime, and the restored `degradation_control` checkpoint.
The runner checks source settings and cohort sizes, verifies reference
checkpoint hashes, runs synthetic and real-data CUDA smoke tests, trains the
candidate, and evaluates it with the EXP-003 control. It reuses the EXP-002 and
EXP-006 evaluations after verifying matching cohorts. Re-running the same
command resumes an interrupted training run from its saved checkpoint.

```powershell
python code/run_experiment.py --runtime $exp007Runtime --early-runtime $exp006EarlyRuntime --degradation-checkpoint $degradationControlCheckpoint
```

The runtime contains the resolved config, smoke outputs, per-epoch metrics,
checkpoints, per-cohort evaluations, and the final `evaluation_comparison.md`.
[EXP-003 checkpoint pointer](../EXP-003-IMPROVEMENT-WGN/artifacts/degradation_control_final/CHECKPOINT.json)

## Follow-up for WGN Table 3 and Table 1

The queue trains four single-manipulation FF++ c23 models for Table 3 in
DF, F2F, FS, NT order, then trains FF++ c40, FaceShifter c23, and FaceShifter
c40 models for Table 1. The existing FF++ c23 evaluation supplies the c23
result for Table 1. The seven new models retain the EXP-007 architecture and paired
degradation recipe, with 25 epochs per run on the original EXP-002 split and
sampling settings. Table 3 reports frame AUC for all 16 cells and a separate
mean for the 12 unseen cells. Table 1 reports frame ACC and AUC.

The data preflight verifies the FF++ archive checksums, restores the FF++
c23/c40 and FaceShifter c23/c40 crops, and decodes all 180,000 reference
images. The queue checks split identities and verifies the Table 1 cohort
fingerprints against the archived EXP-002 evaluations. Each run passes a
real-data CUDA smoke check before training. The queue retries a failed
training process once, resuming from the latest saved epoch when available.
The status and Markdown tables are updated as runs finish.

```powershell
python code/prepare_paper_data.py --manifest $officialManifest --data-root $dataRoot --archive-root $archiveRoot --output $preparedData
python code/run_paper_tables.py --runtime $paperTableRuntime --exp007-runtime $exp007Runtime --prepared-data $preparedData
```

The data root and manifest must match the completed EXP-007 resolved config.
The runtime contains `queue_status.json`, `table3.md`, `table1.md`, and each
run's config, checkpoint, and `paper_evaluation.json`. Run the second
command again with the same arguments to resume after an interruption.
