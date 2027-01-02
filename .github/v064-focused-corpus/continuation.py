"""Seal the prior *observed* prefix; never count its reconstruction as new evidence."""
from __future__ import annotations
import hashlib,json
RUN=53266355785
PREFIX={
 'strict':{'id':18453560000,'outer':'b00b96e7a682b00b60c2344677a90f692e545a2f6704ff02342fbf1f9743dfd8','batch_gz':'57eb72f125c8bf4cb14f1c658181a49f965526310f013f5b1624cd8f90a7c054','projection':'b884f37f1812f29d28d9d4cde1ac5c98c6197b533efa7f5affa10da7666b9180','accepted':459,'failed':41,'native':570},
 'permissive':{'id':18453395761,'outer':'27122440fa8c0aee3b1ee9a2483922e1eb7af85ac268f79c97528e87f4e6e9dd','batch_gz':'3663c13af03a16684d08bd5e45e956f69e5132d3f5a72bb70aa3989bcbcdfce0','projection':'7ab858c8bb2f66b83873ca9e528cdb1d43d925091720ca01ab3fc3cb75db2976','accepted':474,'failed':26,'native':584}}
def sha(data):return hashlib.sha256(data).hexdigest()
def canon(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def verify_prefix(proof):
 mode=proof['mode']; ref=PREFIX[mode]
 assert proof['batch']==0 and proof['historical_match'] is True and proof['hold_codes']==[]
 # Full observed payload: omit only independently checked build/runner provenance
 # and cross-VM Lark bytes (path salted); preserve *both* grammar identities.
 projected={k:v for k,v in proof.items() if k not in ('provenance','builds')}
 assert sha(canon(proof['builds']))=='95af608d9edd97e25e446012d8e92a5961dd7e23480bbae2313d6d69332d2a82'
 shared={k:v for k,v in proof['provenance'].items() if k not in ('run_id','workflow_sha','runner_image','kernel','resources')}
 assert sha(canon(shared))=='3905702624e310c227b355933b8d06ff527c2b0b7b352ac35b131faa05e0b5f2'
 assert proof['provenance']['toolchain_sha256']=='c29969444216bd8f5edc68bbd5d4e633984daf58628a714484bcdc527fca888e'
 for arm,version in (('A',4),('B',6)):
  assert proof['builds'][arm]['python_binary_sha256']=='a9daa2903823e8bc0ce562bcf07be5a9ae27cf5d9d6dccf492438f0a310c0982'
  v=proof[arm]
  assert v['status_counts']=={'compiled':ref['accepted'],'failed':ref['failed']}
  assert len(v['cache_rows'])==ref['native'] and all(record['schema']==version for _,record in v['cache_rows'])
  projected[arm]={**v,'grammar':sorted(v['grammar'])}
 return sha(canon(projected))==ref['projection']
def file_for(batch):
 return 'prefix-reconstruction.json.gz' if batch==0 else f'batch-{batch:02d}.json.gz'
def accounting(mode,n,totals):
 ref=PREFIX[mode];have=n>0
 # totals counts reconstructed prefix exactly once when present; actual newly
 # measured suffix counts start from batch01. Original prefix remains authoritative.
 new={a:{k:totals[a][k]-(ref[k] if have else 0) for k in ('accepted','failed')} for a in ('A','B')}
 expected=max(0,min(4820,n*500)-500)
 assert all(min(new[a].values())>=0 and sum(new[a].values())==expected for a in new)
 combined={a:{k:new[a][k]+ref[k] for k in new[a]} for a in new}
 return {'previous_run_id':RUN,'artifact_id':ref['id'],'original_zip_sha256':ref['outer'],'original_batch_gz_sha256':ref['batch_gz'],'semantic_projection_sha256':ref['projection'],'retained_original_targets_per_arm':500,'reconstruction_verified':have,'new_suffix_batches':max(0,n-1),'new_suffix_targets_per_arm':expected,'new_suffix_counts':new,'combined_counts_including_original_once':combined}
