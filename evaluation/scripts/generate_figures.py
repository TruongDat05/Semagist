#!/usr/bin/env python3
"""Render exact recorded results as deterministic paper and README figures.

Run from any working directory. No network access, model calls, or new evaluation.
"""
import argparse
import hashlib
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
TEST = 'results/arxiv_research_bench/test_400/'
VALID = 'results/arxiv_research_bench/valid_48_discovery/discovery_validation.json'
BLUE, ORANGE, INK, GRID = '#0072B2', '#D55E00', '#222222', '#E5E7EB'
WIDTH = 6.75  # Full-width two-column paper figure, in inches.
STYLE = {
    'font.family': 'serif', 'font.serif': ['DejaVu Serif'],
    'font.size': 8, 'axes.labelsize': 8, 'axes.titlesize': 8.5,
    'axes.titleweight': 'bold', 'axes.titlepad': 10,
    'text.color': INK, 'axes.labelcolor': INK,
    'xtick.color': INK, 'ytick.color': INK,
    'xtick.labelsize': 7, 'ytick.labelsize': 7.5,
    'legend.fontsize': 7.5, 'legend.frameon': False,
    'axes.spines.top': False, 'axes.spines.right': False,
    'axes.linewidth': 0.6, 'axes.axisbelow': True,
    'grid.color': GRID, 'grid.linewidth': 0.5,
    'hatch.linewidth': 0.5, 'pdf.fonttype': 42, 'ps.fonttype': 42,
    'svg.fonttype': 'path', 'svg.hashsalt': 'semagist-evaluation-v1',
    'savefig.facecolor': 'white', 'figure.facecolor': 'white',
}


def load(relative):
    return json.loads((ROOT / relative).read_text(encoding='utf-8'))


def save(fig, name, output, dpi):
    """Keep the nominal 6.75-inch canvas, embedded fonts, and stable metadata."""
    common = {'Title': name.replace('_', ' ').title(),
              'Creator': 'Semagist evaluation figures'}
    fig.savefig(output / f'{name}.pdf', metadata={**common, 'CreationDate': None, 'ModDate': None})
    fig.savefig(output / f'{name}.svg', metadata={**common, 'Date': None})
    fig.savefig(output / f'{name}.png', dpi=dpi,
                metadata={'Title': common['Title'], 'Software': common['Creator']})
    plt.close(fig)


def percent_axis(ax):
    ax.set_xlim(0, 110)  # Room after 100 for exact value labels; scale starts at zero.
    ax.set_xticks(np.arange(0, 101, 20))
    ax.grid(axis='x')
    ax.spines['left'].set_visible(False)
    ax.tick_params(axis='y', length=0, pad=5)
    ax.tick_params(axis='x', length=3)
    ax.set_xlabel('Score (%)')


def paired_horizontal(ax, labels, quality, passed, release_index=None):
    y = np.arange(len(labels))
    for i, (q, p) in enumerate(zip(quality, passed)):
        color = ORANGE if i == release_index else BLUE
        for offset, value, filled in [(-0.18, q, True), (0.18, p, False)]:
            ax.barh(i + offset, value * 100, height=0.29,
                    color=color if filled else 'white', edgecolor=color,
                    linewidth=0.7, hatch=None if filled else '////', zorder=3)
            ax.text(value * 100 + 1.1, i + offset, f'{value * 100:.2f}',
                    va='center', fontsize=6.6, color=INK)
    ax.set_yticks(y, labels)
    ax.set_ylim(len(labels) - 0.5, -0.5)
    percent_axis(ax)
    if release_index is not None:
        ax.get_yticklabels()[release_index].set_fontweight('bold')
        ax.get_yticklabels()[release_index].set_color(ORANGE)


def metric_legend(fig, *, y=0.925):
    handles = [Patch(facecolor=BLUE, edgecolor=BLUE, label='Quality'),
               Patch(facecolor='white', edgecolor=BLUE, hatch='////', label='Pass rate'),
               Patch(facecolor=ORANGE, edgecolor=ORANGE, label='Semagist v1.0')]
    fig.legend(handles=handles, loc='upper center', bbox_to_anchor=(0.5, y),
               ncol=3, handlelength=1.5, columnspacing=2.0)


def progression(output, dpi):
    entries = load('results/leaderboard.json')['entries']
    indexed = {e['system_id']: e for e in entries}
    # Historical comparison is isolated from the release ablation protocol.
    specs = [
        ('(a) Baselines: Protocol A',
         ['B0', 'B1', 'B2', 'v0-proto', 'semagist-v1.0-base (protocol-a-bridge)'],
         ['B0: Direct LLM', 'B1: Sparse RAG', 'B2: Hybrid RAG', 'Semagist v0', 'v1.0-base'], None),
        ('(b) Ablations: Protocol B',
         ['semagist-v1.0-base', 'semagist-v1.0-layout', 'semagist-v1.0-early', 'semagist-v1.0'],
         ['v1.0-base', 'v1.0-layout', 'v1.0-early', 'Semagist v1.0'], 3),
    ]
    fig, axes = plt.subplots(1, 2, figsize=(WIDTH, 3.55))
    fig.subplots_adjust(left=0.16, right=0.97, bottom=0.14, top=0.73, wspace=0.66)
    fig.suptitle('ArxivResearchBench: test split (n = 400)', y=0.98,
                 fontsize=10, fontweight='bold')
    metric_legend(fig)
    for ax, (title, ids, labels, release) in zip(axes, specs):
        paired_horizontal(ax, labels, [indexed[i]['quality'] for i in ids],
                          [indexed[i]['pass_rate'] for i in ids], release)
        ax.set_title(title, loc='left')
    save(fig, 'benchmark_progression', output, dpi)


def discovery(output, dpi):
    data = load(TEST + 'semagist_v1_0_ablation.json')['groups']['literature_discovery:all']
    keys = ['semagist-v1.0-base', 'semagist-v1.0-layout_vs_base',
            'semagist-v1.0-early_vs_layout', 'semagist-v1.0_vs_layout']
    rows = [data[k] for k in keys]
    labels = ['v1.0-base', 'v1.0-layout', 'v1.0-early', 'Semagist v1.0']
    fig, axes = plt.subplots(1, 2, figsize=(WIDTH, 3.35), gridspec_kw={'width_ratios': [1.45, 1]})
    fig.subplots_adjust(left=0.16, right=0.97, bottom=0.16, top=0.72, wspace=0.62)
    fig.suptitle('Literature Discovery: test split (n = 98), Protocol B',
                 y=0.98, fontsize=10, fontweight='bold')
    fig.legend(handles=[Patch(facecolor=BLUE, edgecolor=BLUE, label='Quality'),
                        Patch(facecolor='white', edgecolor=BLUE, hatch='////', label='Pass rate')],
               loc='upper center', bbox_to_anchor=(0.38, 0.91), ncol=2,
               handlelength=1.3, columnspacing=1.2)
    fig.legend(handles=[Patch(facecolor=BLUE, edgecolor=BLUE, label='Any'),
                        Patch(facecolor='white', edgecolor=BLUE, hatch='////', label='Major')],
               loc='upper center', bbox_to_anchor=(0.84, 0.91), ncol=2,
               handlelength=1.3, columnspacing=1.2)
    paired_horizontal(axes[0], labels, [r['quality'] for r in rows],
                      [r['pass_rate'] for r in rows], 3)
    axes[0].set_title('(a) Answer quality and pass rate', loc='left')
    ax = axes[1]
    for i, row in enumerate(rows):
        for offset, field, filled in [(-0.18, 'any_hall', True), (0.18, 'major', False)]:
            color = ORANGE if i == 3 else BLUE
            count = row[field]
            ax.barh(i + offset, count, height=0.29, color=color if filled else 'white',
                    edgecolor=color, hatch=None if filled else '////', linewidth=0.7, zorder=3)
            ax.text(count + 0.12, i + offset, str(count), va='center', fontsize=7)
    ax.set_yticks(range(4), labels)
    ax.get_yticklabels()[-1].set_fontweight('bold')
    ax.get_yticklabels()[-1].set_color(ORANGE)
    ax.set_ylim(3.5, -0.5)
    ax.set_xlim(0, 6)
    ax.set_xticks(range(7))
    ax.grid(axis='x')
    ax.spines['left'].set_visible(False)
    ax.tick_params(axis='y', length=0)
    ax.set_xlabel('Flagged responses (count)')
    ax.set_title('(b) Hallucination flags', loc='left')
    save(fig, 'discovery_ablation', output, dpi)


def validation(output, dpi):
    summary = load(VALID)['summary']
    groups = ['all', 'normal', 'deep_research']
    labels = [f'All\n(n = {summary["all"]["n"]})',
              f'Normal\n(n = {summary["normal"]["n"]})',
              f'Deep Research\n(n = {summary["deep_research"]["n"]})']
    fig, axes = plt.subplots(1, 2, figsize=(WIDTH, 3.35))
    fig.subplots_adjust(left=0.085, right=0.98, bottom=0.23, top=0.73, wspace=0.28)
    fig.suptitle('Literature Discovery: validation split (n = 48), Protocol B',
                 y=0.98, fontsize=10, fontweight='bold')
    fig.legend(handles=[Patch(facecolor=BLUE, edgecolor=INK, hatch='////', label='v1.0-layout'),
                        Patch(facecolor=ORANGE, edgecolor=ORANGE, label='Semagist v1.0')],
               loc='upper center', bbox_to_anchor=(0.5, 0.925), ncol=2, columnspacing=2)
    x = np.arange(3)
    for ax, (suffix, title, ylabel) in zip(axes, [
            ('q', '(a) Quality', 'Quality (%)'),
            ('pass', '(b) Pass rate', 'Pass rate (%)')]):
        for offset, prefix, color, hatch in [(-0.18, 'v1_0_layout', BLUE, '////'),
                                             (0.18, 'v1_0', ORANGE, None)]:
            values = [summary[g][f'{prefix}_{suffix}'] * 100 for g in groups]
            bars = ax.bar(x + offset, values, width=0.31, color=color,
                          edgecolor=INK, linewidth=0.4, hatch=hatch, zorder=3)
            ax.bar_label(bars, labels=[f'{v:.2f}' for v in values], padding=3, fontsize=6.5)
        ax.set_ylim(0, 110)
        ax.set_yticks(range(0, 101, 20))
        ax.set_xticks(x, labels)
        ax.tick_params(axis='x', length=0)
        ax.grid(axis='y')
        ax.set_ylabel(ylabel)
        ax.set_title(title, loc='left')
    save(fig, 'validation_comparison', output, dpi)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'figures')
    parser.add_argument('--dpi', type=int, default=400, help='PNG resolution (minimum: 300)')
    args = parser.parse_args()
    if args.dpi < 300:
        parser.error('--dpi must be at least 300 for paper figures')
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with plt.rc_context(STYLE):
        progression(args.output_dir, args.dpi)
        discovery(args.output_dir, args.dpi)
        validation(args.output_dir, args.dpi)
    sources = ['results/leaderboard.json', TEST + 'semagist_v1_0_ablation.json', VALID]
    provenance = {'figure_width_inches': WIDTH, 'png_dpi': args.dpi,
                  'renderer': {'matplotlib': matplotlib.__version__, 'numpy': np.__version__,
                               'font': 'DejaVu Serif', 'pdf_fonttype': 42},
                  'source_sha256': {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in sources},
                  'figures': ['benchmark_progression', 'discovery_ablation', 'validation_comparison']}
    (args.output_dir / 'provenance.json').write_text(json.dumps(provenance, indent=2) + '\n')
    print(f'Generated 3 figures as PDF, SVG, and {args.dpi}-DPI PNG in {args.output_dir}')


if __name__ == '__main__':
    main()
