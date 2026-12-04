"""Smoke-test, train and evaluate early DCT WGN with paired degradation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

import torch
import yaml


CODE = Path(__file__).resolve().parent
EXPERIMENTS = CODE.parents[1]
SHARED = EXPERIMENTS / 'EXP-003-IMPROVEMENT-WGN' / 'code'
EXP006 = EXPERIMENTS / 'EXP-006-DCT-WGN' / 'code'
DEGRADATION_ARTIFACT = SHARED.parent / 'artifacts' / 'degradation_control_final'
sys.path[:0] = [str(SHARED), str(EXP006)]

from common import EARLY_DCT_DEGRADATION, atomic_json, config_load, sha256  # noqa: E402
from compare import FROZEN_EVALUATION, matching_scores  # noqa: E402
from evaluate import evaluate_run  # noqa: E402
from run_evaluation import preflight, training_complete  # noqa: E402


def save_config(path, config):
    serialized = yaml.safe_dump(config, sort_keys=False)
    if path.is_file() and path.read_text(encoding='utf-8') != serialized:
        raise ValueError(f'Existing runtime config differs: {path}')
    path.write_text(serialized, encoding='utf-8')
    return path


def read_evaluation(run, expected_hash=None):
    evaluation = run / 'evaluation.json'
    result = json.loads(evaluation.read_text(encoding='utf-8'))
    checkpoint_hash = sha256(run / 'best.pt')
    if result['pending'] or result['checkpoint_sha256'] != checkpoint_hash:
        raise ValueError(f'Incomplete or mismatched reference evaluation: {run}')
    if expected_hash is not None and checkpoint_hash != expected_hash:
        raise ValueError(f'Unexpected frozen reference checkpoint: {run}')
    return evaluation, result['datasets']


def stage_degradation_control(runtime, source, config, archived_config):
    pointer = json.loads((DEGRADATION_ARTIFACT / 'CHECKPOINT.json').read_text(encoding='utf-8'))
    run = runtime / 'runs' / 'degradation_control_eval'
    run.mkdir(parents=True, exist_ok=True)
    checkpoint = run / 'best.pt'
    if not checkpoint.is_file():
        if sha256(source) != pointer['sha256']:
            raise ValueError('The supplied degradation-control checkpoint fails the published SHA-256')
        temporary = run / 'best.pt.tmp'
        shutil.copy2(source, temporary)
        temporary.replace(checkpoint)
    if sha256(checkpoint) != pointer['sha256']:
        raise ValueError(f'Staged degradation-control checkpoint does not match: {checkpoint}')
    archived_config.update(data=config['data'], external=config['external'])
    save_config(run / 'resolved_config.yaml', archived_config)
    summary = json.loads((DEGRADATION_ARTIFACT / 'summary.json').read_text(encoding='utf-8'))
    atomic_json(run / 'summary.json', summary)
    print(f'REFERENCE_VERIFIED EXP-003 degradation_control {pointer["sha256"]}', flush=True)
    return run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--early-runtime', type=Path, required=True)
    parser.add_argument('--degradation-checkpoint', type=Path, required=True)
    args = parser.parse_args()

    runtime = args.runtime.resolve()
    runtime.mkdir(parents=True, exist_ok=True)
    early_runs = args.early_runtime.resolve() / 'runs'
    early = early_runs / 'early_dct_band_energy_final'
    if not training_complete('early_dct_band_energy', early):
        raise ValueError('EXP-006 early DCT reference must be a completed final run')
    early_config = config_load(early / 'resolved_config.yaml')
    early_summary = json.loads((early / 'summary.json').read_text(encoding='utf-8'))
    if sha256(early_config['data']['json']) != early_summary['manifest_sha256']:
        raise ValueError('Current FF++ manifest differs from EXP-006 early DCT training')

    config = config_load(CODE / 'configs' / f'{EARLY_DCT_DEGRADATION}.yaml')
    for field in ('seed', 'training', 'model'):
        if config[field] != early_config[field]:
            raise ValueError(f'Combined run differs from early DCT in {field}')
    archived = config_load(DEGRADATION_ARTIFACT / 'resolved_config.yaml')
    for field in ('seed', 'training', 'degradation', 'consistency_lambda'):
        if config[field] != archived[field]:
            raise ValueError(f'Combined run differs from the published degradation recipe in {field}')
    if {key: value for key, value in config['model'].items() if key != 'energy_stage'} != archived['model']:
        raise ValueError('Unexpected difference from the degradation-control backbone')
    config.update(data=early_config['data'], external=early_config['external'])
    config_path = save_config(runtime / 'combined.yaml', config)

    frozen_hash = json.loads((FROZEN_EVALUATION.parent / 'CHECKPOINT.json').read_text(encoding='utf-8'))['sha256']
    frozen, frozen_datasets = read_evaluation(early_runs / 'exp002_frozen_eval', frozen_hash)
    early_evaluation, early_datasets = read_evaluation(early)
    matching_scores(early_datasets, frozen_datasets)
    degradation = stage_degradation_control(runtime, args.degradation_checkpoint, config, archived)

    cohorts = preflight(config)
    atomic_json(runtime / 'evaluation_preflight.json', {'status': 'ready', 'datasets': cohorts})
    python = [sys.executable, '-B', '-u']
    for mode, flags in (('synthetic', ['--synthetic']), ('real', [])):
        result = runtime / f'smoke_{mode}.json'
        if result.is_file() and json.loads(result.read_text(encoding='utf-8'))['status'] == 'passed':
            continue
        print(f'SMOKE_START {mode}', flush=True)
        subprocess.run([*python, str(SHARED / 'smoke_test.py'), '--config', str(config_path),
                        '--output', str(result), *flags], check=True)
        print(f'SMOKE_DONE {mode}', flush=True)

    candidate = runtime / 'runs' / f'{EARLY_DCT_DEGRADATION}_final'
    if not training_complete(EARLY_DCT_DEGRADATION, candidate):
        train = [*python, str(SHARED / 'train.py'), '--config', str(config_path), '--output-dir', str(candidate)]
        if any((candidate / name).is_file() for name in ('last.pt', 'metrics.jsonl')):
            train.append('--resume')
        training = config['training']
        print(f'TRAIN_START EXP-007 {training["epochs"]} epochs, batch {training["micro_batch_size"]}', flush=True)
        subprocess.run(train, check=True)
        if not training_complete(EARLY_DCT_DEGRADATION, candidate):
            raise RuntimeError('EXP-007 training ended without a completed checkpoint')
    print('TRAIN_DONE EXP-007', flush=True)

    torch.set_num_threads(config['training'].get('cpu_threads', 4))
    for run in (degradation, candidate):
        print(f'EVAL_START {run.name}', flush=True)
        evaluated = evaluate_run(run, run / 'resolved_config.yaml', primary_only=True)
        if evaluated['pending'] or evaluated['datasets'].keys() != cohorts.keys():
            raise ValueError(f'Evaluation is incomplete: {run}')
        matching_scores(evaluated['datasets'], frozen_datasets)
        print(f'EVAL_DONE {run.name}', flush=True)

    report = runtime / 'evaluation_comparison.md'
    subprocess.run([*python, str(EXP006 / 'compare.py'), '--baseline', str(frozen),
                    '--early-reference', str(early_evaluation),
                    '--degradation-control', str(degradation / 'evaluation.json'),
                    '--candidate', str(candidate / 'evaluation.json'), '--output', str(report)], check=True)
    print(f'EVAL_COMPLETE {report}', flush=True)


if __name__ == '__main__':
    main()
