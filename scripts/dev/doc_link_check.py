"""Check relative links and anchors of the Markdown files of an export repo (GitHub-style slugs)."""
import re, sys, os
from pathlib import Path
root=Path(sys.argv[1]); dev=Path(sys.argv[2]) if len(sys.argv)>2 else None
files=[root/"README.md",root/"docs/legal/DISCLAIMER.md",*sorted((root/"docs/manual").glob("*.md"))]
def slug(h):
    h=h.strip().lower()
    h=re.sub(r"[^\w\- ]","",h)   # keep letters, digits, _, -, space
    return h.replace(" ","-")
anchors={}
def get_anchors(p):
    if p in anchors: return anchors[p]
    out=set(); counts={}
    incode=False
    for line in p.read_text(encoding="utf-8").split("\n"):
        if line.startswith("```"): incode=not incode; continue
        if incode: continue
        m=re.match(r"^(#{1,6})\s+(.*)$",line)
        if m:
            t=re.sub(r"`","",m.group(2)); t=re.sub(r"\[([^\]]*)\]\([^)]*\)",r"\1",t)
            s=slug(t); n=counts.get(s,0); counts[s]=n+1
            out.add(s if n==0 else f"{s}-{n}")
    anchors[p]=out; return out
bad=0; after_sync=set(); n=0
for f in files:
    text=f.read_text(encoding="utf-8")
    text=re.sub(r"```.*?```","",text,flags=re.S)
    for m in re.finditer(r"\]\(([^)\s]+)\)|(?:href|src|srcset)=\"([^\"]+)\"",text):
        link=m.group(1) or m.group(2)
        if re.match(r"^[a-z]+:",link) or link.startswith("mailto:"): continue
        n+=1
        path,_,anc=link.partition("#")
        target=(f.parent/path).resolve() if path else f
        rel=os.path.relpath(target,root)
        if not target.exists():
            if dev and (dev/rel).exists(): after_sync.add(rel); 
            else: print(f"MISSING {f.relative_to(root)} -> {link}"); bad+=1
            continue
        if anc and target.suffix==".md":
            if anc not in get_anchors(target):
                print(f"ANCHOR {f.relative_to(root)} -> {link}"); bad+=1
print(f"links checked: {n}, problems: {bad}")
print("exist only in the dev repo (after the sync):", sorted(after_sync))
sys.exit(1 if bad else 0)
