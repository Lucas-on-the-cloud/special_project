"""Run EXP-007 Table 3 first, then complete the in-domain Table 1."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path, PureWindowsPath
import subprocess
import sys
from statistics import mean

import numpy as np
import torch

from run_experiment import CODE, EXPERIMENTS, SHARED, read_evaluation, save_config, training_complete
from common import EARLY_DCT_DEGRADATION, atomic_json, config_load, make_model, sha256
from data import build_datasets
from train import evaluate, loader, metrics


REPRO = EXPERIMENTS / 'EXP-002-WGN' / 'reproduction'
ARTIFACTS = REPRO / 'artifacts'
CROSS = {'df': 'FF-DF', 'f2f': 'FF-F2F', 'fs': 'FF-FS', 'nt': 'FF-NT'}
IN_DOMAIN = {
    'ffpp_c23': ('FF++ c23', 95.32, 98.90),
    'ffpp_c40': ('FF++ c40', 80.20, 89.00),
    'faceshifter_c23': ('FaceShifter c23', 98.00, 99.92),
    'faceshifter_c40': ('FaceShifter c40', 94.99, 98.66),
}


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def text_output(path, lines):
    temporary = path.with_suffix('.tmp')
    temporary.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    temporary.replace(path)


def fingerprint(test, root, archived_root):
    rows = [(str(archived_root / r.path.relative_to(root).as_posix()), r.label, r.manipulation, r.video)
            for r in test.records]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def verify_split(config, official):
    expected_frames = 40 + 10 * len(config['data']['manipulations'])
    for name, dataset in zip(('train', 'val', 'test'), build_datasets(config)):
        expected = official[name]
        identities = {identity for record in dataset.records for identity in record.video.split('_')}
        if identities != expected or len(dataset) != len(expected) * expected_frames:
            raise ValueError(f'{config["experiment"]}: {name} differs from the official FF++ split')
        absent = next((record.path for record in dataset.records if not record.path.is_file()), None)
        if absent is not None:
            raise FileNotFoundError(f'{config["experiment"]}: {name} crop not restored: {absent}')


@torch.inference_mode()
def evaluate_run(run, config, table, label):
    path = run / 'paper_evaluation.json'
    checkpoint = run / 'best.pt'
    checkpoint_hash = sha256(checkpoint)
    if path.is_file():
        result = load(path)
        if result['checkpoint_sha256'] != checkpoint_hash:
            raise ValueError(f'Checkpoint changed after evaluation: {run}')
        return result

    model = make_model(config, pretrained=False).cuda().eval()
    model.load_state_dict(torch.load(checkpoint, map_location='cpu', weights_only=False)['model'], strict=True)
    test_config = copy.deepcopy(config)
    if table == 3:
        test_config['data']['manipulations'] = list(CROSS.values())
    _, _, dataset = build_datasets(test_config)
    print(f'EVALUATION_START Table {table} {label}: {len(dataset):,} clean crops', flush=True)
    batches = loader(dataset, test_config)
    result = {'checkpoint_sha256': checkpoint_hash, 'label': label, 'table': table}
    if table == 3:
        scores = []
        labels = []
        for batch in batches:
            scores.extend(model(batch['image'].cuda(non_blocking=True)).sigmoid().cpu().tolist())
            labels.extend(batch['label'].tolist())
        tags = np.asarray([record.manipulation for record in dataset.records])
        scores, labels = np.asarray(scores), np.asarray(labels)
        if labels.tolist() != [record.label for record in dataset.records] or len(scores) != len(tags):
            raise ValueError(f'Unexpected evaluation order for {label}')
        result['results'] = {}
        for group in CROSS.values():
            selected = (labels == 0) | (tags == group)
            if selected.sum() != 7000:
                raise ValueError(f'{group} evaluation should use 7,000 frames')
            result['results'][group] = {'frames': int(selected.sum()),
                                        **metrics(labels[selected].tolist(), scores[selected])}
    else:
        result['metrics'] = evaluate(model, batches)
    atomic_json(path, result)
    del model
    torch.cuda.empty_cache()
    print(f'EVALUATION_DONE Table {table} {label}: {path}', flush=True)
    return result


def perc(value):
    return f'{value:.2f}'


def reports(runtime, cross_results, in_domain_results, base_domains):
    baseline = load(REPRO / 'evidence/current-cross-manipulation/comparison.json')['rows']
    table3 = ['# EXP-007 Table 3 — Cross-manipulation frame AUC (%)', '',
              '| Train | Test DF | Test F2F | Test FS | Test NT | Unseen EXP-007 | Unseen EXP-002 | Unseen WGN paper | Δ vs EXP-002 (pp) |',
              '| --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    unseen = []
    all_values = []
    reproduced_means = []
    paper_means = []
    for i, (key, group) in enumerate(CROSS.items()):
        old = baseline[group.removeprefix('FF-')]
        reproduced, paper = [mean(v for j, v in enumerate(old[row][:4]) if i != j)
                             for row in ('rtx5060ti_current', 'paper')]
        reproduced_means.append(reproduced)
        paper_means.append(paper)
        tested = cross_results.get(key)
        if tested is None:
            fields = ['—'] * 5 + [perc(reproduced), perc(paper), '—']
        else:
            values = [100 * tested['results'][target]['auc'] for target in CROSS.values()]
            held_out = [value for j, value in enumerate(values) if i != j]
            unseen.extend(held_out)
            all_values.extend(values)
            fields = [perc(v) for v in (*values, mean(held_out), reproduced, paper)]
            fields.append(f'{mean(held_out) - reproduced:+.2f}')
        table3.append('| ' + ' | '.join([group.removeprefix('FF-'), *fields]) + ' |')
    if len(unseen) == 12:
        table3 += ['', f'All 16 cells: **{mean(all_values):.2f}%**.',
                   f'Unseen 12 cells: **{mean(unseen):.2f}%** vs EXP-002 **{mean(reproduced_means):.2f}%** '
                   f'and WGN paper **{mean(paper_means):.2f}%**.']
    text_output(runtime / 'table3.md', table3)

    table1 = ['# EXP-007 Table 1 — In-domain frame ACC and AUC (%)', '',
              '| Dataset | WGN paper ACC | WGN paper AUC | EXP-002 ACC | EXP-002 AUC | EXP-007 ACC | EXP-007 AUC | Δ AUC vs EXP-002 (pp) | Δ AUC vs paper (pp) |',
              '| --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    for key, (label, p_acc, p_auc) in IN_DOMAIN.items():
        reference = base_domains[key]
        fields = [label, *(perc(v) for v in (p_acc, p_auc, 100 * reference['accuracy'], 100 * reference['auc']))]
        result = in_domain_results.get(key)
        if result is None:
            fields += ['—'] * 4
        else:
            a = 100 * result['metrics']['auc']
            fields += [perc(100 * result['metrics']['accuracy']), perc(a),
                       f'{a - 100 * reference["auc"]:+.2f}', f'{a - p_auc:+.2f}']
        table1.append('| ' + ' | '.join(fields) + ' |')
    text_output(runtime / 'table1.md', table1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', required=True, type=Path)
    parser.add_argument('--exp007-runtime', required=True, type=Path)
    parser.add_argument('--prepared-data', required=True, type=Path)
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    runtime = args.runtime.resolve()
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / 'configs').mkdir(exist_ok=True)
    original = args.exp007_runtime.resolve() / 'runs' / f'{EARLY_DCT_DEGRADATION}_final'
    config = config_load(original / 'resolved_config.yaml')
    prepared = load(args.prepared_data)
    if (prepared['decoded_frames'] != 180000 or prepared['manifest_sha256'] != sha256(config['data']['json'])
            or Path(prepared['data_root']) != Path(config['data']['root']).resolve()):
        raise ValueError('Use the verified complete FF++ and FaceShifter restore before starting the queue')
    _, measured = read_evaluation(original)

    official = {split: {identity for pair in load(REPRO / f'code/splits/{split}.json') for identity in pair}
                for split in ('train', 'val', 'test')}
    base_domains = {}
    work = []
    for key in (*CROSS, *IN_DOMAIN):
        if key in CROSS:
            archived_run = ARTIFACTS / 'current-cross-manipulation' / key
            table, label = 3, CROSS[key]
        else:
            archived_run = ARTIFACTS / 'current-table1' / key if key != 'ffpp_c23' else ARTIFACTS / 'baseline_final'
            table, label = 1, IN_DOMAIN[key][0]
        archived = config_load(archived_run / 'resolved_config.yaml')
        if archived['training'] != config['training'] or archived['seed'] != config['seed']:
            raise ValueError(f'{key}: candidate and archived EXP-002 training settings differ')
        desired = copy.deepcopy(config)
        desired['experiment'] = f'WGN_exp007_table{table}_{key}'
        desired['data'].update(compression=archived['data']['compression'],
                               manipulations=archived['data']['manipulations'])
        verify_split(desired, official)
        if table == 1:
            baseline = (load(archived_run / 'evaluation.json')['datasets']['FF++ c23'] if key == 'ffpp_c23'
                        else load(archived_run / 'in_domain_evaluation.json'))
            _, _, test = build_datasets(desired)
            if fingerprint(test, desired['data']['root'], PureWindowsPath(archived['data']['root'])) != baseline['manifest_sha256']:
                raise ValueError(f'{key}: EXP-002 evaluation cohort fingerprint differs')
            if key == 'ffpp_c23' and fingerprint(test, desired['data']['root'], Path(desired['data']['root'])) != measured['FF++ c23']['manifest_sha256']:
                raise ValueError('The saved EXP-007 c23 evaluation uses a different cohort')
            base_domains[key] = baseline.get('metrics', baseline)
        if key != 'ffpp_c23':
            name = f'table{table}_{key}'
            path = save_config(runtime / 'configs' / f'{name}.yaml', desired)
            work.append((table, key, label, path, runtime / 'runs' / name))
        print(f'PREFLIGHT_OK Table {table} {label}', flush=True)

    cross_results = {}
    in_domain_results = {'ffpp_c23': {'metrics': measured['FF++ c23']}}
    for table, key, label, _, run in work:
        cached = run / 'paper_evaluation.json'
        if cached.is_file():
            result = load(cached)
            if result['checkpoint_sha256'] != sha256(run / 'best.pt') or result['table'] != table or result['label'] != label:
                raise ValueError(f'Existing result differs from its checkpoint or queue job: {run}')
            (cross_results if table == 3 else in_domain_results)[key] = result
    reports(runtime, cross_results, in_domain_results, base_domains)
    if args.prepare_only:
        return

    python = [sys.executable, '-B', '-u']
    status = runtime / 'queue_status.json'
    completed = []
    torch.set_num_threads(config['training']['cpu_threads'])
    for table, _, label, path, run in work:
        smoke = runtime / 'configs' / f'{run.name}_smoke.json'
        if training_complete(EARLY_DCT_DEGRADATION, run) or (smoke.is_file() and load(smoke)['status'] == 'passed'):
            continue
        job = f'Table {table} {label}'
        atomic_json(status, {'stage': 'smoke', 'job': job, 'total': len(work)})
        try:
            print(f'SMOKE_START {job}', flush=True)
            subprocess.run([*python, str(SHARED / 'smoke_test.py'), '--config', str(path),
                            '--output', str(smoke)], check=True)
            print(f'SMOKE_DONE {job}', flush=True)
        except Exception as exc:
            atomic_json(status, {'stage': 'failed', 'job': job, 'error': str(exc)})
            raise
    for index, (table, key, label, path, run) in enumerate(work, 1):
        state = {'job': f'Table {table} {label}', 'position': index, 'total': len(work), 'completed': completed}
        try:
            if not training_complete(EARLY_DCT_DEGRADATION, run):
                for attempt in (1, 2):
                    atomic_json(status, {**state, 'stage': 'training', 'attempt': attempt})
                    command = [*python, str(SHARED / 'train.py'), '--config', str(path), '--output-dir', str(run)]
                    if any((run / name).is_file() for name in ('last.pt', 'metrics.jsonl')):
                        command.append('--resume')
                    print(f'TRAIN_START {index}/{len(work)} {state["job"]}, attempt {attempt}', flush=True)
                    trained = subprocess.run(command)
                    if trained.returncode == 0:
                        break
                    if attempt == 2:
                        trained.check_returncode()
                    print(f'TRAIN_RETRY {state["job"]}: exit {trained.returncode}; restarting from the latest saved epoch', flush=True)
            if not training_complete(EARLY_DCT_DEGRADATION, run):
                raise RuntimeError(f'Training did not produce a complete run: {run}')
            print(f'TRAIN_DONE {state["job"]}', flush=True)
            atomic_json(status, {**state, 'stage': 'evaluation'})
            result = evaluate_run(run, config_load(run / 'resolved_config.yaml'), table, label)
            (cross_results if table == 3 else in_domain_results)[key] = result
            reports(runtime, cross_results, in_domain_results, base_domains)
            completed.append(state['job'])
        except Exception as exc:
            atomic_json(status, {**state, 'stage': 'failed', 'error': str(exc)})
            raise
    atomic_json(status, {'stage': 'complete', 'total': len(work), 'completed': completed})
    print(f'QUEUE_COMPLETE {runtime / "table3.md"} {runtime / "table1.md"}', flush=True)


if __name__ == '__main__':
    main()
