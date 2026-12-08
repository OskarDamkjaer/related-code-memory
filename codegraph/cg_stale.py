"""Staleness: what changed in the repository since the graph was built.

The graph is a snapshot of the working tree at index time (the indexer reads files,
not commits). `snapshot` records that state; `state` compares it with now and names
the source files whose content differs, so an answer can say exactly which of its
rows to distrust.
"""
import os
import subprocess

SOURCE_EXT = ('.java', '.kt', '.kts', '.scala', '.groovy', '.rs')


def git(repo, *args, stdin=None):
    try:
        r = subprocess.run(['git', '-C', repo] + list(args), capture_output=True, text=True,
                           input=stdin, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def differing(repo, commit):
    """Source files whose working-tree content differs from `commit` (committed since,
    staged, unstaged or untracked). None if git cannot tell."""
    a = git(repo, 'diff', '--name-only', '-z', commit, '--')
    b = git(repo, 'ls-files', '--others', '--exclude-standard', '-z')
    if a is None or b is None:
        return None
    return sorted({p for p in (a + b).split('\0') if p.endswith(SOURCE_EXT)})


def hashes(repo, paths):
    """path -> content hash now ('' when the file is gone)."""
    out = {p: '' for p in paths}
    there = [p for p in paths if os.path.isfile(os.path.join(repo, p))]
    if there:
        r = git(repo, 'hash-object', '--stdin-paths', stdin='\n'.join(there) + '\n')
        if r is not None:
            out.update(zip(there, r.split()))
    return out


def snapshot(repo):
    """Call right before indexing. Goes into meta.json."""
    head = (git(repo, 'rev-parse', 'HEAD') or '').strip()
    dirty = differing(repo, head) if head else None
    return {'commit': head, 'dirty': hashes(repo, dirty or [])}


def state(repo, meta):
    """{'stale': bool, 'commit', 'head', 'behind', 'diverged', 'files': [...], 'unknown': bool}"""
    commit = meta.get('commit') or ''
    head = (git(repo, 'rev-parse', 'HEAD') or '').strip()
    st = {'commit': commit, 'head': head, 'behind': 0, 'diverged': 0, 'files': [],
          'unknown': False, 'stale': False}
    if not commit or not head:
        return st                                     # not a git repository: cannot tell
    changed = differing(repo, commit)
    if changed is None:                               # indexed commit is gone (gc, shallow)
        st.update(unknown=True, stale=head != commit)
        return st
    was = meta.get('dirty') or {}
    now = hashes(repo, sorted(set(changed) | set(was)))
    st['files'] = sorted(p for p in now if p not in was or now[p] != was[p])
    if head != commit:
        st['behind'] = int((git(repo, 'rev-list', '--count', f'{commit}..{head}') or '0').strip() or 0)
        st['diverged'] = int((git(repo, 'rev-list', '--count', f'{head}..{commit}') or '0').strip() or 0)
    st['stale'] = bool(st['files'] or head != commit)
    return st


def source_only_note(meta, mentioned):
    """Files whose class files were older than the source at index time: their edges
    come from source only. '' unless the answer uses one of them."""
    if not mentioned:
        return ''
    rust = [f for f in mentioned if f.endswith('.rs')]
    edited = [f for f in rust if f in set(meta.get('rust_edited_files') or [])]
    if edited:
        note = ('[source only] ' + ', '.join(edited[:12]) + ' was edited after '
                'rust-analyzer last ran, so its declarations and the calls written in it '
                'come from source parsing only: verify them the way you normally would. '
                '`codegraph index` runs rust-analyzer again.')
        rest = [f for f in mentioned if f not in edited]
        return note + ('\n\n' + source_only_note(meta, rest) if rest else '')
    if rust:
        note = ('[source only] ' + ', '.join(rust[:12]) + ' is not in what rust-analyzer '
                'read at index time (code behind a cfg or feature that is off, another '
                'target, or a crate outside the cargo workspace), so its declarations and '
                'calls come from source parsing only: verify them the way you normally would.')
        rest = [f for f in mentioned if not f.endswith('.rs')]
        return note + ('\n\n' + source_only_note(meta, rest) if rest else '')
    return ('[source only] ' + ', '.join(mentioned[:12]) + ' had no current class files at '
            'index time (changed after the last build, or not built), so calls there come '
            'from source parsing only: verify them the way you normally would. '
            'Build, then refresh, for compiled edges.')


def describe(st, mentioned=None, refresh_hint=''):
    """One paragraph for the end of an answer; '' when the graph is current."""
    if not st.get('stale'):
        return ''
    parts = []
    if st['head'] != st['commit']:
        how = []
        if st['behind']:
            how.append(f"{st['behind']} commit(s) newer")
        if st['diverged']:
            how.append(f"{st['diverged']} indexed commit(s) not in it")
        parts.append(f"indexed at {st['commit'][:10]}, the checkout is at {st['head'][:10]}"
                     + (f" ({', '.join(how)})" if how else '')
                     + '; newer commits are not in the git part of the graph')
    if st.get('unknown'):
        parts.append('the indexed commit is not in this clone, so changed files cannot be listed')
    files = st['files']
    if files:
        shown = ', '.join(files[:12]) + (f', ... {len(files) - 12} more' if len(files) > 12 else '')
        parts.append(f'{len(files)} source file(s) changed since indexing: {shown}')
        if mentioned:
            parts.append('THIS ANSWER uses ' + ', '.join(mentioned[:12])
                         + ': line numbers, members and calls there may be off, read the file')
        elif mentioned is not None:
            parts.append('nothing in this answer comes from those files, but calls or types '
                         'added in them are missing')
    return '[stale graph] ' + '. '.join(parts) + '.' + (' ' + refresh_hint if refresh_hint else '')


def changed_lines(repo, commit):
    """{path: [(first, last), ...]} in the line numbers of `commit`, for tracked files that
    differ from it now (uncommitted edits included). An insertion counts as the line it
    follows. Files that are new since `commit` are not in the result."""
    out, path = {}, None
    for line in (git(repo, 'diff', '-U0', '--no-color', '--no-ext-diff', commit, '--') or '').splitlines():
        if line.startswith('--- '):
            path = None if line[4:] == '/dev/null' else line[6:]
        elif line.startswith('@@') and path:
            old = line.split()[1][1:]
            a, _, n = old.partition(',')
            a, n = int(a), int(n) if n else 1
            out.setdefault(path, []).append((max(a, 1), max(a, 1) + max(n, 1) - 1))
    return out


def line_hunks(repo, commit, paths=None):
    """{path: [(old_first, old_count, new_first, new_count), ...]} for tracked files that differ
    from `commit` now. With it a line number of `commit` can be moved to where that line is
    in the working tree (`map_line`). A deleted file maps to None."""
    out, path = {}, None
    args = ['diff', '-U0', '--no-color', '--no-ext-diff', commit, '--'] + list(paths or [])
    for line in (git(repo, *args) or '').splitlines():
        if line.startswith('--- '):
            path = None if line[4:] == '/dev/null' else line[6:]
        elif line.startswith('+++ ') and path:
            if line[4:] == '/dev/null':
                out[path] = None
                path = None
            else:
                out.setdefault(path, [])
        elif line.startswith('@@') and path:
            old, new = line.split()[1][1:], line.split()[2][1:]
            a, _, n = old.partition(',')
            b, _, m = new.partition(',')
            out[path].append((int(a), int(n) if n else 1, int(b), int(m) if m else 1))
    return out


def map_line(hunks, line):
    """(line now, exact, span). `exact` is False when the line itself was changed or removed;
    the line returned is then where the replacement text starts and `span` is how many lines
    the replacement has (0: removed)."""
    shift = 0
    for a, n, b, m in hunks:
        if n == 0:                       # pure insertion after old line a
            if line > a:
                shift = b + m - 1 - a
            continue
        if line < a:
            break
        if line < a + n:
            return max(b, 1), False, m
        shift = (b + m - 1 if m else b) - (a + n - 1)
    return line + shift, True, 1
