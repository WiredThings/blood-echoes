"""Native per-recipe result admission, independent of queue ordering/progress.

These predicates neither import artifacts nor authorize old machine code.
"""
import re

def local_inputs_ready(row):
 """Current Local function/descriptor graph; not PSO success or old-cache trust."""
 w=row.get('worker',{});c=w.get('artifact_counts',{});fs=w.get('functions',[]);events=row.get('artifact_events',[])
 if type(w.get('allow_compile'))is not bool:return False
 if not isinstance(c,dict)or any(type(c.get(k,0))is not int or c.get(k,0)<0 for k in('attempts','hits','built','deferred','failed','critical','unavailable','compile_attempts')):return False
 n=c.get('attempts',0)
 if n<=0 or not isinstance(events,list)or len(events)!=n or sum(c.get(k,0)for k in('hits','built','deferred'))!=n:return False
 if w.get('allow_compile')is False and(c.get('built',0)or c.get('compile_attempts',0)):return False
 if (w.get('source_fallback')is not False or not isinstance(fs,list)or not 0<len(fs)<=6 or
     not isinstance(events,list)or not events or not isinstance(c,dict)or
     any(c.get(k,0)for k in('failed','critical','unavailable'))):return False
 def h(v):return isinstance(v,str)and re.fullmatch('[0-9a-f]{64}',v)
 if not all(isinstance(f,dict)and f.get('actual_route')=='local-metallib'and h(f.get('identity'))for f in fs):return False
 return all(isinstance(e,dict)and type(e.get('state'))is int and e['state']in(1,2,3)and (h(e.get('archive_sha256'))if e['state']in(1,2)else e.get('archive_sha256','')=='')and h(e.get('key'))and h(e.get('descriptor'))and h(e.get('primary'))and
    e.get('primary_route')==2 and ((e.get('fragment_route')==0 and e.get('fragment')=='')or(e.get('fragment_route')==2 and h(e.get('fragment'))))for e in events)

def local_preparation_ready(row,ready):
 try:return bool(ready(row))and local_inputs_ready(row)
 except (KeyError,TypeError,ValueError,AttributeError):return False

def strict_lookup_ready(row,ready):
 if not local_preparation_ready(row,ready):return False
 w=row['worker'];c=w['artifact_counts'];n=c.get('attempts',0)
 return (w.get('allow_compile')is False and type(n)is int and n>0 and
   all(type(c.get(k))is int for k in('hits','built','compile_attempts'))and c['hits']==n and c['built']==c['compile_attempts']==0 and
   len(row['artifact_events'])==n and all(e['state']==1 for e in row['artifact_events']))
