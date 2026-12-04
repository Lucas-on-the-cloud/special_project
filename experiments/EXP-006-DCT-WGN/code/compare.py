"""Compare completed clean evaluations on matching held-out cohorts."""

import argparse
import json
from pathlib import Path
from statistics import mean


FROZEN_EVALUATION = (
    Path(__file__).resolve().parents[2] / 'EXP-002-WGN' / 'reproduction'
    / 'artifacts' / 'baseline_final' / 'evaluation.json'
)
EXTERNAL = ('Celeb-DF-v2 official-direct', 'DFDC', 'WildDeepfake')
IN_DOMAIN = 'FF++ c23'


def matching_scores(evaluation, baseline):
    scores = {}
    for dataset in (*EXTERNAL, IN_DOMAIN):
        metric = 'auc' if dataset == IN_DOMAIN else 'video_auc'
        reference = baseline.get(dataset)
        result = evaluation.get(dataset)
        if result is None or reference is None:
            raise ValueError(f'Missing completed evaluation for {dataset}')
        fingerprint = reference.get('manifest_sha256')
        if not fingerprint or result.get('manifest_sha256') != fingerprint:
            raise ValueError(f'Different evaluation manifests for {dataset}')
        scores[dataset] = result[metric] * 100
    scores['Mean external video AUC'] = mean(scores[name] for name in EXTERNAL)
    return scores


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--control', type=Path)
    parser.add_argument('--baseline', type=Path, default=FROZEN_EVALUATION)
    parser.add_argument('--late-candidate', type=Path)
    parser.add_argument('--early-reference', type=Path)
    parser.add_argument('--degradation-control', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    baseline = json.loads(args.baseline.read_text(encoding='utf-8'))['datasets']
    rows = {'Baseline': matching_scores(baseline, baseline)}
    candidate_name = 'DCT + degradation' if args.degradation_control else 'DCT candidate'
    comparisons = (('Late DCT', args.late_candidate), ('Local energy control', args.control),
                   ('Early DCT', args.early_reference), ('Degradation control', args.degradation_control),
                   (candidate_name, args.candidate))
    for label, path in comparisons:
        if path is not None:
            try:
                rows[label] = matching_scores(json.loads(path.read_text(encoding='utf-8'))['datasets'], baseline)
            except ValueError as exc:
                parser.error(f'{label}: {exc}')
    references = (('Baseline', 'baseline'), ('Local energy control', 'control'),
                  ('Late DCT', 'late DCT'), ('Early DCT', 'early DCT'),
                  ('Degradation control', 'degradation control'))
    references = [(label, name) for label, name in references if label in rows]
    headers = ['Dataset', *rows, *(f'DCT gain vs {name} (pp)' for _, name in references)]
    lines = ['| ' + ' | '.join(headers) + ' |', '| ' + ' | '.join(['---'] * len(headers)) + ' |']
    for dataset in rows['Baseline']:
        values = [f'{scores[dataset]:.2f}' for scores in rows.values()]
        candidate = rows[candidate_name][dataset]
        gains = [f'{candidate - rows[label][dataset]:+.2f}' for label, _ in references]
        lines.append('| ' + ' | '.join([dataset, *values, *gains]) + ' |')
    table = '\n'.join(lines) + '\n'
    if args.output is not None:
        temporary = args.output.with_suffix('.tmp')
        temporary.write_text(table, encoding='utf-8')
        temporary.replace(args.output)
    print(table, end='')


if __name__ == '__main__':
    main()
