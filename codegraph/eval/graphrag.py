# Graph-RAG entry points on commons-lang: full-text, BM25, embeddings (EMB=spacy,
# bge or jina-code; the last two need HF_HUB_DISABLE_XET=1 here),
# fused, and 1-hop graph expansion. See FINDINGS.md,
# "Semantic entry points, first try". Usage: graphrag.py DIR, with DIR/cl an
# indexed commons-lang and DIR/corpus.json, DIR/edges.json written by
# `codegraph query --json` (Method and Type nodes under src/main with id, l,
# fqn, name, doc; edges as a, t, b element ids).
import json, os, re, subprocess, sys, collections
import numpy as np, spacy, spacy.lang.en.stop_words
from rank_bm25 import BM25Okapi
S = sys.argv[1].rstrip('/') + '/'   # holds corpus.json, edges.json and the indexed repository in cl/
CG = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'codegraph')
P = 'org.apache.commons.lang3.'
Q = [
 ("shorten a long text and put dots at the end", "StringUtils.abbreviate"),
 ("check whether a string has only whitespace or nothing in it", "StringUtils.isBlank"),
 ("how many single character edits turn one word into another", "StringUtils.getLevenshteinDistance"),
 ("generate a random password made of letters and digits", "RandomStringUtils.randomAlphanumeric"),
 ("round a date down to the start of the hour", "time.DateUtils.truncate"),
 ("convert text to an integer with a fallback value when it fails", "math.NumberUtils.toInt"),
 ("make text safe to put inside a web page by replacing special characters", "StringEscapeUtils.escapeHtml4"),
 ("print the full trace of an exception into a string", "exception.ExceptionUtils.getStackTrace"),
 ("return the first argument that is not null", "ObjectUtils.firstNonNull"),
 ("glue array elements together with a delimiter between them", "StringUtils.join"),
 ("flip the order of items in an array", "ArrayUtils.reverse"),
 ("find the shared beginning of several strings", "StringUtils.getCommonPrefix"),
 ("measure elapsed time between start and stop", "time.StopWatch"),
 ("compute a hash from all fields of an object automatically", "builder.HashCodeBuilder.reflectionHashCode"),
 ("uppercase the first letter of every word and lowercase the rest", "text.WordUtils.capitalizeFully"),
 ("remove diacritics like accents from letters", "StringUtils.stripAccents"),
 ("throw a checked exception without declaring it", "exception.ExceptionUtils.rethrow"),
 ("add spaces on the left so the text reaches a fixed width", "StringUtils.leftPad"),
]
nodes = json.load(open(S + 'corpus.json'))['data']
byid = {n['id']: i for i, n in enumerate(nodes)}
def split_ident(s): return re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', s or '').replace('_', ' ')
def clean_doc(d):
    d = re.sub(r'/\*\*|\*/|\s\*\s?', ' ', d or '')
    d = re.sub(r'\{@\w+\s+([^}]*)\}', r'\1', d); d = re.sub(r'<[^>]+>', ' ', d)
    d = d.split(' @')[0]                       # summary text, not @param tags
    return ' '.join(d.split())[:400]
def text(n):
    owner = n['fqn'].rsplit('.', 2)[-2] if 'Method' in n['l'] else ''
    return f"{split_ident(n['name'])} {split_ident(owner)}. {clean_doc(n['doc'])}"
docs = [text(n) for n in nodes]
tok = lambda s: re.findall(r'[a-z0-9]+', s.lower())
STOP = set(spacy.lang.en.stop_words.STOP_WORDS)
bm = BM25Okapi([[t for t in tok(d) if t not in STOP] for d in docs])
EMB = os.environ.get('EMB', 'spacy')    # spacy, bge (BAAI/bge-small-en-v1.5), jina-code
if EMB == 'spacy':
    nlp = spacy.load('en_core_web_md', disable=['parser', 'ner', 'tagger', 'lemmatizer',
                                                'attribute_ruler'])
    def vec(s):
        v = [t.vector for t in nlp(s) if t.has_vector and t.lower_ not in STOP and t.is_alpha]
        v = np.mean(v, 0) if v else np.zeros(300); return v / (np.linalg.norm(v) + 1e-9)
    V = np.stack([vec(d) for d in docs])
else:
    import time
    from fastembed import TextEmbedding
    m = TextEmbedding({'bge': 'BAAI/bge-small-en-v1.5',
                       'jina-code': 'jinaai/jina-embeddings-v2-base-code'}[EMB])
    t0 = time.time()
    V = np.stack(list(m.embed(docs, batch_size=64)))
    V /= np.linalg.norm(V, axis=1, keepdims=True)
    print(f'{EMB}: embedded {len(docs)} symbols in {time.time() - t0:.0f}s', file=sys.stderr)
    pre = 'Represent this sentence for searching relevant passages: ' if EMB == 'bge' else ''
    def vec(s):
        v = next(iter(m.query_embed(pre + s) if hasattr(m, 'query_embed') else m.embed([pre + s])))
        return v / np.linalg.norm(v)
def fulltext(q):
    terms = ' OR '.join(t for t in tok(q) if t not in STOP)
    r = subprocess.run([CG, 'query', S + 'cl', "CALL db.index.fulltext.queryNodes('code_names', $q) "
        "YIELD node, score RETURN elementId(node) AS id LIMIT 50", '--json', '--param', 'q=' + terms],
        capture_output=True, text=True)
    return [byid[x['id']] for x in json.loads(r.stdout)['data'] if x['id'] in byid]
def rrf(*lists, k=60):
    s = collections.Counter()
    for L in lists:
        for r, i in enumerate(L[:50]): s[i] += 1 / (k + r)
    return [i for i, _ in s.most_common(50)]
adj = collections.defaultdict(set)
for e in json.load(open(S + 'edges.json'))['data']:
    if e['a'] in byid and e['b'] in byid and e['t'] in ('INVOKES', 'DECLARES', 'OVERRIDES'):
        adj[byid[e['a']]].add(byid[e['b']]); adj[byid[e['b']]].add(byid[e['a']])
def rank(L, tgt):
    for r, i in enumerate(L):
        if nodes[i]['fqn'] == tgt: return r + 1
    return None
res = collections.defaultdict(list); exp = []
for q, t in Q:
    t = P + t
    qt = [w for w in tok(q) if w not in STOP]
    R = {'fulltext': fulltext(q),
         'bm25': list(np.argsort(-bm.get_scores(qt))[:50]),
         'vectors': list(np.argsort(-(V @ vec(q)))[:50])}
    R['bm25+vectors'] = rrf(R['bm25'], R['vectors'])
    for k, L in R.items(): res[k].append(rank(L, t))
    seeds = R['bm25+vectors'][:5]; ctx = set(seeds)
    for s in seeds: ctx |= adj[s]
    exp.append((t in {nodes[i]['fqn'] for i in seeds}, t in {nodes[i]['fqn'] for i in ctx}, len(ctx)))
    print(f"{q[:55]:55} " + ' '.join(f"{k}={res[k][-1]}" for k in R), file=sys.stderr)
print('\nmethod        hit@1 hit@10 hit@50  MRR   (n=%d)' % len(Q))
for k, rs in res.items():
    h = lambda n: sum(1 for r in rs if r and r <= n)
    print(f"{k:13} {h(1):5} {h(10):6} {h(50):6}  {sum(1/r for r in rs if r)/len(rs):.2f}")
print(f"\ngraph expansion from top 5 of bm25+vectors: target in seeds {sum(a for a,_,_ in exp)}, "
      f"in seeds+1 hop {sum(b for _,b,_ in exp)}, median context size {sorted(c for *_,c in exp)[len(exp)//2]} nodes")
