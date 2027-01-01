import httpx, time, json, os, statistics, subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
BASE='http://127.0.0.1:8001'
PW='LoadtestPass123!'
QA_DB='rag_assistant_qa_test'
# wait for server
for _ in range(20):
    try:
        r=httpx.get(BASE+'/api/health/ready',timeout=5)
        if r.status_code==200: break
    except: pass
    time.sleep(1)
print('ready', r.status_code)

# paced registration to satisfy "real signup API" and rate-limit constraint
created=0; failed=0; statuses={}
timings=[]
for i in range(1,101):
    email=f"loadtest_{i:03d}@example.com"
    # check if already exists by trying login
    lr=httpx.post(f"{BASE}/api/auth/login", json={"email":email,"password":PW}, timeout=30)
    if lr.status_code==200:
        created+=1; statuses['already']=statuses.get('already',0)+1
        continue
    t0=time.perf_counter()
    try:
        rr=httpx.post(f"{BASE}/api/auth/register", json={"email":email,"password":PW,"name":f"Load {i}"}, timeout=30)
        dt=(time.perf_counter()-t0)*1000
        timings.append(dt)
        statuses[rr.status_code]=statuses.get(rr.status_code,0)+1
        if rr.status_code==201:
            created+=1
        elif rr.status_code==429:
            # wait for window then retry once
            time.sleep(61)
            t0=time.perf_counter()
            rr2=httpx.post(f"{BASE}/api/auth/register", json={"email":email,"password":PW,"name":f"Load {i}"}, timeout=30)
            dt=(time.perf_counter()-t0)*1000
            timings.append(dt)
            statuses[f"retry_{rr2.status_code}"]=statuses.get(f"retry_{rr2.status_code}",0)+1
            if rr2.status_code==201: created+=1
            else: failed+=1; print('fail',i,rr2.status_code)
        else:
            failed+=1; print('fail',i,rr.status_code, rr.text[:120])
    except Exception as e:
        failed+=1; print('err',i,e)
    # pace to avoid 10/min ip limit
    time.sleep(7)

print('REGISTER_DONE', created, failed, statuses)
out={'created_or_existing':created,'failed':failed,'statuses':statuses,'n_timings':len(timings),'avg_ms':round(statistics.mean(timings),1) if timings else None,'p95_ms':round(sorted(timings)[int(0.95*len(timings))-1],1) if timings else None}
open(r'D:\personal-rag-assistant\qa_load_register.json','w').write(json.dumps(out,indent=2))
print(json.dumps(out))
