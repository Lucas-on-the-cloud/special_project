"""Preflight and run the locked EXP-006 comparison after final training."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

import torch
import yaml

from compare import EXTERNAL, FROZEN_EVALUATION, IN_DOMAIN


CODE = Path(__file__).resolve().parent
SHARED = CODE.parents[1] / 'EXP-003-IMPROVEMENT-WGN' / 'code'
sys.path.insert(0, str(SHARED))

from common import EARLY_FREQUENCY_METHODS, LATE_FREQUENCY_METHODS, atomic_json, config_load, sha256  # noqa: E402
from evaluate import evaluate_run, primary_targets  # noqa: E402
from preflight import inspect  # noqa: E402


def preflight(config):
    archive = json.loads(FROZEN_EVALUATION.read_text(encoding='utf-8'))['datasets']
    results = {}
    for name, dataset in primary_targets(config):
        if name not in (IN_DOMAIN, *EXTERNAL) or name in results or dataset is None:
            raise ValueError(f'Unexpected, duplicate, or missing cohort: {name}')
        report = inspect(dataset, name, full_decode=False)
        for field in ('frames', 'videos'):
            if report[field] != archive[name][field]:
                raise ValueError(f'{name}: expected {archive[name][field]} {field}, got {report[field]}')
        results[name] = report
        print(f'PREFLIGHT {name}: {report["frames"]:,} frames, {report["videos"]:,} videos', flush=True)
    if results.keys() != {IN_DOMAIN, *EXTERNAL}:
        raise ValueError(f'Missing locked cohorts: {sorted({IN_DOMAIN, *EXTERNAL} - results.keys())}')
    return results


def stage_baseline(runtime, source, reference, cached_evaluation=None):
    artifacts = FROZEN_EVALUATION.parent
    expected = json.loads((artifacts / 'CHECKPOINT.json').read_text(encoding='utf-8'))['sha256']
    if sha256(source) != expected:
        raise ValueError(f'The supplied checkpoint does not match the frozen EXP-002 SHA-256: {source}')
    run = runtime / 'runs' / 'exp002_frozen_eval'
    run.mkdir(parents=True, exist_ok=True)
    checkpoint = run / 'best.pt'
    if not checkpoint.is_file():
        staged = run / 'best.pt.tmp'
        shutil.copy2(source, staged)
        staged.replace(checkpoint)
    if sha256(checkpoint) != expected:
        raise ValueError(f'Staged EXP-002 checkpoint checksum mismatch: {checkpoint}')
    atomic_json(run / 'summary.json', json.loads((artifacts / 'summary.json').read_text(encoding='utf-8')))
    config = config_load(artifacts / 'resolved_config.yaml')
    config.update(data=reference['data'], external=reference['external'])
    (run / 'resolved_config.yaml').write_text(yaml.safe_dump(config, sort_keys=False), encoding='utf-8')
    if cached_evaluation is not None:
        evaluation = json.loads(cached_evaluation.read_text(encoding='utf-8'))
        if evaluation['checkpoint_sha256'] != expected or evaluation['pending']:
            raise ValueError('Cached baseline evaluation does not match the complete frozen run')
        if not (run / 'evaluation.json').exists():
            atomic_json(run / 'evaluation.json', evaluation)
    print(f'PREFLIGHT frozen EXP-002 checkpoint SHA-256: {expected}', flush=True)
    return run


def training_complete(method, run):
    progress = run / 'progress.json'
    if not progress.is_file() or json.loads(progress.read_text(encoding='utf-8'))['status'] != 'complete':
        return False
    summary = json.loads((run / 'summary.json').read_text(encoding='utf-8'))
    if summary['method'] != method or summary['pilot'] or summary['completed_epochs'] != 25:
        raise ValueError(f'Expected a completed 25-epoch final run for {method}: {run}')
    if not (run / 'best.pt').is_file():
        raise FileNotFoundError(f'Missing selected checkpoint: {run / "best.pt"}')
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--baseline-checkpoint', type=Path, required=True)
    parser.add_argument('--baseline-evaluation', type=Path, help='Reuse the frozen checkpoint results on identical cohorts')
    parser.add_argument('--early', action='store_true', help='Evaluate the early-feature candidate and its control')
    parser.add_argument('--late-candidate', type=Path, help='Completed late DCT evaluation for a matched comparison')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--prepare-only', action='store_true')
    mode.add_argument('--wait', action='store_true', help='Start evaluation when both final runs complete')
    args = parser.parse_args()

    runtime = args.runtime.resolve()
    methods = EARLY_FREQUENCY_METHODS if args.early else LATE_FREQUENCY_METHODS
    runs = {method: runtime / 'runs' / f'{method}_final' for method in methods}
    candidate_config, control_config = [config_load(run / 'resolved_config.yaml') for run in runs.values()]
    for field in ('data', 'external'):
        if candidate_config[field] != control_config[field]:
            raise ValueError(f'The candidate and control use different {field} settings')
    baseline = stage_baseline(runtime, args.baseline_checkpoint, candidate_config, args.baseline_evaluation)
    cohorts = preflight(candidate_config)
    atomic_json(runtime / 'evaluation_preflight.json', {'status': 'ready', 'datasets': cohorts})
    if args.prepare_only:
        return

    if args.wait:
        print('EVAL_WAIT: preflight passed; waiting for both final checkpoints', flush=True)
        while not all(training_complete(method, run) for method, run in runs.items()):
            time.sleep(5)
    elif not all(training_complete(method, run) for method, run in runs.items()):
        raise RuntimeError('Both final runs must finish before evaluation')

    torch.set_num_threads(candidate_config['training'].get('cpu_threads', 4))
    for method, run in (('exp002_frozen', baseline), *runs.items()):
        print(f'EVAL_START {method}', flush=True)
        result = evaluate_run(run, run / 'resolved_config.yaml', primary_only=True)
        if result['pending'] or result['datasets'].keys() != cohorts.keys():
            raise ValueError(f'Evaluation for {method} is missing a locked cohort')
        print(f'EVAL_DONE {method}', flush=True)

    report = runtime / 'evaluation_comparison.md'
    command = [sys.executable, '-B', str(CODE / 'compare.py'),
               '--baseline', str(baseline / 'evaluation.json'),
               '--candidate', str(runs[methods[0]] / 'evaluation.json'),
               '--control', str(runs[methods[1]] / 'evaluation.json'),
               '--output', str(report)]
    if args.late_candidate is not None:
        command.extend(('--late-candidate', str(args.late_candidate)))
    subprocess.run(command, check=True)
    print(f'EVAL_COMPLETE {report}', flush=True)


if __name__ == '__main__':
    main()
