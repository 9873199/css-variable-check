import sys
from tinycss2.sanitizer import sanitize_declarations as clean
def show(s):
 r=clean(s,{"color","content"},{"calc"},1000);print(r.serialize());return r
if sys.argv[-1]=="simple":
 print("ordinary style:");show("color:red;content:\"url(fake)\"")
 print("resource token removed:");show("--x:url(example.invalid);color:var(--x)")
else:
 print("cycle with fallback, expected blue:");show("--a:var(--a,red);color:var(--a,blue)")
 css="--v0:red;"+"".join("--v%d:var(--v%d);"%(i,i-1) for i in range(1,501))+"color:var(--v500)"
 try: clean(css,{"color"},(),1);print("deep alias chain: accepted")
 except Exception as e: print("deep alias chain:",type(e).__name__)
