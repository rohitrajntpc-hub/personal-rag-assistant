import httpx, json, time, os, statistics, subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
BASE='http://127.0.0.1:8001'
PW='LoadtestPass123!'
QA_DB='rag_assistant_qa_test'
USERS=100
CONC_STEPS=[10,25,50,100]

def status_summary(statuses):
    # Group raw status_code counts into 2xx/4xx/429/5xx + total requests.
    grouped={'2xx':0,'4xx':0,'429':0,'5xx':0,'other':0}
    total=0
    for k,v in statuses.items():
        v=int(v)
        total+=v
        if str(k)=='429' or (isinstance(k,int) and k==429):
            grouped['429']+=v
        elif str(k).isdigit():
            code=int(k)
            if 200<=code<300: grouped['2xx']+=v
            elif 400<=code<500: grouped['4xx']+=v
            elif 500<=code<600: grouped['5xx']+=v
            else: grouped['other']+=v
        else:
            grouped['other']+=v
    return {'total_requests':total, **grouped, 'status_counts':statuses}

for _ in range(30):
    try:
        r=httpx.get(BASE+'/api/health/ready',timeout=5)
        if r.status_code==200: break
    except: time.sleep(1)
print('ready')

# login tokens
tokens={}
def login_one(i):
    email=f"loadtest_{i:03d}@example.com"
    try:
        r=httpx.post(f"{BASE}/api/auth/login", json={"email":email,"password":PW}, timeout=30)
        if r.status_code==200: return i, r.json().get('access_token'), r.status_code
        return i,None,r.status_code
    except Exception as e:
        return i,None,'exc'
with ThreadPoolExecutor(max_workers=20) as ex:
    for fut in as_completed([ex.submit(login_one,i) for i in range(1,USERS+1)]):
        i,tok,st=fut.result()
        if tok: tokens[i]=tok
print('tokens',len(tokens))

def user_flow(i, token):
    h={"Authorization":f"Bearer {token}"}
    timings=[]; errors=0; ops=0; status_counts={}
    with httpx.Client(timeout=30) as c:
        for method, path, kwargs in [
            ('GET','/api/users/me',{}),
            ('GET','/api/documents',{'params':{'page':1,'page_size':10}}),
            ('GET','/api/search',{'params':{'q':'Apollo owner','mode':'hybrid','limit':5}}),
            ('GET','/api/conversations',{}),
            ('GET','/api/stats/overview',{}),
            ('GET','/api/memories',{}),
        ]:
            t0=time.perf_counter()
            try:
                r=c.request(method, BASE+path, headers=h, **kwargs)
                dt=(time.perf_counter()-t0)*1000
                timings.append(dt); ops+=1
                status_counts[r.status_code]=status_counts.get(r.status_code,0)+1
                if r.status_code>=500: errors+=1
            except Exception:
                dt=(time.perf_counter()-t0)*1000
                timings.append(dt); ops+=1; errors+=1
                status_counts['exc']=status_counts.get('exc',0)+1
    return {'ops':ops,'errors':errors,'timings':timings,'status_counts':status_counts}

results={'config':{'db':'rag_assistant_qa_test','redis_db':'15','base':BASE,'rate_limit_disabled_in_test_server':True,'notes':'Real signup API used. Rate-limited registration run reported separately (10/min per IP). This load run used QA-only server override (no app code change) to measure app/DB behavior under concurrency.'}}

for conc in CONC_STEPS:
    print(f'==CONC {conc}==')
    sel=list(tokens.items())[:conc]
    all_timings=[]; total_ops=0; total_err=0; statuses={}
    t0=time.perf_counter()
    with ThreadPoolExecutor(max_workers=conc) as ex:
        futs=[ex.submit(user_flow,i,tok) for i,tok in sel]
        for fut in as_completed(futs):
            res=fut.result(); total_ops+=res['ops']; total_err+=res['errors']; all_timings.extend(res['timings'])
            for k,v in res['status_counts'].items(): statuses[str(k)]=statuses.get(str(k),0)+v
    dur=time.perf_counter()-t0
    all_timings.sort()
    p95=all_timings[int(0.95*len(all_timings))-1] if all_timings else 0
    p99=all_timings[min(int(0.99*len(all_timings)), len(all_timings)-1)] if all_timings else 0
    step={'concurrency':conc,'duration_s':round(dur,2),'ops':total_ops,'errors':total_err,'error_rate_pct':round((total_err/total_ops*100),2) if total_ops else None,'rps':round(total_ops/dur,2) if dur>0 else None,'avg_ms':round(statistics.mean(all_timings),1) if all_timings else None,'p95_ms':round(p95,1),'p99_ms':round(p99,1),'max_ms':round(max(all_timings),1) if all_timings else None,'status_counts':statuses}
    step.update(status_summary(statuses))
    results[f'conc_{conc}']=step
    print(json.dumps(step))

# mixed small upload + search at conc 25
print('==MIXED WRITE 25==')
sample_path=r'D:\personal-rag-assistant\uploads\qa_manual\load_sample.txt'
sel=list(tokens.items())[:25]
all_timings=[]; total_ops=0; total_err=0; statuses={}
def mixed(i,token):
    h={"Authorization":f"Bearer {token}"}
    timings=[]; errors=0; ops=0; sc={}
    with httpx.Client(timeout=60) as c:
        try:
            with open(sample_path,'rb') as fh:
                t0=time.perf_counter(); r=c.post(f"{BASE}/api/documents/upload", headers=h, files={'file':(f'load_{i}.txt', fh, 'text/plain')}, data={}); dt=(time.perf_counter()-t0)*1000
            timings.append(dt); ops+=1; sc[r.status_code]=sc.get(r.status_code,0)+1
            if r.status_code>=500: errors+=1
        except Exception:
            errors+=1; ops+=1; sc['exc']=sc.get('exc',0)+1
        for path,kwargs in [('/api/documents',{'params':{'page':1,'page_size':10}}),('/api/search',{'params':{'q':'Neha Verma','mode':'keyword','limit':5}})]:
            try:
                t0=time.perf_counter(); r=c.get(BASE+path, headers=h, **kwargs); dt=(time.perf_counter()-t0)*1000
                timings.append(dt); ops+=1; sc[r.status_code]=sc.get(r.status_code,0)+1
                if r.status_code>=500: errors+=1
            except Exception:
                errors+=1; ops+=1; sc['exc']=sc.get('exc',0)+1
    return {'ops':ops,'errors':errors,'timings':timings,'status_counts':sc}
t0=time.perf_counter()
with ThreadPoolExecutor(max_workers=25) as ex:
    for fut in as_completed([ex.submit(mixed,i,tok) for i,tok in sel]):
        res=fut.result(); total_ops+=res['ops']; total_err+=res['errors']; all_timings.extend(res['timings'])
        for k,v in res['status_counts'].items(): statuses[str(k)]=statuses.get(str(k),0)+v
all_timings.sort(); dur=time.perf_counter()-t0
results['mixed_write_25']={'concurrency':25,'duration_s':round(dur,2),'ops':total_ops,'errors':total_err,'error_rate_pct':round((total_err/total_ops*100),2) if total_ops else None,'rps':round(total_ops/dur,2) if dur>0 else None,'avg_ms':round(statistics.mean(all_timings),1) if all_timings else None,'p95_ms':round(all_timings[int(0.95*len(all_timings))-1],1) if all_timings else None,'p99_ms':round(all_timings[min(int(0.99*len(all_timings)),len(all_timings)-1)],1) if all_timings else None,'max_ms':round(max(all_timings),1) if all_timings else None,'status_counts':statuses}
results['mixed_write_25'].update(status_summary(statuses))
print(json.dumps(results['mixed_write_25']))

# integrity
print('==INTEGRITY==')
def psql(q):
    r=subprocess.run(['docker','exec','rag-postgres','psql','-U','rag','-d',QA_DB,'-Atc',q],capture_output=True,text=True)
    return r.stdout.strip()
integrity={}
integrity['loadtest_users']=psql("select count(*) from users where email like 'loadtest_%@example.com'")
integrity['duplicate_emails']=psql("select email,count(*) from users group by email having count(*)>1") or 'none'
integrity['orphan_chunks']=psql("select count(*) from document_chunks c left join documents d on d.id=c.document_id where d.id is null")
integrity['orphan_embeddings']=psql("select count(*) from embeddings e left join document_chunks c on c.id=e.chunk_id where c.id is null")
integrity['orphan_messages']=psql("select count(*) from messages m left join conversations c on c.id=m.conversation_id where c.id is null")
integrity['total_documents']=psql("select count(*) from documents")
integrity['total_messages']=psql("select count(*) from messages")
results['integrity']=integrity
print(json.dumps(integrity))
results['db_size']=psql("select pg_size_pretty(pg_database_size('rag_assistant_qa_test'))")
open(r'D:\personal-rag-assistant\qa_load_results.json','w',encoding='utf-8').write(json.dumps(results,ensure_ascii=False,indent=2))
print('SAVED')
