# Find commits that change the signature of a common-name method (run in a git clone).
# usage: python3 find_tasks_scan.py | python3 find_tasks_hard.py
import re,subprocess,collections,sys
# count how many method declarations per name in repo (rough, via grep of decls)
out=subprocess.run(['git','grep','-hoP',r'^\s+(public |protected |default |abstract |static |final )*[A-Z][A-Za-z0-9<>\[\], ?]* [a-z][A-Za-z0-9]*\(|^\s+(public |protected |default |abstract |static |final )*(void|int|long|boolean|double|float|byte|char|short) [a-z][A-Za-z0-9]*\(', '--','*.java'],capture_output=True,text=True).stdout
cnt=collections.Counter(re.search(r'([a-z][A-Za-z0-9]*)\($',l).group(1) for l in out.splitlines() if re.search(r'([a-z][A-Za-z0-9]*)\($',l))
log=subprocess.run(['git','log','--no-merges','-12000','-p','-U0','--format=@@C %h %s','--','*.java'],capture_output=True,text=True,errors='replace').stdout
decl=re.compile(r'^[-+]\s+(?:public |protected |default |abstract |static |final |synchronized )*(?:[A-Z][\w<>\[\], ?.]*|void|int|long|boolean|double|float|byte|char|short) ([a-z]\w*)\(([^)]*)\)?')
cur=None; res=[]
def flush():
    if not cur: return
    sha,subj,files,rem,add=cur
    if len(files)>40: return
    both=set(rem)&set(add)
    for n in both:
        if rem[n]!=add[n] and cnt[n]>=40:
            res.append((cnt[n],sha,n,len(files),subj[:70]))
for line in log.splitlines():
    if line.startswith('@@C '):
        flush(); p=line.split(' ',2); cur=(p[1],p[2] if len(p)>2 else '',set(),{},{})
    elif line.startswith('+++ b/'): cur[2].add(line[6:])
    elif cur and line[:1] in '+-' and not line.startswith(('+++','---')):
        m=decl.match(line)
        if m and ' new ' not in line and 'return' not in line and '=' not in line.split('(')[0]:
            (cur[3] if line[0]=='-' else cur[4]).setdefault(m.group(1),set()).add(m.group(2).strip())
flush()
seen=set()
for r in sorted(res,reverse=True):
    if (r[1],r[2]) in seen: continue
    seen.add((r[1],r[2])); print(*r)
