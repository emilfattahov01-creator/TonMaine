import os, json, time, math, hmac, hashlib, secrets, threading, random, urllib.request, urllib.parse, urllib.error
from datetime import datetime, date
from urllib.parse import parse_qsl
from fastapi import FastAPI, HTTPException, Request, Header
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE=os.path.dirname(__file__); DB=os.getenv('DB_PATH', os.path.join(BASE,'users_gram.json'))
BOT_TOKEN=os.getenv('BOT_TOKEN','')
TELEGRAM_WEBHOOK_SECRET=os.getenv('TELEGRAM_WEBHOOK_SECRET','')
TON_TESTNET_DEPOSIT_ADDRESS=os.getenv('TON_TESTNET_DEPOSIT_ADDRESS','').strip()
ADMIN_USERNAME=os.getenv('ADMIN_USERNAME','dwuzp').lower()
START_BALANCE=1.0; LOCK=threading.RLock()
SUPABASE_URL=os.getenv('SUPABASE_URL','').rstrip('/')
SUPABASE_KEY=os.getenv('SUPABASE_KEY','')
SUPABASE_TABLE=os.getenv('SUPABASE_TABLE','tonmaine_users')
GPUS={"gtx":("🟢 GTX",1,1),"rtx":("🔵 RTX",5,5.5),"pro":("🟣 PRO",20,23),"asic":("🟡 ASIC",100,120),"quantum":("🔴 QUANTUM",500,620),"fusion":("⚪ FUSION",2500,3200),"nebula":("🟤 NEBULA",10000,13400),"galaxy":("🌌 GALAXY",50000,70000)}
DEFAULT_CFG={"daily_bonus":.1,"income_day":.5,"upgrade_price":4.,"pay_fee":.05,"duel_fee":.05,"work_reward":.03,"work_cd_hours":4,"ref_bonus":.2,"boost_price":2.,"shield_price":1.,"vip_price":5.,"auto_price":50.,"ticket_price":.5,"clan_price":10.,"pay_limit":100.,"sell_shield":.5,"sell_title":2.,"oc_price":20.,"prize1":5.,"prize2":3.,"prize3":1.,"sprize1":20.,"sprize2":10.,"sprize3":5.,"raid_cd_min":30,"wk_prize":3.}

def load_db():
    try:
        with open(DB,encoding='utf-8') as f: d=json.load(f)
    except Exception: d={}
    if 'users' not in d: d={'users':d}
    for k,v in {'cfg':{},'promos':{},'clans':{},'market':{},'season':{'n':1},'season_titles':{},'lottery':{},'panel':{},'event':None,'raid':None,'tour':None,'market_n':0}.items(): d.setdefault(k,v)
    return d
DATA=load_db(); USERS=DATA['users']

# Supabase — общая база с Telegram-ботом. Ключ хранится только в переменных Render.
def supabase_request(method, params=None, payload=None):
    if not SUPABASE_URL or not SUPABASE_KEY:
        raise HTTPException(503, 'На Render не настроены SUPABASE_URL и SUPABASE_KEY')
    query = ('?' + urllib.parse.urlencode(params or {})) if params else ''
    url = f"{SUPABASE_URL}/rest/v1/{SUPABASE_TABLE}{query}"
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(url, data=body, method=method, headers={
        'apikey': SUPABASE_KEY,
        'Authorization': f'Bearer {SUPABASE_KEY}',
        'Content-Type': 'application/json',
        'Prefer': 'resolution=merge-duplicates,return=representation'
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            raw = response.read().decode('utf-8')
            return json.loads(raw) if raw else []
    except urllib.error.HTTPError as e:
        detail = e.read().decode('utf-8', errors='replace')[:500]
        raise HTTPException(502, f'Ошибка Supabase ({e.code}): {detail}')
    except Exception as e:
        raise HTTPException(502, f'Не удалось подключиться к Supabase: {str(e)[:200]}')

def supabase_load_user(uid):
    rows = supabase_request('GET', {'select':'telegram_id,user_data', 'telegram_id':f'eq.{uid}', 'limit':'1'})
    if not rows:
        return None
    data = rows[0].get('user_data')
    return data if isinstance(data, dict) else None

def supabase_save_user(uid, user):
    supabase_request('POST', {'on_conflict':'telegram_id'}, [{
        'telegram_id': str(uid),
        'user_data': user
    }])

META_ID='__tonmaine_meta__'
META_KEYS=('cfg','promos','clans','market','season','season_titles','lottery','panel','event','tour','raid','market_n')
def load_shared_meta():
    try:
        meta=supabase_load_user(META_ID)
        if isinstance(meta,dict):
            for key in META_KEYS:
                if key in meta: DATA[key]=meta[key]
    except Exception:
        pass
def save_shared_meta():
    if not SUPABASE_URL or not SUPABASE_KEY: return
    meta={k:DATA.get(k) for k in META_KEYS}
    supabase_save_user(META_ID,meta)

def load_all_users():
    if not SUPABASE_URL or not SUPABASE_KEY: return
    try:
        rows=supabase_request('GET',{'select':'telegram_id,user_data','limit':'1000'}) or []
        for row in rows:
            uid=str(row.get('telegram_id',''))
            value=row.get('user_data')
            if uid and uid!=META_ID and isinstance(value,dict): USERS[uid]=value
    except Exception:
        pass

load_shared_meta()

def load_current_user(tg):
    uid = str(tg['id'])
    remote = supabase_load_user(uid)
    if remote is not None:
        USERS[uid] = remote
    is_new = uid not in USERS
    u = user_defaults(uid, tg.get('first_name'), tg.get('username'))
    start_param=str(tg.get('start_param',''))
    if is_new and start_param.startswith('ref_'):
        ref_id=start_param[4:]
        if ref_id!=uid and player_by_id(ref_id): u['ref_by']=ref_id
    return u

def persist_current_user(u):
    # Локальная копия — резерв; основное сохранение — Supabase.
    supabase_save_user(u['id'], u)
    save()
def save():
    with LOCK:
        tmp=DB+'.tmp'
        with open(tmp,'w',encoding='utf-8') as f: json.dump(DATA,f,ensure_ascii=False)
        os.replace(tmp,DB)
        try: save_shared_meta()
        except Exception: pass
def cfg(k): return DATA.get('cfg',{}).get(k,DEFAULT_CFG.get(k,0))
def user_defaults(uid, name='', username=''):
    u=USERS.setdefault(str(uid),{'balance':START_BALANCE,'daily':0,'level':0,'collected':time.time()})
    defaults={'streak':0,'xp':0,'plvl':1,'boost_until':0,'shield':0,'vip':False,'work_at':0,'refs':0,'ref_by':None,'banned':False,'ach':[],'gpus':{},'wins':0,'games':0,'admin':False,'tasks':{'day':'','p':{},'done':[]},'oc':0,'auto':False,'earned':0.,'keys':0,'titles':[],'title':'','hist':[],'wk':{'id':'','p':{},'done':False},'pay_day':{'day':'','sent':0.},'clan':'','ref_paid':False,'raid_at':0}
    for k,v in defaults.items(): u.setdefault(k,v.copy() if isinstance(v,(dict,list)) else v)
    u['id']=str(uid); u['name']=name or u.get('name') or 'Игрок'; u['username']=(username or u.get('username') or '').lower()
    if u['username']==ADMIN_USERNAME:
        u['admin']=True
        if not u.get('admin_init'):
            u['balance']=max(float(u.get('balance',0)),100000.0); u['admin_init']=True
    return u
def log(u,s):
    u.setdefault('hist',[]).append(f"{datetime.now():%d.%m %H:%M} {s}"); u['hist']=u['hist'][-30:]
MAX_HOURS=24; OVERHEAT_H=12

def cards(u,k=None):
    if k=='gtx': return int(u.get('level',0))
    if k is not None: return int(u.get('gpus',{}).get(k,0))
    return int(u.get('level',0))+sum(int(v) for v in u.get('gpus',{}).values())
def price(k): return cfg('upgrade_price')*GPUS[k][1]
def farm_bonus(u): return min(.5,.02*(cards(u)//100))
def clan_bonus(u):
    c=DATA.get('clans',{}).get(u.get('clan'))
    return min(.2,.02*len(c.get('members',[]))) if c else 0.0
def income(u):
    base=cfg('income_day')*sum(cards(u,k)*GPUS[k][2] for k in GPUS)
    return base*(1+.1*u.get('oc',0))*(1+farm_bonus(u))*(1+clan_bonus(u))
def pending(u):
    now=time.time(); raw=max(0,now-u.get('collected',now))
    eff=raw if u.get('auto') else min(raw,MAX_HOURS*3600)
    if not u.get('auto'): eff=min(eff,OVERHEAT_H*3600)+.5*max(0,eff-OVERHEAT_H*3600)
    boosted=min(max(0,min(now,u.get('boost_until',0))-u.get('collected',now)),eff)
    return income(u)*(eff+boosted)/86400
def collect(u):
    amount=round(pending(u),8); u['balance']=round(u['balance']+amount,8); u['earned']=u.get('earned',0)+amount; u['collected']=time.time(); log(u,f'⛏ Сбор майнинга +{amount:.4f} GRAM'); return amount

def check_achievements(u):
    checks=[('win1',u.get('wins',0)>=1,.05),('win10',u.get('wins',0)>=10,.2),('games50',u.get('games',0)>=50,.3),('miner5',cards(u)>=5,.2),('rich100',u.get('balance',0)>=100,.5),('ref1',u.get('refs',0)>=1,.1)]
    for key,ok,reward in checks:
        if ok and key not in u.setdefault('ach',[]):
            u['ach'].append(key); u['balance']=round(u.get('balance',0)+reward,8); log(u,f'🏆 Достижение {key}: +{reward:g} GRAM')

def add_xp(u,n):
    u['xp']=u.get('xp',0)+n; level=int((u['xp']/20)**.5)+1
    if level>u.get('plvl',1):
        u['plvl']=level; reward=.05*level; u['balance']=round(u.get('balance',0)+reward,8); return reward
    return 0

def bump_progress(u,key,n=1):
    today=date.today().isoformat(); t=u.setdefault('tasks',{'day':'','p':{},'done':[]})
    if t.get('day')!=today: t.update({'day':today,'p':{},'done':[]})
    wkid=datetime.now().strftime('%G-%V'); wk=u.setdefault('wk',{'id':'','p':{},'done':False})
    if wk.get('id')!=wkid: wk.update({'id':wkid,'p':{},'done':False})
    weekly={'games':50,'collect':7,'cases':10}
    if key in weekly and not wk.get('done'):
        wk.setdefault('p',{})[key]=wk.setdefault('p',{}).get(key,0)+n
        if all(wk['p'].get(k,0)>=v for k,v in weekly.items()):
            wk['done']=True; u['balance']=round(u.get('balance',0)+cfg('wk_prize'),8); u['keys']=u.get('keys',0)+2
    tasks={'games':(5,.05),'cases':(2,.05),'collect':(1,.03),'work':(1,.03)}
    if key in tasks and key not in t.get('done',[]):
        goal,reward=tasks[key]; t.setdefault('p',{})[key]=t.setdefault('p',{}).get(key,0)+n
        if t['p'][key]>=goal:
            t.setdefault('done',[]).append(key); u['balance']=round(u.get('balance',0)+reward,8)
            if all(k in t['done'] for k in tasks): u['keys']=u.get('keys',0)+1
    check_achievements(u)

def manual_collect(u):
    got=collect(u); bonus=''
    if got>0:
        ev=DATA.get('event')
        if ev and ev.get('until',0)>time.time() and ev.get('mult',1)>1:
            extra=got*(float(ev['mult'])-1); u['balance']=round(u['balance']+extra,8); u['earned']=u.get('earned',0)+extra; bonus+=f' · ивент +{extra:.4f} GRAM'
        r=random.random()
        if r<.12:
            extra=got*.5; u['balance']=round(u['balance']+extra,8); u['earned']=u.get('earned',0)+extra; bonus+=' · скачок напряжения +50%'
        elif r<.18:
            loss=got*.2; u['balance']=round(max(0,u['balance']-loss),8); bonus+=' · поломка охлаждения −20%'
        if cards(u)>0: bump_progress(u,'collect')
        else: check_achievements(u)
    return got,bonus

def validate_init_data(raw):
    if not BOT_TOKEN: raise HTTPException(503,'На сервере не задан BOT_TOKEN')
    try: pairs=dict(parse_qsl(raw,keep_blank_values=True)); their=pairs.pop('hash')
    except Exception: raise HTTPException(401,'Некорректные данные Telegram')
    check='\n'.join(f'{k}={v}' for k,v in sorted(pairs.items()))
    secret=hmac.new(b'WebAppData',BOT_TOKEN.encode(),hashlib.sha256).digest()
    ours=hmac.new(secret,check.encode(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(ours,their): raise HTTPException(401,'Проверка Telegram не пройдена')
    try:
        auth_date = int(pairs.get('auth_date','0'))
        tg_user = json.loads(pairs['user'])
    except Exception:
        raise HTTPException(401,'Некорректные данные авторизации Telegram')
    if auth_date <= 0 or time.time()-auth_date > 86400 or auth_date-time.time() > 60:
        raise HTTPException(401,'Сессия Telegram устарела')
    if not isinstance(tg_user, dict) or not tg_user.get('id'):
        raise HTTPException(401,'Не найден Telegram ID')
    tg_user['start_param']=pairs.get('start_param','')
    return tg_user
app=FastAPI(title='TonMaine Mini App')
app.mount('/static',StaticFiles(directory=os.path.join(BASE,'static')),name='static')
@app.get('/')
def home(): return FileResponse(os.path.join(BASE,'static','index.html'))
@app.get('/api/me')
async def me(x_telegram_init_data:str=Header(default='')):
    tg = validate_init_data(x_telegram_init_data)
    u = load_current_user(tg)
    if u.get('banned'): raise HTTPException(403,'Аккаунт ограничен')
    persist_current_user(u)
    return snapshot(u)
def safe_active_games(u):
    out={}
    if u.get('bj'):
        g=u['bj']; out['bj']={'bet':g['bet'],'p':list(g['p']),'dealer_visible':g['d'][0] if g.get('d') else None}
    if u.get('mines'):
        g=u['mines']; out['mines']={'bet':g['bet'],'open':list(g.get('open',[]))}
    if u.get('tower'):
        g=u['tower']; out['tower']={'bet':g['bet'],'lvl':g['lvl']}
    if u.get('rocket'):
        g=u['rocket']; out['rocket']={'bet':g['bet'],'started':g.get('started',0)}
    return out

def snapshot(u):
    return {'id':u['id'],'name':u['name'],'username':u.get('username',''),'balance':round(u['balance'],6),'pending':round(pending(u),6),'income_day':round(income(u),6),'level':u.get('level',0),'cards':u.get('gpus',{}),'streak':u.get('streak',0),'keys':u.get('keys',0),'shield':u.get('shield',0),'vip':u.get('vip',False),'auto':u.get('auto',False),'xp':u.get('xp',0),'rank':rank(u),'clan':u.get('clan',''),'earned':u.get('earned',0),'history':u.get('hist',[])[-10:],'admin':bool(u.get('admin')),'oc':u.get('oc',0),'games':u.get('games',0),'level':u.get('level',0),'wins':u.get('wins',0),'plvl':u.get('plvl',1),'titles':u.get('titles',[]),'title':u.get('title',''),'ach':u.get('ach',[]),'tasks':u.get('tasks',{}),'wk':u.get('wk',{}),'refs':u.get('refs',0),'ref_by':u.get('ref_by'),'boost_until':u.get('boost_until',0),'work_at':u.get('work_at',0),'banned':u.get('banned',False),'active_games':safe_active_games(u),'pay_day':u.get('pay_day',{}),'raid_at':u.get('raid_at',0),'wk':u.get('wk',{}),'daily':u.get('daily',0)}
def rank(u):
    e=u.get('earned',0); names=[(0,'🌱 Новичок'),(100,'⛏ Майнер'),(1000,'🔧 Профи'),(10000,'💼 Магнат'),(100000,'🏆 Легенда')]
    return next((n for t,n in reversed(names) if e>=t),names[0][1])
class Action(BaseModel): action:str; data:dict={}
@app.post('/api/action')
async def action(body:Action,x_telegram_init_data:str=Header(default='')):
    tg = validate_init_data(x_telegram_init_data)
    u = load_current_user(tg)
    if u.get('banned'): raise HTTPException(403,'Аккаунт ограничен')
    a,d=body.action,body.data; msg='Готово'; extra={}
    with LOCK:
        bal=lambda:float(u.get('balance',0))
        def spend(x):
            if x<0 or bal()+1e-9<x: raise HTTPException(400,'Недостаточно 💎')
            u['balance']=round(bal()-x,8)
        if a=='collect':
            x,note=manual_collect(u); msg=f'Собрано {x:.4f} GRAM{note}'
        elif a=='daily':
            now=time.time(); last=float(u.get('daily',0) or 0)
            if last and now-last<86400: raise HTTPException(400,'Ежедневный бонус ещё недоступен')
            u['streak']=u.get('streak',0)+1 if last and now-last<=172800 else 1
            x=round(cfg('daily_bonus')+min(u['streak'],7)*.02+(.05 if u.get('vip') else 0),8)
            u['balance']=round(bal()+x,8); u['daily']=now
            if u['streak']%7==0: u['keys']=u.get('keys',0)+1
            check_achievements(u)
            log(u,f'🎁 Бонус +{x:.4f} GRAM'); msg=f'+{x:g} GRAM · серия {u["streak"]} дн.'
        elif a=='work':
            cd=cfg('work_cd_hours')*3600
            if time.time()-u.get('work_at',0)<cd: raise HTTPException(400,'Работа пока недоступна')
            aa,bb=random.randint(10,60),random.randint(10,60)
            if random.random()<.5: answer=aa+bb; question=f'{aa} + {bb}'
            else: answer=aa-bb; question=f'{aa} - {bb}'
            opts={answer}
            while len(opts)<4: opts.add(answer+random.choice([-1,1])*random.randint(1,9))
            options=list(opts); random.shuffle(options); u['work_q']=answer; u['work_at']=time.time()
            msg=f'Решите пример: {question}'; extra['work']={'question':question,'options':options}
        elif a=='work_answer':
            if 'work_q' not in u: raise HTTPException(400,'Сначала начните работу')
            answer=int(d.get('answer',-999)); right=int(u.pop('work_q'))
            if answer!=right: msg=f'Неверно. Правильный ответ: {right}'
            else:
                x=round(cfg('work_reward')*random.uniform(.7,1.3),4); u['balance']=round(bal()+x,8); bump_progress(u,'work'); log(u,f'💼 Работа +{x:.4f} GRAM'); msg=f'Верно! +{x:g} GRAM'
        elif a=='gpu':
            k=d.get('key'); n=max(1,min(10,int(d.get('count',1))))
            if k not in GPUS: raise HTTPException(400,'Неизвестная видеокарта')
            cost=price(k)*n; spend(cost); collect(u)
            if k=='gtx': u['level']=u.get('level',0)+n
            else: u.setdefault('gpus',{})[k]=cards(u,k)+n
            log(u,f'🖥 Куплено {GPUS[k][0]} x{n}'); check_achievements(u); msg=f'Куплено: {GPUS[k][0]} x{n}'
        elif a=='boost': collect(u); spend(cfg('boost_price')); u['boost_until']=max(time.time(),u.get('boost_until',0))+86400; log(u,'⚡ Бустер x2'); msg='Бустер активирован на 24 часа'
        elif a=='shield': spend(cfg('shield_price')); u['shield']=u.get('shield',0)+1; log(u,'🛡 Куплена защита'); msg='Защита куплена'
        elif a=='vip':
            if u.get('vip'): raise HTTPException(400,'VIP уже активен')
            spend(cfg('vip_price')); u['vip']=True; log(u,'👑 VIP активирован'); msg='VIP активирован'
        elif a=='auto':
            if u.get('auto'): raise HTTPException(400,'Автосбор уже куплен')
            collect(u); spend(cfg('auto_price')); u['auto']=True; log(u,'🤖 Автосбор активирован'); msg='Автосбор активирован'
        elif a=='case':
            raise HTTPException(403,'Кейсы с платным случайным выигрышем отключены')
            kind=d.get('kind','bronze'); costs={'bronze':.1,'silver':.5,'gold':2.0}
            if kind not in costs: raise HTTPException(400,'Неизвестный кейс')
            cost=costs[kind]; spend(cost); mult=random.choices([0,.5,1,2,5],[30,30,20,15,5])[0]
            reward=round(cost*mult,4); u['balance']=round(bal()+reward,8); bump_progress(u,'cases'); add_xp(u,1)
            msg=f'{kind}: множитель x{mult:g}, выплата {reward:g} GRAM'
            log(u,f'кейс {kind}: {reward-cost:+.4f} GRAM')
        elif a=='rare_case':
            raise HTTPException(403,'Случайные денежные награды отключены')
            if u.get('keys',0)<1: raise HTTPException(400,'Нужен ключ редкого кейса')
            u['keys']-=1; prizes=[(35,'gem',3),(15,'gem',10),(4,'gem',40),(18,'shield',1),(6,'shield',3),(12,'boost',1),(10,'title',0)]
            _,typ,val=random.choices(prizes,[x[0] for x in prizes])[0]
            if typ=='gem': u['balance']=round(bal()+val,8); msg=f'Редкий кейс: +{val} GRAM'
            elif typ=='shield': u['shield']=u.get('shield',0)+val; msg=f'Редкий кейс: защита x{val}'
            elif typ=='boost': collect(u); u['boost_until']=max(time.time(),u.get('boost_until',0))+86400; msg='Редкий кейс: бустер x2 на 24 часа'
            else:
                free=[k for k in ('fire','dragon','unicorn','diamond','king') if k not in u.get('titles',[])]
                if free: key=random.choice(free); u.setdefault('titles',[]).append(key); msg=f'Редкий кейс: титул {key}'
                else: u['balance']=round(bal()+5,8); msg='Все титулы собраны: +5 GRAM'
            bump_progress(u,'cases'); add_xp(u,1)
        elif a=='upgrade':
            if u.get('oc',0)>=10: raise HTTPException(400,'Достигнут максимальный разгон')
            cost=cfg('oc_price')*(2**u.get('oc',0)); collect(u); spend(cost); u['oc']=u.get('oc',0)+1; log(u,'🔧 Разгон майнинга'); msg=f"Разгон {u['oc']}/10"
        elif a=='ticket':
            raise HTTPException(403,'Покупка лотерейных билетов отключена в Mini App')
        elif a=='mission_start':
            import secrets
            mission_bank=[
              {'id':'m7','reward':7,'q':'Сколько будет 9 × 7?','opts':['56','63','72','79'],'ans':1,'level':'Лёгкое'},
              {'id':'m15','reward':15,'q':'Какая планета имеет кольца, наиболее заметные с Земли?','opts':['Марс','Сатурн','Меркурий','Венера'],'ans':1,'level':'Лёгкое'},
              {'id':'m30','reward':30,'q':'Какое число простое?','opts':['21','27','29','33'],'ans':2,'level':'Среднее'},
              {'id':'m75','reward':75,'q':'Сколько градусов в сумме углов треугольника на плоскости?','opts':['90°','180°','270°','360°'],'ans':1,'level':'Среднее'},
              {'id':'m150','reward':150,'q':'Какой протокол обычно используется для защищённого веб-соединения?','opts':['FTP','HTTP','HTTPS','SMTP'],'ans':2,'level':'Сложное'},
              {'id':'m300','reward':300,'q':'Чему равна двоичная запись числа 13?','opts':['1011','1101','1110','1001'],'ans':1,'level':'Сложное'},
              {'id':'m500','reward':500,'q':'Какое из этих чисел делится на 7 без остатка?','opts':['437','441','445','451'],'ans':1,'level':'Эпическое'},
              {'id':'m1000','reward':1000,'q':'Если 3 машины делают 3 детали за 3 минуты, за сколько минут 100 машин сделают 100 деталей при одинаковой скорости?','opts':['1 минуту','3 минуты','33 минуты','100 минут'],'ans':1,'level':'Легендарное'}
            ]
            day=time.strftime('%Y-%m-%d',time.gmtime())
            done=u.setdefault('missions_done',{})
            if done.get(day,[]):
                available=[m for m in mission_bank if m['id'] not in done[day]]
            else: available=mission_bank
            if not available: raise HTTPException(400,'Все задания на сегодня выполнены. Возвращайтесь завтра!')
            # Не выдаём уже выполненные задания повторно в этот день.
            m=random.choice(available)
            u['mission_active']={'id':m['id'],'reward':m['reward'],'q':m['q'],'options':m['opts'],'correct':m['ans'],'created':time.time(),'nonce':secrets.token_hex(12),'level':m['level']}
            extra['mission']={'question':m['q'],'options':m['opts'],'nonce':u['mission_active']['nonce'],'reward':m['reward'],'level':m['level']}
            msg=f"Задание {m['level'].lower()} сложности. Награда: {m['reward']} TMA💎"
        elif a=='mission_answer':
            m=u.get('mission_active')
            if not m or time.time()-float(m.get('created',0))>600:
                u.pop('mission_active',None); raise HTTPException(400,'Задание устарело. Начните заново.')
            if not secrets.compare_digest(str(d.get('nonce','')),str(m.get('nonce',''))): raise HTTPException(400,'Неверный запрос. Начните заново.')
            try: answer=int(d.get('answer',-1))
            except Exception: answer=-1
            u.pop('mission_active',None)
            if answer==int(m['correct']):
                day=time.strftime('%Y-%m-%d',time.gmtime()); done=u.setdefault('missions_done',{}); done.setdefault(day,[])
                if m['id'] in done[day]: raise HTTPException(400,'Это задание уже выполнено сегодня')
                done[day].append(m['id']); reward=float(m['reward'])
                u['balance']=round(bal()+reward,8); u['earned']=float(u.get('earned',0))+reward
                add_xp(u,10 if reward>=300 else 3); log(u,f"🎯 Задание {m['level']}: +{reward:g} TMA💎")
                msg=f"Верно! +{reward:g} TMA💎"
            else:
                add_xp(u,1); msg='Неверный ответ. Баланс не изменился. Попробуйте другое задание.'
        elif a=='quiz_start':
            import secrets
            bank={
              'general': [('Какая планета известна как Красная планета?',['Марс','Венера','Юпитер','Меркурий'],0),('Сколько будет 12 × 8?',['86','96','108','ંત'],1),('Какой океан самый большой?',['Атлантический','Индийский','Тихий','Северный Ледовитый'],2)],
              'geography': [('Столица Японии?',['Пекин','Токио','Сеул','Бангкок'],1),('На каком материке находится Египет?',['Африка','Европа','Австралия','Южная Америка'],0),('Какая страна похожа на сапог на карте?',['Греция','Италия','Норвегия','Чили'],1)],
              'roblox': [('Как называется платформа с пользовательскими играми?',['Roblox','Steam','Unity Store','Twitch'],0),('Что такое obby в Roblox?',['Обби-полоса препятствий','Валюта','Аватар','Чат'],0),('Как называется валюта Roblox?',['V-Bucks','Robux','Minecoins','Stars'],1)],
              'it': [('Что означает HTML?',['Язык разметки','Антивирус','База данных','Процессор'],0),('Что хранит переменная в программе?',['Значение','Только картинки','Интернет','Питание'],0),('Какой тип данных обычно хранит true/false?',['String','Boolean','Float','Array'],1)],
              'space': [('Какая звезда ближе всего к Земле?',['Сириус','Солнце','Полярная','Вега'],1),('Сколько планет в Солнечной системе?',['7','8','9','10'],1),('Как называется наша галактика?',['Андромеда','Млечный Путь','Сомбреро','Орион'],1)],
              'riddles': [('Что становится мокрее, пока сушит?',['Полотенце','Песок','Солнце','Мыло'],0),('У чего есть клавиши, но нет замков?',['Пианино','Дверь','Сейф','Замок'],0),('Что можно увидеть с закрытыми глазами?',['Сон','Книгу','Экран','Дорогу'],0)]
            }
            topic=str(d.get('topic','general'))
            if topic not in bank: raise HTTPException(400,'Неизвестная категория')
            q=random.choice(bank[topic]); u['quiz_active']={'topic':topic,'q':q[0],'options':q[1],'correct':q[2],'created':time.time(),'nonce':secrets.token_hex(8)}
            msg='Вопрос готов'; extra['quiz']={'question':q[0],'options':q[1],'nonce':u['quiz_active']['nonce']}
        elif a=='quiz_answer':
            q=u.get('quiz_active')
            if not q or time.time()-float(q.get('created',0))>300: u.pop('quiz_active',None); raise HTTPException(400,'Вопрос устарел. Начните заново.')
            if str(d.get('nonce',''))!=q.get('nonce'): raise HTTPException(400,'Неверный запрос. Начните заново.')
            try: answer=int(d.get('answer',-1))
            except Exception: answer=-1
            u.pop('quiz_active',None); u['games']=u.get('games',0)+1
            day=time.strftime('%Y-%m-%d',time.gmtime()); earned=u.setdefault('quiz_earned',{})
            if answer==int(q['correct']):
                today=float(earned.get(day,0)); reward=0.01 if today<0.10 else 0.0
                if reward:
                    u['balance']=round(bal()+reward,8); earned[day]=round(today+reward,8); u['earned']=float(u.get('earned',0))+reward
                    add_xp(u,2); log(u,f'🧠 Викторина +{reward:.2f} TMA')
                    msg=f'Правильно! +{reward:.2f} TMA💎'
                else:
                    add_xp(u,1); msg='Правильно! Дневной лимит наград достигнут. +1 XP'
            else:
                add_xp(u,1); msg='Неверно. Баланс не изменился. Правильный ответ: '+str(q['options'][int(q['correct'])])
        elif a=='game':
            # Мини-игры без ставок и денежных проигрышей: только развлекательный результат.
            game=d.get('game','coin'); outcomes={'coin':['Орёл 🦅','Решка 🪙'],'dice':[f'Выпало {random.randint(1,6)} 🎲'],'rps':['Камень 🪨','Ножницы ✂️','Бумага 📄'],'slots':['🍒 🍋 🍇','💎 💎 ⭐','🍀 🍀 🍀'],'darts':['Попадание в центр 🎯','Попал в сектор 20','Попал в сектор 10'],'basket':['Точное попадание 🏀','Мяч коснулся кольца','Бросок мимо кольца'],'rocket':['Ракета поднялась на 120 м 🚀','Ракета поднялась на 80 м 🚀','Ракета завершила тестовый полёт'],'mines':['Безопасная клетка 💎','Безопасная клетка 🍀','Тренировочная клетка открыта'],'tower':['Этаж 3 достигнут 🗼','Этаж 2 достигнут 🗼','Этаж 1 достигнут 🗼'],'poker':['Пара ♠️','Две пары ♦️','Старшая карта ♥️']}
            if game not in outcomes: raise HTTPException(400,'Неизвестная игра')
            u['games']=u.get('games',0)+1; msg=random.choice(outcomes[game]); u['xp']=u.get('xp',0)+1
        elif a=='tasks':
            bump_progress(u,'_'); msg='Задания обновлены'
        elif a=='profile':
            name=str(d.get('name','')).strip()[:32]
            if name: u['name']=name; msg='Имя профиля обновлено'
        elif a=='clan_create':
            name=str(d.get('name','')).strip()[:24]
            if len(name)<3: raise HTTPException(400,'Название клана — минимум 3 символа')
            if u.get('clan'): raise HTTPException(400,'Сначала выйдите из текущего клана')
            spend(cfg('clan_price')); cid=secrets.token_hex(3); DATA.setdefault('clans',{})[cid]={'name':name,'owner':u['id'],'members':[u['id']],'created':time.time()}; u['clan']=cid; msg=f'Клан {name} создан'
        elif a=='clan_leave':
            cid=u.get('clan'); clan=DATA.get('clans',{}).get(cid)
            if not clan: raise HTTPException(400,'Вы не состоите в клане')
            clan['members']=[x for x in clan.get('members',[]) if x!=u['id']]; u['clan']=''; msg='Вы вышли из клана'
        elif a=='promo':
            code=str(d.get('code','')).strip().upper(); p=DATA.get('promos',{}).get(code)
            if not p: raise HTTPException(400,'Промокод не найден')
            used=u.setdefault('used_promos',[])
            if code in used or (isinstance(p,dict) and (u['id'] in p.get('used_by',[]) or p.get('uses',1)<=0)): raise HTTPException(400,'Промокод уже использован или закончились активации')
            reward=float(p.get('amount',p.get('reward',0)) if isinstance(p,dict) else p if isinstance(p,(int,float)) else 0)
            if reward<=0: raise HTTPException(400,'Промокод недействителен')
            u['balance']=round(bal()+reward,8); used.append(code)
            if isinstance(p,dict): p['uses']=max(0,int(p.get('uses',1))-1); p.setdefault('used_by',[]).append(u['id'])
            msg=f'Промокод: +{reward:g} GRAM'
        elif a=='admin_stats':
            if not u.get('admin'): raise HTTPException(403,'Нет доступа')
            msg=f"Игроков: {len(USERS)} | Кланов: {len(DATA.get('clans',{}))}"
        elif a=='admin_give':
            if not u.get('admin'): raise HTTPException(403,'Нет доступа')
            target=str(d.get('id','')); amount=float(d.get('amount',0))
            if amount<=0 or amount>1000000: raise HTTPException(400,'Проверьте ID и сумму')
            target_user = supabase_load_user(target)
            if target_user is None:
                target_user = USERS.get(target)
            if not isinstance(target_user, dict): raise HTTPException(400,'Игрок не найден')
            target_user['balance']=round(float(target_user.get('balance',0))+amount,8)
            USERS[target]=target_user
            supabase_save_user(target, target_user)
            msg='Баланс игрока пополнен'
        elif a=='market': msg='Маркет доступен через список предложений; торговые операции требуют отдельной проверки владельца предмета.'
        else: raise HTTPException(400,'Неизвестное действие')
        persist_current_user(u)
    return {'message':msg,'user':snapshot(u),'extra':{'tasks':u.get('tasks',{}),'achievements':u.get('ach',[]),'clans':DATA.get('clans',{}),'market':DATA.get('market',{}),'lottery':DATA.get('lottery',{}),'raid':DATA.get('raid'),'tour':DATA.get('tour'),'event':DATA.get('event'),'season':DATA.get('season',{}),'season_titles':DATA.get('season_titles',{}),'promos_count':len(DATA.get('promos',{})),'work':extra.get('work'),'quiz':extra.get('quiz'),'mission':extra.get('mission')}}
@app.post('/api/deposit/stars')
async def create_stars_invoice(body:Action,x_telegram_init_data:str=Header(default='')):
    tg=validate_init_data(x_telegram_init_data); u=load_current_user(tg)
    if u.get('banned'): raise HTTPException(403,'Аккаунт ограничен')
    stars=int(body.data.get('stars',0))
    if stars not in (5,10,25,50,100): raise HTTPException(400,'Выберите пакет 5, 10, 25, 50 или 100 Stars')
    if not BOT_TOKEN: raise HTTPException(503,'На Render не задан BOT_TOKEN')
    nonce=secrets.token_urlsafe(12); payload=f"tmstars:{u['id']}:{nonce}"
    u.setdefault('star_invoices',{})[nonce]={'stars':stars,'created':time.time(),'status':'created'}
    persist_current_user(u)
    data={'title':f'TonMaine {stars} Stars','description':f'Пополнение баланса: {stars*1000} TMA💎','payload':payload,'currency':'XTR','prices':[{'label':f'{stars} Telegram Stars','amount':stars}],'provider_token':''}
    req=urllib.request.Request(f'https://api.telegram.org/bot{BOT_TOKEN}/createInvoiceLink',data=json.dumps(data).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=20) as r: result=json.loads(r.read().decode())
    except Exception as e: raise HTTPException(502,f'Не удалось создать счёт Stars: {str(e)[:160]}')
    if not result.get('ok'): raise HTTPException(502,'Telegram не создал счёт Stars')
    return {'invoice_url':result['result'],'stars':stars,'tma':stars*1000}

@app.post('/telegram/webhook')
async def telegram_webhook(request:Request):
    if not TELEGRAM_WEBHOOK_SECRET: raise HTTPException(503,'Не задан TELEGRAM_WEBHOOK_SECRET')
    if request.headers.get('X-Telegram-Bot-Api-Secret-Token','')!=TELEGRAM_WEBHOOK_SECRET: raise HTTPException(403,'Webhook secret mismatch')
    update=await request.json()
    if 'pre_checkout_query' in update:
        q=update['pre_checkout_query']; payload=str(q.get('invoice_payload','')); parts=payload.split(':')
        valid=False
        if len(parts)==3 and parts[0]=='tmstars' and q.get('currency')=='XTR':
            uid,nonce=parts[1],parts[2]; payer=str((q.get('from') or {}).get('id',''))
            if uid==payer:
                candidate=supabase_load_user(uid) or USERS.get(uid)
                invoice=(candidate or {}).get('star_invoices',{}).get(nonce) if isinstance(candidate,dict) else None
                valid=bool(invoice and invoice.get('status')=='created' and int(invoice.get('stars',0))==int(q.get('total_amount',-1)))
        answer={'pre_checkout_query_id':q['id'],'ok':valid}
        if not valid: answer['error_message']='Счёт недействителен или уже обработан. Создайте новый счёт.'
        req=urllib.request.Request(f'https://api.telegram.org/bot{BOT_TOKEN}/answerPreCheckoutQuery',data=json.dumps(answer).encode(),headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=15) as r: r.read()
        return {'ok':True}
    msg=update.get('message') or update.get('edited_message') or {}
    payment=msg.get('successful_payment')
    if payment:
        payload=str(payment.get('invoice_payload',''))
        parts=payload.split(':')
        if len(parts)!=3 or parts[0]!='tmstars' or payment.get('currency')!='XTR': return {'ok':True}
        uid,nonce=parts[1],parts[2]
        u=supabase_load_user(uid) or USERS.get(uid)
        if not isinstance(u,dict): return {'ok':True}
        USERS[uid]=u
        u=user_defaults(uid,u.get('name','Игрок'),u.get('username',''))
        invoice=u.setdefault('star_invoices',{}).get(nonce)
        if not invoice or invoice.get('status')=='paid': return {'ok':True}
        stars=int(invoice.get('stars',0))
        if stars<=0 or int(payment.get('total_amount',0))!=stars: return {'ok':True}
        charge=str(payment.get('telegram_payment_charge_id',''))
        charges=u.setdefault('star_charge_ids',[])
        if charge and charge not in charges:
            amount=stars*1000; u['balance']=round(float(u.get('balance',0))+amount,8); u['earned']=float(u.get('earned',0))+amount
            charges.append(charge); u['star_charge_ids']=charges[-100:]
            invoice['status']='paid'; invoice['paid_at']=time.time(); log(u,f'⭐ Пополнение {stars} Stars: +{amount} TMA💎')
            persist_current_user(u)
    return {'ok':True}

@app.get('/api/deposit/config')
async def deposit_config(x_telegram_init_data:str=Header(default='')):
    validate_init_data(x_telegram_init_data)
    return {'stars_enabled':bool(BOT_TOKEN),'stars_rate':1000,'testnet_address':TON_TESTNET_DEPOSIT_ADDRESS,'testnet_enabled':bool(TON_TESTNET_DEPOSIT_ADDRESS)}

@app.post('/api/deposit/testnet-request')
async def testnet_deposit_request(body:Action,x_telegram_init_data:str=Header(default='')):
    tg=validate_init_data(x_telegram_init_data); u=load_current_user(tg)
    if not TON_TESTNET_DEPOSIT_ADDRESS: raise HTTPException(503,'На Render не задан TON_TESTNET_DEPOSIT_ADDRESS. Не отправляйте токены на Jetton Master.')
    tx=str(body.data.get('tx_hash','')).strip()
    amount=float(body.data.get('amount',0))
    if len(tx)<20 or len(tx)>160 or not re.fullmatch(r'[A-Za-z0-9_\-:]+',tx): raise HTTPException(400,'Укажите корректный ID тестовой транзакции')
    if not math.isfinite(amount) or amount<=0 or amount>100000: raise HTTPException(400,'Проверьте сумму Testnet')
    reqs=u.setdefault('testnet_deposit_requests',[])
    if any(x.get('tx_hash')==tx for x in reqs): raise HTTPException(400,'Эта транзакция уже отправлена на проверку')
    reqs.append({'tx_hash':tx,'amount':amount,'status':'pending_review','created':time.time()}); reqs[:]=reqs[-20:]
    log(u,f'💎 Заявка Testnet на проверку: {amount:g}')
    persist_current_user(u)
    return {'message':'Заявка отправлена на ручную проверку. Баланс будет изменён только после проверки транзакции.'}

@app.get('/api/data')
async def data(x_telegram_init_data:str=Header(default='')):
    tg = validate_init_data(x_telegram_init_data)
    u = load_current_user(tg)
    if u.get('banned'): raise HTTPException(403,'Аккаунт ограничен')
    load_all_users(); persist_current_user(u)
    top=sorted([{'name':x.get('name','Игрок'),'earned':x.get('earned',0),'rank':rank(x)} for x in USERS.values()],key=lambda x:x['earned'],reverse=True)[:20]
    return {'user':snapshot(u),'top':top,'gpus':{k:{'name':v[0],'price':price(k),'income':cfg('income_day')*v[2]} for k,v in GPUS.items()},'cases':{'bronze':.1,'silver':.5,'gold':2},'shop':{'boost':cfg('boost_price'),'shield':cfg('shield_price'),'vip':cfg('vip_price'),'auto':cfg('auto_price'),'clan':cfg('clan_price')},'tasks':{'daily':['Собрать майнинг','Выполнить работу','Сыграть 5 мини-игр','Открыть 2 кейса'],'weekly':['Собрать майнинг 7 раз','Сыграть 50 мини-игр','Открыть 10 кейсов']},'achievements':['Первая победа','10 побед','50 игр','Майнер 5 уровня','100 💎','Пригласить друга'],'clans':DATA.get('clans',{}),'market':DATA.get('market',{}),'lottery':DATA.get('lottery',{}),'raid':DATA.get('raid'),'tour':DATA.get('tour'),'event':DATA.get('event'),'season':DATA.get('season',{}),'season_titles':DATA.get('season_titles',{}),'promos_count':len(DATA.get('promos',{}))}


# ---- Telegram bot game parity API (all wagers are denominated in GRAM) ----
GAME_TITLES={"coin":"🪙 Монетка","dice":"🎲 Кубик","slots":"🎰 Слоты","darts":"🎯 Дартс","basket":"🏀 Баскетбол","roulette":"🎡 Рулетка","rps":"✊ Камень-ножницы","blackjack":"🃏 Блэкджек","rocket":"🚀 Ракета","upgrader":"🔧 Апгрейдер","mines":"💣 Сапёр","tower":"🗼 Башня","poker":"🎴 Покер"}
REDS={1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36}
RPS_BEATS={'r':'s','s':'p','p':'r'}
def _game_settle(u,bet,ret):
    ret=round(float(ret),8); note=''
    if ret<=0 and u.get('shield',0)>0:
        u['shield']-=1; ret=round(bet*.5,8); note=' Защита вернула половину ставки.'
    u['balance']=round(float(u.get('balance',0))+ret,8); u['games']=u.get('games',0)+1
    if ret>bet+1e-9: u['wins']=u.get('wins',0)+1
    u.setdefault('hist',[]).append(f"{datetime.now():%d.%m %H:%M} игра: {ret-bet:+.4f} GRAM"); u['hist']=u['hist'][-30:]
    # Перенос прогресса задач, недельной цепочки, XP, достижений и турнирных очков из бота.
    today=date.today().isoformat(); t=u.setdefault('tasks',{'day':'','p':{},'done':[]})
    if t.get('day')!=today: t.update({'day':today,'p':{},'done':[]})
    wid=datetime.now().strftime('%G-%V'); wk=u.setdefault('wk',{'id':'','p':{},'done':False})
    if wk.get('id')!=wid: wk.update({'id':wid,'p':{},'done':False})
    if not wk.get('done'):
        wk.setdefault('p',{})['games']=wk.setdefault('p',{}).get('games',0)+1
        if wk['p'].get('games',0)>=50 and wk['p'].get('collect',0)>=7 and wk['p'].get('cases',0)>=10:
            wk['done']=True; u['balance']=round(u['balance']+cfg('wk_prize'),8); u['keys']=u.get('keys',0)+2; note+=' Недельная цепочка: награда и 2 ключа.'
    if 'games' not in t.get('done',[]):
        t.setdefault('p',{})['games']=t.setdefault('p',{}).get('games',0)+1
        if t['p']['games']>=5:
            t.setdefault('done',[]).append('games'); u['balance']=round(u['balance']+.05,8); note+=' Выполнено ежедневное задание «5 игр».'
            if all(k in t['done'] for k in ('games','cases','collect','work')): u['keys']=u.get('keys',0)+1
    tour=DATA.get('tour')
    if tour and tour.get('end',0)>time.time(): tour.setdefault('scores',{})[u['id']]=round(tour.setdefault('scores',{}).get(u['id'],0)+bet,8)
    if u.get('ref_by') and not u.get('ref_paid') and u['games']>=5:
        ref=player_by_id(u['ref_by'])
        if ref:
            bonus=cfg('ref_bonus'); u['balance']=round(u['balance']+bonus,8); ref['balance']=round(float(ref.get('balance',0))+bonus,8); ref['refs']=ref.get('refs',0)+1; u['ref_paid']=True; save_player(ref); note+=f' Реферальный бонус +{bonus:g} GRAM.'
    u['xp']=u.get('xp',0)+2; new_level=int((u['xp']/20)**.5)+1
    if new_level>u.get('plvl',1): u['plvl']=new_level; reward=.05*new_level; u['balance']=round(u['balance']+reward,8); note+=f' Новый уровень {new_level}: +{reward:g} GRAM.'
    checks=[('win1',u.get('wins',0)>=1,.05),('win10',u.get('wins',0)>=10,.2),('games50',u.get('games',0)>=50,.3),('miner5',cards(u)>=5,.2),('rich100',u.get('balance',0)>=100,.5),('ref1',u.get('refs',0)>=1,.1)]
    for key,ok,reward in checks:
        if ok and key not in u.setdefault('ach',[]): u['ach'].append(key); u['balance']=round(u['balance']+reward,8); note+=f' Достижение {key}: +{reward:g} GRAM.'
    return ret,note
def _poker_rank(d):
    from collections import Counter
    cnt=Counter(d); c=sorted(cnt.values(),reverse=True); ss=sorted(d)
    r=7 if c[0]==5 else 6 if c[0]==4 else 5 if c[:2]==[3,2] else 4 if ss in ([1,2,3,4,5],[2,3,4,5,6]) else 3 if c[0]==3 else 2 if c[:2]==[2,2] else 1 if c[0]==2 else 0
    return (r,sorted(d,key=lambda x:(cnt[x],x),reverse=True))
def _mines_mult(k):
    m=.95
    for i in range(k): m*= (16-i)/(13-i)
    return m
def _finish_game(u,bet,ret,title):
    actual,note=_game_settle(u,bet,ret)
    return {'title':title,'bet':bet,'returned':actual,'net':round(actual-bet,8),'balance':u['balance'],'note':note}

@app.get('/api/games')
async def games(x_telegram_init_data:str=Header(default='')):
    tg=validate_init_data(x_telegram_init_data); u=load_current_user(tg)
    return {'games':[{'key':k,'title':v} for k,v in GAME_TITLES.items()], 'bets':[.1,.5,1,5,10,50,100,500], 'balance':u['balance'], 'active':safe_active_games(u)}

@app.post('/api/game')
async def play_game(body:Action,x_telegram_init_data:str=Header(default='')):
    # Paid betting games are intentionally unavailable in this Mini App.
    validate_init_data(x_telegram_init_data)
    raise HTTPException(403,'Игры со ставками отключены. Баланс GRAM не используется для азартных игр.')

@app.get('/api/players')
async def players(q:str='',x_telegram_init_data:str=Header(default='')):
    tg=validate_init_data(x_telegram_init_data); me=load_current_user(tg)
    term=q.strip().lstrip('@').lower()
    if len(term)<2: return {'players':[]}
    load_all_users(); found=[]
    # Only users already registered in the shared user table/local cache are searchable.
    for uid,p in list(USERS.items()):
        if uid==me['id'] or p.get('banned'): continue
        nm=str(p.get('name','')).lower(); un=str(p.get('username','')).lower()
        if term in uid or term in nm or term in un:
            found.append({'id':uid,'name':p.get('name','Игрок'),'username':p.get('username',''),'rank':rank(p)})
    return {'players':found[:20]}

@app.get('/api/social')
async def social(x_telegram_init_data:str=Header(default='')):
    tg=validate_init_data(x_telegram_init_data); u=load_current_user(tg)
    clans=[]
    for cid,c in DATA.get('clans',{}).items():
        clans.append({'id':cid,'name':c.get('name',cid),'members':len(c.get('members',[])),'bank':c.get('bank',0),'owner':c.get('owner')})
    l=DATA.get('lottery') or {'pool':0,'tickets':{},'end':0,'round':1}
    return {'clans':clans,'market':[{'id':oid,'seller':o.get('seller'),'seller_name':(player_by_id(o.get('seller')) or {}).get('name','Игрок'),'kind':o.get('kind'),'val':o.get('val'),'label':item_label(o.get('kind'),o.get('val')),'price':o.get('price')} for oid,o in DATA.get('market',{}).items()], 'lottery':{'pool':l.get('pool',0),'mine':l.get('tickets',{}).get(u['id'],0),'total':sum(l.get('tickets',{}).values()),'round':l.get('round',1),'end':l.get('end',0)},'raid':DATA.get('raid'),'tour':DATA.get('tour'),'event':DATA.get('event'),'season':DATA.get('season',{})}

@app.post('/api/social')
async def social_action(body:Action,x_telegram_init_data:str=Header(default='')):
    tg=validate_init_data(x_telegram_init_data); u=load_current_user(tg)
    if u.get('banned'): raise HTTPException(403,'Аккаунт ограничен')
    a,d=body.action,body.data or {}; msg='Готово'; extra={}
    with LOCK:
        uid=u['id']; bal=lambda:float(u.get('balance',0))
        def spend(x):
            x=float(x)
            if not math.isfinite(x) or x<=0 or bal()+1e-9<x: raise HTTPException(400,'Недостаточно GRAM или неверная сумма')
            u['balance']=round(bal()-x,8)
        if a=='player_info':
            target=player_by_id(d.get('id'))
            if not target: raise HTTPException(404,'Игрок не найден')
            extra={'player':{'id':str(target.get('id')),'name':target.get('name','Игрок'),'username':target.get('username',''),'rank':rank(target),'earned':target.get('earned',0),'clan':target.get('clan','')}}
        elif a=='pay':
            tid=str(d.get('id','')); amount=round(float(d.get('amount',0)),2)
            if tid==uid: raise HTTPException(400,'Нельзя перевести самому себе')
            if not math.isfinite(amount) or amount<.01: raise HTTPException(400,'Минимальный перевод 0.01 GRAM')
            to=player_by_id(tid)
            if not to or to.get('banned'): raise HTTPException(404,'Получатель не найден')
            today=date.today().isoformat(); pd=u.setdefault('pay_day',{'day':'','sent':0.0})
            if pd.get('day')!=today: pd.update({'day':today,'sent':0.0})
            if not u.get('admin') and pd.get('sent',0)+amount>cfg('pay_limit')+1e-9: raise HTTPException(400,f'Дневной лимит: {cfg("pay_limit")} GRAM')
            spend(amount); pd['sent']=round(pd.get('sent',0)+amount,8); got=round(amount*(1-cfg('pay_fee')),8)
            to['balance']=round(float(to.get('balance',0))+got,8); log(u,f'перевод игроку {to.get("name")}: -{amount:.4f} GRAM'); log(to,f'перевод от {u.get("name")}: +{got:.4f} GRAM'); save_player(to)
            msg=f'Переведено {amount:g} GRAM. Получатель получил {got:g} GRAM; комиссия {cfg("pay_fee")*100:g}%.'
        elif a=='duel':
            raise HTTPException(403,'Дуэли со ставками отключены в Mini App')
            tid=str(d.get('id','')); bet=round(float(d.get('amount',0)),2)
            if tid==uid: raise HTTPException(400,'Нельзя вызвать себя')
            if not math.isfinite(bet) or bet<.01: raise HTTPException(400,'Минимальная ставка 0.01 GRAM')
            to=player_by_id(tid)
            if not to or to.get('banned'): raise HTTPException(404,'Игрок не найден')
            if bal()<bet or float(to.get('balance',0))<bet: raise HTTPException(400,'У одного из игроков недостаточно GRAM')
            spend(bet); to['balance']=round(float(to['balance'])-bet,8)
            prize=round(bet*2*(1-cfg('duel_fee')),8); winner=u if random.random()<.5 else to
            winner['balance']=round(float(winner.get('balance',0))+prize,8)
            log(u,f'дуэль против {to.get("name")}: ставка {bet:g} GRAM'); log(to,f'дуэль против {u.get("name")}: ставка {bet:g} GRAM'); save_player(to)
            msg=('Вы победили' if winner is u else 'Вы проиграли')+f'. Победитель получил {prize:g} GRAM.'
        elif a=='clan_create':
            name=str(d.get('name','')).strip(); key=name.lower()
            if not 3<=len(name)<=16: raise HTTPException(400,'Название клана: 3–16 символов')
            if u.get('clan'): raise HTTPException(400,'Сначала выйдите из текущего клана')
            if key in DATA['clans']: raise HTTPException(400,'Такой клан уже существует')
            spend(cfg('clan_price')); DATA['clans'][key]={'name':name,'owner':uid,'members':[uid],'bank':0.0}; u['clan']=key; msg=f'Клан «{name}» создан'
        elif a=='clan_join':
            key=str(d.get('id','')).lower(); c=DATA['clans'].get(key)
            if u.get('clan'): raise HTTPException(400,'Вы уже состоите в клане')
            if not c: raise HTTPException(404,'Клан не найден')
            if len(c.get('members',[]))>=50: raise HTTPException(400,'Клан заполнен')
            c.setdefault('members',[]).append(uid); u['clan']=key; msg=f'Вы вступили в клан «{c["name"]}»'
        elif a=='clan_leave':
            key=u.get('clan'); c=DATA['clans'].get(key)
            if not c: raise HTTPException(400,'Вы не состоите в клане')
            c['members']=[x for x in c.get('members',[]) if x!=uid]; u['clan']=''
            if not c['members']:
                u['balance']=round(bal()+float(c.get('bank',0)),8); del DATA['clans'][key]; msg='Клан распущен, банк возвращён вам'
            else:
                if c.get('owner')==uid: c['owner']=c['members'][0]
                msg='Вы вышли из клана'
        elif a=='clan_deposit':
            c=DATA['clans'].get(u.get('clan'))
            amount=round(float(d.get('amount',0)),2)
            if not c: raise HTTPException(400,'Вы не состоите в клане')
            if not math.isfinite(amount) or amount<.01: raise HTTPException(400,'Минимум 0.01 GRAM')
            spend(amount); c['bank']=round(float(c.get('bank',0))+amount,8); msg=f'В банк клана внесено {amount:g} GRAM'
        elif a=='market_offer':
            kind=str(d.get('kind','')); val=d.get('val'); price_v=round(float(d.get('price',0)),2)
            if kind=='shield':
                val=int(val)
                if not 1<=val<=1000000 or u.get('shield',0)<val: raise HTTPException(400,'Недостаточно щитов')
            elif kind=='title':
                val=str(val)
                if val not in u.get('titles',[]): raise HTTPException(400,'У вас нет такого титула')
            else: raise HTTPException(400,'Можно выставить только защиту или титул')
            if not math.isfinite(price_v) or price_v<.01: raise HTTPException(400,'Цена должна быть от 0.01 GRAM')
            if kind=='shield': u['shield']-=val
            else:
                u['titles'].remove(val)
                if u.get('title')==val: u['title']=''
            DATA['market_n']=int(DATA.get('market_n',0))+1; oid=str(DATA['market_n']); DATA['market'][oid]={'seller':uid,'kind':kind,'val':val,'price':price_v}
            msg=f'Лот #{oid} выставлен за {price_v:g} GRAM'
        elif a=='market_buy':
            oid=str(d.get('id','')); o=DATA['market'].get(oid)
            if not o: raise HTTPException(404,'Лот не найден')
            if o['seller']==uid: raise HTTPException(400,'Нельзя купить собственный лот')
            seller=player_by_id(o['seller'])
            if not seller: raise HTTPException(404,'Продавец не найден')
            spend(o['price']); fee=cfg('pay_fee'); seller_get=round(o['price']*(1-fee),8)
            if o['kind']=='shield': u['shield']=u.get('shield',0)+int(o['val'])
            else:
                if o['val'] in u.get('titles',[]): raise HTTPException(400,'Титул уже есть у вас')
                u.setdefault('titles',[]).append(o['val'])
            seller['balance']=round(float(seller.get('balance',0))+seller_get,8); log(seller,f'продажа лота #{oid}: +{seller_get:.4f} GRAM'); save_player(seller); del DATA['market'][oid]
            msg=f'Лот куплен. Продавцу начислено {seller_get:g} GRAM'
        elif a=='market_cancel':
            oid=str(d.get('id','')); o=DATA['market'].get(oid)
            if not o or o.get('seller')!=uid: raise HTTPException(404,'Ваш лот не найден')
            if o['kind']=='shield': u['shield']=u.get('shield',0)+int(o['val'])
            else: u.setdefault('titles',[]).append(o['val'])
            del DATA['market'][oid]; msg='Лот снят, предмет возвращён'
        elif a=='gift':
            tid=str(d.get('id','')); kind=str(d.get('kind','')); val=d.get('val'); to=player_by_id(tid)
            if tid==uid: raise HTTPException(400,'Нельзя подарить самому себе')
            if not to: raise HTTPException(404,'Получатель не найден')
            if kind=='shield':
                val=int(val)
                if val<1 or u.get('shield',0)<val: raise HTTPException(400,'Недостаточно защиты')
                u['shield']-=val; to['shield']=to.get('shield',0)+val
            elif kind=='title':
                val=str(val)
                if val not in u.get('titles',[]): raise HTTPException(400,'У вас нет такого титула')
                if val in to.get('titles',[]): raise HTTPException(400,'У получателя уже есть этот титул')
                u['titles'].remove(val); to.setdefault('titles',[]).append(val)
                if u.get('title')==val: u['title']=''
            else: raise HTTPException(400,'Неизвестный предмет')
            log(u,f'подарок игроку {to.get("name")}: {item_label(kind,val)}'); log(to,f'подарок от {u.get("name")}: {item_label(kind,val)}'); save_player(to); msg='Подарок отправлен'
        elif a=='sell_item':
            kind=str(d.get('kind','')); val=d.get('val')
            if kind=='shield':
                val=int(val)
                if val<1 or u.get('shield',0)<val: raise HTTPException(400,'Недостаточно защиты')
                price_v=round(cfg('sell_shield')*val,8); u['shield']-=val
            elif kind=='title':
                val=str(val)
                if val not in u.get('titles',[]): raise HTTPException(400,'У вас нет такого титула')
                price_v=cfg('sell_title'); u['titles'].remove(val)
                if u.get('title')==val: u['title']=''
            else: raise HTTPException(400,'Неизвестный предмет')
            u['balance']=round(bal()+price_v,8); msg=f'Продано за {price_v:g} GRAM'
        elif a=='wear_title':
            val=str(d.get('val',''))
            if val=='off': u['title']=''
            elif val in u.get('titles',[]): u['title']=val
            else: raise HTTPException(400,'У вас нет такого титула')
            msg='Титул обновлён'
        elif a=='raid_hit':
            r=DATA.get('raid')
            if not r or r.get('end',0)<=time.time(): raise HTTPException(400,'Сейчас рейда нет')
            left=cfg('raid_cd_min')*60-(time.time()-u.get('raid_at',0))
            if left>0: raise HTTPException(400,f'Следующий удар через {int(left)} сек.')
            dmg=int(random.randint(20,40)*(1+math.log10(1+cards(u))))
            u['raid_at']=time.time(); r.setdefault('dmg',{})[uid]=r.get('dmg',{}).get(uid,0)+dmg; r['hp']-=dmg
            msg=f'Вы нанесли {dmg} урона. Осталось HP: {max(0,r["hp"]):.0f}'
            if r['hp']<=0:
                total=sum(r['dmg'].values())
                for pid,pdmg in r['dmg'].items():
                    pl=player_by_id(pid)
                    if pl:
                        reward=round(float(r['reward'])*pdmg/total,8); pl['balance']=round(float(pl.get('balance',0))+reward,8); log(pl,f'рейд: +{reward:.4f} GRAM'); save_player(pl)
                DATA['raid']=None; msg+=' · Босс побеждён, награда распределена'
        elif a=='lottery_ticket':
            raise HTTPException(403,'Покупка лотерейных билетов отключена в Mini App')
            n=max(1,min(1000,int(d.get('count',1)))); l=DATA.setdefault('lottery',{})
            if not l: l.update({'pool':0.0,'tickets':{},'end':time.time()+86400,'round':1})
            cost=round(n*cfg('ticket_price'),8); spend(cost); l['pool']=round(l.get('pool',0)+cost,8); l.setdefault('tickets',{})[uid]=l['tickets'].get(uid,0)+n; msg=f'Куплено билетов: {n}'
        elif a=='admin_stats':
            if not u.get('admin'): raise HTTPException(403,'Нет доступа')
            nonadmin=[p for p in USERS.values() if not p.get('admin')]; msg=f'Игроков: {len(nonadmin)} · В обороте: {sum(float(p.get("balance",0)) for p in nonadmin):.4f} GRAM · Кланов: {len(DATA["clans"])}'
        elif a=='admin_give' or a=='admin_take':
            if not u.get('admin'): raise HTTPException(403,'Нет доступа')
            tid=str(d.get('id','')); amount=float(d.get('amount',0)); target=player_by_id(tid)
            if not target or target.get('admin') or not math.isfinite(amount) or amount<=0: raise HTTPException(400,'Проверьте ID и сумму')
            target['balance']=round(max(0,float(target.get('balance',0))+(amount if a=='admin_give' else -amount)),8); save_player(target); msg='Баланс игрока обновлён'
        elif a=='admin_ban':
            if not u.get('admin'): raise HTTPException(403,'Нет доступа')
            target=player_by_id(d.get('id'))
            if not target or target.get('admin'): raise HTTPException(400,'Игрок не найден или это администратор')
            target['banned']=bool(d.get('value',True)); save_player(target); msg='Статус блокировки обновлён'
        elif a=='admin_cfg':
            if not u.get('admin'): raise HTTPException(403,'Нет доступа')
            key=str(d.get('key','')); value=float(d.get('value',-1))
            if key not in DEFAULT_CFG or not math.isfinite(value) or value<0: raise HTTPException(400,'Неизвестная настройка или неверное значение')
            DATA.setdefault('cfg',{})[key]=value; msg=f'{key} = {value:g}'
        elif a=='admin_promo':
            if not u.get('admin'): raise HTTPException(403,'Нет доступа')
            code=str(d.get('code','')).strip().upper(); amount=float(d.get('amount',0)); uses=int(d.get('uses',0))
            if not code or not math.isfinite(amount) or amount<=0 or uses<1: raise HTTPException(400,'Проверьте промокод, сумму и количество активаций')
            DATA['promos'][code]={'amount':amount,'uses':uses,'used_by':[]}; msg=f'Промокод {code} создан'
        elif a=='admin_raid_start':
            if not u.get('admin'): raise HTTPException(403,'Нет доступа')
            hp=float(d.get('hp',0)); reward=float(d.get('reward',0)); hours=float(d.get('hours',24)); name=str(d.get('name','🐲 Дракон'))[:50]
            if not all(map(math.isfinite,(hp,reward,hours))) or hp<=0 or reward<0 or hours<=0: raise HTTPException(400,'Проверьте HP, награду и длительность')
            DATA['raid']={'name':name,'hp':hp,'max':hp,'dmg':{},'reward':reward,'end':time.time()+hours*3600}; msg='Рейд запущен'
        elif a=='admin_event':
            if not u.get('admin'): raise HTTPException(403,'Нет доступа')
            if d.get('off'): DATA['event']=None; msg='Ивент выключен'
            else:
                mult=float(d.get('mult',1)); hours=float(d.get('hours',0)); name=str(d.get('name','Ивент'))[:50]
                if not math.isfinite(mult) or not math.isfinite(hours) or mult<1 or hours<=0: raise HTTPException(400,'Неверный множитель или длительность')
                DATA['event']={'mult':mult,'until':time.time()+hours*3600,'name':name}; msg='Ивент запущен'
        elif a=='admin_tour':
            if not u.get('admin'): raise HTTPException(403,'Нет доступа')
            if d.get('off'): DATA['tour']=None; msg='Турнир остановлен'
            else:
                hours=float(d.get('hours',0)); prize=float(d.get('prize',0)); name=str(d.get('name','Турнир'))[:50]
                if not math.isfinite(hours) or not math.isfinite(prize) or hours<=0 or prize<0: raise HTTPException(400,'Неверные параметры турнира')
                DATA['tour']={'name':name,'end':time.time()+hours*3600,'prize':prize,'scores':{}}; msg='Турнир запущен'
        elif a=='admin_broadcast':
            if not u.get('admin'): raise HTTPException(403,'Нет доступа')
            text_msg=str(d.get('text','')).strip()
            if not text_msg or len(text_msg)>3500: raise HTTPException(400,'Введите текст до 3500 символов')
            if not BOT_TOKEN: raise HTTPException(503,'На сервере не настроен BOT_TOKEN')
            sent=0; failed=0
            for pid,pl in list(USERS.items()):
                if pid.startswith('__') or pl.get('banned'): continue
                try:
                    payload=urllib.parse.urlencode({'chat_id':pid,'text':'📢 '+text_msg}).encode()
                    req=urllib.request.Request(f'https://api.telegram.org/bot{BOT_TOKEN}/sendMessage',data=payload,method='POST')
                    with urllib.request.urlopen(req,timeout=8) as response: response.read()
                    sent+=1
                except Exception: failed+=1
            msg=f'Рассылка завершена: отправлено {sent}, ошибок {failed}'
        elif a=='admin_endweek':
            if not u.get('admin'): raise HTTPException(403,'Нет доступа')
            rows=sorted(((float(p.get('balance',0))-float(p.get('week_base',p.get('balance',0))),pid,p) for pid,p in USERS.items() if not p.get('admin') and not p.get('banned')),key=lambda x:-x[0]); prizes=[cfg('prize1'),cfg('prize2'),cfg('prize3')]
            for i,(gain,pid,pl) in enumerate(rows[:3]):
                if i<len(prizes) and gain>0: pl['balance']=round(float(pl.get('balance',0))+prizes[i],8); save_player(pl)
            for pl in USERS.values(): pl['week_base']=pl.get('balance',0); save_player(pl)
            msg='Неделя завершена, призы начислены'
        elif a=='admin_endseason':
            if not u.get('admin'): raise HTTPException(403,'Нет доступа')
            n=int(DATA.setdefault('season',{}).get('n',1)); key=f's{n}'; DATA.setdefault('season_titles',{})[key]=f'🏅 Сезон {n}'; rows=sorted(((float(pl.get('balance',0))-float(pl.get('season_base',pl.get('balance',0))),pid,pl) for pid,pl in USERS.items() if not pl.get('admin') and not pl.get('banned')),key=lambda x:-x[0]); prizes=[cfg('sprize1'),cfg('sprize2'),cfg('sprize3')]
            for i,(gain,pid,pl) in enumerate(rows[:3]):
                if i<3 and gain>0: pl['balance']=round(float(pl.get('balance',0))+prizes[i],8); pl.setdefault('titles',[]).append(key); save_player(pl)
            for pl in USERS.values(): pl['season_base']=pl.get('balance',0); save_player(pl)
            DATA['season']['n']=n+1; msg=f'Сезон {n} завершён'
        else: raise HTTPException(400,'Неизвестное действие')
        persist_current_user(u); save()
    return {'message':msg,'user':snapshot(u),'extra':extra}
