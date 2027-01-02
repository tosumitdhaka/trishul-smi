"""Zero-delta contract: no parser behavior, warning, owner or cache exemptions."""
from __future__ import annotations
import re
import proof_core as core
import public_proof as proof
TYPE_TAG=re.compile(r"SEQUENCE OF ([A-Z](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,62})",re.ASCII)
def token_syntax(value,witnessed):
 """Narrow reference visibility; all other opaque structural values still committed."""
 if type(value)is not str or not value.startswith("SEQUENCE OF "):return None
 m=TYPE_TAG.fullmatch(value)
 if m is None or m[1] not in witnessed:return None
 return {"kind":"sequence_of_entry","entry":m[1],"source_scalar_sha256":proof.commit("opaque_value",value)}

RAW='raw_output_hash_map'
def reasons(ca,cb):
 assert set(ca)==set(cb)==set(proof.COMMITMENT_LABELS)
 return {'changed_'+k for k in set(ca)-{RAW} if ca[k]!=cb[k]}
def direct_delta(A,B):
 assert len(A)==len(B) and set(n for n,_ in A)==set(n for n,_ in B) and len({n for n,_ in A})==len(A)
 assert all(type(ok)is bool for n,ok in [*A,*B])
 a={n for n,ok in A if ok};b={n for n,ok in B if ok}
 return sorted(b-a),sorted(a-b)
def data(markers,g,l):
 return {'mismatches':sorted(markers),'gained_count':len(g),'lost_count':len(l),'gained':g,'lost':l}

def raw(A,B):
 """Uses only attested raw files/witness ledger; do NOT normalize native cache."""
 a,b=A['assets'],B['assets']
 issues=reasons(A['commitments'],B['commitments'])
 if not core.json_equal(a['rawhash'],b['raw_with_version063']):issues.add('changed_normalized_export_bytes')
 if not core.json_equal(A['cache'],B['cache']):issues.add('changed_exact_native_cache')
 if not core.json_equal(A['status'],B['status']):issues.add('changed_status_counts')
 g,l=direct_delta([(n,r['direct_success'])for n,r in A['ledger'].items()],[(n,r['direct_success'])for n,r in B['ledger'].items()])
 if g or l:issues.add('changed_direct_success')
 return data(issues,g,l)

def audit_public(A,B):
 """Second reconstruction from egress. Keep complete per-arm outputs on adverse deltas."""
 issues=reasons(A['commitments'],B['commitments'])
 def assets(x,pos):
  rows=x['asset_hashes'];keys=[r[0]for r in rows];assert all(isinstance(k,str) and proof.ID.fullmatch(k) for k in keys) and len(set(keys))==len(keys)
  return {r[0]:r[pos] for r in rows}
 oa,ob=assets(A,1),assets(B,1)
 assert oa==assets(A,3)
 for arm,records in [(A,oa),(B,ob)]:
  assert proof.commit(RAW,records)==arm['commitments'][RAW]
  assert proof.commit('canonical_asset_hash_map',assets(arm,2))==arm['commitments']['canonical_asset_hash_map']
 if oa!=assets(B,3):issues.add('changed_normalized_export_bytes')
 if not core.json_equal(A['cache_rows'],B['cache_rows']):issues.add('changed_exact_native_cache')
 if not core.json_equal(A['status_counts'],B['status_counts']):issues.add('changed_status_counts')
 g,l=direct_delta([(r['requested'],r['direct_success'])for r in A['targets']],[(r['requested'],r['direct_success'])for r in B['targets']])
 if g or l:issues.add('changed_direct_success')
 # Check witness tables even where unmatched candidates preserve the same counts.
 # Bind the implementation's raw commitments to their independently emitted structured proof.
 checks=[('full_ordered_result_rows','dependency_result_rows'),('normalized_trace','source_trace'),
         ('normalized_target_ledger','targets'),('all_owner_rows','owner_rows'),('ordered_reference_rows','references'),
         ('typed_constraint_rows','types'),('object_constraint_rows','object_constraints')]
 for k,field in checks:
  if not core.json_equal(A[field],B[field]):
   # Resolved reference-witness annotations may differ due to import/alias differences
   # even when underlying unqualified reference strings are equal; never waive them.
   if not issues:raise ValueError('inconsistent_structural_proof')
 if not issues:
  assert A['index_unique_count']==B['index_unique_count']
  assert core.json_equal(A['unknown_structural_values'],B['unknown_structural_values'])
  def mods(arm):
   table={}
   for m in arm['modules']:
    assert m['module'] not in table
    f=dict(m['module_fields_sha256']);assert len(f)==len(m['module_fields_sha256']) and f.pop('producer_version')==proof.commit('module_field','0.6.3' if arm is A else '0.6.4')
    table[m['module']]={'canonical_sha256':m['canonical_sha256'],'warning_count':m['warning_count'],'imports':m['imports'],'fields':f}
   return table
  assert core.json_equal(mods(A),mods(B))
 return data(issues,g,l)
