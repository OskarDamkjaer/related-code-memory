#!/usr/bin/env python3
"""Markdown tables across the model matrix (haiku / sonnet / opus, with and without a shell).

usage: matrix_report.py [WORK]   (default: $WORK or ~/codegraph-eval)
Reads WORK/results[-<model>][-noshell]/scores.json for every directory that exists.
Unscored rows (score None) count as 0 and are listed under each table.
"""
import json
import os
import sys

WORK = sys.argv[1] if len(sys.argv) > 1 else (os.environ.get('WORK') or os.path.expanduser('~/codegraph-eval'))
MODELS = ['haiku', 'sonnet', 'opus']
SETUPS = ['baseline', 'cbm', 'codegraph']
BATCHES = [('Q1-Q6', 'Q'), ('H1-H5', 'H'), ('C1-C8', 'C')]
QUESTIONS = ['Q1', 'Q2', 'Q3', 'Q4', 'Q5', 'Q6', 'H1', 'H2', 'H3', 'H4', 'H5']


def rdir(model, noshell):
    return os.path.join(WORK, 'results' + ('' if model == 'sonnet' else '-' + model)
                        + ('-noshell' if noshell else ''))


def load(model, noshell):
    p = os.path.join(rdir(model, noshell), 'scores.json')
    if not os.path.exists(p):
        return None
    return {(r['task'], r['setup']): r for r in json.load(open(p))}


def graph_calls(r):
    return sum(v for k, v in (r.get('tool_calls') or {}).items() if k.startswith('mcp__'))


def agg(rows):
    """rows: list of score rows -> dict of sums; None scores count as 0 and are reported."""
    a = {'score': 0.0, 'n': len(rows), 'cost': 0.0, 'wall': 0.0, 'tools': 0, 'graph': 0,
         'unscored': [], 'nocost': []}
    for r in rows:
        if r.get('score') is None:
            a['unscored'].append(r['task'])
        else:
            a['score'] += r['score']
        if r.get('cost_usd') is None:
            a['nocost'].append(r['task'])
        a['cost'] += r.get('cost_usd') or 0
        a['wall'] += r.get('wall_s') or 0
        a['tools'] += r.get('tool_calls_total') or 0
        a['graph'] += graph_calls(r)
    return a


def pick(data, tasks, setup):
    return [data[(t, setup)] for t in tasks if (t, setup) in data]


def tasks_of(prefix):
    return [t for t in QUESTIONS if t.startswith(prefix)] if prefix != 'C' else \
        ['C%d' % i for i in range(1, 9)]


def fmt_score(a, maxn):
    s = f"{a['score']:.2f} / {maxn}"
    if a['n'] < maxn:
        s += f" ({a['n']} run)"
    if a['unscored']:
        s += f" ({len(a['unscored'])} unscored)"
    return s


notes = []


def note_missing(label, a):
    if a['unscored']:
        notes.append(f"- {label}: unscored (counted as 0): {', '.join(a['unscored'])}")
    if a['nocost']:
        notes.append(f"- {label}: no cost recorded: {', '.join(a['nocost'])}")


def table_a(shell):
    print('## A. With shell: per model, batch and setup\n')
    print('Cells: score sum / max, cost $, wall time (min), tool calls, graph tool calls '
          '(`mcp__*`). One run per task and setup.\n')
    print('| model | batch | setup | score | cost $ | wall min | tool calls | graph calls |')
    print('|---|---|---|---|---|---|---|---|')
    for m in MODELS:
        data = shell.get(m)
        if data is None:
            print(f'| {m} | (no results) | | | | | | |')
            continue
        for bname, prefix in BATCHES + [('all 19', None)]:
            tasks = tasks_of(prefix) if prefix else QUESTIONS + tasks_of('C')
            for s in SETUPS:
                a = agg(pick(data, tasks, s))
                note_missing(f'{m} shell {bname} {s}', a)
                b = f'**{bname}**' if prefix is None else bname
                print(f"| {m} | {b} | {s} | {fmt_score(a, len(tasks))} | {a['cost']:.2f} | "
                      f"{a['wall'] / 60:.1f} | {a['tools']} | {a['graph']} |")
    print()


def table_b(shell, noshell):
    print('## B. Question tasks only (Q1-Q6, H1-H5; max 11): shell vs no shell\n')
    print('Cells: score / cost $ / tool calls (graph calls in brackets). '
          '"reference: grep with shell" is the with-shell `baseline` run.\n')
    cols = [('reference: grep with shell', shell, 'baseline'),
            ('no shell: baseline', noshell, 'baseline'),
            ('no shell: cbm', noshell, 'cbm'),
            ('no shell: codegraph', noshell, 'codegraph')]
    extra = [('with shell: cbm', shell, 'cbm'), ('with shell: codegraph', shell, 'codegraph')]

    def cell(src, m, s, label):
        data = src.get(m)
        if data is None:
            return 'n/a'
        a = agg(pick(data, QUESTIONS, s))
        note_missing(f'{m} {label}', a)
        out = f"{a['score']:.2f} / ${a['cost']:.2f} / {a['tools']}"
        if s != 'baseline':
            out += f" ({a['graph']})"
        if a['n'] < len(QUESTIONS):
            out += f" [{a['n']} run]"
        if a['unscored']:
            out += f" [{len(a['unscored'])} unscored]"
        return out

    for title, cs in (('B1. Reference and no-shell setups', cols),
                      ('B2. With-shell graph setups, for comparison', [cols[0]] + extra)):
        print(f'### {title}\n')
        print('| model | ' + ' | '.join(c[0] for c in cs) + ' |')
        print('|---|' + '---|' * len(cs))
        for m in MODELS:
            print(f'| {m} | ' + ' | '.join(cell(src, m, s, lbl) for lbl, src, s in cs) + ' |')
        print()


def table_c(noshell, shell):
    for title, src in (('C. Per-task scores, no shell', noshell),
                       ('C2. Per-task scores, with shell (questions only)', shell)):
        models = [m for m in MODELS if src.get(m) is not None]
        print(f'## {title}\n')
        print('Rows: tasks; columns: model / setup (b = baseline, cbm, cg = codegraph). '
              '"-" = no run, "?" = unscored.\n')
        short = {'baseline': 'b', 'cbm': 'cbm', 'codegraph': 'cg'}
        hdr = [f'{m[:1].upper()} {short[s]}' for m in models for s in SETUPS]
        print('| task | ' + ' | '.join(hdr) + ' |')
        print('|---|' + '---|' * len(hdr))
        for t in QUESTIONS:
            cells = []
            for m in models:
                for s in SETUPS:
                    r = src[m].get((t, s))
                    cells.append('-' if r is None else '?' if r.get('score') is None
                                 else f"{r['score']:.2f}".rstrip('0').rstrip('.'))
            print(f'| {t} | ' + ' | '.join(cells) + ' |')
        print()


def tool_usage(noshell):
    print('## D. Graph tool usage, no shell (all 11 questions, summed per model and setup)\n')
    print('| model | setup | graph calls | by tool |')
    print('|---|---|---|---|')
    for m in MODELS:
        data = noshell.get(m)
        if data is None:
            continue
        for s in ('cbm', 'codegraph'):
            by = {}
            for r in pick(data, QUESTIONS, s):
                for k, v in (r.get('tool_calls') or {}).items():
                    if k.startswith('mcp__'):
                        k = k.split('__', 2)[-1]
                        by[k] = by.get(k, 0) + v
            tot = sum(by.values())
            det = ', '.join(f'{k} {v}' for k, v in sorted(by.items(), key=lambda x: -x[1]))
            print(f'| {m} | {s} | {tot} | {det} |')
    print()


def main():
    shell = {m: load(m, False) for m in MODELS}
    noshell = {m: load(m, True) for m in MODELS}
    print('# Model matrix\n')
    print('Sources: ' + ', '.join(
        os.path.basename(rdir(m, ns)) for ns in (False, True) for m in MODELS
        if (noshell if ns else shell)[m] is not None) + '\n')
    table_a(shell)
    table_b(shell, noshell)
    table_c(noshell, shell)
    tool_usage(noshell)
    print('## Unscored or incomplete rows\n')
    print('\n'.join(dict.fromkeys(notes)) if notes else '- none')


if __name__ == '__main__':
    main()
