import os, json, time, math, hmac, hashlib, secrets, threading, random, urllib.request, urllib.parse, urllib.error
from datetime import datetime, date
from urllib.parse import parse_qsl
from fastapi import FastAPI, HTTPException, Request, Header
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE=os.path.dirname(__file__); DB=os.getenv('DB_PATH', os.path.join(BASE,'users_gram.json'))
BOT_TOKEN=os.getenv('BOT_TOKEN','')
ADMIN_USERNAME=os.getenv('ADMIN_USERNAME','dwuzp').lower()
START_BALANCE=1.0; LOCK=threading.RLock()
SUPABASE_URL=os.getenv('SUPABASE_URL','').rstrip('/')
SUPABASE_KEY=os.getenv('SUPABASE_KEY','')
SUPABASE_TABLE=os.getenv('SUPABASE_TABLE','tonmaine_users')
GPUS={"gtx":("🟢 GTX",1,1),"rtx":("🔵 RTX",5,5.5),"pro":("🟣 PRO",20,23),"asic":("🟡 ASIC",100,120),"quantum":("🔴 QUANTUM",500,620),"fusion":("⚪ FUSION",2500,3200),"nebula":("🟤 NEBULA",10000,13400),"galaxy":("🌌 GALAXY",50000,70000)}
DEFAULT_CFG={"daily_bonus":.1,"income_day":.5,"upgrade_price":4.,"pay_fee":.05,"work_reward":.03,"work_cd_hours":4,"ref_bonus":.2,"boost_price":2.,"shield_price":1.,"vip_price":5.,"auto_price":50.,"ticket_price":.5,"clan_price":10.,"pay_limit":100.,"sell_shield":.5,"oc_price":20.}

def load_db():
    try:
        with open(DB,encoding='utf-8') as f: d=json.load(f)
    except Exception: d={}
    if 'users' not in d: d={'users':d}
    for k,v in {'cfg':{},'promos':{},'clans':{},'market':{},'season':{'n':1},'season_titles':{},'lottery':{},'panel':{}}.items(): d.setdefault(k,v)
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

def load_current_user(tg):
    uid = str(tg['id'])
    remote = supabase_load_user(uid)
    if remote is not None:
        USERS[uid] = remote
    u = user_defaults(uid, tg.get('first_name'), tg.get('username'))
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
def cfg(k): return DATA.get('cfg',{}).get(k,DEFAULT_CFG.get(k,0))
def user_defaults(uid, name='', username=''):
    u=USERS.setdefault(str(uid),{'balance':START_BALANCE,'daily':0,'level':0,'collected':time.time()})
    defaults={'streak':0,'xp':0,'plvl':1,'boost_until':0,'shield':0,'vip':False,'work_at':0,'refs':0,'ref_by':None,'banned':False,'ach':[],'gpus':{},'wins':0,'games':0,'admin':False,'tasks':{'day':'','p':{},'done':[]},'oc':0,'auto':False,'earned':0.,'keys':0,'titles':[],'title':'','hist':[],'wk':{'id':'','p':{},'done':False},'pay_day':{'day':'','sent':0.},'clan':'','ref_paid':False,'raid_at':0,'case_opens':0,'game_xp':0}
    for k,v in defaults.items(): u.setdefault(k,v.copy() if isinstance(v,(dict,list)) else v)
    u['id']=str(uid); u['name']=name or u.get('name') or 'Игрок'; u['username']=(username or u.get('username') or '').lower()
    if u['username']==ADMIN_USERNAME: u['admin']=True
    return u
def log(u,s):
    u.setdefault('hist',[]).append(f"{datetime.now():%d.%m %H:%M} {s}"); u['hist']=u['hist'][-30:]
def cards(u,k=None): return sum(u.get('gpus',{}).values()) if k is None else u.get('gpus',{}).get(k,0)
def price(k): return cfg('upgrade_price')*GPUS[k][1]
def income(u):
    base=cfg('income_day')*sum(n*GPUS[k][2] for k,n in u.get('gpus',{}).items())
    base*=1+min(u.get('oc',0),10)*.1
    if u.get('boost_until',0)>time.time(): base*=2
    if u.get('clan'): base*=1.05
    return base

def pending(u):
    now=time.time(); elapsed=max(0,min(now-u.get('collected',now),24*3600)); return income(u)*elapsed/86400

def collect(u):
    amount=round(pending(u),8); u['balance']=round(u['balance']+amount,8); u['earned']=u.get('earned',0)+amount; u['collected']=time.time(); log(u,f'⛏ Сбор майнинга +{amount:.4f} 💎'); return amount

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
    return tg_user
app=FastAPI(title='TonMaine Mini App')
@app.get('/tonconnect-manifest.json')
async def tonconnect_manifest():
    public_url=os.getenv('PUBLIC_URL','').rstrip('/')
    if not public_url:
        raise HTTPException(503,'Добавьте PUBLIC_URL в Render Environment Variables (адрес Web Service)')
    return {'url':public_url,'name':'TonMaine','iconUrl':public_url+'/static/tonmaine-icon.svg'}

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
def snapshot(u):
    return {'id':u['id'],'name':u['name'],'username':u.get('username',''),'balance':round(u['balance'],6),'pending':round(pending(u),6),'income_day':round(income(u),6),'level':u.get('level',0),'cards':u.get('gpus',{}),'streak':u.get('streak',0),'keys':u.get('keys',0),'shield':u.get('shield',0),'vip':u.get('vip',False),'auto':u.get('auto',False),'xp':u.get('xp',0),'rank':rank(u),'clan':u.get('clan',''),'earned':u.get('earned',0),'history':u.get('hist',[])[-10:],'admin':bool(u.get('admin')),'oc':u.get('oc',0),'games':u.get('games',0),'case_opens':u.get('case_opens',0),'level':u.get('level',0)}
def rank(u):
    e=u.get('earned',0); names=[(0,'🌱 Новичок'),(100,'⛏ Майнер'),(1000,'🔧 Профи'),(10000,'💼 Магнат'),(100000,'🏆 Легенда')]
    return next((n for t,n in reversed(names) if e>=t),names[0][1])
class Action(BaseModel): action:str; data:dict={}
@app.post('/api/action')
async def action(body:Action,x_telegram_init_data:str=Header(default='')):
    tg = validate_init_data(x_telegram_init_data)
    u = load_current_user(tg)
    if u.get('banned'): raise HTTPException(403,'Аккаунт ограничен')
    a,d=body.action,body.data; msg='Готово'
    with LOCK:
        bal=lambda:float(u.get('balance',0))
        def spend(x):
            if x<0 or bal()+1e-9<x: raise HTTPException(400,'Недостаточно 💎')
            u['balance']=round(bal()-x,8)
        if a=='collect':
            x=collect(u); msg=f'Собрано {x:.4f} 💎'
        elif a=='daily':
            today=date.today().isoformat()
            if u.get('daily')==today: raise HTTPException(400,'Ежедневный бонус уже получен')
            yesterday=(date.today()).fromordinal(date.today().toordinal()-1).isoformat(); u['streak']=u.get('streak',0)+1 if u.get('daily')==yesterday else 1
            x=round(cfg('daily_bonus')*(1+min(u['streak']-1,7)*.1),6); u['balance']=round(bal()+x,8); u['daily']=today; log(u,f'🎁 Бонус +{x} 💎'); msg=f'+{x} 💎'
        elif a=='work':
            cd=cfg('work_cd_hours')*3600
            if time.time()-u.get('work_at',0)<cd: raise HTTPException(400,'Работа пока недоступна')
            x=cfg('work_reward'); u['work_at']=time.time(); u['balance']=round(bal()+x,8); log(u,f'💼 Работа +{x} 💎'); msg=f'+{x} 💎'
        elif a=='gpu':
            k=d.get('key'); n=max(1,min(10,int(d.get('count',1))))
            if k not in GPUS: raise HTTPException(400,'Неизвестная видеокарта')
            cost=price(k)*n; spend(cost); u.setdefault('gpus',{})[k]=cards(u,k)+n; log(u,f'🖥 Куплено {GPUS[k][0]} x{n}'); msg=f'Куплено: {GPUS[k][0]} x{n}'
        elif a=='boost': spend(cfg('boost_price')); u['boost_until']=max(time.time(),u.get('boost_until',0))+86400; log(u,'⚡ Бустер x2'); msg='Бустер активирован на 24 часа'
        elif a=='shield': spend(cfg('shield_price')); u['shield']=u.get('shield',0)+1; log(u,'🛡 Куплена защита'); msg='Защита куплена'
        elif a=='vip':
            if u.get('vip'): raise HTTPException(400,'VIP уже активен')
            spend(cfg('vip_price')); u['vip']=True; log(u,'👑 VIP активирован'); msg='VIP активирован'
        elif a=='auto':
            if u.get('auto'): raise HTTPException(400,'Автосбор уже куплен')
            spend(cfg('auto_price')); u['auto']=True; log(u,'🤖 Автосбор активирован'); msg='Автосбор активирован (автоматический сбор требует запущенного фонового задания)'
        elif a=='case':
            # Кейс за игровую валюту с заранее известной наградой: без случайных денежных выплат.
            kind=d.get('kind','bronze'); cases={'bronze':(.1,1,1),'silver':(.5,3,2),'gold':(2.0,8,4)}
            if kind not in cases: raise HTTPException(400,'Неизвестный кейс')
            cost,keys,xp=cases[kind]; spend(cost); u['keys']=u.get('keys',0)+keys; u['xp']=u.get('xp',0)+xp; u['case_opens']=u.get('case_opens',0)+1
            reward=f'{keys} 🗝 и {xp} XP'; log(u,f'📦 {kind} кейс: {reward}'); msg=f'В кейсе: {reward}'
        elif a=='upgrade':
            if u.get('oc',0)>=10: raise HTTPException(400,'Достигнут максимальный разгон')
            cost=cfg('oc_price')*(2**u.get('oc',0)); spend(cost); u['oc']=u.get('oc',0)+1; log(u,'🔧 Разгон майнинга'); msg=f"Разгон {u['oc']}/10"
        elif a=='ticket':
            n=max(1,min(50,int(d.get('count',1)))); cost=cfg('ticket_price')*n; spend(cost); DATA.setdefault('lottery',{}).setdefault('tickets',{})[u['id']]=DATA['lottery'].setdefault('tickets',{}).get(u['id'],0)+n; msg=f'Куплено билетов: {n}'
        elif a=='game':
            # Игры стоят фиксированную цену; исход не приносит и не отнимает 💎.
            game=d.get('game','coin'); cost=.01
            outcomes={'coin':['Орёл 🦅','Решка 🪙'],'dice':[f'Выпало {random.randint(1,6)} 🎲'],'rps':['Камень 🪨','Ножницы ✂️','Бумага 📄'],'slots':['🍒 🍋 🍇','💎 💎 ⭐','🍀 🍀 🍀'],'darts':[f'Попадание: {random.randint(10,60)} 🎯'],'basket':[f'Попадание в кольцо: {random.randint(1,3)} 🏀'],'rocket':['Полёт завершён 🚀'],'mines':['Поле пройдено в тренировочном режиме 💣'],'tower':['Этаж пройден 🗼'],'poker':['Раунд завершён ♠️']}
            if game not in outcomes: raise HTTPException(400,'Неизвестная игра')
            spend(cost); u['games']=u.get('games',0)+1; u['xp']=u.get('xp',0)+1; msg=f'{random.choice(outcomes[game])} · +1 XP · −{cost} 💎'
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
            if code in used: raise HTTPException(400,'Промокод уже использован')
            reward=float(p.get('reward',0) if isinstance(p,dict) else p if isinstance(p,(int,float)) else 0); u['balance']=round(bal()+reward,8); used.append(code); msg=f'Промокод: +{reward} 💎'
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
    return {'message':msg,'user':snapshot(u),'extra':{'tasks':u.get('tasks',{}),'achievements':u.get('ach',[]),'clans':DATA.get('clans',{}),'market':DATA.get('market',{})}}
@app.get('/api/data')
async def data(x_telegram_init_data:str=Header(default='')):
    tg = validate_init_data(x_telegram_init_data)
    u = load_current_user(tg)
    if u.get('banned'): raise HTTPException(403,'Аккаунт ограничен')
    persist_current_user(u)
    top=sorted([{'name':x.get('name','Игрок'),'earned':x.get('earned',0),'rank':rank(x)} for x in USERS.values()],key=lambda x:x['earned'],reverse=True)[:20]
    return {'user':snapshot(u),'top':top,'gpus':{k:{'name':v[0],'price':price(k),'income':cfg('income_day')*v[2]} for k,v in GPUS.items()},'cases':{'bronze':.1,'silver':.5,'gold':2},'shop':{'boost':cfg('boost_price'),'shield':cfg('shield_price'),'vip':cfg('vip_price'),'auto':cfg('auto_price'),'clan':cfg('clan_price')},'tasks':{'daily':['Собрать майнинг','Выполнить работу','Сыграть 5 мини-игр','Открыть 2 кейса'],'weekly':['Собрать майнинг 7 раз','Сыграть 50 мини-игр','Открыть 10 кейсов']},'achievements':['Первая победа','10 побед','50 игр','Майнер 5 уровня','100 💎','Пригласить друга'],'clans':DATA.get('clans',{}),'market':DATA.get('market',{})}
