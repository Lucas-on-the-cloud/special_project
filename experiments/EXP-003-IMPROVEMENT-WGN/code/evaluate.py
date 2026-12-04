from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path

import common
import torch
from common import atomic_json, config_load, make_model, sha256
from data import build_datasets, external_datasets
from preflight import inspect
from train import evaluate, loader


def primary_targets(config):
    _, _, test = build_datasets(config)
    yield 'FF++ c23', test
    for target in config.get('external', []):
        if not Path(target['json']).exists():
            yield target['dataset'], None
            continue
        yield from external_datasets(dict(config, external=[target]))


def additional_targets(config):
    c40 = json.loads(Path(config['data']['json']).read_text())['FaceForensics++']
    groups = ('FF-real', 'FF-DF', 'FF-F2F', 'FF-FS', 'FF-NT')
    if all(c40[group]['test'].get('c40') for group in groups):
        control = copy.deepcopy(config)
        control['data']['compression'] = 'c40'
        _, _, test = build_datasets(control)
        yield 'FF++ c40', test
    else:
        yield 'FF++ c40', None
    for compression in ('c23', 'c40'):
        name = f'FaceShifter {compression} (held-out)'
        if not c40.get('FF-FSh', {}).get('test', {}).get(compression):
            yield name, None
            continue
        target = copy.deepcopy(config)
        target['data'].update(compression=compression, manipulations=['FF-FSh'])
        _, _, test = build_datasets(target)
        yield name, test


def report_batches(batches, name, total):
    frames = 0
    for index, batch in enumerate(batches, 1):
        yield batch
        frames += len(batch['label'])
        if index == 1 or index % 256 == 0 or frames == total:
            print(f'EVAL_PROGRESS {name}: {frames:,}/{total:,} frames', flush=True)


def evaluate_run(run, config_path, *, primary_only=False):
    run=Path(run)
    config=config_load(config_path)
    if not (run/'summary.json').exists():
        raise FileNotFoundError('Final training must finish before locked evaluation')
    if json.loads((run/'summary.json').read_text())['pilot']:
        raise ValueError('Pilots cannot evaluate locked targets')
    output=run/'evaluation.json'
    result=json.loads(output.read_text()) if output.exists() else {}
    checkpoint_sha=sha256(run/'best.pt')
    if result and result['checkpoint_sha256'] != checkpoint_sha:
        raise ValueError('Refusing to overwrite evaluation for a different checkpoint')
    result.setdefault('checkpoint_sha256',checkpoint_sha)
    result.setdefault('datasets',{})
    result.setdefault('pending',[])
    model=make_model(config,pretrained=False).cuda().eval()
    model.load_state_dict(torch.load(run/'best.pt',map_location='cpu',weights_only=False)['model'])

    def run_target(name,dataset):
        # Adding c40/FaceShifter to the shared JSON does not change the c23 test set.
        identity=hashlib.sha256(json.dumps([(str(r.path),r.label,r.manipulation,r.video)
                                           for r in dataset.records]).encode()).hexdigest()
        if name in result['datasets']:
            if result['datasets'][name]['manifest_sha256'] != identity:
                raise ValueError(f'Evaluation dataset changed after locked test: {name}')
            return
        inspect(dataset,name,full_decode=False)
        batches = loader(dataset, config)
        if primary_only:
            batches = report_batches(batches, name, len(dataset))
        measured=evaluate(model,batches)
        result['datasets'][name]={'manifest_sha256':identity,**measured}
        atomic_json(output,result)
        print(f'EVALUATED {name} '+json.dumps(measured),flush=True)

    pending = []
    for name, dataset in primary_targets(config):
        if dataset is None:
            pending.append(name)
        else:
            run_target(name, dataset)
    if not primary_only:
        for name, dataset in additional_targets(config):
            if dataset is None:
                pending.append(name)
            else:
                run_target(name, dataset)
    result['pending']=pending
    atomic_json(output,result)
    del model
    torch.cuda.empty_cache()
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--run',required=True)
    parser.add_argument('--config',required=True)
    parser.add_argument('--primary-only', action='store_true')
    args=parser.parse_args()
    evaluate_run(args.run, args.config, primary_only=args.primary_only)
