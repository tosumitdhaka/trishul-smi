"""Private prospective gates for v0.6.4; called on two stopped, read-only arm workspaces."""
from __future__ import annotations
from collections import Counter
from pathlib import Path
import hashlib,json,re
from copy import deepcopy
from typing import Any
import proof_core as core, public_proof as proof, oracle
ENUM={
 "ECS4110-MIB":("BITS",796),"F10-C-SERIES-CHASSIS-MIB":("INTEGER",992),
 "FS-SWITCH-V2-MIB":("INTEGER",25277),"MICROSEMI-PDSINE-MIB":("INTEGER",159),
 "SWITCH":("INTEGER",25253),"TN-DEV-SYS-XNTP-MIB":("INTEGER",193),
 "TN-DHCP-MIB":("INTEGER",128),"UBIQUOSS-SWITCH-INTERFACE-MIB":("INTEGER",320),
 "XAVI-XG6846-MIB":("INTEGER",756)}
TRAP="DEV-CFG-MIB"
DEP="UBIQUOSS-STP-MIB"
PROVIDER="UBIQUOSS-SWITCH-INTERFACE-MIB"
LOSSES=set(ENUM)|{TRAP,DEP}
UPPER="AdminPasswdChange"
# Published v0.6.3 full permissive 27 line markers across 17 source-selected
# modules. A previous strict failure is not counted as a lost accepted module.
COMMA_MARKERS={'CXR-TS-MIB':{435},'ECS2100-MIB':{6173},'ECS4110-MIB':{796},'F10-C-SERIES-CHASSIS-MIB':{992},'FS-SWITCH-V2-MIB':{25277},'GBNDeviceOEM-MIB':{204,233},'MICROSEMI-PDSINE-MIB':{159},'NMS-IF-MIB':{969,1030},'SNR-ERD-4':{132,426,551},'SWITCH':{25253},'TN-ACCESS-MGMT-MIB':{136},'TN-DEV-SYS-IPMGMT-MIB':{80},'TN-DEV-SYS-XNTP-MIB':{193},'TN-DHCP-MIB':{128,482},'UBIQUOSS-SWITCH-INTERFACE-MIB':{320},'VERTIV-ITA2-MIB':{125,604},'XAVI-XG6846-MIB':{756,768,780,792,804}}
TRAP_MARKERS={TRAP:{1114:UPPER},'CTS-cvt_wac_wpc_mac_mpc3112-MIB':{50:'SystemPowerDown'},'EXELTECH-XFERSW':{434:'LowDC-trap',440:'HighDC-trap',448:'MinorAlarm-trap',454:'MajorAlarm-trap'}}
WARN="line 1114: TRAP-TYPE descriptor 'AdminPasswdChange' starts with an uppercase letter (RFC 1215 §2.1.5; ASN.1 X.208 §§8.3–8.4) — accepted in permissive mode"
PREFIX="1.3.6.1.4.1.52642"
PROMOTED={PREFIX+".1":("FS-SMI","products"),PREFIX+".1.1":("FS-SMI","switch")}
HEX=re.compile(r"[0-9a-f]{64}")
TYPE_TAG=re.compile(r"SEQUENCE OF ([A-Z](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,62})",re.ASCII)
def eq(a,b):return core.json_equal(a,b)
def require(ok, code):
 if not ok:raise ValueError(code)
def token_syntax(value, witnessed):
 """Only on an object syntax field. Never permit generic/free text in public receipts."""
 if type(value)is not str or not value.startswith("SEQUENCE OF "):return None
 m=TYPE_TAG.fullmatch(value)
 if m is None or m[1] not in witnessed:return None
 return {"kind":"sequence_of_entry","entry":m[1],"source_scalar_sha256":proof.commit("opaque_value",value)}
def proper(index,key):
 while "." in key:
  key=key.rsplit(".",1)[0]
  if key in index:return [key,index[key]]
 return None
def anchor_rows(x,y):
 old,new=x["unique_index"],y["unique_index"]
 return [[k,proper(old,k),proper(new,k)] for k,allold in sorted(x["all_owners"].items()) if len(allold)>1 and not eq(proper(old,k),proper(new,k))]
def warning_delta(before,after):
 if type(before)is not list or type(after)is not list or len(after)!=len(before)+1 or after.count(WARN)!=1 or WARN in before:return False
 q=after.copy();q.remove(WARN);return eq(q,before)
def check_q_errors(a,b,mode):
 unexpected=[];explained=[]
 for k,x in a['ledger'].items():
  y=b['ledger'][k];s=x['direct_success'];u=y['direct_success']
  if s==u:continue
  if mode!='strict' or not s or u or k not in LOSSES:unexpected.append(k);continue
  r=y['result'][0];e=y['resolver_error']
  if k==DEP:
   rr=b['result']['trace']['resolver'];pr=rr['errors'].get(PROVIDER)
   ok=(r['missing_dependencies']==[PROVIDER] and r['status']=='failed' and not r['output_paths'] and PROVIDER in r['error'] and PROVIDER in a['assets']['modules'][k]['imports'] and strict_marker(PROVIDER,pr))
  else:
   hint=e.get('hint') if isinstance(e,dict) else None
   errline=e.get('line') if isinstance(e,dict) else None; col=e.get('column') if isinstance(e,dict) else None
   expected=1114 if k==TRAP else ENUM[k][1]
   expected_hint="TRAP-TYPE descriptor must start with a lowercase letter (RFC 1215 §2.1.5; ASN.1 X.208 §§8.3–8.4)." if k==TRAP else "Remove the trailing comma from the named-value list."
   path=Path(y['selected_source']);raw=path.read_bytes();sha=hashlib.sha256(raw).hexdigest()
   try:st=raw.decode('utf8')
   except UnicodeDecodeError:st=raw.decode('latin1')
   lines=st.splitlines();t=UPPER if k==TRAP else ','
   ok=(hint==expected_hint and errline==expected and type(col)is int and col>0 and 1<=errline<=len(lines) and lines[errline-1][col-1:].startswith(t) and sha==y['pinned_sha256'] and r['status']=='failed' and not r['output_paths'])
  (explained if ok else unexpected).append(k)
 return unexpected,explained
def cache_changed_ok(a,b,ka,kb,k,mode):
 # Compare raw cache payload after exactly one verified top-level epoch and
 # for DEV-CFG only one line-specific warning. Preserve all malformed source evidence.
 if mode!='permissive' or ka.get('declared')!=TRAP or kb.get('declared')!=TRAP or k!=TRAP+'.json':return False
 if ka['fingerprint']!=kb['fingerprint']:return False
 A=oracle.js((a/k).read_bytes());B=oracle.js((b/k).read_bytes())
 if A.get('cache_schema_version')!=4 or B.get('cache_schema_version')!=6 or not warning_delta(A.get('warnings',[]),B.get('warnings',[])):return False
 aa=A.copy();bb=B.copy()
 for m in (aa,bb):
  m.pop('cache_schema_version');m.pop('warnings',None)
 return eq(aa,bb)
def compare_policy(a,b,mode,cache_a,cache_b):
 x,y=a['assets'],b['assets'];xa,ya=x['modules'],y['modules']
 bad=[];checks={}
 unexpected,explained=check_q_errors(a,b,mode)
 checks['intentional_direct_rejections']=sorted(explained)
 checks['unexplained_direct_deltas']=sorted(unexpected)
 if unexpected:bad.append('unexpected_target_behavior')
 # All unchanged declared outputs byte-equivalent semantically; no stripping
 # nested producer_version, no warning-count or unexpected-key relaxation.
 removed=set(xa)-set(ya);added=set(ya)-set(xa);badmods=[]
 for n in xa.keys()&ya.keys():
  X=xa[n].copy();Y=ya[n].copy()
  if X.pop('producer_version')!='0.6.3' or Y.pop('producer_version')!='0.6.4':badmods.append(n);continue
  if mode=='permissive' and n==TRAP and warning_delta(X.get('warnings',[]),Y.get('warnings',[])):
   X.pop('warnings',None);Y.pop('warnings',None)
  if not eq(X,Y):badmods.append(n)
 checks.update(removed_modules=sorted(removed),added_modules=sorted(added),unexplained_surviving_modules=sorted(badmods))
 if added or badmods or (removed - (LOSSES if mode=='strict' else set())):bad.append('unproven_module_delta')
 # Recompute complete post-subtraction owner/index from raw baseline, exact
 # metadata and actual surviving owners. Nothing with unaffected membership can move.
 exowners={oid:kept for oid,old in x['all_owners'].items()if(kept:=[r for r in old if r['module']not in removed])}
 ix={k:xs[0]for k,xs in exowners.items()if len(xs)==1}
 if not eq(exowners,y['all_owners']) or not eq(ix,y['unique_index']):bad.append('unexpected_numeric_owners')
 # Compare all index envelope fields, rather than just reconstructing oids.
 def envelope(i,v):
  if i is None:return None
  q=dict(i);require(q.pop('producer_version')==v,'index_version');q.pop('oids');return q
 if not eq(envelope(x['index_object'],'0.6.3'),envelope(y['index_object'],'0.6.4')):bad.append('index_envelope_changed')
 anc=anchor_rows(x,y);checks['ancestor_changes']=anc
 stable_owner_anc=[k for k,_,_ in anc if eq(x['all_owners'][k],y['all_owners'].get(k))]
 checks['unaffected_duplicate_shadow_changes']=stable_owner_anc
 if stable_owner_anc:bad.append('legacy_ambiguous_shadow_regression')
 oldix=x['unique_index'];newix=y['unique_index']
 promoted={k:v for k,v in newix.items()if k not in oldix}
 checks['promoted_indices']=[[k,old if (old:=x['all_owners'].get(k)) else [],newix[k]]for k in sorted(promoted)]
 if any(k not in PROMOTED or (v['module'],v['object'])!=PROMOTED[k] for k,v in promoted.items()):bad.append('unreviewed_new_singleton')
 # Retain full anomaly on predicted FS-SMI overlaps in evidence, not an automatic
 # release waiver: same eager/qualified and bounded cold lazy require real consumer.
 if any(k!=PREFIX+'.1.1' for k,_,_ in anc):bad.append('unreviewed_ancestor_change')
 # Manifest modules/ordering sidecar and warning metadata compared independently.
 X=deepcopy(x['manifest']);Y=deepcopy(y['manifest'])
 if X is not None and Y is not None:
  if X.pop('producer_version')!='0.6.3' or Y.pop('producer_version')!='0.6.4':bad.append('wrong_manifest_producer')
  X['modules']=[r for r in X['modules']if r['module'] not in removed]
  if mode=='permissive' and TRAP in xa and TRAP in ya:
   for r in X['modules']:
    if r['module']==TRAP and warning_delta(xa[TRAP].get('warnings',[]),ya[TRAP].get('warnings',[])):r['warning_count']+=1
 if not eq(X,Y):bad.append('unexpected_manifest_delta')
 ca,cb=a['cache'],b['cache'];cachebad=[]
 for k in ca.keys()&cb.keys():
  U,V=ca[k],cb[k]
  if U['declared']!=V['declared'] or U['fingerprint']!=V['fingerprint']:cachebad.append(k);continue
  if U['sha256']!=V['raw_with_schema4_sha256'] or U['bytes']!=V['bytes']:
   if not cache_changed_ok(cache_a,cache_b,U,V,k,mode):cachebad.append(k)
 cacheloss=sorted(ca.keys()-cb.keys());cachegain=sorted(cb.keys()-ca.keys())
 checks.update(native_disappeared=cacheloss,native_added=cachegain,native_unexplained=sorted(cachebad))
 # Strict source can have been parsed/cached even if the explicit compile
 # failed on unresolved imports. Precisely require the new source marker.
 if cachegain or cachebad or any(mode!='strict' or not (ca[k]['declared'] in b['all_explained_marker_errors'] or ca[k]['declared']==DEP and PROVIDER in b['all_explained_marker_errors']) for k in cacheloss):bad.append('unexpected_native_cache_delta')
 return checks,sorted(set(bad))

def strict_marker(n, e):
 """Only verified pinned original source + exact structured new parser location.
 Reject unknown failure changes, and never publish full source/diagnostic."""
 if type(e)is not dict or e.get('error_type')!='ParseError':return False
 line=e.get('line');col=e.get('column');hint=e.get('hint')
 if type(line)is not int or type(col)is not int or line<=0 or col<=0:return False
 comma=(line in COMMA_MARKERS.get(n,()) and hint=='Remove the trailing comma from the named-value list.')
 trap=(line in TRAP_MARKERS.get(n,{}) and hint=='TRAP-TYPE descriptor must start with a lowercase letter (RFC 1215 §2.1.5; ASN.1 X.208 §§8.3–8.4).')
 if not(comma or trap) or n not in core.F:return False
 pinned=core.F[n]; raw=(core.C/pinned['path']).read_bytes()
 if hashlib.sha256(raw).hexdigest()!=pinned['sha256']:return False
 try:txt=raw.decode('utf8')
 except UnicodeDecodeError:txt=raw.decode('latin1')
 lines=txt.splitlines()
 if not 1<=line<=len(lines):return False
 return lines[line-1].count(',')==1 and lines[line-1][col-1:].startswith(',') if comma else bool(re.match(re.escape(TRAP_MARKERS[n][line])+r'\s+TRAP-TYPE\b',lines[line-1][col-1:]))

def trace_policy(a,b,mode):
 """No silently accepted change to a source, result, cached owner or existing
 rejection. Allowed changes keyed by source-proven exact newly enforced marker;
 temporary ordering/provenance discrepancies are HOLD, not normalization."""
 root=str(core.C);A=a['result'];B=b['result']
 tx=A['trace'];ty=B['trace'];rx=tx['resolver'];ry=ty['resolver']
 errset={n for n,e in ry['errors'].items()if mode=='strict' and strict_marker(n,e)}
 failset=errset|({DEP} if mode=='strict' and PROVIDER in errset else set())
 b['all_explained_marker_errors']=errset|b.get('prior_marker_errors',set())
 old=oracle.groups(A['rows'],root);new=oracle.groups(B['rows'],root)
 badrows=[];rowdata=[]
 for n in sorted(old.keys()|new.keys()):
  X=old.get(n,[]);Y=new.get(n,[])
  if eq(X,Y):continue
  ok=False
  if len(X)==len(Y)==1:
   x,y=X[0],Y[0];ok=(mode=='permissive' and n==TRAP and warning_delta(x['warnings'],y['warnings']) and eq({k:v for k,v in x.items()if k!='warnings'},{k:v for k,v in y.items()if k!='warnings'}))
   if n in errset and y['status']=='failed' and not y['output_paths'] and y['source_path']==x['source_path'] and y['is_dependency']==x['is_dependency'] and y['error']==ry['errors'][n]['error'] and not y['warnings'] and not y['missing_dependencies']:
    ok=True
   if n==DEP and n in failset and y['status']=='failed' and y['missing_dependencies']==[PROVIDER] and not y['output_paths'] and y['source_path']==x['source_path'] and y['is_dependency']==x['is_dependency'] and y['error']==f'Unresolved non-base imports for {DEP}: {PROVIDER}' and eq(x['warnings'],y['warnings']):ok=True
  if not ok:badrows.append(n)
  rowdata.append([n,proof.commit('result_rows_a',X),proof.commit('result_rows_b',Y),ok])
 # Normalize only source-pinned newly enforced parse diagnostics/absence, never
 # source provider, ambiguous name or unexplained disappearance. Preserve raw
 # domain-separated per-field before/after commitments in the prepared proof.
 badtrace=[];changes=[]
 txn=oracle.norm(tx,root);tyn=oracle.norm(ty,root)
 for label,X,Y in [(k,tx[k],ty[k])for k in ('fetches','parsed','cache_hits')]+[(f'resolver.{k}',rx[k],ry[k])for k in rx]:
  if eq(X,Y):continue
  names=set()
  if isinstance(X,dict) and isinstance(Y,dict):names={n for n in X.keys()|Y.keys()if not eq(X.get(n),Y.get(n))}
  elif label=='resolver.modules' or label=='resolver.cached':
   names=set(X).symmetric_difference(Y)
   if [n for n in X if n not in names]!=[n for n in Y if n not in names]:names.add('ORDER-DIFF')
  else:names={'UNCLASSIFIED'}
  for n in sorted(names):
   ox=X.get(n) if isinstance(X,dict) else n in X;ny=Y.get(n) if isinstance(Y,dict) else n in Y
   ok=False
   if mode=='permissive' and n==TRAP and label in ('parsed','cache_hits'):
    ok=type(ox)is list and type(ny)is list and len(ox)==len(ny) and all(warning_delta(o.get('warnings'),v.get('warnings')) and eq({k:z for k,z in o.items()if k!='warnings'},{k:z for k,z in v.items()if k!='warnings'}) for o,v in zip(ox,ny))
   if mode=='strict' and n in errset:
    if label=='parsed':ok=type(ny)is list and bool(ny) and all(strict_marker(n,e) for e in ny)
    elif label=='resolver.errors':ok=strict_marker(n,ny)
    elif label in ('resolver.modules','resolver.cached'):ok=not ny
    elif label in ('resolver.source_fingerprints','cache_hits'):ok=ny is None
   if not ok:badtrace.append([label,n])
   def normval(T,val):
    for key in label.split('.'):T=T[key]
    return T.get(n) if isinstance(T,dict)else val
   changes.append([label,n,proof.commit('old_trace_field',normval(txn,ox)),proof.commit('new_trace_field',normval(tyn,ny)),ok])
 return errset,rowdata,badrows,changes,badtrace

def mandatory_warn(A,B,mode,pa,pb):
 if mode!='permissive':return True
 ax=A['assets']['modules'];bx=B['assets']['modules'];at=A['result']['trace'];bt=B['result']['trace'];k=TRAP+'.json'
 ar=[r for r in A['result']['rows']if r['name']==TRAP];br=[r for r in B['result']['rows']if r['name']==TRAP]
 def trwarn(t,kind):
  return [e.get('warnings',[])for evs in t[kind].values()for e in evs if e.get('declared')==TRAP]
 ag=[trwarn(at,kind)for kind in ('parsed','cache_hits')];bg=[trwarn(bt,kind)for kind in ('parsed','cache_hits')]
 active=(TRAP in ax or TRAP in bx or ar or br or any(ag)or any(bg) or k in A['cache']or k in B['cache'])
 if not active:return True
 # Actual pinned declaration + position, same source verified independently by arm validator.
 if not strict_marker(TRAP,{'error_type':'ParseError','line':1114,'column':1,'hint':'TRAP-TYPE descriptor must start with a lowercase letter (RFC 1215 §2.1.5; ASN.1 X.208 §§8.3–8.4).'}):return False
 if (TRAP in ax)!=(TRAP in bx) or len(ar)!=len(br):return False
 if TRAP in ax:
  if not warning_delta(ax[TRAP].get('warnings',[]),bx[TRAP].get('warnings',[])):return False
  am=[r for r in A['assets']['manifest']['modules']if r['module']==TRAP];bm=[r for r in B['assets']['manifest']['modules']if r['module']==TRAP]
  if len(am)!=1 or len(bm)!=1 or type(am[0]['warning_count']) is not int or type(bm[0]['warning_count']) is not int or am[0]['warning_count']+1!=bm[0]['warning_count']:return False
 if not all(warning_delta(x['warnings'],y['warnings'])for x,y in zip(ar,br)):return False
 if not all(len(xs)==len(ys)and all(warning_delta(x,y)for x,y in zip(xs,ys))for xs,ys in zip(ag,bg)):return False
 if (k in A['cache'])!=(k in B['cache']):return False
 return k not in A['cache']or cache_changed_ok(pa,pb,A['cache'][k],B['cache'][k],k,mode)

def order_ok(A,B,mode,errset,rowdata):
 # resolver.errors is a map: child serializes JSON sorted, so its original
 # insertion order is not independently available. Check exact error set,
 # segment, and unaffected previous order; do not fabricate historical ordering.
 def groups(rec):
  rr=rec['trace']['resolver'];rows=rec['rows'];names=[r['name']for r in rows]
  if len(set(names))!=len(names):return None
  ok=[];blocked=[];errors=[]
  for r in rows:
   if r['name'] in rr['errors']:errors.append(r['name'])
   elif r['status']=='failed' and r['missing_dependencies']:blocked.append(r['name'])
   elif r['status'] in ('compiled','cached'):ok.append(r['name'])
   else:return None
  if names!=ok+blocked+errors or set(errors)!=set(rr['errors']):return None
  if ok!=[n for n in rr['modules']if n not in set(blocked)] or blocked!=[n for n in rr['modules']if n in set(blocked)]:return None
  return names
 a=groups(A['result']);b=groups(B['result'])
 if a is None or b is None:return False
 if mode=='permissive':return a==b
 # Exemption from exact relative order requires a source-proven changed
 # result and a material category change (resolver vs blocked vs compiled).
 moved=set()
 for n,_,_,passed in rowdata:
  if not passed or n not in errset|{DEP}:continue
  def cat(T):
   rr=T['result']['trace']['resolver']
   if n in rr['errors']:return 'resolver_error'
   rows=[r for r in T['result']['rows']if r['name']==n]
   if len(rows)!=1:return 'missing'
   return 'blocked' if rows[0]['missing_dependencies'] and rows[0]['status']=='failed'else 'compiled'
  if cat(A)!=cat(B):moved.add(n)
 return [n for n in a if n not in moved]==[n for n in b if n not in moved]
