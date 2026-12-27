# All copies are additive. Never rename, sync, overwrite or remove media.
VIDEO_FOLDER='1Jxv5B8kDsgqyEU2vCo3i0E1v8DHXe4rS'
FAILURES=(OSError, ValueError, KeyError, TypeError, RuntimeError, sp.SubprocessError)
def stopped():
    return (S/'PAUSE').exists()

def local(r):
    for name in dict.fromkeys([r.get('safe_path','')]+r['paths']):
        if not name:continue
        p=Path(name)
        try:
            if p.is_relative_to(Path.home()) and p.resolve()==p and p.is_file() and p.stat().st_size==r['size'] and sha(p)==r['sha256']:
                return p
        except OSError:continue
    return None

def pending(r):
    return not r['drive_id'] or bool(r.get('drive_missing'))

def retry_later(r,lane,err):
    n=r.get(lane+'_attempts',0)+1
    r[lane+'_attempts']=n
    r[lane+'_after']=time.time()+min(6*3600,300*2**min(7,n))
    r[lane+'_error']=str(err)[:200]
    r['phase']=lane.upper()+' retry pending'
    event(r,'retry',provider=lane,reason=r[lane+'_error'],next_attempt=r[lane+'_after'])
    save()

def reset_error(r,lane):
    r[lane+'_attempts']=0
    r[lane+'_after']=0
    r[lane+'_error']=''

def match(r,m):
    return (bool(m.get('ID')) and m.get('Size')==r['size'] and
        m.get('Hashes',{}).get('sha256')==r['sha256'])

def confirm(r,m,parent):
    if not match(r,m):raise ValueError('Drive ID, size or SHA-256 missing or different')
    if r['drive_id'] and r['drive_id']!=m['ID']:
        r.setdefault('previous_drive_ids',[]).append(r['drive_id'])
        r['drive_id']=''
    proof(r,'drive_id',m['ID'],'Drive size and SHA-256 match')
    r.update(drive_parent=parent,drive_checked=now(),drive_missing=False,phase='Drive verified')
    reset_error(r,'drive')
    r['error']=''
    save()

def listing(parent):
    return json.loads(cli('lsjson','gdrive:','--files-only','--drive-skip-shortcuts','--hash-type','sha256',timeout=120,folder=parent))

def reconcile_folder(parent):
    files=listing(parent)
    byhash={x.get('Hashes',{}).get('sha256'):x for x in files}
    byid={x['ID']:x for x in files if x.get('ID')}
    for r in records.values():
        if r.get('drive_parent')==parent and r['drive_id']:
            m=byid.get(r['drive_id'],{})
            if match(r,m):
                r['drive_checked']=now()
                if r.get('drive_missing'):confirm(r,m,parent)
            elif not r.get('drive_missing'):
                r['drive_missing']=True
                r['drive_error']='Missing or changed at last verified location. Check for a move.'
                event(r,'Drive audit alert',previous=r['drive_id'])
        if pending(r) and match(r,byhash.get(r['sha256'],{})):
            confirm(r,byhash[r['sha256']],parent)
    save()

def scan():
    checks=read(S/'drive-checks.json',{})
    parents={r.get('drive_parent') for r in records.values()}-{None,''}
    parents.update([VIDEO_FOLDER,FOLDER])
    for parent in sorted(parents,key=lambda k:checks.get(k,{}).get('success',0)):
        if stopped():return
        row=checks.get(parent,{})
        interval=1800 if parent in [VIDEO_FOLDER,FOLDER] and any(pending(r) for r in records.values()) else 86400
        if row.get('success',0)+interval>time.time() or row.get('retry',0)>time.time():continue
        try:
            reconcile_folder(parent)
            checks[parent]={'success':time.time()}
        except FAILURES as err:
            checks[parent]={**row,'retry':time.time()+1800,'issue':str(err)[:150]}
            atomic(S/'drive-checks.json',json.dumps(checks))
            break
        atomic(S/'drive-checks.json',json.dumps(checks))
        if sum(time.time()-v.get('success',0)<180 for v in checks.values())>=3:break

def migrate(r):
    if stopped():raise ValueError('Paused')
    if not pending(r):return
    src=remote(r['s3']) if r['s3'] and not r.get('audit_alert') else local(r)
    if not src:raise ValueError('No matching source. Inspect original path, Drive ID and S3.')
    name=Path(r['name'])
    dest='gdrive:'+name.stem[:80]+' ['+r['sha256']+']'+name.suffix
    if r.get('drive_missing'):dest='gdrive:Recovered-'+r['drive_id'][:12]+'-'+r['sha256']+name.suffix
    r['phase']='Uploading to Drive'
    event(r,'Drive transfer started',destination=dest)
    publish('Copying to Drive · '+r['name'])
    cli('copyto',str(src),dest,'--immutable','--checksum','--drive-chunk-size','32M',timeout=14400)
    meta=json.loads(cli('lsjson',dest,'--stat','--hash-type','sha256',timeout=180))
    confirm(r,meta,FOLDER)
    publish('Verified Drive copy · '+r['name'])

def transfer(r):
    if stopped() or r['s3']:return
    src=local(r)
    if not src:raise ValueError('No matching local source')
    target=next_key(r)
    r['phase']='Uploading to S3'
    event(r,'sending',destination=target)
    publish('Backing up to S3 · '+r['name'])
    upload(src,target)
    publish('Reading back S3 · '+r['name'])
    readback(target,r['sha256'],r['size'])
    proof(r,'s3',target,'Full S3 readback and SHA-256 match')
    reset_error(r,'s3')
    save()

def running(pid,needle):
    return needle in sp.run(['/bin/ps','-p',str(pid),'-o','command='],capture_output=True,text=True,timeout=10,check=False).stdout

def drive_queue():
    old=running(39494,'DriveVideoUpload-8w35vszv')
    rescue=running(54365,'python3')
    eligible=[r for r in records.values() if pending(r) and r.get('drive_after',0)<=time.time()
              and not (old and r['batch']=='Video batch' and not r['name'].endswith('(revised 04-00).mp4'))
              and not (rescue and r.get('safe_path') and 'Safety copies/' in r['safe_path'])]
    # Never cap the number of attempts. Give other records a turn during backoff.
    eligible.sort(key=lambda r:(not r['removed'],r.get('drive_attempts',0),r['size']))
    for r in eligible[:2]:
        if stopped():return
        try:migrate(r)
        except FAILURES as err:
            retry_later(r,'drive',err)
            if 'quota' in str(err).lower():return

def store_catalog():
    # Upload a version when coverage or recorded notes change, and at least once daily.
    current=read(S/'drive-receipt.json',{})
    signature=hashlib.sha256(json.dumps([(k,r['drive_id'],r['s3'],r['note'],r.get('drive_missing')) for k,r in records.items()],sort_keys=True).encode()).hexdigest()
    if current.get('signature')==signature and time.time()-current.get('time',0)<86400:return
    p=S/'receipt.json.gz'
    digest=sha(p)
    if not (S/'last-receipt').read_text().endswith('/'+digest+'.json.gz'):raise ValueError('S3 catalog verification pending')
    dest='gdrive:Recovery catalog '+digest+'.json.gz'
    cli('copyto',str(p),dest,'--immutable','--checksum',timeout=180)
    m=json.loads(cli('lsjson',dest,'--stat','--hash-type','sha256',timeout=120))
    if not match({'size':p.stat().st_size,'sha256':digest},m):raise ValueError('Drive catalog verification failed')
    data=dict(time=time.time(),checked=now(),signature=signature,sha256=digest,id=m['ID'])
    atomic(S/'drive-receipt.json',json.dumps(data))
    atomic(OUT/'Drive recovery.json',json.dumps(data,indent=2))

def cycle():
    ingest()
    if stopped():publish('Transfers paused. Automatic removal disabled.');return
    alerts={}
    for p in S.glob('rescue-*.json'):
        h=p.stem[7:]
        if h in records and pending(records[h]):confirm(records[h],read(p),FOLDER)
    publish('Checking Google Drive')
    try:audit()
    except FAILURES as err:alerts['S3 audit']=str(err)[:160]
    scan()
    drive_queue()
    if stopped():publish('Paused');return
    ingest()
    old=running(45307,'s3.py')
    queue=[r for r in records.values() if not r['s3'] and (r.get('enabled') or (r['batch']=='Video batch' and not old and not r['removed'])) and r.get('s3_after',0)<=time.time()]
    for r in sorted(queue,key=lambda r:(not pending(r),r['size']))[:1]:
        if stopped():break
        try:transfer(r)
        except FAILURES as err:retry_later(r,'s3',err)
    if not stopped():
        try:
            snapshot()
            store_catalog()
        except FAILURES as err:alerts['Catalog replication']=str(err)[:180]
    atomic(OUT/'Health.json',json.dumps(dict(checked=now(),alerts=alerts,folders=read(S/'drive-checks.json',{}),pending=sum(pending(r) for r in records.values())),indent=2))
    publish('Paused' if stopped() else (' · '.join(alerts)+' needs retry' if alerts else 'Waiting for next check'))
