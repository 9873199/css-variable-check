import pytest
from tinycss2 import serialize
from tinycss2.sanitizer import sanitize_declarations as sanitize

def value(r,name):
 d=next((d for d in r.declarations if d.name==name),None)
 return None if d is None else serialize(d.value).strip()
def clean(s,n=1000):return sanitize(s,{'color','width','content','border'},{'calc','min','max'},n)
def test_plain_and_string():
 r=clean('color:red;content:"url(fake)"');assert value(r,'color')=='red';assert value(r,'content')=='"url(fake)"'
@pytest.mark.parametrize('url',['url(x)','u\\72l(x)','URL("x")'])
def test_no_url_through_variable(url):
 assert value(clean('--a:'+url+';color:var(--a)'),'color') is None
def test_cascade_important():
 assert value(clean('--x:blue!important;--x:red;color:var(--x)'),'color')=='blue'
def test_missing_nested_fallback():
 assert value(clean('color:var(--a,var(--b,green))'),'color')=='green'
def test_normal_cycle_fallback():
 r=clean('--a:var(--b);--b:var(--a);color:var(--a,blue);border:0');assert value(r,'color')=='blue';assert value(r,'border')=='0'
def test_count_per_occurrence():
 r=clean('--x:red;color:var(--x);content:var(--x)',1);assert value(r,'color')=='red';assert value(r,'content') is None
def test_isolation():
 clean('--x:red;color:var(--x)');assert value(clean('color:var(--x)'),'color') is None
def test_round_trip():
 r=clean('--x:2px;width:calc(var(--x) + 3px);content:"ok"');assert clean(r.serialize()).serialize()==r.serialize()
@pytest.mark.parametrize('css',[
 '--a:var(--a,red);color:var(--a,blue)',
 '--a:var(--b,var(--a));--b:green;color:var(--a,blue)',
])
def test_cycle_graph_includes_fallback_edges(css):
 # Every var() reference in a custom-property value contributes a dependency,
 # including fallback references. A self dependency invalidates --a.
 assert value(clean(css),'color')=='blue'
def test_deep_alias_chain_with_single_output_token():
 css='--v0:red;'+''.join('--v%d:var(--v%d);'%(i,i-1) for i in range(1,501))+'color:var(--v500)'
 assert value(clean(css,1),'color')=='red'
