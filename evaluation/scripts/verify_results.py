#!/usr/bin/env python3
"""Check the public result package without network access or third-party packages."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
TEST = 'results/arxiv_research_bench/test_400/'
CONFIGS = {
    'semagist-v1.0-base': ('v1_0_base', 'semagist-v1.0-base'),
    'semagist-v1.0-layout': ('v1_0_layout', 'semagist-v1.0-layout_vs_base'),
    'semagist-v1.0-early': ('v1_0_early', 'semagist-v1.0-early_vs_layout'),
    'semagist-v1.0': ('v1_0', 'semagist-v1.0_vs_layout'),
}
TEXT_EXT = {'.md', '.json', '.csv', '.py', '.txt', '.svg'}


def load(relative):
    return json.loads((ROOT / relative).read_text(encoding='utf-8'))


def table(relative):
    with (ROOT / relative).open(encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        return reader.fieldnames, list(reader)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory():
    return {str(p.relative_to(ROOT)): sha256(p) for p in sorted(ROOT.rglob('*'))
            if p.is_file() and p.name != 'manifest.json'
            and '__pycache__' not in p.parts and p.suffix != '.pyc'}


def check_data(errors):
    def require(condition, message):
        if not condition:
            errors.append(message)

    def close(actual, expected, label, tolerance=1e-10):
        require(math.isfinite(float(actual)) and math.isfinite(float(expected))
                and abs(float(actual) - float(expected)) <= tolerance,
                f'{label}: {actual} != {expected}')

    lb = load('results/leaderboard.json')
    entries = lb['entries']
    indexed = {e['system_id']: e for e in entries}
    fields, csv_rows = table('results/leaderboard.csv')
    require(len(entries) == len(indexed) == len(csv_rows) == 9, 'Expected nine unique leaderboard records')
    require(fields == list(entries[0]), 'Leaderboard CSV/JSON column mismatch')
    require(lb['sample_count'] == 400, 'Wrong leaderboard sample count')
    require(lb['task_breakdown'] == {'provided_papers': 302, 'literature_discovery': 98}, 'Wrong task breakdown')
    require(lb['regime_breakdown'] == {'normal': 200, 'deep_research': 200}, 'Wrong regime breakdown')
    for entry, row in zip(entries, csv_rows):
        require(set(entry) == set(fields), f'Inconsistent entry schema: {entry["system_id"]}')
        for field in fields:
            value = entry[field]
            if value is None:
                require(row[field] == '', f'Null lost: {entry["system_id"]}.{field}')
            elif isinstance(value, (int, float)):
                close(row[field], value, f'CSV {entry["system_id"]}.{field}', tolerance=0)
            else:
                require(row[field] == value, f'CSV mismatch: {entry["system_id"]}.{field}')
        require(entry['samples'] == 400, f'Wrong entry denominator: {entry["system_id"]}')
        require(entry['evaluation_protocol'] in {'protocol_a', 'protocol_b'}, 'Unknown protocol')
        for field in ['quality', 'pass_rate', 'major_hallucination_rate']:
            require(0 <= entry[field] <= 1, f'Out-of-range leaderboard metric: {field}')
        close(entry['major_hallucination_count'] / 400, entry['major_hallucination_rate'], 'Major flag rate')

    _, paired = table(TEST + 'paired_4way_test.csv')
    require(len(paired) == 400, 'Expected 400 paired rows')
    require(len({r['sample_id'] for r in paired}) == 400, 'Duplicate sample IDs')
    require(all(re.fullmatch(r'ARXIV-\d{6}', r['sample_id']) for r in paired), 'Malformed sample ID')
    require(Counter((r['task_category'], r['regime']) for r in paired) == {
        ('provided_papers', 'normal'): 157, ('provided_papers', 'deep_research'): 145,
        ('literature_discovery', 'normal'): 43, ('literature_discovery', 'deep_research'): 55},
        'Paired task/mode assignments do not match the reported split')
    for row in paired:
        for prefix, _ in CONFIGS.values():
            require(0 <= float(row[prefix + '_quality']) <= 1, f'Invalid quality: {row["sample_id"]}')
            require(float(row[prefix + '_pass']) in {0, 0.5, 1}, f'Invalid pass: {row["sample_id"]}')
        for ref in ['layout', 'base']:
            close(row[f'delta_v1_0_vs_{ref}'], float(row['v1_0_quality']) - float(row[f'v1_0_{ref}_quality']),
                  f'Paired delta: {row["sample_id"]}')
        for field, value in row.items():
            if 'hallucination' in field or field in {'v1_0_early_read', 'v1_0_normal_36k_budget'}:
                require(value in {'True', 'False'}, f'Invalid Boolean: {field}')
        for prefix in ['v1_0_layout', 'v1_0_early', 'v1_0']:
            require(row[prefix + '_major_hallucination'] != 'True'
                    or row[prefix + '_hallucination'] == 'True', 'Major flag without any flag')
        if row['v1_0_status'] == 'failed':
            require(float(row['v1_0_quality']) == float(row['v1_0_pass']) == 0, 'Failed row must score zero')
            require((row['task_category'], row['regime']) == ('provided_papers', 'deep_research'),
                    'Unexpected final failure subgroup')

    ablation = load(TEST + 'semagist_v1_0_ablation.json')
    for group, systems in ablation['groups'].items():
        task, mode = group.split(':')
        subset = [r for r in paired if (task == 'all' or r['task_category'] == task)
                  and (mode == 'all' or r['regime'] == mode)]
        n = len(subset)
        for system, (prefix, raw_key) in CONFIGS.items():
            raw = systems[raw_key]
            require(raw['n'] == n, f'{group} denominator mismatch')
            close(sum(float(r[prefix + '_quality']) for r in subset) / n, raw['quality'], f'{group} {system} quality')
            close(sum(float(r[prefix + '_pass']) for r in subset) / n, raw['pass_rate'], f'{group} {system} pass')
            if prefix != 'v1_0_base':
                for field, raw_field in [('hallucination', 'any_hall'), ('major_hallucination', 'major')]:
                    require(sum(r[prefix + '_' + field] == 'True' for r in subset) == raw[raw_field],
                            f'{group} {system} {field} mismatch')
            if group == 'all:all':
                entry = indexed[system]
                for field in ['quality', 'pass_rate']:
                    close(entry[field], raw[field], f'Leaderboard {system} {field}', 5.1e-7)
                for field, source in [('mean_cost_usd', 'online_usd'), ('mean_latency_s', 'latency_mean')]:
                    close(entry[field], raw[source], f'Leaderboard {system} {field}',
                          5.1e-7 if field == 'mean_cost_usd' else 0.01)
                for field, source in [('major_hallucination_count', 'major'),
                                      ('any_hallucination_count', 'any_hall'), ('failed_count', 'failed')]:
                    require(entry[field] == raw[source], f'Leaderboard {system} {field} mismatch')
            if group == 'literature_discovery:all':
                for field, source in [('discovery_quality', 'quality'), ('discovery_pass_rate', 'pass_rate')]:
                    close(indexed[system][field], raw[source], f'Leaderboard {system} {field}', 5.1e-7)
                require(indexed[system]['discovery_major_count'] == raw['major'], 'Discovery flag mismatch')
            if group == 'provided_papers:all':
                close(indexed[system]['provided_quality'], raw['quality'], f'Provided quality {system}', 5.1e-7)
        for key, raw in systems.items():
            if '-composite' in key or '_vs_' not in key:
                continue
            candidate, reference = key.split('_vs_')
            ref_id = 'semagist-v1.0-' + reference
            cprefix, rprefix = CONFIGS[candidate][0], CONFIGS[ref_id][0]
            diffs = [float(r[cprefix + '_quality']) - float(r[rprefix + '_quality']) for r in subset]
            close(sum(diffs) / n, raw['delta_quality'], f'{group} {key} delta')
            close(sum(float(r[cprefix + '_pass']) - float(r[rprefix + '_pass']) for r in subset) / n,
                  raw['delta_pass'], f'{group} {key} pass delta')
            counts = (sum(x > 1e-9 for x in diffs), sum(abs(x) <= 1e-9 for x in diffs), sum(x < -1e-9 for x in diffs))
            require(counts == (raw['wins'], raw['ties'], raw['losses']), f'{group} {key} paired counts mismatch')
            require(0 <= raw['p_value'] <= 1, f'Invalid reported p-value: {key}')

    scores = load(TEST + 'semagist_v1_0_scores.json')
    for group in scores['groups']:
        subset = [r for r in paired if (group['task'] == 'all' or r['task_category'] == group['task'])
                  and (group['mode'] == 'all' or r['regime'] == group['mode'])]
        n = len(subset)
        require(n == group['n'], 'Final score group denominator mismatch')
        require(dict(Counter(r['v1_0_status'] for r in subset)) == group['status'], 'Final status counts mismatch')
        for field, col in [('quality', 'v1_0_quality'), ('pass_rate', 'v1_0_pass'),
                           ('latency_s', 'v1_0_latency_s'), ('pipeline_usd', 'v1_0_online_usd')]:
            close(group[field], sum(float(r[col]) for r in subset) / n, f'Final score group {field}')
        raw = ablation['groups'][f'{group["task"]}:{group["mode"]}']['semagist-v1.0_vs_layout']
        close(group['quality'], raw['quality'], 'Final/ablation group quality')
        require(group['hall_count'] == raw['any_hall'] and group['major_count'] == raw['major'], 'Final flag counts mismatch')
    require(scores['early_read_triggered'] == sum(r['v1_0_early_read'] == 'True' for r in paired), 'Early-read count mismatch')
    require(scores['normal_36k_budget_expanded'] == sum(r['v1_0_normal_36k_budget'] == 'True' for r in paired), 'Budget expansion count mismatch')
    overall = next(g for g in scores['groups'] if g['task'] == g['mode'] == 'all')
    close(overall['pipeline_usd'] * 400, scores['costs_usd']['pipeline_usd'], 'Total recorded pipeline cost')

    baselines = load(TEST + 'baselines_protocol_a.json')
    for system, raw in baselines['pipelines'].items():
        entry = indexed[system]
        close(entry['quality'], raw['grading']['mean_overall_score_10'] / 10, f'{system} historical quality', 5.1e-7)
        close(entry['pass_rate'], raw['grading']['pass_rate'], f'{system} historical pass')
        close(entry['major_hallucination_rate'], raw['grading']['major_hallucination_rate'], f'{system} historical major')
        close(entry['mean_latency_s'], raw['latency_seconds']['mean'], f'{system} historical latency', 0.01)
        close(entry['mean_cost_usd'], raw['cost']['mean_usd_per_sample'], f'{system} historical cost', 5.1e-7)
        for field in ['answer_f1', 'numerical_accuracy', 'metadata_accuracy']:
            close(entry[field], raw[field], f'{system} {field}')
    bridge = load(TEST + 'semagist_v1_0_base_protocol_a.json')
    for field in ['quality', 'pass_rate']:
        close(indexed['semagist-v1.0-base (protocol-a-bridge)'][field], bridge[field], f'Bridge {field}', 5.1e-7)
    valid = load('results/arxiv_research_bench/valid_48_discovery/discovery_validation.json')
    require(valid['samples'] == 48 and valid['regimes'] == {'normal': 17, 'deep_research': 31}, 'Wrong validation composition')
    for key, row in valid['summary'].items():
        require(row['wins'] + row['ties'] + row['losses'] == row['n'], f'Validation {key} paired count mismatch')
        for metric in ['q', 'pass']:
            close(row['delta_' + metric], row['v1_0_' + metric] - row['v1_0_layout_' + metric], f'Validation {key} delta {metric}')
    for metric in ['q', 'pass']:
        for prefix in ['v1_0', 'v1_0_layout']:
            close(valid['summary']['all'][prefix + '_' + metric],
                  sum(valid['summary'][k][prefix + '_' + metric] * valid['summary'][k]['n'] for k in ['normal', 'deep_research']) / 48,
                  f'Validation weighted {prefix} {metric}')


def check_public_files(errors):
    # Match evaluator family names and generic identity fields, not particular IDs.
    forbidden = re.compile(r'(?i)\b(?:claude|sonnet|qwen|gemma|deepseek|perplexity)\b|'
                           r'/home/[^\s"<>]+|sk-[A-Za-z0-9]{20,}|API_KEY\s*=\s*\S+')
    for p in ROOT.rglob('*'):
        if p.is_symlink():
            errors.append(f'Unexpected symlink: {p.relative_to(ROOT)}')
        if not p.is_file() or p.suffix not in TEXT_EXT or p == Path(__file__).resolve():
            continue
        body = p.read_text(encoding='utf-8')
        if forbidden.search(body) or forbidden.search(p.name):
            errors.append(f'Non-public identity, local path, or secret-like token: {p.relative_to(ROOT)}')
        if p.suffix == '.json':
            data = json.loads(body)
            def inspect(value):
                if isinstance(value, dict):
                    if set(value) & {'model_stack', 'judges', 'internal_id', 'internal_id_mapping', 'judge_protocol'}:
                        errors.append(f'Private identity fields: {p.relative_to(ROOT)}')
                    for item in value.values():
                        inspect(item)
                elif isinstance(value, list):
                    for item in value:
                        inspect(item)
            inspect(data)
    # Check local Markdown and HTML asset links in the main public entry points.
    documents = [ROOT.parent / 'README.md', *ROOT.rglob('*.md')]
    for doc in documents:
        body = doc.read_text(encoding='utf-8')
        for target in re.findall(r'\]\(([^)]+)\)|(?:src|srcset)="([^"]+)"', body):
            link = next(x for x in target if x)
            if '://' in link or link.startswith('#'):
                continue
            if not (doc.parent / link.split('#')[0]).exists():
                errors.append(f'Broken local link: {doc.name} -> {link}')


def check_figures(errors):
    provenance = load('figures/provenance.json')
    if provenance['figure_width_inches'] != 6.75 or provenance['png_dpi'] < 300:
        errors.append('Figure size or raster resolution does not meet publication settings')
    for relative, expected in provenance['source_sha256'].items():
        if sha256(ROOT / relative) != expected:
            errors.append(f'Stale figures: input changed: {relative}')
    for stem in provenance['figures']:
        for ext in ['pdf', 'svg', 'png']:
            path = ROOT / 'figures' / f'{stem}.{ext}'
            if not path.is_file():
                errors.append(f'Missing figure: {path.name}')
                continue
            data = path.read_bytes()
            if ext == 'svg':
                ET.fromstring(data)
            elif ext == 'pdf' and not data.startswith(b'%PDF-'):
                errors.append(f'Invalid PDF: {path.name}')
            elif ext == 'png':
                if not data.startswith(b'\x89PNG\r\n\x1a\n'):
                    errors.append(f'Invalid PNG: {path.name}')
                else:
                    width = struct.unpack('>I', data[16:20])[0]
                    if width != round(provenance['figure_width_inches'] * provenance['png_dpi']):
                        errors.append(f'PNG resolution/width mismatch: {path.name}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--refresh-manifest', action='store_true',
                        help='After validation, replace checksums for intentional public-artifact changes')
    args = parser.parse_args()
    errors = []
    try:
        check_data(errors)
        check_public_files(errors)
        check_figures(errors)
        manifest = load('manifest.json')
        current = inventory()
        if not args.refresh_manifest:
            recorded = manifest['checksums']
            for rel in sorted(set(recorded) | set(current)):
                if rel not in current:
                    errors.append(f'Missing artifact: {rel}')
                elif rel not in recorded:
                    errors.append(f'Unmanifested artifact: {rel}')
                elif current[rel] != recorded[rel]:
                    errors.append(f'Checksum mismatch: {rel}')
        if errors:
            print('VERIFICATION FAILED:\n' + '\n'.join('  - ' + e for e in errors))
            return 1
        if args.refresh_manifest:
            manifest['checksums'] = current
            (ROOT / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
            print('Refreshed manifest after result, privacy, link, and figure checks.')
        print(f'OK: {len(current)} artifacts, 9 leaderboard records, 400 unique paired rows, '
              '9 test subgroups, 48-question validation aggregates, 3 figure bundles; public checks passed.')
        return 0
    except (KeyError, ValueError, TypeError, OSError, ET.ParseError) as exc:
        print(f'VERIFICATION FAILED: malformed or missing artifact: {exc}')
        return 1


if __name__ == '__main__':
    sys.exit(main())
