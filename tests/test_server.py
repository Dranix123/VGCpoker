import http.cookiejar
import json
import re
import tempfile
import threading
import unittest
import urllib.error
from datetime import date, timedelta
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
import server
from engine import Game


class ServerIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        cls.old_db=server.DB_PATH
        server.DB_PATH=Path(cls.temp.name)/'test.sqlite3'
        server.ROOMS.clear();server.ATTEMPTS.clear();server.MODEL_CONFIG.clear()
        server.initialize()
        cls.http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        cls.thread=threading.Thread(target=cls.http.serve_forever,daemon=True);cls.thread.start()
        cls.url='http://127.0.0.1:'+str(cls.http.server_port)
        cls.clients=[]
        cls.users=[]
        for i in range(4):
            client=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
            cls.clients.append(client)
            status,data=cls.request(client,'register',{'name':'测试玩家'+str(i),'password':'testpass123'})
            assert status==200,data
            cls.users.append(data['user'])

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown();cls.http.server_close();cls.thread.join()
        import gc
        gc.collect()
        server.DB_PATH=cls.old_db;server.ROOMS.clear();server.ATTEMPTS.clear();server.MODEL_CONFIG.clear();cls.temp.cleanup()

    @classmethod
    def request(cls,client,path,body=None,headers=None):
        req=urllib.request.Request(cls.url+'/api/'+path,data=json.dumps(body).encode() if body is not None else None,headers={'Content-Type':'application/json',**(headers or {})})
        try:
            with client.open(req) as r:return r.status,json.load(r)
        except urllib.error.HTTPError as e:return e.code,json.load(e)

    def setUp(self):
        server.ROOMS.clear();server.WATCHING.clear()

    def pick_skills(self, *keys):
        host=self.clients[0]
        room=self.request(host,'state')[1]['room']
        first=room['skillFirst']
        for offset in range(4):
            seat=(first+offset)%4
            self.assertEqual(room['skillTurn'],seat)
            body={'skill':keys[seat] if seat<len(keys) else 'anchor'}
            bot=room['players'][seat]['bot']
            if bot: body['botSeat']=seat
            status,data=self.request(host if bot else self.clients[seat],'skill',body)
            self.assertEqual(status,200,data)
            room=data['room']
        self.assertIsNone(room['skillTurn'])

    def test_shop_purchase(self):
        client=self.clients[0]
        uid=self.users[0]['id']
        def shop(group,item,action='buy'):
            return self.request(client,'shop',dict(group=group,item=item,action=action,price=0))[0]
        with server.db() as c:
            old=c.execute('SELECT points FROM users WHERE id=?',(uid,)).fetchone()[0]
            c.execute('UPDATE users SET points=2600 WHERE id=?',(uid,))
        try:
            self.assertEqual(shop('effects','彩带'),400)
            self.assertEqual(shop('titles','墨线新秀','equip'),200)
            self.assertEqual(shop('titles','墨线新秀','remove'),200)
            self.assertEqual(shop('titles','银笔高手'),200)
            self.assertEqual(shop('titles','无冕传奇'),400)
            self.assertEqual(shop('titles','银笔高手'),400)
            self.assertEqual(shop('titles','银笔高手','equip'),200)
            self.assertEqual(shop('effects','星芒绽放','equip'),400)
            self.assertEqual(shop('effects','星芒绽放'),200)
            self.assertEqual(shop('effects','星芒绽放','equip'),200)
            u=self.request(client,'state')[1]['user']
            self.assertEqual((u['points'],u['effect'],u['rank']),(0,'星芒绽放','银笔高手'))
            self.assertEqual(shop('effects','星芒绽放','remove'),200)
        finally:
            with server.db() as c:
                c.execute('DELETE FROM effects WHERE user_id=?',(uid,))
                c.execute("DELETE FROM title_grants WHERE user_id=? AND title='银笔高手'",(uid,))
                c.execute("UPDATE users SET points=?,title='' WHERE id=?",(old,uid))

    def test_title_selection_and_grants(self):
        client=self.clients[0]
        uid=self.users[0]['id']
        def choose(title):
            return self.request(client,'account',dict(currentPassword='testpass123',title=title))[0]
        with server.db() as db:
            old=db.execute('SELECT points FROM users WHERE id=?',(uid,)).fetchone()[0]
            db.execute('UPDATE users SET points=2500 WHERE id=?',(uid,))
        try:
            self.assertEqual(self.request(client,'state')[1]['user']['titles'],['墨线新秀'])
            self.assertEqual(choose('无冕传奇'),400)
            self.assertEqual(choose(''),200)
            self.assertEqual(self.request(client,'state')[1]['user']['rank'],'')
            self.assertEqual(choose('墨线新秀'),200)
            self.assertEqual(self.request(client,'state')[1]['user']['rank'],'墨线新秀')
            self.assertEqual(choose('纪念'),400)
            with server.db() as db: db.execute('INSERT INTO title_grants VALUES (?,?)',(uid,'纪念'))
            self.assertEqual(self.request(client,'shop',dict(group='titles',item='纪念',action='equip'))[0],200)
        finally:
            with server.db() as db:
                db.execute('DELETE FROM title_grants WHERE user_id=?',(uid,))
                db.execute("UPDATE users SET points=?,title='' WHERE id=?",(old,uid))

    def test_campaign_independent_tiers(self):
        uid=self.users[1]['id']
        admin={'id':self.users[0]['id'],'can_playtest':1}
        body=dict(name='跨年',deadline='2099-01-01T00:00',modes=['conveyor','standard110'])
        tiers=[dict(kind='points',goal='games',target=1,repeat=True,reward=20),
               dict(kind='points',goal='wins',target=1,repeat=True,reward=30),
               dict(kind='points',goal='games',target=2,reward=100),
               dict(kind='titles',goal='wins',target=1,reward='2027跨年纪念'),
               dict(kind='effects',goal='games',target=3,reward='彩带')]
        for bad in [dict(tiers[3],repeat=True),dict(tiers[3],reward='随便写'),dict(tiers[4],repeat=True,target=1)]:
            with self.assertRaises(server.RuleError):
                server.create_campaign(admin,dict(body,tiers=[bad]))
        key=server.create_campaign(admin,dict(body,tiers=tiers))
        game=unittest.mock.Mock(mode='standard',winner=[1])
        room=dict(game=game,players=[dict(id=uid),dict(bot=True)])
        with server.db() as c:
            old=c.execute('SELECT points FROM users WHERE id=?',(uid,)).fetchone()[0]
        try:
            with server.db() as c:
                server.campaign_game(c,dict(room,players=[dict(bot=True)]),'normal')
                server.campaign_game(c,dict(room,options={'dlc':True}),'normal')
                server.campaign_game(c,room,'normal')
                game.mode='conveyor'
                game.winner=[0]
                server.campaign_game(c,room,'normal')
                items=server.campaign_list(c,uid)[0]['tiers']
                self.assertEqual([t['available'] for t in items],[40,30,100,0,0])
                self.assertEqual([t['claimed'] for t in items],[0,0,0,1,0])
                self.assertTrue(c.execute("SELECT 1 FROM title_grants WHERE user_id=? AND title='2027跨年纪念'",(uid,)).fetchone())
            for slot in range(3):
                server.claim_campaign(uid,key,slot)
                with self.assertRaises(server.RuleError): server.claim_campaign(uid,key,slot)
            with server.db() as c:
                server.campaign_game(c,room,'normal')
                self.assertTrue(c.execute("SELECT 1 FROM effects WHERE user_id=? AND effect='彩带'",(uid,)).fetchone())
                self.assertEqual([t['available'] for t in server.campaign_list(c,uid)[0]['tiers']],[20,30,0,0,0])
                self.assertEqual(c.execute('SELECT points FROM users WHERE id=?',(uid,)).fetchone()[0],old+170)
        finally:
            with server.db() as c:
                c.execute('DELETE FROM reward_progress WHERE campaign=?',(key,))
                c.execute('DELETE FROM campaigns WHERE id=?',(key,))
                c.execute("DELETE FROM title_grants WHERE user_id=? AND title='2027跨年纪念'",(uid,))
                c.execute("DELETE FROM effects WHERE user_id=? AND effect='彩带'",(uid,))
                c.execute('UPDATE users SET points=? WHERE id=?',(old,uid))

    def test_campaign_creation_progress_rewards_and_deadline(self):
        admin,player=self.clients[:2]
        aid,uid=[u['id'] for u in self.users[:2]]
        body=dict(name='挑战',goal='wins',target=2,mode='basic',kind='points',reward='88',deadline='2099-02-17T18:30')
        def create(**changes):
            return self.request(admin,'campaign-create',{**body,**changes})
        def claim(key):
            return self.request(player,'campaign-claim',dict(id=key))[0]
        self.assertEqual(create()[0],400)
        with server.db() as c:
            old=c.execute('SELECT points FROM users WHERE id=?',(uid,)).fetchone()[0]
            c.execute('INSERT INTO playtest_access(user_id) VALUES (?)',(aid,))
        try:
            for change in [dict(deadline=''),dict(deadline='2000-01-01T00:00'),dict(mode='bad'),dict(target=0),dict(kind='effects')]:
                self.assertEqual(create(**change)[0],400)
            self.assertEqual(create(rewards={})[0],400)
            self.assertEqual(create(modes=['basic','bad'])[0],400)
            self.assertEqual(create(rewards={'points':80,'effects':'bad'})[0],400)
            bundle=create(modes=['conveyor','standard110'],goal='games',rewards={'points':12,'effects':'红枫飞舞','titles':'2027跨年纪念'})[1]['id']
            wins=create()[1]['id']
            title=create(kind='titles',reward='五年的陪伴',goal='games',mode='')[1]['id']
            effect=create(kind='effects',reward='彩带',target=1)[1]['id']
            self.assertEqual(claim(wins),400)
            game=unittest.mock.Mock(mode='standard',winner=[0])
            room=dict(game=game,players=[dict(id=uid),dict(bot=True)])
            with server.db() as c:
                server.campaign_game(c,room,'normal')
                game.mode='basic';game.winner=[1]
                server.campaign_game(c,room,'normal')
                server.campaign_game(c,room,'resign')
            self.assertEqual(claim(bundle),400)
            with server.db() as c:
                game.mode='standard'
                server.campaign_game(c,dict(room,options={'dlc':True}),'normal')
            self.assertEqual(claim(bundle),400)
            with server.db() as c:
                game.mode='conveyor'
                server.campaign_game(c,room,'normal')
            game.mode='basic'
            self.assertEqual(claim(bundle),200)
            self.assertEqual(claim(bundle),400)
            self.assertEqual(claim(title),200)
            self.assertEqual(claim(effect),400)
            game.winner=[0]
            with server.db() as c:
                for _ in range(3):server.campaign_game(c,room,'normal')
            view=self.request(player,'state')[1]
            self.assertEqual(view['campaigns'][0]['deadline'],'2099-02-17 18:30')
            self.assertIn('五年的陪伴',view['user']['titles'])
            self.assertEqual(claim(wins),200)
            self.assertEqual(claim(wins),400)
            self.assertEqual(claim(effect),200)
            view=self.request(player,'state')[1]
            self.assertIn('彩带',view['user']['effects'])
            self.assertEqual(self.request(player,'campaign-delete',dict(id=bundle))[0],400)
            self.assertEqual(self.request(admin,'campaign-delete',dict(id=bundle))[0],200)
            self.assertEqual(self.request(admin,'campaign-delete',dict(id=0))[0],200)
            view=self.request(player,'state')[1]
            self.assertTrue(view['anniversary']['deleted'])
            self.assertNotIn(bundle,[x['id'] for x in view['campaigns']])
            self.assertEqual(claim(bundle),400)
            self.assertEqual(view['user']['points'],old+100)
            self.assertIn('2027跨年纪念',view['user']['titles'])
            self.assertIn('红枫飞舞',view['user']['effects'])
            with server.db() as c:
                end=c.execute('SELECT deadline FROM campaigns WHERE id=?',(wins,)).fetchone()[0]
                self.assertEqual(server.datetime.fromtimestamp(end,server.timezone.utc).hour,10)
                with patch.object(server.time,'time',return_value=end):
                    self.assertFalse(server.campaign_list(c,uid)[0]['active'])
        finally:
            with server.db() as c:
                c.execute('DELETE FROM deleted_campaigns')
                c.execute('DELETE FROM campaign_progress')
                c.execute('DELETE FROM campaigns')
                c.execute('DELETE FROM playtest_access WHERE user_id=?',(aid,))
                c.execute("DELETE FROM title_grants WHERE user_id=? AND title IN ('五年的陪伴','2027跨年纪念')",(uid,))
                c.execute("DELETE FROM effects WHERE user_id=? AND effect IN ('彩带','红枫飞舞')",(uid,))
                c.execute('UPDATE users SET points=? WHERE id=?',(old,uid))

    def test_admin_skill_toggle(self):
        client,guest=self.clients[:2]
        uid=self.users[0]['id']
        def toggle(disabled):
            return self.request(client,'skill-status',dict(skill='anchor',disabled=disabled))[0]
        self.assertEqual(toggle(True),400)
        with server.db() as db: db.execute('INSERT INTO playtest_access(user_id) VALUES (?)',(uid,))
        try:
            self.request(guest,'create',dict(mode='conveyor'))
            with patch('server.secrets.randbelow',return_value=0):
                for _ in range(3): self.request(guest,'bot',{})
            self.assertEqual(self.request(guest,'skill',dict(skill='anchor'))[0],200)
            self.assertEqual(toggle(True),200)
            room=self.request(guest,'state')[1]['room']
            self.assertIsNone(room['players'][0]['skill'])
            self.assertTrue(next(s for s in room['skills'] if s['id']=='anchor')['disabled'])
            self.assertEqual(self.request(guest,'skill',dict(skill='anchor'))[0],400)
            self.assertEqual(toggle(False),200)
            self.assertEqual(self.request(guest,'skill',dict(skill='anchor'))[0],200)
        finally:
            toggle(False)
            with server.db() as db: db.execute('DELETE FROM playtest_access WHERE user_id=?',(uid,))

    def test_return_bonus_after_seven_missed_dates(self):
        uid=self.users[0]['id']
        today=server.checkin_day()
        self.assertNotIn('returnBonus',server.checkin_status(None,today))
        with server.db() as c:
            initial=c.execute('SELECT points FROM users WHERE id=?',(uid,)).fetchone()[0]
            c.execute('INSERT INTO daily_checkins VALUES(?,?,1,10)',(uid,(today-timedelta(days=8)).isoformat()))
        try:
            with patch.object(server,'checkin_day',return_value=today),patch.object(server.secrets,'randbelow',return_value=0):
                self.assertNotIn('returnBonus',server.checkin_status(dict(day=(today-timedelta(days=7)).isoformat()),today))
                self.assertEqual(server.daily_checkin(uid),dict(checked=True,streak=1,reward=130,returnBonus=100))
                self.assertEqual(server.daily_checkin(uid)['reward'],130)
                with server.db() as c:
                    self.assertEqual(c.execute('SELECT points FROM users WHERE id=?',(uid,)).fetchone()[0],initial+130)
        finally:
            with server.db() as c:
                c.execute('DELETE FROM daily_checkins WHERE user_id=?',(uid,))
                c.execute('UPDATE users SET points=? WHERE id=?',(initial,uid))

    def test_checkin_extra_period(self):
        uid=self.users[0]['id']
        admin=dict(id=uid,can_playtest=True)
        today=server.checkin_day()
        end=(today+timedelta(days=5)).isoformat()
        body=dict(day=today.isoformat(),deadline=end,target=2,kind='points',reward=50)
        with server.db() as c:
            old=c.execute('SELECT points FROM users WHERE id=?',(uid,)).fetchone()[0]
        try:
            with self.assertRaises(server.RuleError):server.edit_checkin_extra(admin,dict(body,target=7))
            server.edit_checkin_extra(admin,body)
            server.edit_checkin_extra(admin,dict(body,rule='streak',reward=90))
            def sign(offset):
                with patch.object(server,'checkin_day',return_value=today+timedelta(days=offset)),patch.object(server.secrets,'randbelow',return_value=0):
                    return server.daily_checkin(uid)
            self.assertEqual(sign(0)['hints'],[end+' 截止 · 再签到1天可以获得50 积分',end+' 截止 · 再连续签到1天可以获得90 积分'])
            self.assertEqual(sign(0)['reward'],30)
            self.assertEqual(sign(2)['reward'],80)
            self.assertEqual(sign(3)['reward'],120)
            self.assertEqual(sign(5)['reward'],30)
            self.assertEqual(sign(6)['reward'],30)
        finally:
            with server.db() as c:
                c.execute('DELETE FROM checkin_extras')
                c.execute('DELETE FROM daily_checkins WHERE user_id=?',(uid,))
                c.execute('UPDATE users SET points=? WHERE id=?',(old,uid))

    def test_checkin_extra_admin_only_and_once(self):
        uid=self.users[0]['id']
        client=self.clients[0]
        day=server.checkin_day().isoformat()
        body=dict(day=day,kind='points',reward=70)
        self.assertEqual(self.request(client,'checkin-extra',body)[0],400)
        with server.db() as c:
            old=c.execute('SELECT points FROM users WHERE id=?',(uid,)).fetchone()[0]
            c.execute('INSERT INTO playtest_access(user_id) VALUES (?)',(uid,))
        try:
            for kind,reward in [('points',70),('effects','冰晶飘雪'),('titles','2027跨年纪念')]:
                self.assertEqual(self.request(client,'checkin-extra',dict(day=day,kind=kind,reward=reward))[0],200)
            with patch.object(server.secrets,'randbelow',return_value=0):
                for _ in range(2):self.assertEqual(server.daily_checkin(uid)['reward'],100)
            view=self.request(client,'state')[1]
            self.assertEqual(view['user']['points'],old+100)
            self.assertIn('冰晶飘雪',view['user']['effects'])
            self.assertIn('2027跨年纪念',view['user']['titles'])
            self.assertNotIn('checkinExtras',self.request(self.clients[1],'state')[1]['features'])
            for item in view['features']['checkinExtras']:
                self.assertEqual(self.request(client,'checkin-extra-delete',dict(id=item['id']))[0],200)
            self.assertFalse(self.request(client,'state')[1]['features']['checkinExtras'])
        finally:
            with server.db() as c:
                c.execute('DELETE FROM checkin_extras')
                c.execute('DELETE FROM daily_checkins WHERE user_id=?',(uid,))
                c.execute('DELETE FROM playtest_access WHERE user_id=?',(uid,))
                c.execute("DELETE FROM effects WHERE user_id=? AND effect='冰晶飘雪'",(uid,))
                c.execute("DELETE FROM title_grants WHERE user_id=? AND title='2027跨年纪念'",(uid,))
                c.execute('UPDATE users SET points=? WHERE id=?',(old,uid))

    def test_checkin_once_daily_doubles_from_day_seven_and_resets_after_gap(self):
        local_day = date(2026,11,26)
        client = self.clients[0]
        uid = self.users[0]['id']
        initial = self.request(client,'state')[1]['user']['points']
        total = 0
        try:
            for offset, expected_streak in enumerate([1,2,3,4,5,6,7,8,0,1]):
                with patch.object(server,'checkin_day',return_value=local_day+timedelta(days=offset)), patch.object(server.secrets,'randbelow',return_value=30):
                    if expected_streak == 0:
                        self.assertEqual(self.request(client,'state')[1]['checkin']['streak'],8)
                        continue
                    points = 120 if expected_streak >= 7 else 60
                    total += points
                    expected = dict(checked=True,streak=expected_streak,reward=points)
                    for _ in range(2):
                        self.assertEqual(self.request(client,'checkin',{}) ,(200,{'checkin':expected}))
                    status = self.request(client,'state')[1]
                    self.assertEqual(status['checkin'],expected)
                    self.assertEqual(status['user']['points'],initial+total)
        finally:
            with server.db() as connection:
                connection.execute('DELETE FROM daily_checkins WHERE user_id=?',(uid,))
                connection.execute('UPDATE users SET points=? WHERE id=?',(initial,uid))

    def test_player_profile_is_visible_to_room_members_and_spectators(self):
        host, peer, viewer, outsider = self.clients
        _, created = self.request(host, 'create', {'mode': 'basic', 'options': {'allowSpectators': True}})
        code = {'code': created['room']['code']}
        self.request(peer, 'join', code)
        self.request(viewer, 'watch', code)
        path = 'leaderboard?roomPlayer=' + str(self.users[1]['id'])
        for client in (host, peer, viewer):
            status, data = self.request(client, path)
            self.assertEqual(status, 200)
            profile = self.request(peer, 'state')[1]['user']
            self.assertEqual(data['players'], [{k:v for k,v in profile.items() if k not in ('title','titles','effect','effects','titleCatalog')}])
        self.assertEqual(self.request(outsider, path)[0], 404)
        self.assertEqual(self.request(host, 'leaderboard?roomPlayer=' + str(self.users[3]['id']))[0], 404)

    def test_usage_tracks_start_completion_and_abandonment(self):
        client=self.clients[0]
        self.request(client,'create',{'mode':'landlord','single':True})
        for _ in range(2):self.request(client,'bot',{})
        self.assertEqual(self.request(client,'start',{})[0],200)
        room=server.room_of(self.users[0]['id']);match=room['matchId']
        self.assertEqual(self.request(client,'start',{})[0],400)
        self.assertEqual(self.request(client,'resign',{})[0],200)
        server.persist_result(room)
        with server.db() as c:
            row=c.execute('SELECT * FROM usage_matches WHERE id=?',(match,)).fetchone()
            self.assertEqual((row['status'],row['channel'],row['humans'],row['bots'],row['reason']),('completed','single',1,2,'resign'))
        self.request(client,'leave',{})
        self.request(client,'join',{'code':'001255','single':True})
        match=server.room_of(self.users[0]['id'])['matchId']
        self.request(client,'leave',{})
        with server.db() as c:
            row=c.execute('SELECT * FROM usage_matches WHERE id=?',(match,)).fetchone()
            self.assertEqual((row['status'],row['variant'],row['reason']),('interrupted','alternate','leave'))

    def test_stats_are_private_and_background_polling_does_not_record_activity(self):
        client=self.clients[0]
        with patch.object(server.STATS,'activity') as activity:
            self.request(client,'state',headers={'X-Poker-Audio':'0'});activity.assert_not_called()
            self.request(client,'state',headers={'X-Poker-Audio':'1'});activity.assert_called_once_with(self.users[0]['id'])
        self.assertEqual(self.request(client,'stats')[0],404)
        for path in ('/admin','/admin/index.html','/../admin/index.html','/analytics.py'):
            with self.assertRaises(urllib.error.HTTPError) as error:urllib.request.urlopen(self.url+path)
            self.assertEqual(error.exception.code,404)

    def test_web_playtest_is_scoped_to_granted_accounts_and_uses_per_run_model(self):
        from playtest_web import set_access

        alice, bob, ungranted = self.clients[:3]
        names = [self.request(client, 'state')[1]['user']['accountName'] for client in (alice, bob)]
        for path in ('playtest', 'playtest/runs/0123456789abcdef/log'):
            self.assertEqual(self.request(ungranted,path)[0],403)
        self.assertEqual(self.request(ungranted,'playtest/runs',{'driver':'rules'})[0],403)
        with server.db() as db:
            for name in names:
                set_access(db,name,True)
        try:
            self.assertTrue(self.request(alice,'state')[1]['features']['playtest'])
            self.assertFalse(self.request(ungranted,'state')[1]['features']['playtest'])
            self.assertEqual(self.request(alice,'playtest/credential',{'key':'alice-test-only'}),(200,{'configured':True}))
            self.assertFalse(self.request(bob,'playtest')[1]['configured'])
            self.assertNotIn('alice-test-only',json.dumps(self.request(alice,'playtest')[1]))
            self.assertEqual(self.request(bob,'playtest/runs',{'driver':'deepseek'})[0],400)
            with patch('playtest.DeepSeek.choose', return_value=(0, {'total_tokens':7})):
                status,data=self.request(alice,'playtest/runs',{'mode':'landlord','model':'deepseek-v4-pro','thinking':True,'maxSteps':2})
                self.assertEqual(status,202,data)
                route='playtest/runs/'+data['id']
                for _ in range(120):
                    run=self.request(alice,route)[1]
                    if run['status'] not in ('queued','running'): break
                    __import__('time').sleep(.01)
                self.assertEqual(run['status'],'step_limit')
                self.assertEqual(run['model'],'deepseek-v4-pro')
                self.assertTrue(run['thinking'])
                self.assertGreater(run['calls'],0)
            self.assertEqual(self.request(bob,route)[0],404)
            self.assertEqual(self.request(bob,route+'/log')[0],404)
            replay=route+'/matches/1'
            self.assertEqual(self.request(bob,replay)[0],404)
            self.assertEqual(self.request(bob,replay+'/frames/1')[0],404)
            self.assertEqual(self.request(ungranted,replay+'/frames/1')[0],403)
            status,view=self.request(alice,replay)
            self.assertEqual(status,200)
            self.assertEqual(view['frames'],3)
            self.assertTrue(view['room']['spectator'])
            self.assertEqual(view['first']['game']['hand'],[])
            self.assertEqual([len(h['cards']) for h in view['first']['game']['publicHands']],[17,17,17])
            self.assertEqual(self.request(alice,replay+'/frames/2')[1]['step'],2)
            status, batch = self.request(alice,replay+'/frames/1/16')
            self.assertEqual(status,200)
            self.assertEqual([frame['step'] for frame in batch['frames']],[1,2])
            self.assertEqual(batch['frames'][1],self.request(alice,replay+'/frames/2')[1])
            self.assertEqual(self.request(alice,replay+'/frames/0/33')[0],400)
            self.assertEqual(self.request(alice,replay+'/frames/3/16')[0],404)
            self.assertEqual(self.request(bob,replay+'/frames/1/16')[0],404)
            self.assertEqual(self.request(ungranted,replay+'/frames/1/16')[0],403)
            self.assertEqual(self.request(alice,replay+'/frames/3')[0],404)
            self.assertEqual(self.request(alice,route+'/matches/2')[0],404)
            with alice.open(self.url+'/api/'+route+'/log') as response:
                self.assertIn('attachment;',response.headers['Content-Disposition'])
                log=response.read().decode()
                self.assertIn('run_finished',log)
                self.assertNotIn('alice-test-only',log)
            with server.db() as db:
                set_access(db,names[0],False)
            self.assertEqual(self.request(alice,route)[0],403)
        finally:
            with server.db() as db:
                for name in names:
                    set_access(db,name,False)

    def test_play_preview_uses_the_submitted_rules_without_playing_the_cards(self):
        client = self.clients[0]
        for mode in ('standard', 'conveyor'):
            with self.subTest(mode=mode):
                server.ROOMS.clear()
                self.request(client, 'create', {'mode': mode, 'single': True})
                for _ in range(3):
                    self.request(client, 'bot', {})
                if mode == 'conveyor':
                    self.pick_skills('balance')
                self.request(client, 'start', {})
                room = server.room_of(self.users[0]['id'])
                game = room['game']
                core = game.core if mode == 'conveyor' else game
                core.phase, core.turn = 'play', 0
                card = {'id': 'test-5', 'suit': 'H', 'rank': 5}
                core.hands[0] = [card, {'id': 'test-8', 'suit': 'D', 'rank': 8}]
                revision = room['revision']
                sample = {'ids': [card['id']], 'revision': revision}
                if mode == 'conveyor':
                    sample['actor'] = 0
                self.assertEqual(self.request(client, 'play-preview', sample), (200, {'kind': '单张'}))
                self.assertEqual(self.request(client, 'play-preview', {**sample, 'revision': revision - 1}), (200, {'stale': True}))
                self.assertEqual(room['revision'], revision)
                self.assertIsNone(core.last)
                self.assertIn(card, core.hands[0])
                result, data = self.request(client, 'action', {'action': 'auto', **sample})
                self.assertEqual(result, 200, data)
                self.assertEqual(core.seat_plays[0]['kind'], '单张')

    def test_tribute_option_is_saved_and_controls_next_deal(self):
        client=self.clients[0]
        for mode in ('basic','standard'):
            for enabled in (False,True):
                server.ROOMS.clear()
                _,data=self.request(client,'create',{'mode':mode,'options':{'tribute':enabled}})
                self.assertEqual(data['room']['options']['tribute'],enabled)
                for _ in range(3):self.request(client,'bot',{})
                self.request(client,'start',{})
                room=server.room_of(self.users[0]['id']);g=room['game']
                self.assertEqual(g.phase,'setup')
                g.phase='over';g.finished=[0,2,1,3];g.captured=[1,3]
                status,data=self.request(client,'start',{})
                self.assertEqual(status,200)
                if enabled: self.assertEqual(data['room']['game']['phase'],'tribute')
                else: self.assertIn(data['room']['game']['phase'],('setup','play'))

    def test_reserved_room_never_enables_tribute(self):
        client=self.clients[0]
        for single in (False,True):
            server.ROOMS.clear()
            _,data=self.request(client,'join',{'code':'001255','single':single,'options':{'tribute':True}})
            room=server.room_of(self.users[0]['id'])
            self.assertFalse(data['room']['options']['tribute'])
            if not single:
                for _ in range(3):self.request(client,'bot',{})
                self.request(client,'start',{})
            g=room['game'];g.phase='over';g.finished=[0,2,1,3];g.captured=[1,3]
            self.assertEqual(self.request(client,'start',{})[0],200)
            self.assertIn(room['game'].phase,('setup','play'));self.assertIsNone(room['game'].tribute)

    def test_reserved_room_handoff_and_recreation(self):
        first,second,third=self.clients[:3]
        status,data=self.request(first,'join',{'code':'001255'})
        self.assertEqual(status,200);room=server.ROOMS['001255']
        self.assertEqual(data['room']['mode'],'standard');self.assertTrue(data['room']['options']['advancedHui'])
        self.assertNotIn('_alternate',data['room']['options'])
        self.assertEqual(self.request(second,'join',{'code':'001255'})[0],200)
        self.assertEqual(self.request(third,'join',{'code':'001255'})[0],200)
        self.assertEqual(self.request(first,'leave',{})[0],200)
        self.assertEqual(room['host'],self.users[1]['id'])
        self.assertEqual(self.request(second,'leave',{})[0],200)
        self.assertEqual(room['host'],self.users[2]['id'])
        self.assertEqual(self.request(third,'leave',{})[0],200)
        self.assertNotIn('001255',server.ROOMS)
        self.assertEqual(self.request(second,'join',{'code':'001255'})[0],200)
        self.assertEqual(server.ROOMS['001255']['host'],self.users[1]['id'])

    def test_reserved_single_is_private_and_only_accepts_reserved_number(self):
        first,second,third=self.clients[:3]
        self.request(third,'create',{'mode':'basic'})
        normal_code=server.room_of(self.users[2]['id'])['code']
        self.assertEqual(self.request(first,'join',{'code':normal_code,'single':True})[0],400)
        _,one=self.request(first,'join',{'code':'001255','single':True})
        _,two=self.request(second,'join',{'code':'001255','single':True})
        self.assertNotEqual(one['room']['code'],two['room']['code']);self.assertNotIn('001255',server.ROOMS)
        for data in (one,two):
            r=data['room'];self.assertEqual(r['mode'],'standard');self.assertEqual(len(r['players']),4)
            self.assertEqual(sum(bool(p['bot']) for p in r['players']),3)
            self.assertTrue(r['game']['options']['advancedHui']);self.assertNotIn('_alternate',r['game']['options'])
            self.assertEqual(server.ROOMS[r['code']]['game'].pattern,(6,8))
        self.request(third,'leave',{})
        self.assertEqual(self.request(third,'join',{'code':one['room']['code']})[0],400)
        self.assertEqual(self.request(third,'join',{'code':'001255'})[0],200)
        self.assertEqual(self.request(first,'leave',{})[0],200)
        self.assertNotIn(one['room']['code'],server.ROOMS)

    def test_reserved_round_keeps_guests_and_recovers_a_departed_seat(self):
        from test_engine import cards
        code = {'code': '001255'}
        host, peer = self.clients[:2]
        for client in self.clients:
            self.assertEqual(self.request(client, 'join', code)[0], 200)
        self.assertEqual(self.request(host, 'start', {})[0], 200)
        room = server.ROOMS['001255']
        match = room['matchId']
        game = room['game']
        game.phase = 'play'; game.turn = 2
        game.hands = [cards(ranks, prefix=str(s)) for s, ranks in enumerate(([6], [7, 8], [4], [9, 10]))]
        self.assertEqual(self.request(peer, 'leave', {})[0], 200)
        self.assertEqual(self.request(peer, 'join', code)[0], 400)
        for seat, move in ((2, {'action': 'auto', 'ids': ['20']}), (3, {'action': 'pass'}),
                           (0, {'action': 'auto', 'ids': ['00']})):
            status, data = self.request(self.clients[seat], 'action', {**move, 'revision': room['revision']})
            self.assertEqual(status, 200, data)
        self.assertEqual(game.phase, 'over')
        for seat in (0, 2, 3):
            view = self.request(self.clients[seat], 'state')[1]['room']
            self.assertEqual((view['seat'], view['matchId'], view['game']['phase']), (seat, match, 'over'))
        status, data = self.request(peer, 'join', code)
        self.assertEqual(status, 200, data)
        self.assertEqual((data['room']['seat'], data['room']['matchId']), (1, match))
        self.assertFalse(data['room']['players'][1]['autoplay'])
        self.assertEqual(self.request(host, 'start', {})[0], 200)
        self.assertNotEqual(room['matchId'], match)
        self.assertEqual(self.request(peer, 'leave', {**code, 'matchId': match})[0], 400)
        for seat, client in enumerate(self.clients):
            view = self.request(client, 'state')[1]['room']
            self.assertEqual((view['seat'], view['matchId']), (seat, room['matchId']))
            self.assertFalse(view['spectator'])

    def test_reserved_host_leaves_during_game_and_logs_out(self):
        first,second=self.clients[:2]
        self.request(first,'join',{'code':'001255'})
        self.request(second,'join',{'code':'001255'})
        for _ in range(2):self.request(first,'bot',{})
        self.assertEqual(self.request(first,'start',{})[0],200)
        room=server.ROOMS['001255'];self.assertEqual(room['game'].pattern,(6,8))
        self.assertEqual(self.request(first,'leave',{})[0],200)
        self.assertIsNotNone(room['game']);self.assertEqual(room['host'],self.users[1]['id'])
        self.assertTrue(room['players'][0]['autoplay']);self.assertIsNone(server.room_of(self.users[0]['id']))
        other=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        status,data=self.request(other,'register',{'name':'临时房主','password':'testpass123'})
        self.assertEqual(status,200)
        self.request(second,'leave',{});self.request(other,'join',{'code':'001255'})
        self.request(first,'join',{'code':'001255'})
        self.assertEqual(self.request(other,'logout',{})[0],200)
        self.assertEqual(server.ROOMS['001255']['host'],self.users[0]['id'])

    def test_multiplayer_exit_preserves_game_and_seat_even_during_audio(self):
        code=self.new_room('basic',4)
        self.request(self.clients[0],'start',{})
        room=server.ROOMS[code];game=room['game']
        for p in room['players']: p.update(audioEnabled=True,seen=__import__('time').time())
        server.queue_audio(room,[{'voice':'deal'}])
        status,data=self.request(self.clients[0],'resign',{})
        self.assertEqual(status,200);self.assertIsNone(data['room'])
        self.assertIs(room['game'],game);self.assertNotEqual(game.phase,'over')
        self.assertEqual(len(room['players']),4);self.assertTrue(room['players'][0]['autoplay'])
        self.assertIsNone(server.room_of(self.users[0]['id']))
        self.assertEqual(room['host'],self.users[1]['id'])

    def test_single_can_end_during_opening_audio(self):
        self.request(self.clients[0],'create',{'mode':'basic','single':True})
        for _ in range(3):self.request(self.clients[0],'bot',{})
        self.request(self.clients[0],'start',{})
        room=server.room_of(self.users[0]['id'])
        room['players'][0].update(audioEnabled=True,seen=__import__('time').time())
        server.queue_audio(room,[{'voice':'deal'}])
        self.assertTrue(server.audio_waiting(room))
        self.assertEqual(self.request(self.clients[0],'resign',{})[0],200)
        self.assertEqual(room['game'].phase,'over')

    def test_missing_audio_ack_does_not_block_solo_ai_opening(self):
        from test_engine import cards

        client = self.clients[0]
        headers = {'X-Poker-Audio':'1'}
        self.request(client,'create',{'mode':'basic','single':True},headers)
        for _ in range(3): self.request(client,'bot',{})
        self.request(client,'start',{},headers)
        room = server.room_of(self.users[0]['id'])
        game = room['game']
        game.phase = 'setup'
        game.hands = [cards([5,6],prefix=str(seat)) for seat in range(4)]
        game.hands[3][0].update(rank=3,suit='S')
        with patch('server.time.sleep',side_effect=[None,RuntimeError('stop loop')]):
            with self.assertRaisesRegex(RuntimeError,'stop loop'): server.bot_loop()
        self.assertTrue(server.audio_waiting(room))
        self.assertEqual(game.reveals,[])
        room['audioEvent']['expires'] = 0
        with patch('server.time.sleep',side_effect=[None,RuntimeError('stop loop')]):
            with self.assertRaisesRegex(RuntimeError,'stop loop'): server.bot_loop()
        self.assertEqual(game.reveals,[3])
        self.assertEqual(game.phase,'setup')
        room['openingClock']['expires'] = 0
        with patch('server.time.sleep',side_effect=[None,RuntimeError('stop loop')]):
            with self.assertRaisesRegex(RuntimeError,'stop loop'): server.bot_loop()
        self.assertEqual(game.phase,'play')
        self.assertEqual(game.turn,3)
        self.assertEqual(game.reveals,[3])

    def test_conveyor_solo_priority_identifies_human_and_resumes_after_decline(self):
        from test_conveyor import ConveyorRules

        fixture = ConveyorRules()
        game = fixture.game(*['anchor'] * 4)
        core = fixture.table(game,[[5,8,9], [5,5,14], [7,11,13], [6,10,12]])
        for seat, player in enumerate(game.players):
            player['bot'] = seat != 0
        core.interactive = True
        core.turn = 1
        game.action(1,'play',[c['id'] for c in core.hands[1] if c['rank']==5])
        self.assertEqual(core.turn,2)
        room = dict(code='fixture-priority', mode='conveyor', game=game, single=True, matchId='test',
                    players=game.players, options={}, revision=1, host=game.players[0]['id'])
        server.ROOMS[room['code']] = room
        view = server.room_view(room,game.players[0]['id'])['game']
        self.assertTrue(view['priorityWaiting'])
        self.assertEqual(view['conveyor']['actor'],0)
        self.assertNotIn('priorityResponder',view)
        self.assertEqual(view['response']['moves'][0]['action'],'dot')
        server.perform_game_action(room,0,{'action':'pass','actor':0})
        for now in (100,101):
            with patch('server.time.monotonic',return_value=now), patch('server.time.sleep',side_effect=[None,RuntimeError('stop loop')]):
                with self.assertRaisesRegex(RuntimeError,'stop loop'): server.bot_loop()
            self.assertEqual(core.turn==2,now==100)

    def test_audio_ack_from_previous_match_cannot_release_current_event(self):
        code=self.new_room('basic',4);room=server.ROOMS[code];room['matchId']='current'
        server.queue_audio(room,[{'voice':'deal'}]);event=room['audioEvent']
        status,_=self.request(self.clients[0],'audio-ack',{'event':event['id'],'code':code,'matchId':'old'})
        self.assertEqual(status,200);self.assertEqual(event['acknowledged'],[])
        self.request(self.clients[0],'audio-ack',{'event':event['id'],'code':code,'matchId':'current'})
        self.assertEqual(event['acknowledged'],[self.users[0]['id']])

    def test_shared_opening_clocks_accept_concurrent_actions_without_confirmation(self):
        from test_engine import cards
        code=self.new_room('standard',4)
        with patch('server.time.monotonic',return_value=100):
            self.request(self.clients[0],'start',{})
        room=server.ROOMS[code];g=room['game'];g.phase='setup'
        g.hands=[cards([3,5],'S','a'),cards([7]*6,'H','b'),cards([5,6],'H','c'),cards([3,6],'S','d')]
        def action(client, phase, round_number, **args):
            return self.request(self.clients[client],'action',dict(matchId=room['matchId'],openingPhase=phase,
                                openingRound=round_number,revision=0,**args))
        with patch('server.time.monotonic',return_value=102):
            states=[self.request(client,'state')[1]['room']['game'] for client in self.clients]
            self.assertTrue(all(state['openingClock']['remaining']==8 for state in states))
            self.assertEqual(states[0]['confirmationSeats'],[0,1,3])
            self.assertEqual(action(2,'setup',0,action='reveal')[0],400)
            with ThreadPoolExecutor(max_workers=3) as pool:
                results=list(pool.map(lambda item:action(item[0],'setup',0,**item[1])[0],
                             [(0,dict(action='reveal')),(3,dict(action='reveal')),(1,dict(action='promote',rank=7))]))
            self.assertEqual(results,[200,200,200])
            self.assertEqual(set(g.reveals),{0,3})
            self.assertEqual(g.phase,'setup')
        with patch('server.time.monotonic',return_value=110):
            view=self.request(self.clients[0],'state')[1]['room']['game']
            self.assertEqual(view['phase'],'rps')
            self.assertEqual(view['openingClock']['remaining'],10)
            self.assertEqual(g.main,7)
            self.assertEqual(action(0,'rps',0,action='rps',value='rock')[0],200)
            self.assertEqual(action(3,'rps',0,action='rps',value='rock')[0],200)
            self.assertEqual(action(0,'rps',0,action='rps',value='paper')[0],400)
        with patch('server.time.monotonic',return_value=118):
            view=self.request(self.clients[3],'state')[1]['room']['game']
            self.assertEqual(view['openingClock'],dict(round=1,remaining=2,waiting=False))
            self.assertEqual(action(3,'rps',1,action='rps',value='scissors')[0],200)
        with patch('server.time.monotonic',return_value=120):
            view=self.request(self.clients[0],'state')[1]['room']['game']
            self.assertEqual((view['phase'],view['turn']),('play',3))
            self.assertNotIn('openingClock',view)

    def test_priority_clock_is_public_and_expires_without_solo_takeover(self):
        code=self.new_room('basic',4);self.request(self.clients[0],'start',{})
        room=server.ROOMS[code];g=room['game'];g.phase='play';g.priority={'pending':[1,2],'bots':[]}
        server.update_priority_clock(room)
        other=server.room_view(room,self.users[3]['id'])['game']
        owner=server.room_view(room,self.users[1]['id'])['game']
        self.assertFalse(other['priorityClock']['mine'])
        self.assertTrue(owner['priorityClock']['mine'])
        self.assertEqual(set(other['priorityClock']),{'mine','paused','remaining'})
        self.assertIsNone(other['priority'])
        self.assertIsNone(other['response'])
        room['priorityClock']['expires']=0;server.update_priority_clock(room)
        self.assertNotIn(1,g.priority['pending'])
        room['single']=True;server.update_priority_clock(room)
        self.assertNotIn('priorityClock',room)

    def test_conveyor_twins_use_both_opening_actions_and_keep_the_winning_hand(self):
        from test_conveyor import ConveyorRules
        fixture=ConveyorRules()
        game=fixture.game('twins','anchor','anchor','anchor')
        core=fixture.table(game,[[(3,'S'),5],[(3,'S'),6],[7,9],[8],[10]])
        core.phase='setup'
        core.options['_timedOpening']=True
        room=dict(mode='conveyor',game=game,players=game.players,revision=1)
        for actor in (0,1):
            self.assertEqual(game.view(0)['conveyor']['actor'],actor)
            server.perform_game_action(room,0,{'action':'reveal'})
        self.assertEqual(core.reveals,[0,1])
        server.update_opening_clock(room)
        room['openingClock']['expires']=0
        server.update_opening_clock(room)
        self.assertEqual(core.phase,'rps')
        server.perform_game_action(room,0,{'action':'rps','value':'rock'})
        self.assertEqual(game.view(0)['conveyor']['actor'],1)
        server.perform_game_action(room,0,{'action':'rps','value':'paper'})
        self.assertEqual((core.phase,core.turn),('play',1))
        self.assertEqual(game.view(0)['conveyor']['actor'],1)

    def test_conveyor_room_requires_a_skill_that_can_open(self):
        client=self.clients[0]
        enabled={'redirect','scavenge'}
        options={'skillDlc':[1,3], 'disabledSkills':sorted(server.SKILLS.keys()-enabled)}
        status,data=self.request(client,'create',{'mode':'conveyor','options':options})
        self.assertEqual(status,200)
        self.assertEqual(len(data['room']['skills']),41)
        room=server.ROOMS[data['room']['code']]
        with patch('server.secrets.randbelow',return_value=1):
            for _ in range(3):self.request(client,'bot',{})
        self.assertEqual(self.request(client,'skill',{'skill':'balance'})[0],400)
        self.assertEqual(self.request(client,'skill',{'skill':'redirect','botSeat':1})[0],400)
        self.pick_skills('redirect','balance','redirect','redirect')
        self.assertEqual(self.request(client,'start',{})[0],200)
        self.assertEqual(room['game'].first,1)

    def test_priority_decline_does_not_sound_like_an_actual_pass(self):
        from test_engine import cards
        players = [dict(id=i,name=str(i)) for i in range(4)]
        game = Game('basic',players,interactive=True)
        game.phase='play';game.turn=0
        game.hands=[cards([5,8],prefix='a'),cards([8,9],prefix='b'),
                    cards([6,7],prefix='c'),cards([5,5,9],prefix='d')]
        room=dict(mode='basic',game=game,players=players)
        server.perform_game_action(room,0,{'action':'play','ids':['a0']})
        last_audio=room['audioEvent']
        previous_log=game.log[:]
        self.assertIn(3,game.priority['pending'])
        server.perform_game_action(room,3,{'action':'priority-decline'})
        self.assertIs(room['audioEvent'],last_audio)
        self.assertIsNone(game.seat_plays[3])
        self.assertEqual(game.log,previous_log)
        server.perform_game_action(room,1,{'action':'pass'})
        self.assertEqual(room['audioEvent']['items'],[{'voice':'pass'}])
        self.assertTrue(game.seat_plays[1]['passed'])
        self.assertIn('1：不出。',game.log)

    def test_priority_and_natural_turn_do_not_share_a_pass(self):
        from test_engine import cards
        from test_conveyor import ConveyorRules
        for mode in ('basic', 'standard', 'trio', 'conveyor'):
            with self.subTest(mode=mode):
                count = 3 if mode == 'trio' else 4
                natural = 1
                hands = [[5, 8], [8, 10], [6, 7], [6, 7]][:count]
                hands[natural] = [5, 5, 9]
                if mode == 'conveyor':
                    fixture = ConveyorRules()
                    game = fixture.game(*['anchor'] * 4)
                    core = fixture.table(game, hands)
                    for player in game.players: player['bot'] = False
                    game.sync_players()
                    pile_size = len(core.pile)
                else:
                    game = core = Game(mode, [dict(id=i, name=str(i)) for i in range(count)])
                    core.hands = [cards(hand, prefix=str(i)) for i, hand in enumerate(hands)]
                core.phase = 'play'; core.turn = 0; core.interactive = True
                room = dict(mode=mode, game=game, players=game.players, revision=0)
                actor = {'actor': natural} if mode == 'conveyor' else {}
                server.perform_game_action(room, 0, {'action': 'play', 'ids': [core.hands[0][0]['id']]})
                self.assertIn(natural, core.priority['pending'])
                self.assertEqual(core.turn, natural)
                server.update_priority_clock(room)
                self.assertNotIn('priorityClock', room)
                old_audio = room['audioEvent']
                if mode == 'basic':
                    room['priorityClock'] = dict(key=(None, core.play_number, natural), seat=natural, actor=natural)
                    server.perform_game_action(room, natural, {'action': 'pass'})
                    server.update_priority_clock(room)
                else:
                    server.perform_game_action(room, natural, {'action': 'priority-decline', **actor})
                self.assertEqual(core.turn, natural)
                self.assertIsNone(core.seat_plays[natural])
                self.assertIs(room['audioEvent'], old_audio)
                if mode == 'conveyor': self.assertEqual(len(core.pile), pile_size - 1)
                server.perform_game_action(room, natural, {'action': 'auto', 'ids': [core.hands[natural][2]['id']], **actor})
                self.assertEqual(core.last_seat, natural)
                self.assertEqual(core.last['ranks'], [9])

    def test_next_player_can_hook_before_later_players_without_a_countdown(self):
        from test_engine import cards
        code = self.new_room('standard', 4)
        self.assertEqual(self.request(self.clients[0], 'start', {})[0], 200)
        room = server.ROOMS[code]
        game = room['game']
        game.phase = 'play'; game.turn = 0
        game.hands = [cards(hand, prefix=str(seat)) for seat, hand in enumerate(([6, 8], [6, 6, 9], [6, 10], [6, 6, 11]))]

        def play(seat, *ids):
            return self.request(self.clients[seat], 'action', {'action': 'auto', 'ids': ids, 'revision': room['revision']})

        self.assertEqual(play(0, '00')[0], 200)
        self.assertEqual(play(1, '10', '11')[0], 200)
        self.assertEqual((game.turn, game.last['kind']), (2, '叉'))
        first = self.request(self.clients[2], 'state')[1]['room']['game']
        later = self.request(self.clients[3], 'state')[1]['room']['game']
        self.assertEqual(first['response']['moves'][0]['label'], '勾')
        self.assertIsNone(first['priorityClock'])
        self.assertIsNone(later['response'])
        self.assertEqual(play(3, '30')[0], 400)
        self.assertEqual(play(2, '20')[0], 200)
        self.assertEqual((game.last_seat, game.last['kind']), (2, '勾'))
        self.assertEqual(play(3, '30', '31')[0], 200)
        self.assertEqual((game.last_seat, game.last['kind']), (3, '叉'))

    def test_urgent_gift_can_insert_into_priority_in_the_same_match(self):
        from test_engine import cards
        code = self.new_room('standard', 4)
        self.assertEqual(self.request(self.clients[0], 'start', {})[0], 200)
        room = server.ROOMS[code]
        game = room['game']
        game.phase = 'play'; game.turn = 0
        game.hands = [cards(hand, prefix=str(seat)) for seat, hand in enumerate(([6, 6, 8, 18], [6, 6, 9], [7, 10], [6, 11]))]
        revision = room['revision']
        for seat, ids in ((0, ['00']), (1, ['10', '11'])):
            self.assertEqual(self.request(self.clients[seat], 'action', {'action': 'auto', 'ids': ids, 'revision': room['revision']})[0], 200)
        self.assertEqual(room['priorityClock']['seat'], 3)
        room['players'][0].update(audioEnabled=True,seen=server.time.time())
        server.queue_audio(room,[{'voice':'叉'}])
        first=room['audioEvent']
        move = {'action': 'urgent', 'ids': ['01', '03'], 'target': 2, 'revision': revision}
        self.assertEqual(self.request(self.clients[0], 'action', {**move, 'matchId': 'different-match'})[0], 400)
        self.assertEqual(self.request(self.clients[0], 'action', {**move, 'matchId': room['matchId']})[0], 200)
        self.assertIs(first,room['audioEvent'])
        first['acknowledged'].append(self.users[0]['id'])
        self.assertTrue(server.audio_waiting(room))
        self.assertIn({'voice':'urgent'},room['audioEvent']['items'])
        self.assertEqual((game.turn, game.play_number, game.last['kind']), (2, 2, '叉'))
        receiver = self.request(self.clients[2], 'state')[1]['room']['game']
        self.assertIsNone(receiver['priorityClock'])
        self.assertEqual(receiver['response']['moves'][0]['ids'], ['01'])
        self.assertEqual(self.request(self.clients[2], 'action', {'action': 'auto', 'ids': ['01'], 'revision': room['revision']})[0], 200)
        self.assertEqual(game.last['kind'], '勾')

    def test_suitmark_selected_suit_reaches_the_game_through_http(self):
        from conveyor import ConveyorGame
        code=self.new_room('basic',4);room=server.ROOMS[code]
        for player,skill in zip(room['players'],['suitmark','balance','anchor','leap']):player['skill']=skill
        g=ConveyorGame('conveyor',room['players'],{'skillDlc':[1]})
        room.update(game=g,mode='conveyor');g.phase='play';g.core.pending=[];g.core.turn=0
        g.core.offer(0,'suitmark','烙印',target=1,suits=['C','H'])
        status,data=self.request(self.clients[0],'action',{'action':'choice','actor':0,'suit':'C','revision':room['revision']})
        self.assertEqual(status,200,data)
        self.assertEqual(data['room']['game']['conveyor']['actors'][1]['resources']['suits'],['C'])

    def test_priority_clock_pauses_during_an_intervening_announcement(self):
        code=self.new_room('basic',4);self.request(self.clients[0],'start',{})
        room=server.ROOMS[code];g=room['game'];g.phase='play';g.priority={'pending':[1],'bots':[]}
        with patch.object(server.time,'time',return_value=100):server.update_priority_clock(room)
        room['players'][0].update(audioEnabled=True,seen=100);server.queue_audio(room,[{'voice':'pass'}])
        with patch.object(server.time,'time',return_value=102):server.update_priority_clock(room)
        with patch.object(server.time,'time',return_value=106):
            self.assertEqual(server.room_view(room,self.users[3]['id'])['game']['priorityClock']['remaining'],8)
        room['audioEvent']['acknowledged']=[self.users[0]['id']]
        with patch.object(server.time,'time',return_value=107):server.update_priority_clock(room)
        self.assertEqual(room['priorityClock']['expires'],115)
        self.assertEqual(g.priority['pending'],[1])

    def test_priority_clock_shows_full_time_while_the_opening_voice_plays(self):
        code=self.new_room('basic',4);self.request(self.clients[0],'start',{})
        room=server.ROOMS[code];g=room['game'];g.phase='play';g.priority={'pending':[1],'bots':[]}
        room['players'][0].update(audioEnabled=True,seen=100)
        with patch.object(server.time,'time',return_value=100):
            server.queue_audio(room,[{'voice':'单张-5'}])
            clock=server.room_view(room,self.users[1]['id'])['game']['priorityClock']
            self.assertTrue(clock['paused'])
            self.assertEqual(clock['remaining'],10)
        with patch.object(server.time,'time',return_value=108):
            server.update_priority_clock(room)
            self.assertEqual(g.priority['pending'],[1])
            room['audioEvent']['acknowledged']=[self.users[0]['id']]
            clock=server.room_view(room,self.users[1]['id'])['game']['priorityClock']
            self.assertFalse(clock['paused'])
            self.assertEqual(clock['remaining'],10)

    def test_autoplay_response_precedes_automatic_pass_for_other_seat(self):
        code=self.new_room('basic',4);self.request(self.clients[0],'start',{})
        room=server.ROOMS[code];g=room['game'];g.phase='play'
        g.priority={'pending':[1],'bots':[]};room['players'][1]['autoplay']=True
        g.forced_pass=lambda:True
        g.bot_action=lambda seat:{'action':'priority-decline'}
        with patch.object(server,'update_autoplay'),patch.object(server,'perform_game_action') as action,patch.object(server.time,'sleep',side_effect=[None,RuntimeError('loop stopped')]):
            with self.assertRaisesRegex(RuntimeError,'loop stopped'):server.bot_loop()
        action.assert_called_once_with(room,1,{'action':'priority-decline'})

    def test_priority_clock_tracks_twins_b_hand(self):
        from conveyor import ConveyorGame
        code=self.new_room('basic',4);room=server.ROOMS[code]
        for player,skill in zip(room['players'],['twins','balance','anchor','leap']):player['skill']=skill
        g=ConveyorGame('conveyor',room['players'],{'skillDlc':[3]})
        room.update(game=g,mode='conveyor')
        g.phase='play';g.core.pending=[];g.core.turn=0
        g.core.priority={'pending':[1],'bots':[]}
        server.update_priority_clock(room)
        own=server.room_view(room,self.users[0]['id'])['game']
        other=server.room_view(room,self.users[3]['id'])['game']
        self.assertTrue(own['priorityClock']['mine'])
        self.assertEqual(own['conveyor']['actor'],1)
        self.assertNotIn('actor',other['priorityClock'])
        self.assertFalse(other['priorityClock']['mine'])
        with self.assertRaisesRegex(server.RuleError,'等待优先'):
            server.perform_game_action(room,0,{'action':'pass','actor':0})
        room['priorityClock']['expires']=0;server.update_priority_clock(room)
        self.assertFalse(g.core.priority)
        self.assertEqual(server.room_view(room,self.users[0]['id'])['game']['conveyor']['actor'],0)

    def test_twins_announce_actual_hand_and_destroyed_counts(self):
        from test_conveyor import ConveyorRules
        rules=ConveyorRules()
        for actor,label in enumerate(('A','B')):
            g=rules.game('twins','anchor','anchor','anchor')
            c=rules.table(g,[[5,9],[6,10],[7,11],[8,12],[9,13]])
            c.turn=actor
            c.destroyed=[dict(rank=18),dict(rank=15),dict(rank=15)]
            room=dict(code='twins',mode='conveyor',game=g,players=g.players,options={},revision=1)
            server.perform_game_action(room,0,dict(action='play',actor=actor,ids=[c.hands[actor][0]['id']]))
            name=g.players[0]['name']+'（'+label+'）'
            self.assertIn(dict(text=name+'出牌'),room['audioEvent']['items'])
            self.assertTrue(any(name in line for line in c.log))
            view=g.view(0)['conveyor']
            self.assertEqual((view['destroyedUrgent'],view['destroyedNormal']),(1,2))

    def test_buy_logs_the_card_and_preserves_private_gain_voice(self):
        from conveyor import ConveyorGame
        room=server.ROOMS[self.new_room('basic',4)]
        for player, skill in zip(room['players'], ('money','anchor','anchor','anchor')):
            player['skill']=skill
        g=ConveyorGame('conveyor',room['players'])
        room.update(mode='conveyor',game=g)
        c=g.core
        c.phase='play'; c.pending=[]; c.turn=0
        card=dict(id='public-buy',rank=9,suit='D')
        c.discard.append(card)
        c.resources[0]['money']=c.price(card)
        c.offer(0,'buy','聚宝',cards=[card])
        server.perform_game_action(room,0,{'action':'choice','ids':[card['id']]})
        for seat, user in enumerate(self.users):
            view=server.room_view(room,user['id'])
            self.assertTrue(any('买入方片9' in line for line in view['game']['log']))
            self.assertFalse(any('获得1张牌' in line for line in view['game']['log']))
            voices = [item.get('voice') for item in view['audioEvent']['items']]
            self.assertIn('cv-choice', voices)
            self.assertIn('cv-suit-D', voices)
            self.assertIn('单张-9', voices)
            self.assertEqual('cv-deal-1' in voices, seat == 0)
        c.offer(0,'deal','选择发牌',maximum=1)
        server.perform_game_action(room,0,{'action':'choice','value':1})
        self.assertTrue(any('获得1张牌' in line for line in c.log))

    def test_draw_voice_is_visible_only_to_recipient(self):
        code=self.new_room('basic',4);room=server.ROOMS[code]
        server.queue_audio(room,[{'voice':'cv-deal-2','recipient':self.users[1]['id']},{'dealTo':1,'count':2}])
        for i,user in enumerate(self.users):
            items=server.room_view(room,user['id'])['audioEvent']['items']
            self.assertEqual(any('voice' in item for item in items),i==1)
            self.assertTrue(any(item.get('dealTo')==1 for item in items))
            self.assertTrue(all('recipient' not in item for item in items))

    def test_static_assets_are_versioned_and_never_cached(self):
        with urllib.request.urlopen(self.url+'/') as response:
            self.assertEqual(response.headers['Cache-Control'],'no-store')
            self.assertEqual(response.headers['CDN-Cache-Control'],'no-store')
            html=response.read().decode()
        for asset in ('app.js','audio.js','style.css'):
            url=re.search(r'/'+re.escape(asset)+r'\?v=[0-9a-f]{12}',html).group(0)
            with urllib.request.urlopen(self.url+url) as response:
                self.assertEqual(response.headers['Cache-Control'],'no-store')
                self.assertEqual(response.headers['CDN-Cache-Control'],'no-store')
                self.assertEqual(response.read(),(server.ROOT/'public'/asset).read_bytes())

    def test_recorded_voice_assets_are_served_as_audio(self):
        with urllib.request.urlopen(self.url+'/audio/manifest.json') as response:
            voices=json.load(response)['voices']
        for key in ('pass','单张-8','对子-8','三带一对','连对'):
            self.assertTrue((server.ROOT/'public'/voices[key].split('?',1)[0].lstrip('/')).is_file())
        with urllib.request.urlopen(self.url+voices['pass']) as response:
            self.assertEqual(response.headers['Content-Type'],'audio/mpeg')
            self.assertGreater(len(response.read()),500)

    def test_autoplay_runs_rules_and_cancels_even_during_audio(self):
        client=self.clients[0]
        _,data=self.request(client,'create',{'mode':'landlord'})
        for _ in range(2):self.request(client,'bot',{})
        _,data=self.request(client,'start',{})
        room=server.ROOMS[data['room']['code']];g=room['game'];g.phase='play';g.turn=0;g.landlord=0
        g.hands[0]=[{'id':'a'+str(i),'rank':r,'suit':'H'} for i,r in enumerate([3,4,5,6,7,9])]
        for seat in (1,2):g.hands[seat]=[{'id':str(seat)+str(i),'rank':r,'suit':'H'} for i,r in enumerate([8,10])]
        status,data=self.request(client,'autoplay',{'enabled':True})
        self.assertEqual(status,200);self.assertTrue(data['room']['players'][0]['autoplay'])
        self.assertFalse(room['players'][0].get('bot'))
        self.assertEqual(self.request(client,'action',{'action':'pass','revision':room['revision']})[0],400)
        before=len(g.hands[0])
        with patch('server.time.sleep',side_effect=[None,RuntimeError('stop loop')]),patch('server.model_move',side_effect=AssertionError('must use rules')):
            with self.assertRaisesRegex(RuntimeError,'stop loop'):server.bot_loop()
        self.assertLess(len(g.hands[0]),before)
        room['players'][0]['audioEnabled']=True
        server.queue_audio(room,[{'voice':'pass'}])
        status,data=self.request(client,'autoplay',{'enabled':False},{'X-Poker-Audio':'1'})
        self.assertEqual(status,200);self.assertFalse(data['room']['players'][0]['autoplay'])
        g.turn=0;g.last=None;before=len(g.hands[0])
        room['players'][0]['audioEnabled']=False
        for p in room['players'][1:]:p['bot']=False
        with patch('server.time.sleep',side_effect=[None,RuntimeError('stop loop')]),patch.object(g,'bot_action',side_effect=AssertionError('manual player must not run')):
            with self.assertRaisesRegex(RuntimeError,'stop loop'):server.bot_loop()
        self.assertEqual(len(g.hands[0]),before)
        self.assertEqual(self.request(client,'autoplay',{'enabled':'true'})[0],400)

    def test_autoplay_keeps_multiplayer_room_rated_and_only_changes_self(self):
        first=self.clients[0]
        _,data=self.request(first,'create',{'mode':'standard'})
        for client in self.clients[1:]:self.request(client,'join',{'code':data['room']['code']})
        _,data=self.request(first,'start',{})
        status,data=self.request(self.clients[1],'autoplay',{'enabled':True,'seat':0})
        self.assertEqual(status,200);self.assertTrue(data['room']['rated'])
        self.assertTrue(data['room']['players'][1]['autoplay']);self.assertFalse(data['room']['players'][0]['autoplay'])
        self.assertFalse(data['room']['players'][1]['bot'])
        room=server.ROOMS[data['room']['code']]
        g=room['game'];g.phase='play';g.turn=1
        self.assertIsNotNone(g.bot_action(1))

    def test_wildcard_bomb_passes_back_to_airplane_or_pair_run(self):
        client=self.clients[0]
        for follow in ([11,11,11,12,12,12,8,10],[4,4,5,5,6,6]):
            server.ROOMS.clear()
            _,data=self.request(client,'create',{'mode':'standard'})
            for _ in range(3):self.request(client,'bot',{})
            _,data=self.request(client,'start',{})
            room=server.ROOMS[data['room']['code']];g=room['game'];g.phase='play';g.turn=0
            def hand(ranks,prefix):
                return [{'id':prefix+str(i),'rank':r,'suit':'S' if r==14 else 'H'} for i,r in enumerate(ranks)]
            g.hands[0]=hand([9,9,9,14]+follow+[7],'a')
            for seat in (1,2,3):g.hands[seat]=hand([5,6,8],str(seat))
            status,data=self.request(client,'action',{'action':'auto','ids':['a0','a1','a2','a3'],'wildcard':9,'revision':room['revision']})
            self.assertEqual(status,200);self.assertEqual(g.last['power'],4)
            for seat in (1,2,3):server.perform_game_action(room,seat,{'action':'pass'})
            self.assertEqual(g.turn,0);self.assertIsNone(g.last)
            status,data=self.request(client,'action',{'action':'auto','ids':['a'+str(i) for i in range(4,4+len(follow))],'revision':room['revision']})
            self.assertEqual(status,200)
            self.assertEqual(data['room']['game']['last']['kind'],'飞机带单' if len(follow)==8 else '连对')

    def test_three_jokers_hint_and_play_beat_five_and_six_card_bombs(self):
        client=self.clients[0]
        for size in (5,6):
            for jokers in ([16,16,17],[16,17,17],[17,17,17]):
                server.ROOMS.clear()
                _, data=self.request(client,'create',{'mode':'standard'})
                for _ in range(3):self.request(client,'bot',{})
                _,data=self.request(client,'start',{})
                room=server.ROOMS[data['room']['code']];g=room['game'];g.phase='play';g.turn=3
                def hand(ranks,prefix):
                    return [{'id':prefix+str(i),'rank':rank,'suit':'J' if rank>=16 else 'H'} for i,rank in enumerate(ranks)]
                g.hands[0]=hand(jokers+[8],'a');g.hands[3]=hand([5]*(size-1)+[14,10],'b')
                g.hands[3][size-1]['suit']='S'
                g.hands[2]=hand([6,7],'c');g.hands[1]=hand([6,7],'d')
                _,hint=self.request(client,'hint',{})
                self.assertEqual(hint['reason'],'还没轮到你出牌。')
                g.priority={'pending':[],'bots':[3]}
                _,hint=self.request(client,'hint',{})
                self.assertEqual(hint['reason'],'等待优先管牌处理完成。')
                g.priority=None
                server.perform_game_action(room,3,{'action':'auto','ids':['b'+str(i) for i in range(size)],'wildcard':5})
                self.assertEqual(g.last['power'],size)
                self.assertEqual(g.last['ranks'],[5]*size)
                self.assertEqual(g.turn,0)
                status,data=self.request(client,'hint',{})
                self.assertEqual(status,200)
                self.assertTrue(any(m['label']=='王炸' and m['power']==6.5 and set(m['ids'])=={'a0','a1','a2'} for m in data['moves']))
                status,data=self.request(client,'action',{'action':'auto','ids':['a0','a1','a2'],'revision':room['revision']})
                self.assertEqual(status,200)
                self.assertEqual(data['room']['game']['last']['power'],6.5)

    def test_server_automatically_passes_without_requesting_a_bot_move(self):
        self.request(self.clients[0], 'create', {'mode': 'basic'})
        for _ in range(3): self.request(self.clients[0], 'bot', {})
        _, data = self.request(self.clients[0], 'start', {})
        room = server.ROOMS[data['room']['code']];g=room['game'];g.phase='play';g.turn=1
        def hand(ranks, prefix):
            return [{'id': prefix+str(i), 'rank':r, 'suit':'H'} for i,r in enumerate(ranks)]
        g.hands=[hand([7,8],'a'),hand([5,9],'b'),hand([6,7],'c'),hand([5,5,9],'d')]
        g.action(1,'play',['b0']);g.action(3,'cross',['d0','d1'])
        g.turn=0;g.priority=None
        revision=room['revision']
        room['players'][0]['audioEnabled']=True
        server.queue_audio(room,[{'voice':'pass'}])
        with patch('server.time.sleep', side_effect=[None, RuntimeError('stop loop')]), patch.object(g,'forced_pass', side_effect=AssertionError('wait for narration')):
            with self.assertRaisesRegex(RuntimeError,'stop loop'): server.bot_loop()
        self.assertEqual(room['revision'],revision)
        room['audioEvent']['acknowledged']=[room['players'][0]['id']]
        with patch('server.time.monotonic',return_value=100):
            self.assertFalse(server.auto_pass_due(room))
        with patch('server.time.monotonic',return_value=104.9):
            self.assertFalse(server.auto_pass_due(room))
        with patch('server.time.monotonic',return_value=105), patch('server.time.sleep', side_effect=[None, RuntimeError('stop loop')]), patch.object(g,'bot_action', side_effect=AssertionError('must skip first')):
            with self.assertRaisesRegex(RuntimeError,'stop loop'): server.bot_loop()
        self.assertEqual(g.turn,1)
        self.assertEqual(room['revision'],revision+1)
        self.assertTrue(g.seat_plays[0]['passed'])
        self.assertEqual(room['audioEvent']['items'],[{'voice':'pass'}])

    def test_guandan_start_and_play(self):
        host=self.clients[0]
        status,data=self.request(host,'create',{'mode':'guandan'})
        self.assertEqual(status,200,data)
        self.assertEqual(data['room']['seatGrades'],[15]*4)
        for _ in range(3): self.request(host,'bot',{})
        with patch('guandan.random.randrange',return_value=0):
            status,data=self.request(host,'start',{})
        self.assertEqual(status,200,data)
        game=data['room']['game']
        self.assertEqual(len(game['hand']),27)
        self.assertEqual(game['main'],15)
        self.assertEqual(game['phase'],'play')
        move=self.request(host,'hint',{})[1]['moves'][0]
        status,data=self.request(host,'action',dict(action='auto',ids=move['ids'],revision=data['room']['revision']))
        self.assertEqual(status,200,data)

    def test_standard_match_point_options(self):
        for point in (None,6,9,14,8):
            server.ROOMS.clear()
            options={} if point is None else {'matchPoint':point}
            status,data=self.request(self.clients[0],'create',dict(mode='standard',options=options))
            self.assertEqual(status,400 if point==8 else 200)
            if status==200:self.assertEqual(data['room']['options']['matchPoint'],point or 14)

    def test_advanced_options_default_on_and_allow_explicit_disable(self):
        for mode in ('standard', 'trio', 'basic', 'landlord'):
            for options in ({}, {'advancedHui': False, 'advancedDead': False}):
                server.ROOMS.clear()
                status, data = self.request(self.clients[0], 'create', {'mode': mode, 'options': options})
                self.assertEqual(status, 200)
                for key in ('advancedHui', 'advancedDead'):
                    self.assertEqual(data['room']['options'][key], mode in ('standard', 'trio') and not options)

    def test_automatic_autoplay_times_only_required_player_and_offline_host(self):
        players=[{'id':i+1,'name':str(i),'seen':100,'connected':True} for i in range(4)]
        g=Game('basic',players,interactive=True);g.phase='play';g.turn=1
        room={'host':1,'players':players,'game':g,'revision':1}
        for now in (100,159):
            players[0]['seen']=now
            with patch('server.time.time',return_value=now):server.update_autoplay(room)
            self.assertFalse(players[1].get('autoplay'))
        players[0]['seen']=160
        with patch('server.time.time',return_value=160):server.update_autoplay(room)
        self.assertTrue(players[1]['autoplay']);self.assertFalse(players[2].get('autoplay'));self.assertFalse(players[3].get('autoplay'))
        self.assertEqual(room['revision'],2);self.assertFalse(players[1].get('bot'))
        g.phase='setup';players[0]['seen']=200
        with patch('server.time.time',return_value=214):server.update_autoplay(room)
        self.assertFalse(players[0].get('autoplay'))
        with patch('server.time.time',return_value=215):server.update_autoplay(room)
        self.assertTrue(players[0]['autoplay'])

    def test_idle_timeout_pauses_during_audio_and_resets_after_action(self):
        players=[{'id':i+1,'name':str(i),'seen':100,'connected':True} for i in range(4)]
        g=Game('basic',players,interactive=True);g.phase='play';g.turn=1
        room={'host':1,'players':players,'game':g,'revision':1}
        players[1]['audioEnabled']=True
        server.queue_audio(room,[{'voice':'pass'}])
        for now in (100,180):
            players[0]['seen']=now;players[1]['seen']=now
            with patch('server.time.time',return_value=now):server.update_autoplay(room)
            self.assertNotIn('idleWait',room)
        room['audioEvent']['acknowledged']=[2]
        for now in (200,259):
            players[0]['seen']=now
            with patch('server.time.time',return_value=now):server.update_autoplay(room)
            self.assertFalse(players[1].get('autoplay'))
        players[0]['seen']=260
        with patch('server.time.time',return_value=260):server.update_autoplay(room)
        self.assertTrue(players[1]['autoplay'])
        room['idleWait']={1:200}
        card=g.hands[1][0]
        server.perform_game_action(room,1,{'action':'play','ids':[card['id']]})
        self.assertNotIn('idleWait',room)

    def test_spectator_has_public_view_and_cannot_control_or_block_game(self):
        host,viewer=self.clients[:2]
        _,data=self.request(host,'create',{'mode':'landlord','options':{'allowSpectators':True}})
        code=data['room']['code']
        for _ in range(2):self.request(host,'bot',{})
        room=server.ROOMS[code]
        status,data=self.request(viewer,'watch',{'code':code})
        self.assertEqual(status,200);self.assertTrue(data['room']['spectator']);self.assertIsNone(data['room']['seat'])
        self.assertEqual(len(room['players']),3)
        self.request(host,'start',{}, {'X-Poker-Audio':'1'})
        status,data=self.request(viewer,'state',headers={'X-Poker-Audio':'1'})
        watch=data['room'];self.assertTrue(watch['spectator']);self.assertEqual(watch['game']['hand'],[])
        g=room['game']
        self.assertEqual(watch['game']['publicHands'],
                         [dict(owner=s,actor=s,cards=g.visible_hand(s)) for s in range(3)])
        self.assertEqual(self.request(host,'state')[1]['room']['game']['publicHands'],[])
        g.hands[1].pop()
        self.assertEqual(self.request(viewer,'state')[1]['room']['game']['publicHands'][1]['cards'],g.visible_hand(1))
        self.assertIsNone(watch['game']['response']);self.assertIsNone(watch['game']['priority'])
        self.assertIsNone(watch['audioEvent']);self.assertFalse(watch['audioWaiting'])
        self.assertNotIn(self.users[1]['id'],room['audioEvent']['listeners'])
        for path,body in (('action',{'action':'pass','revision':room['revision']}),('autoplay',{'enabled':True}),('resign',{}),('start',{}),('bot',{}),('chat',{'text':'悲'})):
            self.assertEqual(self.request(viewer,path,body)[0],400)
        self.assertEqual(self.request(viewer,'join',{'code':code})[0],400)
        before=room['revision'];self.assertEqual(self.request(viewer,'leave',{})[0],200)
        self.assertEqual(room['revision'],before);self.assertIsNotNone(room['game'])
        self.assertIsNone(self.request(viewer,'state')[1]['room'])

    def test_finished_player_can_watch_until_round_end_without_leaving_their_seat(self):
        from test_engine import cards
        code=self.new_room('standard',4)
        first=self.clients[0]
        self.request(first,'start',{})
        room=server.ROOMS[code];g=room['game']
        g.phase='play';g.turn=0
        g.hands=[cards(ranks,prefix=str(s)) for s,ranks in enumerate(([4],[7,8],[6],[9,10]))]
        self.assertEqual(self.request(first,'watch-finished',{'enabled':True})[0],400)
        self.assertEqual(self.request(first,'action',{'action':'auto','ids':['00'],'revision':room['revision']})[0],200)
        status,data=self.request(first,'watch-finished',{'enabled':True})
        self.assertEqual(status,200)
        watching=data['room']
        self.assertTrue(watching['spectator'])
        self.assertTrue(watching['finishedWatch'])
        self.assertEqual(self.request(first,'chat',{'text':'悲'})[0],200)
        self.assertEqual(watching['viewSeat'],0)
        self.assertEqual(watching['game']['publicHands'],g.public_hands())
        self.assertEqual(self.request(first,'action',{'action':'pass','revision':room['revision']})[0],400)
        self.assertFalse(self.request(first,'watch-finished',{'enabled':False})[1]['room']['spectator'])
        self.assertTrue(self.request(first,'watch-finished',{'enabled':True})[1]['room']['spectator'])
        self.assertEqual(self.request(self.clients[1],'action',{'action':'pass','revision':room['revision']})[0],200)
        self.assertEqual(self.request(self.clients[2],'action',{'action':'auto','ids':['20'],'revision':room['revision']})[0],200)
        final=self.request(first,'state')[1]['room']
        self.assertEqual(final['game']['phase'],'over')
        self.assertFalse(final['spectator'])
        self.assertEqual(final['seat'],0)
        self.assertEqual(len(room['players']),4)
        self.assertTrue(room['rated'])

    def test_multiplayer_match_and_watch_defaults(self):
        for mode in server.MODES:
            server.ROOMS.clear()
            _,data=self.request(self.clients[0],'create',{'mode':mode})
            self.assertTrue(data['room']['options']['allowMatching'])
            self.assertTrue(data['room']['options']['allowSpectators'])

    def test_watch_permissions_closed_rooms_and_practice_rooms(self):
        host,viewer=self.clients[:2]
        _,data=self.request(host,'create',{'mode':'standard','options':{'allowMatching':False,'allowSpectators':False}})
        self.assertFalse(data['room']['options']['allowMatching'])
        code=data['room']['code']
        self.assertFalse(data['room']['options']['allowSpectators'])
        self.assertEqual(self.request(viewer,'watch',{'code':code})[0],400)
        server.ROOMS[code]['options']['allowSpectators']=True
        self.assertEqual(self.request(viewer,'watch',{'code':code})[0],200)
        self.request(host,'leave',{})
        self.assertIsNone(self.request(viewer,'state')[1]['room']);self.assertNotIn(self.users[1]['id'],server.WATCHING)
        _,data=self.request(host,'create',{'mode':'basic','single':True,'options':{'allowMatching':True,'allowSpectators':True}})
        self.assertFalse(data['room']['options']['allowMatching']);self.assertFalse(data['room']['options']['allowSpectators'])
        self.assertEqual(self.request(viewer,'watch',{'code':data['room']['code']})[0],400)

    def test_match_counts_and_join_filter_private_full_active_and_offline_rooms(self):
        host,joiner=self.clients[:2]
        _,data=self.request(host,'create',{'mode':'standard','options':{'allowMatching':True}})
        code=data['room']['code'];room=server.ROOMS[code]
        self.assertEqual(self.request(joiner,'state')[1]['matchCounts']['standard'],1)
        self.assertEqual(self.request(joiner,'match',{'mode':'basic'})[0],400)
        room['options']['allowMatching']=False
        self.assertEqual(self.request(joiner,'state')[1]['matchCounts']['standard'],0)
        self.assertEqual(self.request(joiner,'match',{'mode':'standard'})[0],400)
        room['options']['allowMatching']=True
        room['players'][0]['seen']=0
        self.assertEqual(self.request(joiner,'state')[1]['matchCounts']['standard'],0)
        self.request(host,'state')
        status,data=self.request(joiner,'match',{'mode':'standard'})
        self.assertEqual(status,200);self.assertEqual(data['room']['code'],code)
        room['players'][0]['seen']=0
        self.assertEqual(self.request(self.clients[2],'state')[1]['matchCounts']['standard'],0)
        self.request(host,'state')
        for _ in range(2):self.request(host,'bot',{})
        self.assertEqual(self.request(self.clients[2],'state')[1]['matchCounts']['standard'],0)
        self.request(host,'start',{})
        self.assertEqual(self.request(self.clients[2],'match',{'mode':'standard'})[0],400)

    def test_matching_cannot_overfill_room_or_expose_reserved_room(self):
        from concurrent.futures import ThreadPoolExecutor
        host=self.clients[0]
        _,data=self.request(host,'create',{'mode':'landlord','options':{'allowMatching':True}})
        code=data['room']['code']
        with ThreadPoolExecutor(max_workers=3) as pool:
            results=list(pool.map(lambda client:self.request(client,'match',{'mode':'landlord'})[0],self.clients[1:]))
        self.assertEqual(sorted(results),[200,200,400]);self.assertEqual(len(server.ROOMS[code]['players']),3)
        server.ROOMS.clear()
        _,data=self.request(host,'join',{'code':'001255'})
        self.assertEqual(data['room']['code'],'001255')
        server.ROOMS['001255']['options']['allowMatching']=True
        self.assertEqual(self.request(self.clients[1],'state')[1]['matchCounts']['standard'],0)
        self.assertEqual(self.request(self.clients[1],'match',{'mode':'standard'})[0],400)
        self.assertEqual(self.request(self.clients[1],'join',{'code':'001255'})[0],200)

    def test_four_players_can_display_messages_at_the_same_time(self):
        _,data=self.request(self.clients[0],'create',{'mode':'standard'})
        for client in self.clients[1:]:self.request(client,'join',{'code':data['room']['code']})
        self.request(self.clients[0],'start',{})
        expected={}
        for seat,client in enumerate(self.clients):
            text=server.CHAT_PHRASES[seat%len(server.CHAT_PHRASES)]
            status,data=self.request(client,'chat',{'text':text})
            self.assertEqual(status,200)
            expected[str(seat)]=text
        for client in self.clients:self.assertEqual(self.request(client,'state')[1]['room']['bubbles'],expected)

    def test_chat_is_preset_only_shared_temporary_and_does_not_change_game_revision(self):
        first, second = self.clients[:2]
        _, data = self.request(first, 'create', {'mode': 'standard'})
        code = data['room']['code']
        self.request(second, 'join', {'code': code})
        for _ in range(2): self.request(first, 'bot', {})
        _, data = self.request(first, 'start', {})
        revision = data['room']['revision']
        event = data['room']['audioEvent']
        presets = [
            '恶性bug！！！','四个10你出','回上不管你', '悲', '你能秒我？', '你可以来点核', '爽！爽爽爽！', 'どうぞ。',
            '白居易！', '那我就跑了。', '急了。', '脑子不清醒？',
        ]
        self.assertEqual(self.request(first, 'state')[1]['features']['chatPhrases'], presets)
        for text in presets:
            server.ROOMS[code].pop('bubbles', None)
            status, data = self.request(first, 'chat', {'text': text})
            self.assertEqual(status, 200)
            self.assertEqual(data['room']['bubbles'], {'0': text})
            self.assertEqual(data['room']['revision'], revision)
            self.assertEqual(data['room']['audioEvent'], event)
            self.assertEqual(self.request(second, 'state')[1]['room']['bubbles'], {'0': text})
        self.assertEqual(self.request(first, 'chat', {'text': '悲'})[0], 400)
        for text in ('给阿姨倒一杯卡布奇诺', '任意文本', '<script>alert(1)</script>', None, ['悲']):
            self.assertEqual(self.request(first, 'chat', {'text': text})[0], 400)
        with patch('server.time.time', return_value=__import__('time').time() + 7):
            self.assertEqual(self.request(second, 'state')[1]['room']['bubbles'], {})
        self.assertEqual(self.request(self.clients[2], 'chat', {'text': '悲'})[0], 400)

    def test_show_hand_is_public_live_and_resets_next_match(self):
        first,second=self.clients[:2]
        _,data=self.request(first,'create',{'mode':'standard'})
        code=data['room']['code'];self.request(second,'join',{'code':code})
        for _ in range(2):self.request(first,'bot',{})
        self.request(first,'start',{});room=server.ROOMS[code];g=room['game']
        self.assertEqual(self.request(first,'show-hand',{})[0],200)
        g.phase='play';g.turn=1
        g.hands[0]=list(reversed(g.visible_hand(0)))
        status,data=self.request(first,'show-hand',{})
        self.assertEqual(status,200)
        public=self.request(second,'state')[1]['room']['game']['publicHands']
        self.assertEqual([h['owner'] for h in public],[0])
        self.assertEqual(public[0]['cards'],g.view(0)['hand'])
        g.hands[0].pop()
        peer_id=self.users[1]['id']
        self.assertEqual(len(server.room_view(room,peer_id)['game']['publicHands'][0]['cards']),len(g.hands[0]))
        room['matchId']='next-match'
        self.assertEqual(server.room_view(room,peer_id)['game']['publicHands'],[])
        self.assertEqual(len(server.room_view(room,None)['game']['publicHands']),4)

    def test_report_uses_shared_bubble_once_instead_of_log(self):
        first=self.clients[0]
        _,data=self.request(first,'create',{'mode':'standard','single':True})
        for _ in range(3):self.request(first,'bot',{})
        self.request(first,'start',{});room=server.room_of(self.users[0]['id']);g=room['game']
        g.phase='play';g.turn=0;g.last=None;g.priority=None
        g.hands[0]=[dict(id='report-'+str(i),rank=4,suit='H') for i in range(11)]
        server.perform_game_action(room,0,dict(action='auto',ids=['report-0']))
        self.assertEqual(server.room_view(room,None)['bubbles']['0'],'我只剩10张牌了')
        self.assertFalse(any('爆牌' in line for line in g.log))
        g.report(0);self.assertEqual(g.report_counts[0],10)

    def test_live_counts_are_private_until_reported_or_revealed(self):
        for mode in ('basic', 'trio', 'landlord', 'conveyor', 'standard'):
            with self.subTest(mode=mode):
                self.setUp()
                count = 3 if mode in ('landlord', 'trio') else 4
                host, guest, viewer = self.clients[:3]
                _, created = self.request(host, 'create', {'mode': mode, 'options': {'allowSpectators': True}})
                code = {'code': created['room']['code']}
                self.assertEqual(self.request(guest, 'join', code)[0], 200)
                for _ in range(count - 2): self.assertEqual(self.request(host, 'bot', {})[0], 200)
                if mode == 'conveyor': self.pick_skills()
                self.assertEqual(self.request(host, 'start', {})[0], 200)
                game = server.ROOMS[code['code']]['game']
                initial = self.request(host, 'state')[1]['room']['game']
                self.assertEqual(initial['counts'][0], len(initial['hand']))
                if mode == 'conveyor':
                    actors=initial['conveyor']['actors']
                    self.assertEqual([a['count'] for a in actors], [len(hand) for hand in game.core.hands])
                    self.assertEqual(initial['counts'], [sum(a['count'] for a in actors if a['owner']==i) for i in range(count)])
                    continue
                if mode == 'landlord':
                    self.assertEqual(initial['counts'], [17,17,17])
                    self.assertEqual(initial['publicHands'], [])
                    game.hands[1].pop()
                    self.assertEqual(self.request(host, 'state')[1]['room']['game']['counts'], [17,16,17])
                else:
                    self.assertEqual(initial['counts'][1:], [None] * (count - 1))
                if mode in ('basic', 'trio', 'standard'):
                    game.hands[1] = game.hands[1][:10]
                    game.report(1)
                    self.assertEqual(self.request(host, 'state')[1]['room']['game']['counts'][1], 10)
                self.assertEqual(self.request(guest, 'show-hand', {})[0], 200)
                shown = self.request(host, 'state')[1]['room']['game']
                self.assertEqual(shown['counts'][1], len(shown['publicHands'][0]['cards']))
                view = self.request(viewer, 'watch', code)[1]['room']['game']
                self.assertTrue(all(n is not None for n in view['counts']))

    def test_extended_airplane_uses_recorded_voice(self):
        players = [{'id': i, 'name': str(i)} for i in range(4)]
        for extra, voice in (([], '飞机'), ([7]*4, '飞机'), ([8, 9, 10, 11], '飞机带单'), ([8, 8, 9, 9, 10, 10, 11, 11], '飞机带对')):
            g = Game('standard', players); g.phase = 'play'; g.turn = 0
            ranks = [5]*4 + [6]*4 + extra
            g.hands[0] = [{'id': str(i), 'rank': rank, 'suit': 'H'} for i, rank in enumerate(ranks + [13])]
            room = {'players': players, 'game': g}
            server.perform_game_action(room, 0, {'action': 'auto', 'ids': [str(i) for i in range(len(ranks))]})
            self.assertEqual(room['audioEvent']['items'], [{'effect': 'play'}, {'voice': voice}])

    def test_audio_gate_requires_current_completion_acknowledgement(self):
        client=self.clients[0];headers={'X-Poker-Audio':'1'}
        self.request(client,'create',{'mode':'basic'},headers)
        for _ in range(3):self.request(client,'bot',{})
        status,data=self.request(client,'start',{},headers);self.assertEqual(status,200)
        room=data['room'];self.assertTrue(room['audioWaiting'])
        g=server.ROOMS[room['code']]['game']
        for hand in g.hands:
            for card in hand:
                if card['rank']==3 and card['suit']=='S': card['suit']='H'
        g.hands[0][0].update(rank=3,suit='S')
        action={'action':'reveal','matchId':room['matchId'],'openingPhase':'setup','openingRound':0}
        status,data=self.request(client,'action',action,headers)
        self.assertEqual(status,200)
        self.request(client,'audio-ack',{'event':-1},headers)
        self.assertTrue(server.audio_waiting(server.ROOMS[room['code']]))
        self.request(client,'audio-ack',{'event':room['audioEvent']['id']},headers)
        self.assertFalse(server.audio_waiting(server.ROOMS[room['code']]))
        self.assertEqual(data['room']['game']['reveals'],[0])
        self.assertEqual(data['room']['game']['openingClock']['remaining'],10)
        self.assertEqual(data['room']['audioEvent']['items'],[{'effect':'deal'},{'voice':'deal'}])
        server.ROOMS[room['code']]['openingClock']['expires']=0
        updated=self.request(client,'state',headers=headers)[1]['room']
        self.assertEqual(updated['game']['phase'],'play')
        self.assertEqual(updated['audioEvent']['items'],[{'voice':'reveal'}])
        server.ROOMS[room['code']]['players'][0]['seen']=0
        self.assertFalse(server.audio_waiting(server.ROOMS[room['code']]))

    def test_audio_gate_waits_for_all_foreground_players(self):
        headers={'X-Poker-Audio':'1'}
        _,data=self.request(self.clients[0],'create',{'mode':'basic'},headers)
        code=data['room']['code']
        for client in self.clients[1:]:self.request(client,'join',{'code':code},headers)
        _,data=self.request(self.clients[0],'start',{},headers)
        room=server.ROOMS[code];event=data['room']['audioEvent']['id']
        for client in self.clients[:3]:
            self.request(client,'audio-ack',{'event':event},headers)
            self.assertTrue(server.audio_waiting(room))
        self.request(self.clients[3],'audio-ack',{'event':event},headers)
        self.assertFalse(server.audio_waiting(room))
        server.queue_audio(room,[{'voice':'pass'}])
        for client in self.clients[:3]:self.request(client,'audio-ack',{'event':room['audioEvent']['id']},headers)
        self.request(self.clients[3],'state',headers={'X-Poker-Audio':'0'})
        self.assertFalse(server.audio_waiting(room))

    def test_ace_round_start_resets_grades_and_reveals(self):
        client=self.clients[0];self.request(client,'create',{'mode':'standard'})
        for _ in range(3):self.request(client,'bot',{})
        self.request(client,'start',{})
        room=server.room_of(self.users[0]['id']);g=room['game'];g.phase='over';g.round_complete=True;g.finished=[0,2,1,3];g.scores=[11,5];g.captured=[1,3]
        self.assertEqual(self.request(client,'start',{})[0],200)
        self.assertEqual(room['game'].main,3);self.assertEqual(room['game'].scores,[0,0]);self.assertIsNone(room['game'].first);self.assertIsNone(room['game'].tribute)

    def test_account_settings_and_session_revocation(self):
        client=self.clients[3]
        other=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.assertEqual(self.request(other,'login',{'name':'测试玩家3','password':'testpass123'})[0],200)
        self.assertEqual(self.request(client,'account',{'name':'新的名字','currentPassword':'wrongpass'})[0],400)
        self.assertEqual(self.request(client,'create',{'mode':'landlord'})[0],200)
        self.assertEqual(self.request(client,'account',{'name':'新的名字','currentPassword':'testpass123','newPassword':'newpass123'})[0],200)
        data=self.request(client,'state')[1]
        self.assertEqual(data['user']['name'],'新的名字')
        self.assertEqual(data['room']['players'][0]['name'],'新的名字')
        self.assertIsNone(self.request(other,'state')[1]['user'])
        self.assertEqual(self.request(other,'login',{'name':'新的名字','password':'testpass123'})[0],400)
        self.assertEqual(self.request(other,'login',{'name':'新的名字','password':'newpass123'})[0],400)
        self.assertEqual(self.request(other,'login',{'name':'测试玩家3','password':'newpass123'})[0],200)
        self.assertEqual(data['user']['accountName'],'测试玩家3')
        self.assertNotIn('accountName',data['room']['players'][0])
        board=self.request(client,'leaderboard')[1]['players']
        self.assertTrue(all('accountName' not in p for p in board))
        detail=self.request(client,'leaderboard?rankPlayer='+str(data['user']['id']))[1]['players'][0]
        self.assertEqual((detail['name'],detail['accountName']),('新的名字','测试玩家3'))
        self.assertEqual(self.request(client,'account',{'nickname':'测试玩家3','currentPassword':'newpass123','newPassword':'testpass123'})[0],200)

    def test_model_settings_apply_to_new_rooms_and_hide_key(self):
        client=self.clients[0]
        with patch.object(server,'validate_endpoint',return_value='https://example.com/v1'):
            self.assertEqual(self.request(client,'model-settings',{'endpoint':'https://example.com/v1','key':'private-test-key','model':'demo'})[0],200)
        state=self.request(client,'state')[1]
        self.assertEqual(state['preferences'],{'configured':True,'endpoint':'https://example.com/v1','model':'demo'})
        self.assertNotIn('private-test-key',json.dumps(state))
        self.assertFalse(state['features']['wildUrgent'])
        code=self.new_room(humans=1)
        self.assertEqual(self.request(client,'bot',{'model':True})[0],200)
        self.assertEqual(server.ROOMS[code]['modelConfig']['key'],'private-test-key')
        self.assertEqual(self.request(client,'model-settings',{'clear':True})[0],200)
        self.assertFalse(self.request(client,'state')[1]['preferences']['configured'])
        self.assertEqual(self.request(client,'bot',{'model':True})[0],400)

    def test_authentication_and_origin(self):
        anonymous=urllib.request.build_opener()
        self.assertEqual(self.request(anonymous,'create',{'mode':'landlord'})[0],401)
        self.assertEqual(self.request(anonymous,'state')[1]['user'],None)
        self.assertEqual(self.request(anonymous,'login',{'name':'测试玩家0','password':'wrongpass'})[0],400)
        self.assertEqual(self.request(anonymous,'register',{'name':'测试玩家0','password':'testpass123'})[0],400)
        self.assertEqual(self.request(self.clients[0],'create',{'mode':'landlord'},{'Origin':'https://evil.example'})[0],403)
        with server.db() as c:
            row=c.execute('SELECT password,salt FROM users LIMIT 1').fetchone()
            self.assertNotEqual(row['password'],'testpass123');self.assertEqual(len(row['salt']),32)

    def new_room(self,mode='landlord',humans=3):
        status,data=self.request(self.clients[0],'create',{'mode':mode})
        self.assertEqual(status,200,data)
        code=data['room']['code']
        for i in range(1,humans):self.assertEqual(self.request(self.clients[i],'join',{'code':code})[0],200)
        return code

    def test_solo_priority_waits_before_any_bot_or_model_dispatch(self):
        for mode in ('basic','standard'):
            server.ROOMS.clear()
            code=self.new_room(mode,1)
            for _ in range(3):self.request(self.clients[0],'bot',{})
            room=server.ROOMS[code]
            self.assertEqual([p['name'] for p in room['players'][1:]],['1号','2号','3号'])
            self.request(self.clients[0],'start',{})
            g=room['game'];g.phase='play';g.turn=0
            g.hands=[[{'id':str(s)+'-'+str(i),'rank':r,'suit':'H'} for i,r in enumerate(ranks)] for s,ranks in enumerate(([5,5,8],[5,5,9],[8,10],[7,9]))]
            g.action(0,'play',['0-0'])
            g.action(1,'priority-play',['1-0','1-1'],special='cross')
            self.assertEqual(g.priority['pending'],[0])
            state=self.request(self.clients[0],'state')[1]['room']['game']
            self.assertTrue(any(m['action']=='hook' for m in state['priority']['moves']))
            with patch.object(server.time,'sleep',side_effect=[None,StopIteration]),patch.object(server.threading.Thread,'start') as dispatch,patch.object(g,'bot_action') as bot:
                with self.assertRaises(StopIteration):server.bot_loop()
                dispatch.assert_not_called();bot.assert_not_called()
            status,_=self.request(self.clients[0],'action',{'action':'auto','ids':['0-1'],'revision':room['revision']})
            self.assertEqual(status,200);self.assertEqual(g.last['special'],'hook')

    def test_rooms_authority_and_privacy(self):
        code=self.new_room()
        self.assertEqual(self.request(self.clients[3],'join',{'code':code})[0],400)
        self.assertEqual(self.request(self.clients[1],'start',{})[0],400)
        self.assertEqual(self.request(self.clients[0],'start',{})[0],200)
        data=self.request(self.clients[0],'state')[1]['room']
        self.assertEqual(len(data['game']['hand']),17)
        self.assertNotIn('hands',data['game'])
        self.assertEqual(self.request(self.clients[0],'action',{'action':'bid','value':3,'revision':0})[0],400)
        status,_=self.request(self.clients[0],'action',{'action':'bid','value':3,'revision':data['revision']})
        self.assertEqual(status,200)
        data=self.request(self.clients[1],'state')[1]['room']
        self.assertEqual(self.request(self.clients[1],'action',{'action':'play','ids':[data['game']['hand'][0]['id']],'revision':data['revision']})[0],400)
        # Unknown/unowned cards cannot be injected into a hand.
        data=self.request(self.clients[0],'state')[1]['room']
        self.assertEqual(self.request(self.clients[0],'action',{'action':'play','ids':['forged'],'revision':data['revision']})[0],400)
        # A fresh client with the same session returns to exactly the same room.
        self.assertEqual(self.request(self.clients[0],'state')[1]['room']['code'],code)

    def test_anniversary_claim_and_unlocks(self):
        uid=self.users[0]['id']
        players=[dict(id=uid),dict(id='bot',bot=True)]
        with server.db() as original,server.sqlite3.connect(':memory:') as c:
            original.backup(c)
            c.execute('DELETE FROM anniversary_progress')
            c.commit()
            before=c.execute('SELECT points FROM users WHERE id=?',(uid,)).fetchone()[0]
            with patch.object(server,'db',return_value=c),patch.object(server,'checkin_day',return_value=date(2027,2,17)) as day:
                server.anniversary_game(c,players[1:],'normal')
                server.anniversary_game(c,players,'resign')
                self.assertEqual(server.anniversary_status(c,uid)['played'],0)
                for _ in range(7): server.anniversary_game(c,players,'normal')
                c.commit()
                self.assertTrue(c.execute("SELECT 1 FROM effects WHERE user_id=? AND effect='彩带'",(uid,)).fetchone())
                self.assertEqual(server.claim_anniversary(uid),140)
                with self.assertRaises(server.RuleError): server.claim_anniversary(uid)
                for _ in range(8): server.anniversary_game(c,players,'normal')
                c.commit()
                self.assertTrue(c.execute("SELECT 1 FROM title_grants WHERE user_id=? AND title='五年的陪伴'",(uid,)).fetchone())
                self.assertEqual(server.claim_anniversary(uid),160)
                self.assertEqual(c.execute('SELECT points FROM users WHERE id=?',(uid,)).fetchone()[0],before+300)
                server.anniversary_game(c,players,'normal')
                c.commit()
                day.return_value=date(2027,2,18)
                server.anniversary_game(c,players,'normal')
                self.assertEqual(server.anniversary_status(c,uid)['played'],16)
                with self.assertRaises(server.RuleError): server.claim_anniversary(uid)

    def test_rating_floor_in_balance_and_history(self):
        code=self.new_room()
        self.request(self.clients[0],'start',{})
        room=server.ROOMS[code]
        g=room['game']
        g.phase='over';g.winner=[0]
        with server.db() as source, server.sqlite3.connect(':memory:') as db:
            source.backup(db)
            for p,balance in zip(room['players'],[100,7,0]):
                db.execute('UPDATE users SET points=? WHERE id=?',(balance,p['id']))
            with patch.object(server,'db',return_value=db),patch.object(server.STATS,'finish'):
                server.persist_result(room)
            for p,points,delta in zip(room['players'],[124,0,0],[24,-7,0]):
                self.assertEqual(db.execute('SELECT points FROM users WHERE id=?',(p['id'],)).fetchone()[0],points)
                self.assertEqual(db.execute('SELECT delta FROM rating_events WHERE result_id=? AND user_id=?',(room['matchId'],p['id'])).fetchone()[0],delta)

    def test_bot_delay_and_human_plays_during_voice(self):
        code=self.new_room('basic',4)
        self.request(self.clients[0],'start',{})
        room=server.ROOMS[code]
        g=room['game']
        g.phase='play';g.turn=0
        g.hands=[[dict(id=str(i),rank=4+i,suit='H'),dict(id='x'+str(i),rank=10+i,suit='S')] for i in range(4)]
        room['players'][0]['audioEnabled']=True
        server.queue_audio(room,[{'voice':'pass'}])
        for seat in (0,1):
            self.assertTrue(server.audio_waiting(room))
            server.perform_game_action(room,seat,dict(action='play',ids=[str(seat)]))
        self.assertGreaterEqual(len(room['audioQueue']),2)
        with patch.object(server.time,'monotonic',return_value=10) as clock:
            self.assertFalse(server.bot_ready(room))
            clock.return_value=10.9
            self.assertFalse(server.bot_ready(room))
            clock.return_value=11
            self.assertTrue(server.bot_ready(room))

    def test_all_human_result_and_idempotency(self):
        code=self.new_room('standard',4)
        self.request(self.clients[0],'start',{})
        room=server.ROOMS[code]
        for step in range(1000):
            g=room['game']
            if g.phase=='over':break
            if g.phase=='setup' and all(s in g.rps for s in g.confirmation_seats()):
                room['openingClock']['expires']=0
                server.update_opening_clock(room)
                continue
            responder = server.priority_responder(g)
            for seat in range(4):
                if responder and responder[0] != seat: continue
                move={'action':'priority-decline'} if g.priority and seat in g.priority['pending'] else g.bot_action(seat)
                if move:
                    move={k:v for k,v in move.items() if k in ('action','ids','target','rank','value','wildcard')}
                    move['revision']=room['revision']
                    status,result=self.request(self.clients[seat],'action',move)
                    self.assertEqual(status,200,result)
                    break
        self.assertEqual(room['game'].phase,'over')
        with server.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM rating_events WHERE result_id=?',(room['matchId'],)).fetchone()[0],4)
            points=[c.execute('SELECT points FROM users WHERE id=?',(u['id'],)).fetchone()[0] for u in self.users]
        for seat,pts in enumerate(points):self.assertEqual(pts,1020 if seat in room['game'].winner else 980)
        server.persist_result(room)
        with server.db() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM rating_events WHERE result_id=?',(room['matchId'],)).fetchone()[0],4)
        self.assertEqual(len(self.request(self.clients[0],'history')[1]['history']),1)

    def test_new_round_has_a_new_match_identity(self):
        self.new_room('landlord',1)
        server.room_of(self.users[0]['id'])['single']=True
        self.request(self.clients[0],'bot',{});self.request(self.clients[0],'bot',{})
        first=self.request(self.clients[0],'start',{})[1]['room']['matchId']
        self.assertEqual(self.request(self.clients[0],'state')[1]['room']['matchId'],first)
        self.request(self.clients[0],'resign',{})
        second=self.request(self.clients[0],'start',{})[1]['room']['matchId']
        self.assertNotEqual(first,second)

    def test_ai_games_never_change_rating(self):
        code=self.new_room('landlord',1)
        server.ROOMS[code]['single']=True
        self.request(self.clients[0],'bot',{});self.request(self.clients[0],'bot',{})
        self.request(self.clients[0],'start',{})
        with server.db() as c:before=c.execute('SELECT points FROM users WHERE id=?',(self.users[0]['id'],)).fetchone()[0]
        self.request(self.clients[0],'resign',{})
        with server.db() as c:
            self.assertEqual(c.execute('SELECT points FROM users WHERE id=?',(self.users[0]['id'],)).fetchone()[0],before)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM rating_events WHERE result_id=?',(server.ROOMS[code]['matchId'],)).fetchone()[0],0)
        self.assertEqual(self.request(self.clients[0],'leave',{})[0],200)
        self.assertNotIn(code,server.ROOMS)

    def test_model_failure_falls_back_and_stale_response_is_ignored(self):
        code=self.new_room('landlord',1)
        self.request(self.clients[0],'bot',{});self.request(self.clients[0],'bot',{})
        self.request(self.clients[0],'start',{})
        room=server.ROOMS[code];g=room['game'];g.action(0,'bid',value=3)
        import copy
        old_count=len(g.hands[0]);version=room['revision']
        room['modelConfig'] = {'endpoint':'https://example.com'}
        with patch.object(server,'validate_endpoint',side_effect=TimeoutError()) as requests:
            server.BOT_BUSY.add(code)
            server.tick_bot(code,0,version,copy.deepcopy(g),{'endpoint':'https://example.com'})
        self.assertEqual(requests.call_count,3)
        self.assertLess(len(g.hands[0]),old_count)
        self.assertNotIn(code,server.BOT_BUSY)
        version=room['revision'];old_hands=copy.deepcopy(g.hands)
        with patch.object(server,'model_move') as dispatch:
            server.tick_bot(code,1,version-1,copy.deepcopy(g),room['modelConfig'])
            dispatch.assert_not_called()
        self.assertEqual(room['revision'],version);self.assertEqual(g.hands,old_hands)

    def test_live_auth_error_retries_three_times_then_uses_rules_once(self):
        import copy
        code = self.new_room('landlord',1)
        for _ in range(2): self.request(self.clients[0],'bot',{})
        self.request(self.clients[0],'start',{})
        room = server.ROOMS[code]
        game = room['game']
        game.action(0,'bid',value=3)
        config = {'endpoint':'https://api.deepseek.com','model':'deepseek-flash','key':'test-secret'}
        room['modelConfig'] = config.copy()
        fallback = game.bot_action(0)
        with patch.object(server,'validate_endpoint',side_effect=urllib.error.HTTPError(config['endpoint'],401,'auth',{},None)) as requests:
            server.tick_bot(code,0,room['revision'],copy.deepcopy(game),config,room['matchId'],fallback)
        self.assertEqual(requests.call_count,3)
        self.assertEqual(room['modelConfig'],config)
        self.assertEqual(game.play_number,1)
        with patch.object(server,'validate_endpoint',return_value=config['endpoint']):
            self.request(self.clients[0],'model-settings',config)
        self.assertNotIn('modelRetryAt',room)
        self.request(self.clients[0],'model-settings',{'clear':True})

    def test_model_output_validation(self):
        g=Game('landlord',[{'name':str(i)} for i in range(3)]);g.action(0,'bid',value=3)
        response=unittest.mock.MagicMock()
        response.__enter__.return_value.read.return_value=json.dumps({'choices':[{'message':{'content':'{"index":0}'}}]}).encode()
        opener=unittest.mock.MagicMock();opener.open.return_value=response
        with patch.object(server,'validate_endpoint',return_value='https://example.com/v1'),patch.object(server.urllib.request,'build_opener',return_value=opener):
            move,api,_=server.model_move({'endpoint':'https://example.com/v1','key':'test-key','model':'test'},g,0,g.bot_action(0))
            g.validate_play(0,g.select(0,move['ids']),move['action'])
            request=opener.open.call_args[0][0]
            payload=json.loads(request.data)
            self.assertNotIn('hands',payload['messages'][1]['content'])
            response.__enter__.return_value.read.return_value=b'{"choices":[{"message":{"content":"{\\"index\\":9999}"}}]}'
            _,api,memory=server.model_move({'endpoint':'https://example.com/v1','key':'test','model':'test'},g,0,g.bot_action(0))
            self.assertEqual([a['reason'] for a in api['attempts']],['invalid_move_index']*3)
            self.assertIsNone(memory)
        for url in ('http://example.com/v1','https://127.0.0.1/v1','https://user:pass@example.com/v1'):
            with self.assertRaises(ValueError):server.validate_endpoint(url)

    def test_room_model_can_choose_a_pending_skill_with_full_hand_and_goal(self):
        from test_conveyor import ConveyorRules
        fixture = ConveyorRules()
        game = fixture.game('money','anchor','anchor','anchor')
        core = fixture.table(game,[[4,9],[8],[10],[11,12]])
        card = core.hands[3].pop()
        core.discard.append(card)
        core.resources[0]['money'] = core.price(card)
        core.offer(0,'buy','聚宝',cards=[card])
        expected = {'action':'choice','ids':[card['id']]}
        response = unittest.mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(
            {'choices':[{'message':{'content':json.dumps({'move':expected})}}]}).encode()
        opener = unittest.mock.MagicMock()
        opener.open.return_value = response
        with patch.object(server,'validate_endpoint',return_value='https://example.com/v1'), patch.object(server.urllib.request,'build_opener',return_value=opener):
            move,api,_ = server.model_move({'endpoint':'https://example.com/v1','key':'test-key','model':'test'},game,0,game.bot_action(0))
        prompt = json.loads(json.loads(opener.open.call_args[0][0].data)['messages'][1]['content'])
        self.assertEqual(set(prompt['base']['hand']),{c['id'] for c in core.visible_hand(0)})
        self.assertEqual(prompt['base']['choice']['kind'],'buy')
        self.assertIn('各自为战',prompt['table']['goal'])
        self.assertEqual(move,{**expected,'actor':0})
        self.assertEqual(core.resources[0]['money'],core.price(card))
        game.action(0,**move)
        self.assertIn(card,core.hands[0])
        self.assertEqual(core.resources[0]['money'],0)

    def test_brawl_round_robin_and_start(self):
        client=self.clients[0]
        for invalid in (1,5,True):
            self.assertEqual(self.request(client,'create',{'mode':'brawl','options':{'skillCount':invalid}})[0],400)
        status,data=self.request(client,'create',{'mode':'brawl','options':{'skillCount':4}})
        self.assertEqual(status,200,data)
        self.assertEqual(data['room']['options']['skillCount'],4)
        for _ in range(3): _,data=self.request(client,'bot',{})
        first=data['room']['skillFirst']
        for index,key in enumerate(('balance','mutation','leap','coerce')):
            for offset in range(4):
                seat=(first+offset)%4
                self.assertEqual(data['room']['skillTurn'],seat)
                body={'botSeat':seat} if seat else {}
                if index:
                    self.assertEqual(self.request(client,'skill',dict(body,skill='balance'))[0],400)
                status,data=self.request(client,'skill',dict(body,skill=key))
                self.assertEqual(status,200,data)
            if index<3:self.assertEqual(self.request(client,'start',{})[0],400)
        self.assertIsNone(data['room']['skillTurn'])
        status,data=self.request(client,'start',{})
        self.assertEqual(status,200,data)
        cv=data['room']['game']['conveyor']
        self.assertEqual(cv['skillSet'],['balance','mutation','leap','coerce'])
        self.assertEqual(cv['keep'],max(server.SKILLS[k]['keep'] for k in cv['skillSet']))
        self.assertEqual(len(data['room']['game']['hand']),max(server.SKILLS[k]['deal'] for k in cv['skillSet']))

    def test_conveyor_room_selection_start_and_private_view(self):
        client=self.clients[0]
        status,data=self.request(client,'create',{'mode':'conveyor','single':True,'options':{'skillDlc':[1,2,3,4],'tribute':True,'recycle':False}})
        self.assertEqual(status,200,data)
        self.assertFalse(data['room']['options']['tribute'])
        self.assertFalse(data['room']['options']['recycle'])
        self.assertEqual(len(data['room']['skills']),41)
        for _ in range(3):self.assertEqual(self.request(client,'bot',{})[0],200)
        self.assertEqual(self.request(client,'start',{})[0],400)
        self.pick_skills('twins')
        status,data=self.request(client,'start',{})
        self.assertEqual(status,200,data)
        self.assertEqual(data['room']['game']['phase'],'draft')
        self.assertEqual(len(data['room']['game']['conveyor']['actors']),4 + sum(p['skill']=='twins' for p in data['room']['players']))
        self.assertTrue(all(p['skill'] in server.SKILLS for p in data['room']['players']))
        room=server.room_of(self.users[0]['id'])
        public=server.room_view(room,self.users[1]['id'])
        self.assertEqual(public['game']['hand'],[])
        self.assertIsNone(public['game']['conveyor']['choice'])
        self.assertEqual(self.request(client,'skill',{'skill':'balance'})[0],400)
        with server.db() as c:
            metric=c.execute('SELECT * FROM usage_matches WHERE id=?',(room['matchId'],)).fetchone()
            self.assertEqual((metric['mode'],metric['channel']),('conveyor','single'))

    def test_four_players_can_submit_draft_from_one_revision_during_deal_audio(self):
        code = self.new_room('conveyor',4)
        self.pick_skills()
        for client in self.clients:
            self.request(client,'state',headers={'X-Poker-Audio':'1'})
        status, data = self.request(self.clients[0],'start',{})
        self.assertEqual(status,200,data)
        room = server.ROOMS[code]
        game = room['game']
        self.assertTrue(server.audio_waiting(room))
        audio_id = room['audioEvent']['id']
        requests = [
            dict(action='keep', actor=seat, matchId=room['matchId'], revision=room['revision'],
                 ids=[card['id'] for card in game.core.hands[seat][:game.core.keep_counts[seat]]])
            for seat in range(4)
        ]
        stale = {**requests[0], 'matchId':'previous-match'}
        self.assertEqual(self.request(self.clients[0],'action',stale)[0],400)
        self.assertEqual(game.core.drafted,set())
        selected = (3,0,2)
        with ThreadPoolExecutor(len(selected)) as clients:
            replies = list(clients.map(lambda seat: self.request(self.clients[seat],'action',requests[seat]), selected))
        for status, response in replies:
            self.assertEqual(status,200,response)
            self.assertEqual(response['room']['game']['phase'],'draft')
            self.assertTrue(response['room']['game']['conveyor']['drafted'])
        self.assertEqual(game.core.drafted,set(selected))
        self.assertEqual(room['audioEvent']['id'],audio_id)
        self.assertEqual(self.request(self.clients[0],'action',requests[0])[0],400)
        status, response = self.request(self.clients[1],'action',requests[1])
        self.assertEqual(status,200,response)
        self.assertEqual(response['room']['game']['phase'],'play')
        self.assertEqual(game.turn,room['skillFirst'])
        self.assertEqual(game.core.drafted,{0,1,2,3})
        self.assertEqual(room['audioEvent']['id'],audio_id)

    def test_twins_can_view_other_hand_during_audio(self):
        client=self.clients[0]
        self.request(client,'create',{'mode':'conveyor','single':True,'options':{'skillDlc':[3]}})
        for _ in range(3):self.request(client,'bot',{})
        self.pick_skills('twins','balance','anchor','leap')
        self.request(client,'start',{})
        room=server.room_of(self.users[0]['id']);g=room['game']
        status,_=self.request(client,'action',{'action':'keep','actor':0,'ids':[x['id'] for x in g.core.hands[0][:9]],'revision':room['revision']})
        self.assertEqual(status,200)
        room['players'][0].update(audioEnabled=True,seen=__import__('time').time())
        server.queue_audio(room,[{'voice':'cv-keep'}])
        self.assertTrue(server.audio_waiting(room))
        status,data=self.request(client,'action',{'action':'focus','actor':1,'matchId':room['matchId'],'revision':room['revision']-1})
        self.assertEqual(status,200,data)
        self.assertEqual(data['room']['game']['conveyor']['actor'],1)
        self.assertEqual(len(data['room']['game']['hand']),9)
        self.assertTrue(server.audio_waiting(room))

    def test_conveyor_rm_bans_actual_choices_including_bots(self):
        client=self.clients[0]
        _,data=self.request(client,'create',{'mode':'conveyor','single':True,'options':{'disabledSkills':['balance']}})
        room=server.ROOMS[data['room']['code']]
        self.assertEqual(len(data['room']['skills']),41)
        for _ in range(3):self.request(client,'bot',{})
        self.pick_skills('balance','balance','coerce','show')
        self.assertEqual(self.request(client,'start',{})[0],200)
        game=room['game']
        game.phase='over'
        server.persist_result(room)
        server.persist_result(room)
        status,data=self.request(client,'prepare-next',{'matchId':room['matchId']})
        self.assertEqual(status,200)
        self.assertEqual(room['rmBatches'],[['balance','coerce','show']])
        self.assertEqual(len(data['room']['skills']),38)
        self.assertFalse(any(p.get('skill') or p.get('botSkill') for p in room['players']))
        for body in ({'skill':'coerce'},{'skill':'balance','botSeat':2}):
            self.assertEqual(self.request(client,'skill',body)[0],400)
        self.assertEqual(self.request(client,'start',{})[0],400)
        self.pick_skills('anchor','leap','gift','stars')
        self.assertEqual(self.request(client,'start',{})[0],200)
        self.assertTrue(set(game.core.skills).isdisjoint(room['game'].core.skills))

    def test_conveyor_all_groups_enabled_and_distinct_skills_start(self):
        client=self.clients[0]
        _,data=self.request(client,'create',{'mode':'conveyor','options':{'skillDlc':[5]}})
        code=data['room']['code']
        self.assertEqual(len(data['room']['skills']),41)
        for other in self.clients[1:]:self.request(other,'join',{'code':code})
        keys=['encourage','shadow','equilibrium','imprison']
        self.pick_skills(*keys)
        status,data=self.request(client,'start',{})
        self.assertEqual(status,200,data)
        self.assertEqual([p['skill'] for p in data['room']['players']],keys)
        self.assertEqual([a['count'] for a in data['room']['game']['conveyor']['actors']],[12,8,12,8])

    def test_host_assigns_bot_skills_in_order(self):
        host,guest=self.clients[:2]
        self.new_room('conveyor',2)
        with patch('server.secrets.randbelow',return_value=2):
            for _ in range(2):self.request(host,'bot',{})
        move={'skill':'money','botSeat':2}
        self.assertEqual(self.request(guest,'skill',move)[0],400)
        self.assertEqual(self.request(host,'skill',move)[0],200)
        self.assertEqual(self.request(host,'skill',move)[0],400)
        with patch('server.secrets.choice',return_value='anchor'):
            self.assertEqual(self.request(host,'skill',{'skill':None,'botSeat':3})[0],200)
        for client in (host,guest):self.assertEqual(self.request(client,'skill',{'skill':'balance'})[0],200)
        status,data=self.request(host,'start',{})
        self.assertEqual(status,200,data)
        self.assertEqual([p['skill'] for p in data['room']['players']],['balance','balance','money','anchor'])
        self.assertEqual(data['room']['game']['openingFirst'],2)

    def test_conveyor_new_round_resets_all_four_personal_grades(self):
        client=self.clients[0]
        self.request(client,'create',{'mode':'conveyor','single':True})
        for _ in range(3):self.request(client,'bot',{})
        self.pick_skills('balance');self.request(client,'start',{})
        room=server.room_of(self.users[0]['id']);g=room['game'];c=g.core
        c.phase='play';c.pending=[];c.main=14;c.scores=[11,7,4,3]
        for r in c.resources:r.update(turns=2,turnStart=2)
        for owner in (0,1,2):
            actor=next(s for s,o in enumerate(c.owners) if o==owner)
            c.hands[actor]=[];c.finish(actor)
        self.assertTrue(c.round_complete)
        self.assertEqual(self.request(client,'prepare-next',{'matchId':room['matchId']})[0],200)
        self.pick_skills('gift','gift','gift','gift')
        status,data=self.request(client,'start',{})
        self.assertEqual(status,200,data)
        self.assertEqual(room['game'].scores,[0,0,0,0]);self.assertEqual(room['game'].main,3)
        self.assertEqual(room['game'].first,room['skillFirst'])

    def test_conveyor_first_out_room_can_change_skill_before_the_new_round(self):
        client=self.clients[0]
        _,data=self.request(client,'create',{'mode':'conveyor','single':True,'options':{'firstOutEndsRound':True}})
        self.assertTrue(data['room']['options']['firstOutEndsRound'])
        for _ in range(3):self.request(client,'bot',{})
        self.pick_skills('balance');self.request(client,'start',{})
        room=server.room_of(self.users[0]['id']);core=room['game'].core
        core.phase='play';core.pending=[];core.turn=0;core.resources[0].update(turns=2,turnStart=2)
        core.hands[0]=[{'id':'closing-play','rank':7,'suit':'C'}]
        status,data=self.request(client,'action',{'action':'auto','ids':['closing-play'],'revision':room['revision']})
        self.assertEqual(status,200,data)
        game=data['room']['game']
        self.assertTrue(game['roundComplete'])
        self.assertEqual(game['conveyor']['gradeChanges'],[2,0,0,0])
        self.assertEqual(game['winner'],[0])
        status,data=self.request(client,'prepare-next',{'matchId':room['matchId']})
        self.assertEqual(status,200,data)
        self.assertIsNone(data['room']['game'])
        available={s['id'] for s in data['room']['skills'] if not s['disabled']}
        chosen=next(key for key in ('money','gift','anchor','show','coerce') if key in available)
        self.pick_skills(*([chosen]*4))
        status,data=self.request(client,'start',{})
        self.assertEqual(status,200,data)
        self.assertTrue(data['room']['options']['firstOutEndsRound'])
        self.assertEqual(room['game'].first,room['skillFirst'])
        self.assertEqual(room['game'].scores,[0,0,0,0])
        self.assertEqual(room['game'].main,3)
        self.assertEqual(room['game'].core.skills[0],chosen)

    def test_conveyor_guests_return_to_preparation_and_keep_grades_after_skill_changes(self):
        host, guest = self.clients[:2]
        _, data = self.request(host, 'create', {'mode': 'conveyor', 'options': {'rmBan': False}})
        code = data['room']['code']
        self.assertEqual(self.request(guest, 'join', {'code': code})[0], 200)
        for _ in range(2): self.assertEqual(self.request(host, 'bot', {})[0], 200)
        self.pick_skills()
        self.assertEqual(self.request(host, 'start', {})[0], 200)
        room = server.ROOMS[code]
        match = room['matchId']
        core = room['game'].core
        core.phase = 'play'; core.pending = []; core.play_number = 1
        for seat in (1, 0, 2):
            core.resources[seat].update(turns=2, turnStart=2)
            core.hands[seat] = []
            core.finish(seat)
        server.persist_result(room)
        self.assertEqual(core.phase, 'over')
        self.assertEqual(self.request(host, 'start', {})[0], 400)
        self.assertEqual(self.request(guest, 'prepare-next', {'matchId': match})[0], 400)
        status, data = self.request(host, 'prepare-next', {'matchId': match})
        self.assertEqual(status, 200, data)
        self.assertIsNone(data['room']['game'])
        peer_view = self.request(guest, 'state')[1]['room']
        self.assertEqual((peer_view['code'], peer_view['seat'], peer_view['game']), (code, 1, None))
        self.assertEqual(peer_view['seatGrades'], [3 + score for score in core.scores])
        self.assertTrue(all(not p['skill'] for p in peer_view['players']))
        self.pick_skills('anchor','twins','leap','anchor')
        status, data = self.request(host, 'start', {})
        self.assertEqual(status, 200, data)
        self.assertNotEqual(data['room']['matchId'], match)
        self.assertEqual(data['room']['game']['phase'], 'draft')
        self.assertEqual(data['room']['game']['scores'], [1, 2, 0, 0])
        self.assertEqual(data['room']['game']['main'], 5)
        first=room['skillFirst']
        self.assertEqual(data['room']['game']['openingFirst'], first)
        self.assertEqual(room['game'].core.first, first+int(first>1))
        self.assertEqual([p['skill'] for p in data['room']['players'][:3]], ['anchor', 'twins', 'leap'])

    def test_conveyor_ending_practice_keeps_all_grades_and_no_winner(self):
        client=self.clients[0]
        self.request(client,'create',{'mode':'conveyor','single':True})
        for _ in range(3):self.request(client,'bot',{})
        self.pick_skills('balance');self.request(client,'start',{})
        room=server.room_of(self.users[0]['id']);room['game'].core.scores=[1,3,5,7]
        status,data=self.request(client,'resign',{})
        self.assertEqual(status,200,data)
        self.assertEqual(data['room']['game']['winner'],[])
        self.assertEqual(data['room']['game']['scores'],[1,3,5,7])

    def test_conveyor_waiting_skill_choice_auto_takeover(self):
        from conveyor import ConveyorGame
        players=[{'id':self.users[i]['id'],'name':str(i),'skill':skill,'seen':100,'connected':True} for i,skill in enumerate(['balance','anchor','leap','stars'])]
        game=ConveyorGame('conveyor',players,{})
        game.core.phase='play';game.core.turn=0;game.core.pending=[]
        game.core.offer(1,'discard','选择',count=1)
        room={'code':'123456','mode':'conveyor','host':-1,'players':players,'game':game,'revision':1}
        with patch('server.time.time',return_value=100):server.update_autoplay(room)
        self.assertIn(1,room['idleWait'])
        with patch('server.time.time',return_value=161):server.update_autoplay(room)
        self.assertTrue(players[1]['autoplay'])
        self.assertFalse(game.priority_paused())

if __name__=='__main__':unittest.main()
