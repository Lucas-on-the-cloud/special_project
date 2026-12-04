# EXP-006 — Parallel DCT frequency branch for WGN

EXP-006 is the architecture study in the WGN reproduction project. EXP-002
provides the reproduced reference, EXP-003 records earlier improvements, and
EXP-004/005 characterize the frozen detector under attack. The primary EXP-006
question is whether a second frequency representation improves clean
generalization to datasets outside the FF++ training domain.
[WGN paper](https://openaccess.thecvf.com/content/CVPR2026W/PPMisDet/html/Ghosh_WGN_Wavelet-Guided_Network_for_Efficient_and_Generalised_Deepfake_Detection_CVPRW_2026_paper.html)
· [EXP-002 reproduction](../EXP-002-WGN/reproduction/CURRENT-FULL-REPRODUCTION.md)
· [EXP-003 comparison](../EXP-003-IMPROVEMENT-WGN/results/RESULTS.md)
· [EXP-004/005 comparison](../EXP-005-STATATTACK-WGN/results/five-method-comparison.md)

## Architecture

Sections 3.1–3.3 and Figure 1 of the original paper show one MobileViT-S
backbone. WGN concatenates its spatial feature map
with a frequency-guided copy produced by WGSA. WGSA applies Haar DWT to a
channel-pooled guide, weights the subbands, and reconstructs a spatial
attention mask. EXP-006 retains both of those inputs to fusion and adds a DCT
branch that receives the same backbone features as WGSA.
The paper's Table 6 ablation also supports retaining its original concatenation
path. [WGN paper PDF](https://openaccess.thecvf.com/content/CVPR2026W/PPMisDet/papers/Ghosh_WGN_Wavelet-Guided_Network_for_Efficient_and_Generalised_Deepfake_Detection_CVPRW_2026_paper.pdf)
· [Reproduced architecture](../EXP-002-WGN/reproduction/code/src/wgn/model.py)

The new branch uses a learned 1 × 1 projection to four channels, then applies
a fixed orthonormal 2D DCT-II to centered 5 × 5 feature windows with stride
one and replicated borders. It excludes the DC coefficient and sums squared
coefficients in three bands indexed by frequency order $u+v$ (1–2, 3–4,
and 5–8). The branch divides each band's energy by total AC energy with a
denominator floor. Each window yields 12 aligned channels. A learned 1 × 1
fusion combines those channels, the original backbone features, and the
WGSA output before pooling and classification.

The hypothesis is that local spectral energy allocation complements Haar
attention and transfers across capture, compression, and manipulation
pipelines. EXP-004 perturbed DCT coefficients of input crops and motivates
testing another spectral representation. That experiment measured the full
WGN detector. EXP-006 extracts DCT features from internal activations during
ordinary supervised training. F³-Net already uses local DCT statistics for
face forgery detection. The proposed contribution is the lightweight
DCT-energy branch alongside Haar WGSA and its measured effect on generalization.
[EXP-004 results](../EXP-004-ADVERSARIAL-WGN/results/cross-dataset-overview.md)
· [F³-Net](https://arxiv.org/abs/2007.09355)
· [Implementation](code/frequency_wgn.py)

## Controls and endpoints

| Configuration | Purpose |
|---|---|
| `baseline.yaml` | Original EXP-002 WGN architecture. Use the frozen checkpoint as the primary comparator and this config if a same-environment rerun is needed. |
| `local_energy_control.yaml` | Same projection, 5 × 5 windows, normalization, fusion width, and trainable parameter count. It groups centered spatial energy into the center and two rings. |
| `dct_band_energy.yaml` | Proposed WGN with low, mid, and high DCT energy alongside WGSA. |

All three configurations use the frozen EXP-002 FF++ c23 recipe, including
seed 1024, ImageNet initialization, 25 epochs, batch size 32, Adam at 1e-4,
cosine annealing, BCE, and checkpoint selection by source validation accuracy.
The two new runs use source frames with the baseline augmentation. Use source
validation during development, then evaluate the selected checkpoints on the
locked target splits.

The primary target is **+3 to +5 percentage points** over the frozen EXP-002
mean of video AUC on official-direct Celeb-DF v2 (70.14), DFDC (69.67), and
WildDeepfake (71.54). That gives a target mean of **73.45–75.45%**, from a
baseline of 70.45%. Report the three dataset results individually, FF++ c23
frame AUC with a one-point loss tolerance, and the gain over the local
energy control. The original paper's Table 2 reports 77.62, 70.41, and 68.65%
AUC for those datasets, respectively. Keep those values as context and
identify any evaluation protocol differences. EXP-003's degradation result
can appear as a separate comparison. The 4 × 4 cross-manipulation matrix and
DCT robustness are follow-up checks once the clean generalization result is
established.
[Frozen EXP-002 evaluation](../EXP-002-WGN/reproduction/artifacts/baseline_final/evaluation.json)

## Training and evaluation

Both variants passed synthetic CUDA smoke tests and a two-step smoke test on
32 FF++ c23 training crops with ImageNet initialization. The checks used an
RTX 4080 SUPER at batch size 32.

From this experiment directory on the configured CUDA machine, run the
synthetic smoke, real-data smoke, and validation-only pilot for both variants.
Final runs use new output directories and the configured 25 epochs.

```powershell
$shared = "../EXP-003-IMPROVEMENT-WGN/code"
$runs = "C:/sp/runs/wgn_exp006"

foreach ($method in @("local_energy_control", "dct_band_energy")) {
    $config = "code/configs/$method.yaml"
    python "$shared/smoke_test.py" --config $config --synthetic --output "$runs/${method}_synthetic.json"
    if ($LASTEXITCODE -ne 0) { throw "Synthetic smoke failed for $method" }
    python "$shared/smoke_test.py" --config $config --output "$runs/${method}_real.json"
    if ($LASTEXITCODE -ne 0) { throw "Real-data smoke failed for $method" }
    python "$shared/train.py" --config $config --output-dir "$runs/${method}_pilot" --epochs 5 --pilot
    if ($LASTEXITCODE -ne 0) { throw "Pilot failed for $method" }
}
```

Once the pilots complete, train and evaluate both configurations.

```powershell
foreach ($method in @("local_energy_control", "dct_band_energy")) {
    $run = "$runs/${method}_final"
    python "$shared/train.py" --config "code/configs/$method.yaml" --output-dir $run
    if ($LASTEXITCODE -ne 0) { throw "Training failed for $method" }
    python "$shared/evaluate.py" --run $run --config "$run/resolved_config.yaml" --primary-only
    if ($LASTEXITCODE -ne 0) { throw "Evaluation failed for $method" }
}
python code/compare.py --candidate "$runs/dct_band_energy_final/evaluation.json" --control "$runs/local_energy_control_final/evaluation.json"
```

The comparison checks cohort fingerprints. If data paths differ from the
archived baseline, evaluate the restored frozen EXP-002 checkpoint with
`baseline.yaml` on that machine and pass the resulting file to
`compare.py --baseline`. For that evaluation, keep `best.pt` and the
archived EXP-002 `summary.json` together in a separate runtime directory.

The evaluation runner prepares and verifies the frozen EXP-002 checkpoint
and all four primary cohorts before using CUDA. Use `--wait` while training
is active. It starts inference after both 25-epoch runs are complete and
saves `evaluation_comparison.md` in the runtime directory.

```powershell
python code/run_evaluation.py --runtime $runs --baseline-checkpoint $frozenExp002Checkpoint --wait
```

The runner uses the locally resolved training configs in each final run.
Pass the path to the restored EXP-002 `best.pt` as `$frozenExp002Checkpoint`.
Each model writes `evaluation.json` in its run directory as datasets finish.

## Follow-up with earlier backbone features

The completed late-feature DCT variant reached 71.20% mean external video
AUC, compared with 70.45% for frozen EXP-002 and 71.62% for the matched
control. The diagnostic found a final feature grid of 8 × 8. With a 5 × 5
window, 48 of 64 positions use replicated padding. The early experiment moves
the energy branch to MobileViT-S `stages.2`, which yields a 96-channel
32 × 32 grid for a 256 × 256 input. On this grid, 240 of 1,024 positions use
padding. The experiments still use the final 8 × 8 grid for WGSA.
[Completed late-branch report](results/exp006-report.pdf)
· [Checkpoint and run records](artifacts/)

| Configuration | What it tests |
|---|---|
| `early_dct_band_energy.yaml` | DCT energy computed on 32 × 32 features and average-pooled to 8 × 8 before fusion |
| `early_local_energy_control.yaml` | Spatial energy computed and aligned at the same stage, with the same parameter count and fusion |

The early pair uses the EXP-006 source split, seed 1024, batch 32 and
25-epoch training budget. Use synthetic and real-data CUDA smoke tests before
the final runs. Report mean external video AUC against frozen EXP-002, DCT at
the final feature stage, and the early energy control. The target remains
73.45–75.45% mean video AUC, a gain of 3–5 percentage points over EXP-002.
Check FF++ c23 frame AUC against the one-point in-domain tolerance.

Use separate runtime output paths for the early pair. The evaluation runner
accepts `--early` and `--late-candidate` with the previous DCT
`evaluation.json`. Its optional `--baseline-evaluation` reuses frozen
EXP-002 results after checking the checkpoint hash and cohort fingerprints.
