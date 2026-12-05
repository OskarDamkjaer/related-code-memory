# Reads find_tasks_scan.py output; prints commits whose changed callers never name the declaring type.
import re,subprocess,sys
def sh(*a): return subprocess.run(a,capture_output=True,text=True,errors='replace').stdout
for line in sys.stdin:
    p=line.split(); sha,n=p[1],p[2]
    if n in ('toString','equals','hashCode','assertThat','setUp','setup'): continue
    d=sh('git','show','-U0','--format=','--',  '*.java'.replace('',''),) if False else sh('git','show','-U0','--format=',sha,'--','*.java')
    files={};cur=None
    for l in d.splitlines():
        if l.startswith('+++ b/'): cur=l[6:]; files[cur]=[]
        elif cur and l[:1] in '+-' and not l.startswith(('+++','---')): files[cur].append(l)
    # declaring types: files with an abstract/interface decl of n removed (line ends with ;)
    decl=[f for f,ls in files.items() if any(re.match(r'^-\s+(default |public |abstract )*[\w<>\[\], ?.]+ '+n+r'\(.*\);',x) for x in ls)]
    if not decl: continue
    tnames=[f.rsplit('/',1)[1][:-5] for f in decl]
    callers=[f for f,ls in files.items() if f not in decl and any(re.search(r'\.'+n+r'\(',x) for x in ls if x[0]=='-')]
    hard=[]
    for f in callers:
        try: txt=sh('git','show',sha+'^:'+f)
        except: continue
        if not any(t in txt for t in tnames): hard.append(f.rsplit('/',1)[1])
    if callers: print(sha,n,tnames,'callers',len(callers),'no-type-name',len(hard),hard[:5],flush=True)
