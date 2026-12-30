#!/usr/bin/env python3
import base64
import copy
import hashlib
import http.cookies
import json
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
import urllib.error
import urllib.request
import urllib.parse
import ipaddress
import socket
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from guandan import LEVELS as GUANDAN_LEVELS
from engine import Game, RuleError, MODES, LABELS, printed_rank, anniversary_options
from conveyor import ConveyorGame
from conveyor_skills import SKILLS, available as conveyor_skills, can_open
from analytics import Analytics
from admin import start_admin
from playtest_web import WebPlaytest, initialize_access, set_access
from game_ai import (alternatives, bot_turn_order, model_payload,
                     read_model_reply, request_decision)

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / 'data' / 'poker.sqlite3'
ROOMS, MODEL_CONFIG, ATTEMPTS = {}, {}, {}
WATCHING = {}
RESERVED_ROOM = '001255'
LOCK = threading.RLock()
BOT_BUSY = set()

def db():
    connection = sqlite3.connect(str(DB_PATH), timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys = ON')
    return connection

STATS = Analytics(db)
WEB_PLAYTEST = WebPlaytest()

def initialize():
    DB_PATH.parent.mkdir(exist_ok=True)
    with db() as c:
        c.executescript('''
        PRAGMA journal_mode = WAL;
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL COLLATE NOCASE, salt TEXT NOT NULL, password TEXT NOT NULL, points INTEGER NOT NULL DEFAULT 1000, wins INTEGER NOT NULL DEFAULT 0, games INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS avatars(user_id INTEGER PRIMARY KEY REFERENCES users(id), version TEXT UNIQUE, image BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS deleted_campaigns(id INTEGER PRIMARY KEY, deleted_by INTEGER REFERENCES users(id));
        CREATE TABLE IF NOT EXISTS campaigns(
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, goal TEXT NOT NULL, target INTEGER NOT NULL,
            mode TEXT NOT NULL, kind TEXT NOT NULL, reward TEXT NOT NULL, deadline INTEGER NOT NULL,
            creator INTEGER NOT NULL REFERENCES users(id));
        CREATE TABLE IF NOT EXISTS campaign_progress(
            campaign INTEGER REFERENCES campaigns(id), user_id INTEGER REFERENCES users(id),
            progress INTEGER NOT NULL, claimed INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(campaign,user_id));
        CREATE TABLE IF NOT EXISTS reward_progress(
            campaign INTEGER REFERENCES campaigns(id), user_id INTEGER REFERENCES users(id),
            slot INTEGER, progress INTEGER NOT NULL, claimed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(campaign,user_id,slot));
        CREATE TABLE IF NOT EXISTS anniversary_progress(user_id INTEGER PRIMARY KEY REFERENCES users(id), played INTEGER NOT NULL DEFAULT 0, claimed INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS daily_checkins(user_id INTEGER PRIMARY KEY REFERENCES users(id), day TEXT NOT NULL, streak INTEGER NOT NULL, reward INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS effects(user_id INTEGER REFERENCES users(id), effect TEXT NOT NULL, equipped INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(user_id,effect));
        CREATE TABLE IF NOT EXISTS title_grants(user_id INTEGER REFERENCES users(id), title TEXT NOT NULL, PRIMARY KEY(user_id,title));
        CREATE TABLE IF NOT EXISTS disabled_skills(skill TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS results(id TEXT PRIMARY KEY, room TEXT NOT NULL, mode TEXT NOT NULL, outcome TEXT NOT NULL, created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS rating_events(result_id TEXT NOT NULL REFERENCES results(id), user_id INTEGER NOT NULL REFERENCES users(id), delta INTEGER NOT NULL, PRIMARY KEY(result_id,user_id));
        ''')
        c.execute('BEGIN IMMEDIATE')
        columns={r[1] for r in c.execute('PRAGMA table_info(checkin_extras)')}
        legacy=columns and 'deadline' not in columns
        if legacy: c.execute('ALTER TABLE checkin_extras RENAME TO legacy_checkin_extras')
        c.execute('''CREATE TABLE IF NOT EXISTS checkin_extras(
            id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, deadline TEXT NOT NULL,
            rule TEXT NOT NULL, target INTEGER NOT NULL, kind TEXT NOT NULL, reward TEXT NOT NULL,
            UNIQUE(day,deadline,rule,target,kind,reward))''')
        if legacy:
            c.execute("INSERT INTO checkin_extras SELECT id,day,day,'total',1,kind,reward FROM legacy_checkin_extras")
            c.execute('DROP TABLE legacy_checkin_extras')
        c.execute('''CREATE TABLE IF NOT EXISTS checkin_progress(
            extra INTEGER REFERENCES checkin_extras(id) ON DELETE CASCADE,
            user_id INTEGER REFERENCES users(id), last_day TEXT NOT NULL, days INTEGER NOT NULL,
            PRIMARY KEY(extra,user_id))''')
        if 'title' not in {row[1] for row in c.execute('PRAGMA table_info(users)')}:
            c.execute("ALTER TABLE users ADD COLUMN title TEXT NOT NULL DEFAULT ''")
        if 'nickname' not in {row[1] for row in c.execute('PRAGMA table_info(users)')}:
            c.execute('ALTER TABLE users ADD COLUMN nickname TEXT')
        DISABLED.clear()
        DISABLED.update(row[0] for row in c.execute('SELECT skill FROM disabled_skills'))
        initialize_access(c)
        c.execute('DELETE FROM sessions WHERE expires < ?', (int(time.time()),))
    STATS.initialize()

def checkin_day():
    return datetime.now(timezone(timedelta(hours=8))).date()


RETURN_BONUS = 100

def checkin_status(row, today):
    checked = row is not None and row['day'] == today.isoformat()
    current = row is not None and row['day'] >= (today - timedelta(days=1)).isoformat()
    status = dict(checked=checked, streak=row['streak'] if current else 0, reward=row['reward'] if checked else 0)
    # Seven whole missed dates between the two check-ins.
    if row and row['day'] <= (today - timedelta(days=8)).isoformat():
        status['returnBonus'] = RETURN_BONUS
    return status


def edit_checkin_extra(user, body, delete=False):
    if not skill_admin(user): raise RuleError('需要管理员权限。')
    with db() as c:
        if delete:
            key=body.get('id')
            if type(key)!=int or not c.execute('DELETE FROM checkin_extras WHERE id=?',(key,)).rowcount:
                raise RuleError('该奖励不存在。')
            return
        try:
            day=datetime.strptime(body.get('day'),'%Y-%m-%d').date()
            deadline=datetime.strptime(body.get('deadline',body.get('day')),'%Y-%m-%d').date()
        except (TypeError,ValueError): raise RuleError('请选择签到日期。')
        if day<checkin_day(): raise RuleError('请选择今天或之后的日期。')
        rule,target=body.get('rule','total'),body.get('target',1)
        if rule not in ('total','streak'): raise RuleError('请选择累计或连续签到。')
        if type(target)!=int or not 1<=target<=(deadline-day).days+1:
            raise RuleError('目标天数须为正整数，且不能超过签到日期范围。')
        kind=body.get('kind')
        reward=validate_reward(kind,body.get('reward'))
        if not c.execute('INSERT OR IGNORE INTO checkin_extras(day,deadline,rule,target,kind,reward) VALUES(?,?,?,?,?,?)',
                         (day.isoformat(),deadline.isoformat(),rule,target,kind,reward)).rowcount: raise RuleError('已有相同的签到奖励。')

def daily_checkin(uid):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        today = checkin_day()
        row = c.execute('SELECT * FROM daily_checkins WHERE user_id=?', (uid,)).fetchone()
        status = checkin_status(row, today)
        if status['checked']: return status
        streak = status['streak'] + 1
        reward = (30 + secrets.randbelow(31)) * (2 if streak >= 7 else 1)
        reward += status.get('returnBonus', 0)
        extras=[]
        hints=[]
        active=c.execute('''SELECT e.*,p.last_day,COALESCE(p.days,0) AS days FROM checkin_extras e
            LEFT JOIN checkin_progress p ON p.extra=e.id AND p.user_id=?
            WHERE ? BETWEEN e.day AND e.deadline ORDER BY e.deadline,e.id''',(uid,today.isoformat())).fetchall()
        for item in active:
            days=item['days']
            if days>=item['target']: continue
            consecutive=item['rule']=='streak'
            if consecutive and item['last_day']!=(today-timedelta(days=1)).isoformat(): days=0
            days+=1
            c.execute('''INSERT INTO checkin_progress VALUES(?,?,?,?) ON CONFLICT(extra,user_id)
                DO UPDATE SET last_day=excluded.last_day,days=excluded.days''',(item['id'],uid,today.isoformat(),days))
            kind,value=item['kind'],item['reward']
            left=item['target']-days
            if left:
                label=value+' 积分' if kind=='points' else ('称号「' if kind=='titles' else '特效「')+value+'」'
                prefix=item['deadline']+' 截止 · '
                if left>(datetime.fromisoformat(item['deadline']).date()-today).days:
                    hints.append(prefix+label+' 剩余天数不足，已无法达成')
                else:
                    hints.append(prefix+('再连续签到' if consecutive else '再签到')+str(left)+'天可以获得'+label)
                continue
            if kind=='points': reward+=int(value)
            elif kind=='titles': c.execute('INSERT OR IGNORE INTO title_grants VALUES(?,?)',(uid,value))
            else: c.execute('INSERT OR IGNORE INTO effects(user_id,effect) VALUES(?,?)',(uid,value))
            extras.append(value+' 积分' if kind=='points' else value)
        if hints: status['hints']=hints
        if extras: status['extras']=extras
        c.execute("""INSERT INTO daily_checkins VALUES(?,?,?,?)
                     ON CONFLICT(user_id) DO UPDATE SET day=excluded.day, streak=excluded.streak, reward=excluded.reward""",
                  (uid, today.isoformat(), streak, reward))
        c.execute('UPDATE users SET points=points+? WHERE id=?', (reward, uid))
        return dict(status, checked=True, streak=streak, reward=reward)


DISABLED = set()
SHOP = {
    'effects': {'星芒绽放': 1500, '碧波涟漪': 1500, '红枫飞舞': 1500, '彩带': None, '冰晶飘雪': None, '流萤夜光': None, '紫电穿云': None, '鎏金烟火': None, '星河流陨': None, '樱吹雪': None, '极光之幕': None},
    'titles': {'银笔高手': 1100, '黑金大师': 1400, '牌桌宗师': 1800, '无冕传奇': 2400},
}

def shop_action(uid, body):
    group, item, action = (body.get(k) for k in ('group','item','action'))
    if not isinstance(group,str) or not isinstance(item,str) or group not in SHOP:
        raise RuleError('商品不存在。')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        effects = group == 'effects'
        query = 'SELECT effect FROM effects WHERE user_id=?' if effects else 'SELECT title FROM title_grants WHERE user_id=?'
        owned = (not effects and item == '墨线新秀') or any(row[0] == item for row in c.execute(query,(uid,)))
        if action == 'buy':
            if owned: raise RuleError('已拥有该商品。')
            price = SHOP[group].get(item)
            if price is None: raise RuleError('该商品不可购买。')
            if not c.execute('UPDATE users SET points=points-? WHERE id=? AND points>=?',(price,uid,price)).rowcount:
                raise RuleError('积分不足。')
            c.execute('INSERT INTO effects(user_id,effect) VALUES(?,?)' if effects else 'INSERT INTO title_grants VALUES(?,?)',(uid,item))
        elif action in ('equip','remove') and owned:
            if effects:
                c.execute('UPDATE effects SET equipped=(effect=?) WHERE user_id=?',(item if action=='equip' else '',uid))
            else:
                c.execute('UPDATE users SET title=? WHERE id=?',(item if action=='equip' else '',uid))
        else: raise RuleError('请先购买该商品。')

def avatar_bytes(encoded):
    if not isinstance(encoded,str): raise RuleError('请选择图片。')
    image=base64.b64decode(encoded,validate=True)
    if len(image)>1024*1024: raise RuleError('头像压缩后仍超过 1 MB。')
    # Accept only the baseline JPEG layout produced by the canvas encoder.
    if image.startswith(b'\xff\xd8') and image.endswith(b'\xff\xd9'):
        pos=2
        while pos+10<len(image) and image[pos]==255:
            marker=image[pos+1]
            size=int.from_bytes(image[pos+2:pos+4],'big')
            if size<2 or pos+2+size>len(image): break
            if marker==192:
                if size==17 and image[pos+4:pos+10]==b'\x08\x04\x00\x04\x00\x03' and b'\xff\xda' in image[pos+19:]:
                    return image
                break
            if marker not in (219,196,254,221) and not 224<=marker<=239: break
            pos+=2+size
    raise RuleError('头像须为 1024 × 1024 的 JPEG 图片。')

def display_name(row):
    return row['nickname'] or row['username']

def user_view(row, private=False):
    titles = ['墨线新秀']
    selected = row['title'] if 'title' in row.keys() else ''
    if private or selected:
        with db() as c:
            if private:
                avatar=c.execute('SELECT version FROM avatars WHERE user_id=?',(row['id'],)).fetchone()
                catalog = sorted(campaign_titles(c))
                effects = {r[0]:r[1] for r in c.execute('SELECT effect,equipped FROM effects WHERE user_id=?',(row['id'],))}
            titles.extend(t for t, in c.execute('SELECT title FROM title_grants WHERE user_id=?', (row['id'],)) if t not in titles)
    selected = selected if selected in titles else ''
    data = dict(id=row['id'], name=display_name(row), points=row['points'], rank=selected, wins=row['wins'], games=row['games'])
    if private and avatar: data['avatar']=avatar[0]
    if private: data.update(accountName=row['username'], titleCatalog=catalog, titles=titles, title=selected, effects=list(effects), effect=next((e for e in effects if effects[e]),''))
    return data

def skill_admin(user):
    return user['id'] == 8 or bool(user['can_playtest'])

def skill_catalog(options):
    return [dict(s, disabled=s['id'] in DISABLED) for s in conveyor_skills(options)]

def selectable(options):
    return [s['id'] for s in conveyor_skills(options) if s['id'] not in DISABLED]

def reset_skill_order(room):
    if room['mode'] != 'conveyor': return
    for player in room['players']:
        player.pop('skill', None)
        player.pop('skillSet', None)
        player.pop('botSkill', None)
    room['skillFirst'] = secrets.randbelow(4) if len(room['players']) == 4 else None

def skill_turn(room):
    first = room.get('skillFirst')
    if first is None: return None
    for pick in range(room.get('options',{}).get('skillCount',1)):
        for offset in range(4):
            seat = (first + offset) % 4
            p = room['players'][seat]
            if len(p.get('skillSet', [p['skill']] if p.get('skill') else [])) <= pick: return seat
    return None

def clear_disabled(room):
    if room.get('game') and room['game'].phase != 'over': return
    for p in room['players']:
        if p.get('skillSet'):
            p['skillSet'] = [k for k in p['skillSet'] if k not in DISABLED]
            if p['skillSet']: p['skill'] = p['skillSet'][0]
        for field in ('skill','botSkill'):
            if p.get(field) in DISABLED: p.pop(field, None)

BEIJING = timezone(timedelta(hours=8))

def campaign_rewards(row):
    return json.loads(row['reward']) if row['kind']=='bundle' else {row['kind']:row['reward']}

def campaign_titles(c):
    return ({'墨线新秀','五年的陪伴','2027跨年纪念',*SHOP['titles']} |
            {r[0] for r in c.execute('SELECT DISTINCT title FROM title_grants')}) - {'VGC缔造者'}

def validate_reward(kind, reward):
    if not isinstance(reward,(str,int)): raise RuleError('无效的奖励。')
    reward=str(reward).strip()
    if kind == 'points':
        if not reward.isdecimal() or not 1 <= int(reward) <= 1000000: raise RuleError('积分奖励须为1至1000000。')
        reward = str(int(reward))
    elif kind == 'effects':
        if reward not in SHOP['effects']: raise RuleError('请选择有效的出牌特效。')
    elif kind == 'titles':
        with db() as c:
            if reward not in campaign_titles(c): raise RuleError('请选择已有称号。')
    else: raise RuleError('请选择奖励类型。')
    return reward

def create_campaign(user, body):
    if not skill_admin(user): raise RuleError('需要管理员权限。')
    name, goal, mode, kind, reward, deadline = (str(body.get(k) or '').strip() for k in
        ('name','goal','mode','kind','reward','deadline'))
    target = body.get('target')
    if not 1 <= len(name) <= 50: raise RuleError('请填写活动名称，最多50个字符。')
    if 'tiers' in body:
        # Legacy columns are unused for independent rewards.
        goal,target='games',1
    if goal not in ('wins','games') or type(target) is not int or not 1 <= target <= 1000000:
        raise RuleError('请选择条件并填写正整数场次。')
    modes=body.get('modes',[mode] if mode else [])
    if not isinstance(modes,list) or any(not isinstance(m,str) or m not in (*MODES,'standard110','standard150') for m in modes):
        raise RuleError('请选择有效模式。')
    mode=','.join(dict.fromkeys(modes))
    if 'tiers' in body:
        tiers=body['tiers']
        if not isinstance(tiers,list) or not tiers: raise RuleError('请至少选择一项奖励。')
        items=[]
        for t in tiers:
            if not isinstance(t,dict) or t.get('goal') not in ('wins','games'):
                raise RuleError('请选择奖励条件。')
            repeat=t.get('repeat',False)
            count=t.get('target')
            if type(repeat) is not bool or (repeat and (t.get('kind')!='points' or count!=1)):
                raise RuleError('仅积分可按单局发放。')
            if type(count) is not int or not 1<=count<=1000000: raise RuleError('请填写有效场次。')
            value=validate_reward(t.get('kind'),t.get('reward'))
            items.append(dict(kind=t['kind'],reward=value,goal=t['goal'],target=count,repeat=repeat))
        kind,reward='tiers',json.dumps(items,ensure_ascii=False)
    else:
        rewards=body.get('rewards',{kind:reward})
        if not isinstance(rewards,dict) or not rewards: raise RuleError('请至少选择一项奖励。')
        rewards={k:validate_reward(k,v) for k,v in rewards.items()}
        kind,reward=next(iter(rewards.items())) if len(rewards)==1 else ('bundle',json.dumps(rewards,ensure_ascii=False))
    try:
        end = datetime.strptime(deadline,'%Y-%m-%dT%H:%M').replace(tzinfo=BEIJING)
    except ValueError: raise RuleError('请填写北京时间截止日期和时间。')
    if end.timestamp() <= time.time(): raise RuleError('截止时间必须晚于当前北京时间。')
    with db() as c:
        return c.execute('''INSERT INTO campaigns(name,goal,target,mode,kind,reward,deadline,creator)
            VALUES(?,?,?,?,?,?,?,?)''',(name,goal,target,mode,kind,reward,int(end.timestamp()),user['id'])).lastrowid

def delete_campaign(user, key):
    if not skill_admin(user): raise RuleError('需要管理员权限。')
    if type(key) is not int or key < 0: raise RuleError('请选择活动。')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        # ID 0 represents the built-in anniversary campaign.
        if key and not c.execute('SELECT 1 FROM campaigns WHERE id=?',(key,)).fetchone():
            raise RuleError('活动不存在。')
        if not c.execute('INSERT OR IGNORE INTO deleted_campaigns VALUES (?,?)',(key,user['id'])).rowcount:
            raise RuleError('该活动已删除。')

def campaign_list(c, uid):
    now = time.time()
    rows = c.execute('''SELECT a.id,name,goal,target,mode,kind,reward,deadline,
        COALESCE(progress,0) AS progress, COALESCE(claimed,0) AS claimed FROM campaigns a
        LEFT JOIN campaign_progress p ON a.id=p.campaign AND p.user_id=? WHERE a.id NOT IN (SELECT id FROM deleted_campaigns) ORDER BY a.id DESC''',(uid,))
    result=[]
    for r in rows:
        item=dict(r,modes=r['mode'].split(',') if r['mode'] else [],active=r['deadline']>now,
                  deadline=datetime.fromtimestamp(r['deadline'],BEIJING).strftime('%Y-%m-%d %H:%M'))
        if r['kind']=='tiers':
            item['tiers']=reward_status(c,r,uid)
            del item['reward']
        else:
            item['rewards']=campaign_rewards(r)
        result.append(item)
    return result

def reward_status(c,row,uid):
    counts={i:(n,k) for i,n,k in c.execute(
        'SELECT slot,progress,claimed FROM reward_progress WHERE campaign=? AND user_id=?',(row['id'],uid))}
    tiers=json.loads(row['reward'])
    for i,t in enumerate(tiers):
        n,k=counts.get(i,(0,0))
        available=(n-k if t['repeat'] else int(n>=t['target'] and not k))
        t.update(progress=n,claimed=k,available=available*int(t['reward']) if t['kind']=='points' else 0)
    return tiers

def advance_rewards(c,key,tiers,uid,won):
    for i,t in enumerate(tiers):
        if t['goal']=='wins' and not won: continue
        row=c.execute('''INSERT INTO reward_progress(campaign,user_id,slot,progress) VALUES(?,?,?,1)
            ON CONFLICT(campaign,user_id,slot) DO UPDATE SET progress=progress+1
            WHERE ? OR progress<? RETURNING progress''',(key,uid,i,t['repeat'],t['target'])).fetchone()
        if not row or row[0]!=t['target'] or t['kind']=='points': continue
        if t['kind']=='titles':
            c.execute('INSERT OR IGNORE INTO title_grants VALUES(?,?)',(uid,t['reward']))
        else:
            c.execute('INSERT OR IGNORE INTO effects(user_id,effect) VALUES(?,?)',(uid,t['reward']))
        c.execute('UPDATE reward_progress SET claimed=1 WHERE campaign=? AND user_id=? AND slot=?',(key,uid,i))

def campaign_game(c, room, reason):
    if reason != 'normal': return
    game = room['game']
    variant = game.mode
    if game.mode=='standard':
        variant='standard150' if room.get('options',{}).get('dlc') else 'standard110'
    now = time.time()
    events=[(key,json.loads(data)) for key,data,modes in c.execute(
        "SELECT id,reward,mode FROM campaigns WHERE kind='tiers' AND deadline>? AND id NOT IN (SELECT id FROM deleted_campaigns)",(now,))
        if not modes or {game.mode,variant}.intersection(modes.split(','))]
    for seat,p in enumerate(room['players']):
        if p.get('bot') or p.get('departed'): continue
        for key,tiers in events:
            advance_rewards(c,key,tiers,p['id'],seat in (game.winner or ()))
        c.execute('''INSERT INTO campaign_progress(campaign,user_id,progress)
            SELECT id,?,1 FROM campaigns WHERE kind<>'tiers' AND id NOT IN (SELECT id FROM deleted_campaigns) AND deadline>? AND (mode='' OR
                instr(','||mode||',', ','||?||',') OR instr(','||mode||',', ','||?||','))
                AND (goal='games' OR ?)
            ON CONFLICT(campaign,user_id) DO UPDATE SET progress=progress+1
            WHERE claimed=0 AND progress<(SELECT target FROM campaigns WHERE id=campaign)''',
            (p['id'],now,game.mode,variant,seat in (game.winner or ())))

def claim_campaign(uid, key, slot=None):
    if type(key) is not int: raise RuleError('请选择活动。')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT * FROM campaigns WHERE id=? AND id NOT IN (SELECT id FROM deleted_campaigns)',(key,)).fetchone()
        if not row or row['deadline']<=time.time(): raise RuleError('活动不存在或已结束。')
        if row['kind']=='tiers':
            tiers=reward_status(c,row,uid)
            if type(slot) is not int or not 0<=slot<len(tiers) or not tiers[slot]['available']:
                raise RuleError('暂无可领取积分。')
            c.execute('UPDATE reward_progress SET claimed=progress WHERE campaign=? AND user_id=? AND slot=?',(key,uid,slot))
            c.execute('UPDATE users SET points=points+? WHERE id=?',(tiers[slot]['available'],uid))
            return
        if not c.execute('''UPDATE campaign_progress SET claimed=1 WHERE campaign=? AND user_id=?
                            AND claimed=0 AND progress>=?''',(key,uid,row['target'])).rowcount:
            raise RuleError('尚未达标或已经领取。')
        for kind,reward in campaign_rewards(row).items():
            if kind=='points':
                c.execute('UPDATE users SET points=points+? WHERE id=?',(int(reward),uid))
            elif kind=='effects':
                c.execute('INSERT OR IGNORE INTO effects(user_id,effect) VALUES(?,?)',(uid,reward))
            else:
                c.execute('INSERT OR IGNORE INTO title_grants VALUES(?,?)',(uid,reward))

ANNIVERSARY_END = datetime(2027, 2, 17).date()

def anniversary_deleted(c):
    return bool(c.execute('SELECT 1 FROM deleted_campaigns WHERE id=0').fetchone())

def anniversary_status(c, uid):
    if anniversary_deleted(c): return dict(deleted=True,active=False,available=0)
    row = c.execute('SELECT played,claimed FROM anniversary_progress WHERE user_id=?',(uid,)).fetchone()
    played, claimed = row or (0,0)
    active = checkin_day() <= ANNIVERSARY_END
    return dict(active=active, played=played, claimed=claimed, available=(played-claimed)*20 if active else 0)

def anniversary_game(c, players, reason):
    if reason != 'normal' or checkin_day() > ANNIVERSARY_END or anniversary_deleted(c): return
    for uid in {p['id'] for p in players if not p.get('bot') and not p.get('departed')}:
        c.execute('''INSERT INTO anniversary_progress(user_id,played) VALUES(?,1)
                     ON CONFLICT(user_id) DO UPDATE SET played=played+1''',(uid,))
        played = c.execute('SELECT played FROM anniversary_progress WHERE user_id=?',(uid,)).fetchone()[0]
        if played == 7:
            c.execute("INSERT OR IGNORE INTO effects(user_id,effect) VALUES(?,'彩带')",(uid,))
        if played == 15:
            c.execute("INSERT OR IGNORE INTO title_grants VALUES(?,'五年的陪伴')",(uid,))

def claim_anniversary(uid):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        status = anniversary_status(c,uid)
        if not status['active']: raise RuleError('活动已结束。')
        if not status['available']: raise RuleError('暂无可领取积分。')
        c.execute('UPDATE anniversary_progress SET claimed=played WHERE user_id=?',(uid,))
        c.execute('UPDATE users SET points=points+? WHERE id=?',(status['available'],uid))
        return status['available']

def persist_result(room, reason='normal'):
    g = room['game']
    if g.phase != 'over' or room.get('settled'): return
    rated = all(not p.get('bot') for p in room['players'])
    room['rated'] = rated
    delta = 24 if g.mode == 'landlord' else 20
    with db() as c:
        c.execute('INSERT INTO results VALUES(?,?,?,?,?)', (room['matchId'], room['code'], g.mode, json.dumps({'winner': g.winner, 'rated': rated, 'order': g.finished}), int(time.time())))
        anniversary_game(c, room['players'], reason)
        campaign_game(c,room,reason)
        if rated:
            for seat, player in enumerate(room['players']):
                won = seat in g.winner
                balance = c.execute('SELECT points FROM users WHERE id=?',(player['id'],)).fetchone()[0]
                change = delta if won else -min(delta,max(0,balance))
                room.setdefault('ratingChanges',{})[player['id']] = change
                c.execute('UPDATE users SET points = MAX(0,points+?), games=games+1, wins=wins+? WHERE id=?', (change, int(won), player['id']))
                c.execute('INSERT INTO rating_events VALUES(?,?,?)', (room['matchId'], player['id'], change))
    STATS.finish(room, 'completed', reason)
    room['settled'] = True
    if g.mode == 'conveyor':
        from conveyor_skills import rotate_rm
        rotate_rm(room, [k for i in range(len(g.core.skills)) for k in g.core.keys_for(i)])
    g.announce('真人对局已结算积分。' if rated else '练习对局：含AI玩家，本局不计积分。')

def room_of(uid):
    return next((r for r in ROOMS.values() if any(p['id'] == uid and not p.get('departed') for p in r['players'])), None)

def leave_room(room, uid):
    if room.get('game') and room['game'].phase != 'over' and not room.get('single'):
        player = next(p for p in room['players'] if p['id'] == uid)
        player.update(departed=True, autoplay=True, connected=False, audioEnabled=False, seen=0)
        humans = [p for p in room['players'] if not p.get('bot') and not p.get('departed')]
        if room['host'] == uid: room['host'] = humans[0]['id'] if humans else None
        if not humans:
            STATS.finish(room, 'interrupted', 'leave')
            ROOMS.pop(room['code'], None)
        return
    if room.get('game') and room['game'].phase != 'over': STATS.finish(room, 'interrupted', 'leave')
    room['players'] = [p for p in room['players'] if p['id'] != uid]
    reset_skill_order(room)
    room['game'] = None; room.pop('audioEvent', None); room.pop('audioQueue', None)
    humans = [p for p in room['players'] if not p.get('bot') and not p.get('departed')]
    if not humans: del ROOMS[room['code']]
    elif room['host'] == uid:
        room['host'] = humans[0]['id']
        if room['options'].get('_alternate'):
            room.pop('modelConfig', None)
            room.pop('modelSessions', None)
            if room['host'] in MODEL_CONFIG: room['modelConfig'] = MODEL_CONFIG[room['host']].copy()

def audio_waiting(room):
    while not current_audio_waiting(room):
        if not room.get('audioQueue'): return False
        event = room['audioEvent'] = room['audioQueue'].pop(0)
        event['expires'] = time.monotonic() + event.pop('timeout')
    return True

def current_audio_waiting(room):
    event = room.get('audioEvent')
    if not event or time.monotonic() >= event['expires']: return False
    active = {p['id'] for p in room['players'] if not p.get('bot') and p.get('audioEnabled')
              and p['id'] not in room.get('finishedWatch', ()) and time.time() - p.get('seen', 0) < 15}
    return bool((set(event['listeners']) & active) - set(event['acknowledged']))

def queue_audio(room, items):
    room['audioSequence'] = room.get('audioSequence', 0) + 1
    # A suspended browser or a stalled audio request must not lock the table.
    animation_cards = sum(item.get('count', 0) for item in items if 'dealTo' in item and not item.get('voice'))
    timeout = 12 + len(items) + animation_cards * .12
    event = {'id': room['audioSequence'], 'items': items,
                          'listeners': [p['id'] for p in room['players'] if not p.get('bot') and p.get('audioEnabled')],
                          'acknowledged': [], 'expires': time.monotonic() + timeout}
    if audio_waiting(room):
        event['timeout'] = timeout
        room.setdefault('audioQueue', []).append(event)
    else:
        room['audioEvent'] = event
    g = room.get('game')
    if room.get('priorityClock') and (audio_waiting(room) or g and g.mode == 'conveyor' and g.core.pending):
        room['priorityClock'].setdefault('pausedAt', time.time())

OPENING_ACTIONS = {'setup': {'reveal', 'promote', 'confirm'}, 'rps': {'rps'}}

def update_opening_clock(room):
    g = room.get('game')
    if not g or g.phase not in OPENING_ACTIONS:
        room.pop('openingClock', None)
        return
    core = g.core if g.mode == 'conveyor' else g
    key = (room.get('matchId'), g.phase, core.rps_round)
    clock = room.get('openingClock')
    now = time.monotonic()
    if not clock or clock['key'] != key:
        clock = room['openingClock'] = dict(key=key, expires=None)
    if clock['expires'] is None and not audio_waiting(room):
        clock['expires'] = now + 10
    if clock['expires'] is not None and now >= clock['expires']:
        old_phase = g.phase
        g.expire_opening()
        room['revision'] += 1
        if old_phase == 'setup':
            items = room.pop('openingVoices', [])
            if items: queue_audio(room, items)
        return update_opening_clock(room)
    return clock

def priority_responder(g):
    if not g or g.phase != 'play' or not g.priority or not g.priority['pending']: return None
    core = g.core if g.mode == 'conveyor' else g
    actor = core.priority['pending'][0]
    return (core.owners[actor] if g.mode == 'conveyor' else actor, actor)

def auto_pass_due(room):
    g = room['game']
    core = g.core if g.mode == 'conveyor' else g
    if g.phase != 'play': return False
    player = room['players'][g.turn]
    if player.get('bot') or player.get('autoplay'): return g.forced_pass()
    key = (room.get('matchId'), room['revision'], core.turn, core.play_number)
    if room.get('passKey') != key:
        forced = core.forced_pass(ordinary=True)
        room['passKey'] = key
        room['passAt'] = time.monotonic() + 5 if forced else None
    return room.get('passAt') is not None and time.monotonic() >= room['passAt']

def update_priority_clock(room, expire=True):
    g = room.get('game')
    responder = priority_responder(g)
    if not responder or room.get('single'):
        room.pop('priorityClock', None); return
    seat, actor = responder
    if actor == (g.core.turn if g.mode == 'conveyor' else g.turn):
        room.pop('priorityClock', None); return
    key = (room.get('matchId'), g.play_number, actor)
    clock = room.get('priorityClock')
    now = time.time()
    if not clock or clock['key'] != key:
        clock = room['priorityClock'] = dict(key=key, seat=seat, actor=actor, expires=now+10)
        room['revision'] += 1
    if audio_waiting(room) or g.mode == 'conveyor' and g.core.pending:
        clock.setdefault('pausedAt', now)
        return
    if 'pausedAt' in clock: clock['expires'] += now - clock.pop('pausedAt')
    if expire and now >= clock['expires']:
        perform_game_action(room, seat, {'action':'priority-decline', **({'actor':actor} if g.mode == 'conveyor' else {})})
        room.pop('priorityClock', None); room['revision'] += 1

def opening_keep(game, action):
    return game and game.mode == 'conveyor' and game.phase == 'draft' and action == 'keep'


def perform_game_action(room, seat, move):
    clock = room.get('priorityClock')
    g = room['game']
    pressure = g.mode == 'conveyor' and move.get('action') == 'skill' and move.get('skillKey',g.core.skills[g.actor(seat, move.get('actor'))]) in ('pressure','mutation')
    pressure = pressure or (g.mode=='conveyor' and move.get('action')=='skill' and move.get('effect')=='retrieve' and move.get('skillKey',g.core.skills[g.actor(seat,move.get('actor'))])=='stash')
    pressure = pressure or (g.mode=='conveyor' and move.get('action')=='skill' and move.get('effect')=='release' and move.get('skillKey',g.core.skills[g.actor(seat,move.get('actor'))])=='seven')
    choice = g.mode == 'conveyor' and move.get('action') == 'choice' and g.core.pending and g.core.owners[g.core.pending[0]['seat']] == seat
    urgent = move.get('action') == 'urgent'
    responder = priority_responder(g)
    if responder and not pressure and not choice and not urgent:
        actor = g.actor(seat, move.get('actor')) if g.mode == 'conveyor' else seat
        if (seat, actor) != responder:
            raise RuleError('等待优先管牌处理完成。')
        if clock and clock['key'][1:] == (g.play_number, actor) and move['action'] == 'pass':
            move = {**move, 'action': 'priority-decline'}
    drafting = opening_keep(g, move['action'])
    if not drafting and audio_waiting(room) and (room['players'][seat].get('bot') or room['players'][seat].get('autoplay')): raise RuleError('等待本次行动播报完成。')
    if move['action'] == 'reaction-decline':
        g.action(seat, **move)
        return
    action = move['action']
    if action in OPENING_ACTIONS.get(g.phase, ()):
        g.action(seat, **move)
        if action in ('reveal', 'promote'):
            items = room.setdefault('openingVoices', [])
            items.append({'voice': action})
            if action == 'promote': items.append({'voice': '单张-' + str(move['rank'])})
        return
    core = g.core if g.mode == 'conveyor' else g
    previous_plays = core.seat_plays[:]
    previous = g.last_voice_play; old_phase = g.phase
    reported = set(g.reported) if g.mode != 'conveyor' else set()
    g.action(seat, **move)
    if g.mode=='conveyor':
        for actor in core.four_reports:
            owner=core.owners[actor]
            room.setdefault('bubbles',{})[room['players'][owner]['id']]=dict(text='我只剩4张牌了',expires=time.time()+6)
    else: g.finish_setup()
    if g.mode != 'conveyor':
        for reporter in g.reported - reported:
            room.setdefault('bubbles', {})[room['players'][reporter]['id']] = dict(text='我只剩%d张牌了' % g.report_counts[reporter], expires=time.time()+6)
    room.pop('idleWait', None)
    if drafting:
        # One confirmation for the whole table. An in-progress deal keeps playing.
        if len(g.core.drafted) == len(room['players']) and not audio_waiting(room):
            queue_audio(room, [{'voice': 'cv-keep'}])
        return
    items = []
    silent_requests = ('pass', 'priority-decline')
    labels = {'bid': 'bid-' + str(move.get('value', 0)), 'urgent': 'urgent', 'auto': 'urgent', 'tribute-pick': 'tribute-pick', 'tribute-return': 'tribute-return'}
    if g.last_voice_play is not previous:
        play = g.last_voice_play; kind = play['kind']
        key = kind + '-' + str(printed_rank(play['ranks'][0])) if kind in ('单张', '对子') else kind
        if kind == '死点': key = '点'
        if '张飞机' in kind: key = '飞机带对' if kind.endswith('对') else '飞机带单' if '带' in kind else '飞机'
        if g.mode == 'conveyor' and 'twins' in g.core.keys_for(play['seat']):
            items.append({'text':g.core.name(play['seat'])+'出牌'})
        items += [{'effect': 'play'}, {'voice': key}]
    elif action not in silent_requests:
        items.append({'voice': labels.get(action, action)})
    if g.phase == 'over' and old_phase != 'over': items.append({'effect': 'result'})
    if room.get('mode') == 'conveyor':
        reports = getattr(g.core, 'action_reports', [])
        played = g.last_voice_play is not previous
        actor = move.get('actor', g.actor(seat))
        if not played and action not in silent_requests:
            key = 'cv-urgent-' + move.get('effect', 'discard') if action == 'urgent' else 'cv-skill-' + move.get('skillKey',g.core.skills[actor]) if action == 'skill' else 'cv-choice' if action == 'choice' else labels.get(action, 'cv-action')
            if key in ('cv-urgent-silence', 'cv-urgent-judge-boost', 'cv-skill-mutation'): key = 'cv-action'
            items = [{'voice': key}]
        for report in reports:
            count = re.search(r'获得(\d+)张牌', report)
            if count: continue
            elif '牌堆已轮回' in report: items.append({'voice':'cv-recycle'})
            elif '完成出牌，第' in report: items.append({'voice':'cv-finish'})
            for verb in ('买入', '拾取', '赠送', '弃置'):
                if verb not in report: continue
                detail = report.split(verb, 1)[1]
                for suit, label in re.findall(r'(黑桃|红桃|梅花|方片)?(小王|大王|急|10|[3-9JQKA2])', detail):
                    if suit: items.append({'voice':'cv-suit-' + {'黑桃':'S','红桃':'H','梅花':'C','方片':'D'}[suit]})
                    rank = next((r for r, name in LABELS.items() if name == label), None)
                    if rank and rank != 18: items.append({'voice':'单张-' + str(rank)})
                break
        for target, count in getattr(g.core, 'action_gains', []):
            items.append({'dealTo':g.core.owners[target], 'count':count})
            items.append({'voice':'cv-deal-' + str(count) if count <= 30 else 'cv-deal', 'recipient':room['players'][g.core.owners[target]]['id'], 'dealTo':g.core.owners[target], 'count':count})
        if g.phase == 'over' and old_phase != 'over' and not any(i.get('effect') == 'result' for i in items): items.append({'effect':'result'})
    items.extend({'voice': 'pass'} for before, after in zip(previous_plays, core.seat_plays)
                 if after is not before and after and after.get('passed'))
    if items: queue_audio(room, items)

CHAT_PHRASES = (
    '恶性bug！！！','四个10你出',
    '回上不管你',
    '悲', '你能秒我？', '你可以来点核', '爽！爽爽爽！', 'どうぞ。',
    '白居易！', '那我就跑了。', '急了。', '脑子不清醒？',
)

def matchable(room, mode=None):
    return (room['code'] != RESERVED_ROOM and not room.get('single') and not room['options'].get('_alternate')
            and room['options'].get('allowMatching') is True and (mode is None or ('brawl' if room['options'].get('skillCount') else room['mode']) == mode)
            and (not room.get('game') or room['game'].phase == 'over') and len(room['players']) < MODES[room['mode']]
            and any(p['id'] == room['host'] and not p.get('bot') and p.get('connected') and time.time() - p.get('seen', 0) < 15 for p in room['players']))

def match_counts():
    return {mode: sum(matchable(r, mode) for r in ROOMS.values()) for mode in (*MODES,'brawl')}

def can_watch_finished(game, seat):
    return bool(game and game.phase == 'play' and seat is not None and seat in game.finished and seat not in game.urgent_last)

def room_view(room, uid):
    player_seat = next((i for i, p in enumerate(room['players']) if p['id'] == uid and not p.get('departed')), None)
    audio_waiting(room)
    opening = update_opening_clock(room)
    g = None if room.get('preparingNext') else room.get('game')
    finished_watch = can_watch_finished(g, player_seat) and uid in room.get('finishedWatch', ())
    seat = None if finished_watch else player_seat
    spectator = seat is None
    game = None
    if g:
        update_priority_clock(room, expire=False)
        clock = room.get('priorityClock')
        owns_clock = bool(clock and clock['seat'] == seat)
        responder = priority_responder(g)
        owns_response = bool(responder and responder[0] == seat)
        game = g.view(seat, priority_actor=responder[1] if owns_response else None) if g.mode == 'conveyor' else g.view(seat)
        core = g.core if g.mode == 'conveyor' else g
        if g.phase == 'over' and room.get('rated') and not spectator:
            game['ratingChange'] = room.get('ratingChanges',{}).get(uid)
        if core.last_voice_play:
            actor = core.last_voice_play['seat']
            owner = core.owners[actor] if g.mode == 'conveyor' else actor
            game['playEffect'] = room.get('playEffects',{}).get(room['players'][owner]['id'])
        shown = room.get('shownSeats', ()) if room.get('shownMatch') == room.get('matchId') else ()
        watching = finished_watch or (spectator and room['options'].get('allowSpectators') and not room.get('single'))
        game['publicHands'] = core.public_hands(None if watching else shown)
        if g.mode=='conveyor' and not watching:
            game['publicHands'].extend(dict(owner=core.owners[i],actor=i,cards=core.visible_hand(i))
                for i,state in enumerate(core.resources) if state.get('reveal') and core.owners[i] not in shown)
            if g.phase == 'play':
                game['publicHands'] = [h for h in game['publicHands']
                    if h['owner'] != seat or not core.resources[h['actor']]['blind']]
        if g.mode != 'conveyor' and not watching and g.phase != 'over':
            game['tension'] = any(0 < initial and len(hand) * 10 <= initial * 3 for hand, initial in zip(core.hands, core.initial_counts))
            if g.mode != 'landlord':
                visible = {seat, *shown, *core.reported}
                game['counts'] = [count if owner in visible else None for owner, count in enumerate(game['counts'])]
        if opening:
            expires = opening['expires']
            game['openingClock'] = {'round':opening['key'][2], 'waiting':expires is None,
                                    'remaining':10 if expires is None else max(0, math.ceil(expires - time.monotonic()))}
        if (seat == g.turn and room.get('passAt') is not None
                and room.get('passKey') == (room.get('matchId'), room['revision'], core.turn, core.play_number)):
            game['autoPassSeconds'] = max(0, math.ceil(room['passAt'] - time.monotonic()))
        game['priorityWaiting'] = bool(clock or g.priority_paused())
        if responder and not owns_response: game['response'] = None
        game['priority'] = {'moves':game['response']['moves']} if game['response'] else None
        if game['phase'] == 'setup':
            game['confirmationSeats'] = sorted({core.owners[s] if g.mode == 'conveyor' else s for s in core.confirmation_seats()})
        game['priorityClock'] = {'mine':owns_clock, 'paused':'pausedAt' in clock,
                                 'remaining':max(0, math.ceil(clock['expires']-clock.get('pausedAt', time.time())))} if clock else None

    previous = room.get('game') if room.get('preparingNext') else None
    grades = [3 + score for score in previous.scores] if previous and not previous.round_complete else []
    if room['mode']=='guandan':
        scores=previous.scores if previous and not previous.round_complete else [0,0]
        grades=[GUANDAN_LEVELS[scores[i%2]] for i in range(4)]
    if room['mode']=='standard' and grades:
        grades = [grades[i % 2] for i in range(4)]
    with db() as c:
        avatars=dict(c.execute('SELECT user_id,version FROM avatars WHERE user_id IN (?,?,?,?)',
                               ([p['id'] for p in room['players'] if not p.get('bot')]+[None]*4)[:4]))
    return {'skillFirst': room.get('skillFirst'), 'skillTurn': skill_turn(room) if not g else None, 'seatGrades': grades, 'single': bool(room.get('single')), 'code': room['code'], 'mode': room['mode'], 'host': room['host'], 'seat': seat, 'finishedWatch':finished_watch, 'viewSeat':player_seat,
            'canWatchFinished':not spectator and can_watch_finished(g, seat), 'players': [dict({k: p.get(k) for k in ('id', 'name', 'bot', 'model', 'connected', 'autoplay', 'skill', 'skillSet', 'botSkill')}, **({'avatar':avatars[p['id']]} if not p.get('bot') and p['id'] in avatars else {})) for p in room['players']],
            'skills': skill_catalog(room['options']) if room['mode'] == 'conveyor' else [], 'spectator': spectator, 'matchId': room.get('matchId'), 'capacity': MODES[room['mode']], 'options': {k:v for k,v in room['options'].items() if not k.startswith('_')}, 'rated': all(not p.get('bot') for p in room['players']), 'canLeave': bool(room['options'].get('_alternate')),
            'audioEvent': {'id':room['audioEvent']['id'], 'items':[{k:v for k,v in item.items() if k != 'recipient'} for item in room['audioEvent']['items'] if 'recipient' not in item or item['recipient'] == uid]} if room.get('audioEvent') and not spectator else None, 'audioWaiting': audio_waiting(room) if not spectator else False, 'bubbles': {str(i): room['bubbles'][p['id']]['text'] for i, p in enumerate(room['players']) if room.get('bubbles', {}).get(p['id'], {}).get('expires', 0) > time.time()}, 'game': game, 'revision': room['revision']}

def validate_endpoint(endpoint):
    parsed = urllib.parse.urlsplit(endpoint)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.fragment or parsed.query:
        raise RuleError('模型地址应为 HTTPS API 地址，不含账号、查询参数或片段。')
    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
        if any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses): raise RuleError('模型API必须使用公网地址。')
    except socket.gaierror: raise RuleError('无法解析模型API地址。')
    return endpoint.rstrip('/')

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs): return None

def model_move(config, g, seat, fallback, memory=None, active=lambda: True, shown=()):
    core = g.core if g.mode == 'conveyor' else g
    actor = fallback.get('actor', seat)
    moves = alternatives(g, core, actor, {k: v for k, v in fallback.items() if k != 'actor'})
    if len(moves) == 1:
        return fallback, {'attempts': []}, None

    deepseek = urllib.parse.urlsplit(config['endpoint']).hostname == 'api.deepseek.com'

    def choose(packet, count):
        endpoint = validate_endpoint(config['endpoint'])
        if not endpoint.endswith('/chat/completions'): endpoint += '/chat/completions'
        payload = model_payload(config['model'], packet, thinking=False if deepseek else None)
        req = urllib.request.Request(endpoint, data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + config['key']})
        with urllib.request.build_opener(NoRedirect).open(req, timeout=12) as response:
            return read_model_reply(response, count)

    move, api, next_memory = request_decision(g, core, seat, actor, moves, memory, choose, active=active, shown=shown, reuse_history=deepseek)
    if move and g.mode == 'conveyor':
        move = {**move, 'actor':actor}
    return move or fallback, api, next_memory

def tick_bot(code, seat, version, snapshot, config, match_id=None, fallback=None, opening_key=None):
    try:
        fallback = fallback if fallback is not None else snapshot.bot_action(seat)
        if not fallback: return
        actor = fallback.get('actor', seat)
        def active():
            with LOCK:
                room = ROOMS.get(code)
                if not room or match_id is not None and room.get('matchId') != match_id: return False
                if room.get('modelConfig', {}) != config: return False
                if opening_key:
                    clock = update_opening_clock(room)
                    return (clock and clock['key'] == opening_key
                            and room['game'].bot_action(seat) is not None)
                return (opening_keep(room.get('game'), fallback['action']) or
                        room['revision'] == version and not audio_waiting(room))
        with LOCK:
            if not active(): return
            room = ROOMS[code]
            memories = room.setdefault('modelSessions', {})
            shown = tuple(room.get('shownSeats', ())) if room.get('shownMatch') == room.get('matchId') else ()
        move, api, memory = model_move(config, snapshot, seat, fallback, memories.get(actor), active, shown)
        with LOCK:
            for attempt in api['attempts']:
                STATS.ai(config.get('model', 'unknown'), 'error' in attempt, attempt['milliseconds'] / 1000, attempt.get('usage'))
            if not active(): return
            try:
                perform_game_action(room, seat, move)
                if memory is not None: memories[actor] = memory
                room['revision'] += 1
                persist_result(room)
            except RuleError: pass
    finally:
        with LOCK: BOT_BUSY.discard((code, opening_key, seat) if opening_key else code)

def update_autoplay(room):
    g = room.get('game')
    if room.get('single') or not g or g.phase == 'over':
        room.pop('idleWait', None)
        return
    now = time.time()
    def take_over(seat):
        player = room['players'][seat]
        if player.get('bot') or player.get('autoplay') or seat in g.finished: return
        player['autoplay'] = True
        room['revision'] += 1
        g.announce(player['name'] + '已自动托管。')
    for seat, player in enumerate(room['players']):
        if player['id'] == room['host'] and now - player.get('seen', 0) >= 15:
            player['connected'] = False
            take_over(seat)
    if audio_waiting(room) or g.phase != 'play':
        room.pop('idleWait', None)
        return
    if room.get('mode') == 'conveyor' and g.core.pending: waiting = [g.core.owners[g.core.pending[0]['seat']]]
    else: waiting = g.priority['pending'] if g.priority_paused() else [g.turn]
    old = room.get('idleWait', {})
    room['idleWait'] = {seat: old.get(seat, now) for seat in waiting if seat not in g.finished and not (room['players'][seat].get('bot') or room['players'][seat].get('autoplay'))}
    for seat, since in room['idleWait'].items():
        if now - since >= 60: take_over(seat)

def bot_ready(room):
    key = (room.get('matchId'), room['revision'])
    if room.get('botTurnKey') != key:
        room['botTurnKey'] = key
        room['botReadyAt'] = time.monotonic() + 1
    return time.monotonic() >= room['botReadyAt']

def expire_mutation(room):
    game = room['game']
    if game.mode != 'conveyor' or not game.core.pending: return False
    q = game.core.pending[0]
    if q['kind'] != 'mutation-window' or time.monotonic() < q['expires']: return False
    actor = q['seat']
    game.action(game.core.owners[actor], 'choice', actor=actor, value=0)
    room['revision'] += 1
    persist_result(room)
    return True

def bot_loop():
    while True:
        time.sleep(.2 if ROOMS else .9)
        with LOCK:
            for room in list(ROOMS.values()):
                g = room.get('game')
                if not g or g.phase == 'over': continue
                if expire_mutation(room): continue
                opening = update_opening_clock(room)
                opening_key = opening['key'] if opening else None
                update_autoplay(room)
                update_priority_clock(room)
                waiting_for_bot = g.phase == 'play' and not bot_ready(room)
                selecting = g.mode == 'conveyor' and g.phase == 'draft' and not g.core.pending
                if not opening_key and room['code'] in BOT_BUSY or not selecting and audio_waiting(room): continue
                clock = room.get('priorityClock') if not (g.mode == 'conveyor' and g.core.pending) else None
                responder = priority_responder(g) if not (g.mode == 'conveyor' and g.core.pending) else None
                if clock and not room['players'][clock['seat']].get('autoplay'): continue
                if g.priority_paused(): continue
                if not responder and auto_pass_due(room):
                    perform_game_action(room, g.turn, {'action': 'pass'})
                    if g.mode=='conveyor': persist_result(room)
                    room['revision'] += 1
                    continue
                config = room.get('modelConfig')
                if g.mode == 'conveyor':
                    for actor in g.core.players:
                        actor['model'] = bool(config and room['players'][actor['owner']].get('model'))
                for seat in bot_turn_order(g):
                    p = room['players'][seat]
                    if responder and responder[0] != seat: continue
                    if not (p.get('bot') or p.get('autoplay')): continue
                    if waiting_for_bot and p.get('bot'): continue
                    job = (room['code'], opening_key, seat) if opening_key else room['code']
                    if job in BOT_BUSY: continue
                    move = g.bot_action(seat)
                    if not move: continue
                    if config and p.get('bot') and p.get('model'):
                        BOT_BUSY.add(job)
                        threading.Thread(target=tick_bot, args=(room['code'], seat, room['revision'], copy.deepcopy(g), config.copy(), room['matchId'], move, opening_key), daemon=True).start()
                    else:
                        try:
                            perform_game_action(room, seat, move)
                            room['revision'] += 1
                            persist_result(room)
                        except RuleError as e: g.announce('AI出牌失败：' + str(e))
                    break

class Handler(BaseHTTPRequestHandler):
    server_version = 'PaperPoker/1.0'
    def log_message(self, format, *args):
        # Avoid logging request bodies, model keys, passwords, or cookies.
        if '/api/state' not in args[0]: super().log_message(format, *args)

    def respond(self, data, status=200, cookie=None):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        if cookie: self.send_header('Set-Cookie', cookie)
        self.end_headers()
        self.wfile.write(body)

    def session(self):
        cookie = http.cookies.SimpleCookie()
        try: cookie.load(self.headers.get('Cookie', ''))
        except http.cookies.CookieError: return None
        token = cookie.get('poker_session')
        if not token: return None
        with db() as c:
            return c.execute('''SELECT users.*, EXISTS(SELECT 1 FROM playtest_access WHERE user_id=users.id) AS can_playtest
                                FROM users JOIN sessions ON users.id=sessions.user_id WHERE token=? AND expires>?''',
                             (token.value, int(time.time()))).fetchone()

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == '/api/playtest' or path.startswith('/api/playtest/'):
            return WEB_PLAYTEST.get(self, DB_PATH.parent, self.session(), path)
        if path.startswith('/api/'):
            with LOCK:
                user = self.session()
                if path == '/api/health': return self.respond({'ok': True, 'port': self.server.server_port})
                if path == '/api/state':
                    if not user: return self.respond({'user': None, 'room': None, 'matchCounts': match_counts(), 'features': {'wildUrgent': False, 'conveyorSkills': skill_catalog({}), 'chatPhrases': CHAT_PHRASES}})
                    if self.headers.get('X-Poker-Audio') != '0': STATS.activity(user['id'])
                    room = room_of(user['id'])
                    if room:
                        p = next(p for p in room['players'] if p['id'] == user['id'])
                        p['connected'] = True; p['seen'] = time.time(); p['audioEnabled'] = self.headers.get('X-Poker-Audio') == '1'
                        for p in room['players']:
                            if not p.get('bot'): p['connected'] = time.time() - p.get('seen', 0) < 15
                    if not room:
                        room = ROOMS.get(WATCHING.get(user['id']))
                        if room and not room['options'].get('allowSpectators'): room = None
                        if not room: WATCHING.pop(user['id'], None)
                    with db() as c:
                        extras = [dict(r) for r in c.execute('SELECT * FROM checkin_extras ORDER BY day,id')] if skill_admin(user) else None
                        campaigns = campaign_list(c,user['id'])
                        anniversary = anniversary_status(c,user['id'])
                        checkin = checkin_status(c.execute('SELECT * FROM daily_checkins WHERE user_id=?', (user['id'],)).fetchone(), checkin_day())
                    return self.respond({'campaigns': campaigns, 'anniversary': anniversary, 'checkin': checkin, 'matchCounts': match_counts(), 'features': {**({'checkinExtras':extras,'today':checkin_day().isoformat()} if extras is not None else {}), 'wildUrgent': False, 'conveyorSkills': skill_catalog({}), 'chatPhrases': CHAT_PHRASES, 'playtest': bool(user['can_playtest']), 'shop': SHOP, 'skillAdmin': skill_admin(user)}, 'user': user_view(user, True), 'room': room_view(room, user['id']) if room else None, 'preferences': {'configured': user['id'] in MODEL_CONFIG, **{k: v for k, v in MODEL_CONFIG.get(user['id'], {}).items() if k != 'key'}}})
                if not user: return self.respond({'error': '请先登录。'}, 401)
                if path == '/api/avatar':
                    version=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('v',[''])[0]
                    with db() as c:
                        row=c.execute('SELECT image FROM avatars WHERE version=?',(version,)).fetchone()
                    if not row: return self.respond({'error':'头像不存在'},404)
                    self.send_response(200)
                    self.send_header('Content-Type','image/jpeg')
                    self.send_header('X-Content-Type-Options','nosniff')
                    self.send_header('Cache-Control','private, max-age=86400')
                    self.send_header('Content-Length',str(len(row[0])))
                    self.end_headers()
                    self.wfile.write(row[0])
                    return
                if path == '/api/leaderboard':
                    query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    target = query.get('roomPlayer')
                    ranked = query.get('rankPlayer')
                    with db() as c:
                        if target:
                            room = room_of(user['id'])
                            if not room:
                                room = ROOMS.get(WATCHING.get(user['id']))
                                if room and not room['options'].get('allowSpectators'): room = None
                            if not room or not any(str(p['id']) == target[0] and not p.get('bot') for p in room['players']):
                                return self.respond({'error': '玩家已离桌。'}, 404)
                            users = c.execute('SELECT id, username, nickname, points, wins, games, title FROM users WHERE id=?', (target[0],)).fetchall()
                        else:
                            users = c.execute('SELECT * FROM users ORDER BY points DESC, wins DESC LIMIT 50').fetchall()
                            if ranked:
                                users = [u for u in users if str(u['id']) == ranked[0]]
                                if not users: return self.respond({'error':'玩家已离榜。'},404)
                        players=[user_view(u) for u in users]
                        for player, row in zip(players, users):
                            if target or ranked: player['accountName'] = row['username']
                            avatar=c.execute('SELECT version FROM avatars WHERE user_id=?',(player['id'],)).fetchone()
                            if avatar: player['avatar']=avatar[0]
                            if not target:
                                effect=c.execute('SELECT effect FROM effects WHERE user_id=? AND equipped=1',(player['id'],)).fetchone()
                                player['effect']=effect[0] if effect else ''
                    return self.respond({'players':players})
                if path == '/api/history':
                    with db() as c:
                        rows = c.execute('SELECT results.mode, results.created, rating_events.delta FROM rating_events JOIN results ON result_id=results.id WHERE user_id=? ORDER BY created DESC LIMIT 20', (user['id'],)).fetchall()
                    return self.respond({'history': [dict(r) for r in rows]})
                return self.respond({'error': '接口不存在。'}, 404)
        filename = 'index.html' if path == '/' else path.lstrip('/')
        file = (ROOT / 'public' / filename).resolve()
        if not file.is_relative_to(ROOT / 'public') or not file.is_file(): return self.respond({'error': '页面不存在。'}, 404)
        content = file.read_bytes()
        if file.name == 'index.html':
            for asset in ('app.js', 'conveyor.js', 'audio.js', 'style.css', 'splashes.js', 'playtest.js'):
                version = hashlib.sha256((ROOT / 'public' / asset).read_bytes()).hexdigest()[:12]
                content = content.replace(('/' + asset + '"').encode(), ('/' + asset + '?v=' + version + '"').encode())
        self.send_response(200)
        self.send_header('Content-Type', {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml', '.json': 'application/json', '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.ogg': 'audio/ogg', '.m4a': 'audio/mp4'}.get(file.suffix, 'application/octet-stream'))
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('CDN-Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; media-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers(); self.wfile.write(content)

    def do_POST(self):
        # Reject cross-origin requests even if a browser attaches a session cookie.
        origin = self.headers.get('Origin')
        if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get('Host'): return self.respond({'error': '跨站请求被拒绝。'}, 403)
        try:
            size = int(self.headers.get('Content-Length', '0'))
            limit=1400000 if urllib.parse.urlsplit(self.path).path=='/api/avatar' else 16384
            if not 0 < size <= limit: return self.respond({'error': '请求大小无效。'}, 400)
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict): raise ValueError()
            path = urllib.parse.urlsplit(self.path).path
            if path == '/api/playtest' or path.startswith('/api/playtest/'):
                return WEB_PLAYTEST.post(self, DB_PATH.parent, self.session(), path, body)
            with LOCK: self.post(path, body)
        except (RuleError, ValueError, TypeError, KeyError) as e:
            self.respond({'error': str(e) if isinstance(e, RuleError) else '请求参数无效。'}, 400)
        except Exception:
            import traceback
            traceback.print_exc()
            self.respond({'error': '服务暂时无法处理请求。'}, 500)

    def post(self, path, b):
        if path in ('/api/register', '/api/login'):
            ip = self.client_address[0]
            attempts = ATTEMPTS.setdefault(ip, [])
            attempts[:] = [t for t in attempts if time.time() - t < 60]
            if len(attempts) >= 20: return self.respond({'error': '请求过于频繁，请稍后再试。'}, 429)
            attempts.append(time.time())
            name, password = b.get('name', ''), b.get('password', '')
            if not isinstance(name, str) or not isinstance(password, str): raise RuleError('账号名与密码格式无效。')
            name = name.strip()
            if not 2 <= len(name) <= 18 or not 8 <= len(password) <= 128: raise RuleError('账号名为2–18个字符，密码为8–128个字符。')
            if any(ord(c) < 32 for c in name): raise RuleError('账号名包含无效字符。')
            with db() as c:
                if path == '/api/register':
                    salt = secrets.token_hex(16)
                    hashed = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600000).hex()
                    try: c.execute('INSERT INTO users(username,salt,password,created) VALUES(?,?,?,?)', (name, salt, hashed, int(time.time())))
                    except sqlite3.IntegrityError: raise RuleError('这个账号名已被注册。')
                user = c.execute('SELECT * FROM users WHERE username=?', (name,)).fetchone()
                if not user or not secrets.compare_digest(user['password'], hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(user['salt']), 600000).hex()): raise RuleError('账号名或密码不正确。')
                token = secrets.token_urlsafe(32)
                c.execute('INSERT INTO sessions VALUES(?,?,?)', (token, user['id'], int(time.time()) + 7 * 86400))
            secure = '; Secure' if self.headers.get('X-Forwarded-Proto') == 'https' or self.headers.get('Origin', '').startswith('https://') else ''
            STATS.activity(user['id'])
            return self.respond({'user': user_view(user)}, cookie='poker_session=' + token + '; HttpOnly; SameSite=Lax; Path=/; Max-Age=604800' + secure)
        user = self.session()
        if not user: return self.respond({'error': '请先登录。'}, 401)
        uid = user['id']
        if path != '/api/play-preview' and self.headers.get('X-Poker-Audio') != '0': STATS.activity(uid)
        if path == '/api/avatar':
            image=avatar_bytes(b.get('image'))
            with db() as c:
                c.execute('''INSERT INTO avatars VALUES(?,?,?) ON CONFLICT(user_id)
                    DO UPDATE SET version=excluded.version,image=excluded.image''',(uid,secrets.token_hex(16),image))
            return self.respond({'ok':True})
        if path == '/api/shop':
            shop_action(uid,b)
            return self.respond({'ok':True})
        if path == '/api/campaign-delete':
            delete_campaign(user,b.get('id'))
            return self.respond({'ok':True})
        if path == '/api/campaign-create':
            return self.respond({'id':create_campaign(user,b)})
        if path == '/api/campaign-claim':
            claim_campaign(uid,b.get('id'),b.get('slot'))
            return self.respond({'ok':True})
        if path == '/api/anniversary-claim':
            return self.respond({'reward':claim_anniversary(uid)})
        if path in ('/api/checkin-extra','/api/checkin-extra-delete'):
            edit_checkin_extra(user,b,path.endswith('-delete'))
            return self.respond({'ok':True})
        if path == '/api/checkin':
            return self.respond({'checkin': daily_checkin(uid)})
        if path == '/api/logout':
            WATCHING.pop(uid, None)
            room = room_of(uid)
            if room and room['options'].get('_alternate'):
                leave_room(room, uid); room['revision'] += 1
            cookie = http.cookies.SimpleCookie(self.headers.get('Cookie', ''))
            with db() as c: c.execute('DELETE FROM sessions WHERE token=?', (cookie['poker_session'].value,))
            return self.respond({'ok': True}, cookie='poker_session=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0')
        if path == '/api/model-settings':
            if b.get('clear') is True:
                MODEL_CONFIG.pop(uid, None)
                for r in ROOMS.values():
                    if r['host'] == uid:
                        r.pop('modelConfig', None)
                        r.pop('modelSessions', None)
                        r['revision'] += 1
                return self.respond({'ok': True})
            endpoint = validate_endpoint(str(b.get('endpoint', '')))
            key = str(b.get('key', '')).strip() or MODEL_CONFIG.get(uid, {}).get('key', '')
            model = str(b.get('model', '')).strip()
            if not key or not model or len(key) > 4096 or len(model) > 100 or '\n' in key or '\r' in key: raise RuleError('请输入有效的API密钥和模型名称。')
            MODEL_CONFIG[uid] = {'endpoint': endpoint, 'key': key, 'model': model}
            for r in ROOMS.values():
                if r['host'] == uid:
                    r['modelConfig'] = MODEL_CONFIG[uid].copy()
                    r.pop('modelSessions', None)
                    r['revision'] += 1
            return self.respond({'ok': True})
        if path == '/api/skill-status':
            if not skill_admin(user): raise RuleError('需要管理员权限。')
            key, disabled = b.get('skill'), b.get('disabled')
            if not isinstance(key,str) or key not in SKILLS or type(disabled) is not bool: raise RuleError('无效的技能设置。')
            with db() as c:
                c.execute('INSERT OR IGNORE INTO disabled_skills VALUES (?)' if disabled else 'DELETE FROM disabled_skills WHERE skill=?', (key,))
            (DISABLED.add if disabled else DISABLED.discard)(key)
            for r in ROOMS.values():
                if r['mode'] != 'conveyor': continue
                if not r.get('game') or r['game'].phase == 'over':
                    clear_disabled(r)
                    r['revision'] += 1
            return self.respond({'ok':True})
        if path == '/api/account':
            current = b.get('currentPassword', '')
            if not isinstance(current, str) or not secrets.compare_digest(user['password'], hashlib.pbkdf2_hmac('sha256', current.encode(), bytes.fromhex(user['salt']), 600000).hex()): raise RuleError('当前密码不正确。')
            name, password = b.get('nickname', b.get('name', display_name(user))), b.get('newPassword', '')
            if not isinstance(name, str) or not isinstance(password, str): raise RuleError('账号信息格式无效。')
            title = b.get('title', user_view(user, True)['title'])
            if title != '' and title not in user_view(user, True)['titles']: raise RuleError('尚未获得该称号。')
            name = name.strip()
            if not 2 <= len(name) <= 18 or any(ord(c) < 32 for c in name): raise RuleError('昵称为2–18个字符，不含控制字符。')
            if password and not 8 <= len(password) <= 128: raise RuleError('新密码为8–128个字符。')
            salt, hashed = user['salt'], user['password']
            if password:
                salt = secrets.token_hex(16)
                hashed = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600000).hex()
            with db() as c:
                c.execute('UPDATE users SET nickname=?,salt=?,password=?,title=? WHERE id=?', (name, salt, hashed, title, uid))
                if password:
                    cookie = http.cookies.SimpleCookie(self.headers.get('Cookie', ''))
                    c.execute('DELETE FROM sessions WHERE user_id=? AND token!=?', (uid, cookie['poker_session'].value))
            for r in ROOMS.values():
                for p in r['players']:
                    if p['id'] == uid: p['name'] = name; r['revision'] += 1
            return self.respond({'ok': True})
        room = room_of(uid)
        if path == '/api/watch':
            if room: raise RuleError('请先离开当前房间。')
            target = ROOMS.get(str(b.get('code', '')).strip())
            if not target or target.get('single') or not target['options'].get('allowSpectators'): raise RuleError('房间不存在或不允许观战。')
            WATCHING[uid] = target['code']
            return self.respond({'ok': True, 'room': room_view(target, uid)})
        if path == '/api/leave' and not room and uid in WATCHING:
            WATCHING.pop(uid, None)
            return self.respond({'ok': True, 'room': None})
        if path == '/api/match':
            if room: raise RuleError('请先离开当前房间。')
            mode = b.get('mode')
            if mode not in (*MODES,'brawl'): raise RuleError('未知玩法。')
            target = next((r for r in ROOMS.values() if matchable(r, mode)), None)
            if not target: raise RuleError('暂无可匹配房间，可先创建房间。')
            b = {'code': target['code']}; path = '/api/join'
        reserved = path == '/api/join' and str(b.get('code', '')).strip() == RESERVED_ROOM
        single = path == '/api/join' and b.get('single') is True
        if single and not reserved: raise RuleError('房间不存在，请检查六位房间号。')
        if path == '/api/create' or reserved and (single or RESERVED_ROOM not in ROOMS):
            if room: raise RuleError('请先离开当前房间。')
            brawl = not reserved and b.get('mode') == 'brawl'
            mode = 'standard' if reserved else 'conveyor' if brawl else b.get('mode', 'landlord')
            if mode not in MODES: raise RuleError('未知玩法。')
            code = ''.join(secrets.choice('0123456789') for _ in range(6))
            while code in ROOMS or code == RESERVED_ROOM: code = ''.join(secrets.choice('0123456789') for _ in range(6))
            if reserved and not single: code = RESERVED_ROOM
            if not isinstance(b.get('options', {}), dict): raise RuleError('房间选项格式无效。')
            options = {k: b.get('options', {}).get(k) is True for k in ('advancedHui', 'advancedDead', 'dlc', 'tribute')}
            for key in ('advancedHui', 'advancedDead'): options[key] = mode in ('standard', 'trio', 'conveyor') and b.get('options', {}).get(key, True) is True
            for key in ('allowMatching', 'allowSpectators'): options[key] = not reserved and not b.get('single') and b.get('options', {}).get(key, True) is True
            options['dlc'] = mode in ('standard','conveyor') and anniversary_options(b.get('options', {}).get('dlc'))
            if mode == 'conveyor':
                options['tribute'] = False
                if brawl:
                    count = b.get('options',{}).get('skillCount',2)
                    if type(count) is not int or not 2 <= count <= 4: raise RuleError('每人可选 2 到 4 个技能。')
                    options['skillCount'] = count
                options['recycle'] = False
                options['firstOutEndsRound'] = b.get('options', {}).get('firstOutEndsRound') is True
                options['rmBan'] = b.get('options', {}).get('rmBan', True) is True
            if mode=='guandan':
                options.update(dlc=False,tribute=True)
            if mode == 'standard' and not reserved:
                point = b.get('options', {}).get('matchPoint', 14)
                if type(point) is not int or point not in (6, 9, 14):
                    raise RuleError('请选择东风、半庄或全庄。')
                options['matchPoint'] = point
            if reserved: options = {'advancedHui': True, 'advancedDead': False, 'dlc': False, 'tribute': False, '_alternate': True}
            room = {'code': code, 'mode': mode, 'host': uid, 'players': [{'id': uid, 'name': display_name(user), 'seen': time.time(), 'connected': True, 'audioEnabled': self.headers.get('X-Poker-Audio') == '1'}], 'options': options, 'game': None, 'revision': 1}
            if b.get('single') is True: room['single'] = True
            WATCHING.pop(uid, None)
            if uid in MODEL_CONFIG: room['modelConfig'] = MODEL_CONFIG[uid].copy()
            ROOMS[code] = room
            if single:
                room['single'] = True
                for number in range(1, 4): room['players'].append({'id': 'bot-' + secrets.token_hex(4), 'name': str(number) + '号', 'bot': True, 'model': False, 'connected': True})
                room['game'] = Game('standard', room['players'], {**options, '_timedOpening':True}, interactive=True)
                room['game'].finish_setup()
                room.pop('idleWait', None)
                room.pop('modelSessions', None)
                with db() as c:
                    room['playEffects'] = {p['id']: row[0] for p in room['players'] if not p.get('bot')
                        if (row := c.execute('SELECT effect FROM effects WHERE user_id=? AND equipped=1',(p['id'],)).fetchone())}
                room['settled'] = False; room['matchId'] = secrets.token_hex(16)
                STATS.start(room)
                room.pop('audioEvent', None); room.pop('audioQueue', None)
                queue_audio(room, [{'effect': 'deal'}, {'voice': 'deal'}])
        elif path == '/api/join':
            if room: raise RuleError('请先离开当前房间。')
            code = str(b.get('code', '')).strip()
            room = ROOMS.get(code)
            if not room: raise RuleError('房间不存在，请检查六位房间号。')
            if room.get('single'): raise RuleError('房间不可加入。')
            if room['game'] and room['game'].phase != 'over': raise RuleError('本房间正在对局。')
            player = {'id': uid, 'name': display_name(user), 'seen': time.time(), 'connected': True, 'audioEnabled': self.headers.get('X-Poker-Audio') == '1'}
            departed = next((p for p in room['players'] if p['id'] == uid and p.get('departed')), None) if reserved else None
            if departed is not None:
                departed.update(player, departed=False, autoplay=False)
            else:
                if len(room['players']) >= MODES[room['mode']]: raise RuleError('房间已满。')
                room['game'] = None
                room['players'].append(player)
                reset_skill_order(room)
            WATCHING.pop(uid, None)
            room['revision'] += 1
        else:
            if not room: raise RuleError('你还没有加入房间。')
            host = room['host'] == uid
            seat = next(i for i, p in enumerate(room['players']) if p['id'] == uid)
            if path == '/api/watch-finished':
                enabled = b.get('enabled')
                if not isinstance(enabled, bool) or not can_watch_finished(room.get('game'), seat):
                    raise RuleError('本局出完牌后才能切换观战。')
                watching = room.setdefault('finishedWatch', set())
                if enabled: watching.add(uid)
                else: watching.discard(uid)
                event = room.get('audioEvent')
                if event and uid not in event['acknowledged']: event['acknowledged'].append(uid)
                return self.respond({'ok': True, 'room': room_view(room, uid)})
            if uid in room.get('finishedWatch', ()) and can_watch_finished(room.get('game'), seat) and path not in ('/api/leave', '/api/audio-ack', '/api/chat'):
                raise RuleError('观战中，请先回到玩家视角。')
            if path == '/api/play-preview':
                g = room['game']
                if not g or g.phase != 'play' or seat in g.finished or room['players'][seat].get('autoplay'):
                    return self.respond({'kind': None})
                if b.get('revision') != room['revision']:
                    return self.respond({'stale': True})
                ids = b.get('ids')
                if not isinstance(ids, list) or not ids or len(ids) > 128 or any(not isinstance(i, str) for i in ids):
                    raise RuleError('请选择手牌。')
                args = {k: b[k] for k in ('actor', 'double') if g.mode == 'conveyor' and k in b}
                try:
                    kind = g.preview_play(seat, ids, b.get('wildcard'), **args)
                except RuleError as error:
                    return self.respond({'kind':None, 'reason':str(error)})
                return self.respond({'kind':kind})
            room['players'][seat]['seen'] = time.time()
            if self.headers.get('X-Poker-Audio') is not None: room['players'][seat]['audioEnabled'] = self.headers.get('X-Poker-Audio') == '1'
            if path == '/api/skill':
                if room['mode'] != 'conveyor' or room.get('game') and room['game'].phase != 'over': raise RuleError('请在开局前选择技能。')
                if room.get('game') and not room.get('preparingNext'): raise RuleError('请先返回准备室。')
                target = b.get('botSeat', seat)
                if type(target) is not int or target != skill_turn(room): raise RuleError('请按顺序选择技能。')
                player = room['players'][target]
                if 'botSeat' in b:
                    if not host or not player.get('bot'): raise RuleError('只有房主可以为 AI 指定技能。')
                key = b.get('skill')
                choices = selectable(room['options'])
                picked = player.get('skillSet',[])
                choices = [k for k in choices if k not in picked]
                if target == room['skillFirst']:
                    choices = [k for k in choices if can_open(k)]
                if not choices: raise RuleError('没有符合首出条件的技能。')
                if player.get('bot') and key is None: key = secrets.choice(choices)
                if key not in choices: raise RuleError('该技能未开放或不能首出。')
                if room['options'].get('skillCount'):
                    player['skillSet'] = picked + [key]
                player['skill'] = picked[0] if picked else key
                room['revision'] += 1
                return self.respond({'ok':True, 'room':room_view(room, uid)})
            if path == '/api/autoplay':
                if not isinstance(b.get('enabled'), bool): raise RuleError('托管状态无效。')
                if b['enabled'] and (not room.get('game') or room['game'].phase == 'over'): raise RuleError('请在对局中开启托管。')
                room['players'][seat]['autoplay'] = b['enabled']
                room.get('idleWait', {}).pop(seat, None)
                room['revision'] += 1
                return self.respond({'ok': True, 'room': room_view(room, uid)})
            if path == '/api/show-hand':
                if not room.get('game') or room['game'].phase == 'over': raise RuleError('请在对局中明牌。')
                if room.get('shownMatch') != room.get('matchId'):
                    room['shownMatch'] = room.get('matchId'); room['shownSeats'] = []
                if seat not in room['shownSeats']: room['shownSeats'].append(seat)
                room['revision'] += 1
                return self.respond({'ok':True, 'room':room_view(room, uid)})
            if path == '/api/chat':
                text = b.get('text')
                if text not in CHAT_PHRASES: raise RuleError('请选择预设发言。')
                if not room.get('game'): raise RuleError('请在牌桌中发言。')
                bubbles = room.setdefault('bubbles', {})
                if bubbles.get(uid, {}).get('sent', 0) > time.time() - 2: raise RuleError('发言太快，请稍候。')
                bubbles[uid] = {'text': text, 'sent': time.time(), 'expires': time.time() + 6}
                return self.respond({'ok': True, 'room': room_view(room, uid)})
            if path == '/api/audio-ack':
                if b.get('code', room['code']) != room['code'] or b.get('matchId', room.get('matchId')) != room.get('matchId'): return self.respond({'ok': True})
                event = room.get('audioEvent')
                if event and b.get('event') == event['id'] and uid not in event['acknowledged']: event['acknowledged'].append(uid)
                return self.respond({'ok': True})
            viewing_hand = path == '/api/action' and room['mode'] == 'conveyor' and b.get('action') == 'focus'
            drafting = path == '/api/action' and opening_keep(room.get('game'), b.get('action'))
            if viewing_hand:
                if not room.get('game') or b.get('matchId', room.get('matchId')) != room.get('matchId'): raise RuleError('对局已更新。')
                room['game'].action(seat, 'focus', actor=b.get('actor'))
                return self.respond({'ok': True, 'room': room_view(room, uid)})
            if path == '/api/leave':
                if 'matchId' in b and (b.get('code') != room['code'] or b['matchId'] != room.get('matchId') or not room['game'] or room['game'].phase != 'over'):
                    raise RuleError('牌桌已更新，请重新选择是否离开。')
                leave_room(room, uid)
            elif path == '/api/bot':
                if not host: raise RuleError('只有房主可以添加AI。')
                if room['game'] and room['game'].phase != 'over': raise RuleError('对局中不能变更玩家。')
                if len(room['players']) >= MODES[room['mode']]: raise RuleError('房间已满。')
                model = b.get('model', False) is True
                if model and not room.get('modelConfig'): raise RuleError('请先配置模型API。')
                number = next(n for n in range(1, MODES[room['mode']]) if str(n) + '号' not in [p['name'] for p in room['players'] if p.get('bot')])
                room['players'].append({'id': 'bot-' + secrets.token_hex(4), 'name': str(number) + '号', 'bot': True, 'model': model, 'connected': True})
                room['game'] = None
                reset_skill_order(room)
            elif path == '/api/remove':
                if not host: raise RuleError('只有房主可以移除AI。')
                if room['game'] and room['game'].phase != 'over': raise RuleError('对局中不能变更玩家。')
                target = int(b.get('seat', -1))
                if target not in range(len(room['players'])) or not room['players'][target].get('bot'): raise RuleError('请选择AI玩家。')
                room['players'].pop(target); room['game'] = None
                reset_skill_order(room)
            elif path == '/api/prepare-next':
                if not host: raise RuleError('只有房主可以准备下一局。')
                game = room.get('game')
                if room['mode'] != 'conveyor' or not game or game.phase != 'over' or b.get('matchId') != room.get('matchId'):
                    raise RuleError('本局结算后才能准备下一局。')
                if room.get('preparingNext'): raise RuleError('已进入准备室。')
                for player in room['players']:
                    if player.get('departed'):
                        player.update(id='bot-' + secrets.token_hex(4), bot=True, model=False)
                reset_skill_order(room)
                room['preparingNext'] = True
                room.pop('audioEvent', None); room.pop('audioQueue', None)
            elif path == '/api/start':
                if not host: raise RuleError('只有房主可以开始对局。')
                if len(room['players']) != MODES[room['mode']]: raise RuleError('请等待玩家加入或补充AI。')
                if room['game'] and room['game'].phase != 'over': raise RuleError('游戏已经开始。')
                if room['mode'] == 'conveyor' and room['game'] and not room.get('preparingNext'):
                    raise RuleError('请先返回准备室选择技能。')
                for p in room['players']:
                    if p.get('departed'): p.update(id='bot-' + secrets.token_hex(4), bot=True, model=False)
                prev = room.get('game')
                game_options = {**room['options'], '_timedOpening':True}
                previous = {'first': next((s for s in prev.finished if s not in getattr(prev, 'urgent_last', [])), 0), 'main': prev.next_main, 'scores': prev.scores, 'captured': prev.captured} if prev and prev.mode != 'landlord' else None
                if prev and prev.round_complete: previous = {'first': None, 'main': 3, 'scores': [0] * len(prev.scores), 'captured': []}
                if room['mode']=='guandan' and previous and not prev.round_complete:
                    previous['attempts']=prev.attempts
                if room['mode'] == 'conveyor':
                    clear_disabled(room)
                    choices = selectable(room['options'])
                    if not choices: raise RuleError('暂无可用技能。')
                    if skill_turn(room) is not None or any(k not in choices for p in room['players'] for k in p.get('skillSet',[p.get('skill')])): raise RuleError('请等待所有玩家选择技能。')
                    previous = dict(previous or {}, first=room['skillFirst'])
                    room['game'] = ConveyorGame(room['mode'], room['players'], game_options, previous, interactive=True)
                else:
                    room['game'] = Game(room['mode'], room['players'], game_options, previous, interactive=True)
                    room['game'].finish_setup()
                room.pop('preparingNext', None)
                room.pop('idleWait', None)
                room.pop('modelSessions', None)
                room.pop('openingVoices', None)
                room.pop('finishedWatch', None)
                with db() as c:
                    room['playEffects'] = {p['id']: row[0] for p in room['players'] if not p.get('bot')
                        if (row := c.execute('SELECT effect FROM effects WHERE user_id=? AND equipped=1',(p['id'],)).fetchone())}
                room['settled'] = False; room['matchId'] = secrets.token_hex(16)
                STATS.start(room)
                room.pop('audioEvent', None); room.pop('audioQueue', None)
                queue_audio(room, [{'effect': 'deal'}, {'voice': 'deal'}])
            elif path == '/api/hint':
                if not room['game'] or room['game'].phase != 'play': raise RuleError('请先开始出牌。')
                g = room['game']
                responder = priority_responder(g)
                waiting = (room['mode'] == 'conveyor' and bool(g.core.pending)
                           or responder and responder[0] != seat
                           or g.priority and g.solo() and seat not in g.priority['pending'])
                moves = [] if waiting else g.candidates(seat)
                reason = '等待优先管牌处理完成。' if waiting else '还没轮到你出牌。' if seat != g.turn and not moves else '当前没有能管住上一手的牌。' if not moves else ''
                return self.respond({'moves': moves[:80], 'reason': reason})
            elif path == '/api/action':
                if room['players'][seat].get('autoplay'): raise RuleError('请先取消托管。')
                if not room['game']: raise RuleError('对局尚未开始。')
                opening = update_opening_clock(room)
                if 'openingRound' in b:
                    if not opening or opening['key'] != (b.get('matchId'), b.get('openingPhase'), b['openingRound']) or b.get('action') not in OPENING_ACTIONS[opening['key'][1]]:
                        raise RuleError('本轮开局操作已结束。')
                elif drafting and 'matchId' in b:
                    if b['matchId'] != room['matchId']: raise RuleError('对局已更新，请重新选牌。')
                elif room['mode'] in ('standard', 'trio', 'conveyor') and b.get('action') == 'urgent' and 'matchId' in b:
                    if b['matchId'] != room['matchId']: raise RuleError('对局已更新，请重新选择赠牌。')
                elif b.get('revision') != room['revision']:
                    raise RuleError('牌桌已变化，请按最新局面出牌。')
                args = {k: v for k, v in b.items() if k in ('action', 'ids', 'value', 'rank', 'target', 'wildcard', 'special', 'actor', 'skillKey', 'effect', 'direction', 'double', 'ranks', 'suits', 'suit')}
                perform_game_action(room, seat, args)
                persist_result(room)
            elif path == '/api/resign':
                g = room.get('game')
                if not g or g.phase == 'over': raise RuleError('没有正在进行的对局。')
                if not room.get('single'):
                    leave_room(room, uid)
                    room['revision'] += 1
                    return self.respond({'ok':True, 'room':None})
                if g.mode == 'landlord': g.winner = [s for s in range(len(g.players)) if (s == g.landlord) != (seat == g.landlord)]
                elif g.mode == 'conveyor': g.winner = []
                elif g.mode == 'trio': g.winner = [s for s in range(len(g.players)) if s != seat]
                else: g.winner = [s for s in range(len(g.players)) if s % 2 != seat % 2]
                g.phase = 'over'; g.announce(display_name(user) + '认输。'); queue_audio(room, [{'voice': 'resign'}, {'effect': 'result'}]); persist_result(room, reason='resign')
            else: return self.respond({'error': '接口不存在。'}, 404)
            room['revision'] += 1
        return self.respond({'ok': True, 'room': room_view(room, uid) if any(p['id'] == uid and not p.get('departed') for p in room['players']) else None})

def admin_snapshot():
    with LOCK: return STATS.report(list(ROOMS.values()))

def main():
    port = int(os.getenv('PORT', '4141'))
    server = ThreadingHTTPServer((os.getenv('HOST', '127.0.0.1'), port), Handler)
    initialize()
    admin = start_admin(admin_snapshot, DB_PATH.parent / 'admin-token', int(os.getenv('ADMIN_PORT', '4143')))
    threading.Thread(target=bot_loop, daemon=True).start()
    print('VGC 运行于 http://localhost:%s' % port, flush=True)
    print('本机统计后台：http://localhost:%s（管理口令：data/admin-token）' % admin.server_port, flush=True)
    server.serve_forever()

if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='VGC game server')
    parser.add_argument('command', nargs='?', choices=('grant-playtest', 'revoke-playtest', 'grant-title'))
    parser.add_argument('accounts', nargs='*')
    args = parser.parse_args()
    if args.command == 'grant-title':
        if len(args.accounts)!=2 or not args.accounts[0].isdigit() or not args.accounts[1].strip():
            parser.error('请提供玩家 ID 和称号。')
        uid, title = int(args.accounts[0]), args.accounts[1].strip()
        initialize()
        with db() as connection:
            if not connection.execute('SELECT 1 FROM users WHERE id=?',(uid,)).fetchone():
                parser.error('该玩家不存在。')
            connection.execute('INSERT OR IGNORE INTO title_grants VALUES (?,?)',(uid,title))
        print('已发放称号', title, '玩家 ID', uid)
    elif args.command:
        if not args.accounts:
            parser.error('请指定至少一个已注册账号。')
        try:
            with db() as connection:
                initialize_access(connection)
                for account in args.accounts:
                    set_access(connection, account, args.command == 'grant-playtest')
        except ValueError as error:
            parser.error(str(error))
        print(('已开通自动对局：' if args.command == 'grant-playtest' else '已关闭自动对局：') + '、'.join(args.accounts))
    else:
        main()
