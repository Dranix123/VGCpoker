import copy
import itertools
import json
import random
import unittest
from unittest.mock import patch
from conveyor import ConveyorGame
from conveyor_skills import SKILLS, available
from engine import RuleError


class ConveyorRules(unittest.TestCase):
    def game(self, *skills, recycle=True, first_out=False):
        keys=list(skills)
        keys += [s for s in SKILLS if s not in keys][:4-len(keys)]
        players=[dict(id=i,name='玩家'+str(i),bot=True,skill=s) for i,s in enumerate(keys)]
        return ConveyorGame('conveyor',players,{'skillDlc':[1,2,3,4,5],'recycle':recycle,'firstOutEndsRound':first_out},interactive=False)

    def table(self, g, hands):
        c=g.core
        c.phase='play';c.pending=[];c.last=None;c.last_seat=None;c.turn=0;c.finished=[];c.complete_owners=[];c.log=[]
        cards=[]
        c.hands=[]
        for s,ranks in enumerate(hands):
            hand=[]
            for item in ranks:
                rank,suit=item if isinstance(item,tuple) else (item,'H')
                card=dict(id='fixture-'+str(len(cards)),rank=rank,suit=suit)
                cards.append(card);hand.append(card)
            c.hands.append(hand)
        c.pile=[dict(id='pile-'+str(i),rank=7+i%8,suit='C') for i in range(40)]
        c.discard=[];c.zones=[[] for _ in c.hands];c.all_cards={x['id']:x for x in cards+c.pile}
        c.seat_plays=[None for _ in c.hands];c.initial_counts=list(map(len,c.hands))
        for resource in c.resources: resource.update(turns=2,turnStart=2)
        c.priority=None;c.start_turn=None;c.lead_key=None
        return c

    def test_bot_only_bombs(self):
        c=self.table(self.game('balance'),[[6]*4+[10]*5+[13]*5,[5],[6],[7]])
        self.assertEqual(set(c.bot_action(0)['ids']),{f'fixture-{i}' for i in range(4)})

    def conservation(self,g):
        c=g.core
        cards=c.pile+c.discard+sum(c.hands,[])+sum(c.zones,[])
        cards += c.destroyed
        cards += [x for r in c.resources for x in r.get('markCards',[])]
        cards += [x for q in c.pending if q['kind'] in ('stars','retain') for x in q.get('cards',[])]
        ids=[x['id'] for x in cards]
        self.assertEqual(len(ids),len(set(ids)), 'duplicate physical card')
        self.assertEqual(set(ids),set(c.all_cards),'lost physical card')

    def test_judgment_display_before_and_after_play(self):
        game=self.game('show','money','blood','anchor')
        c=self.table(game,[[4,8],[6,9],[7,11],[10,12]])
        def actor(): return game.view(1)['conveyor']['actors'][0]
        old=dict(kind='单张',cards=[dict(rank=9,suit='S')],ranks=[9],order=0)
        c.display_action(0,old)
        c.enter_turn()
        c.performance(0)
        self.assertIsNone(actor()['play'])
        self.assertEqual(actor()['judgments'],[dict(rank=7,suit='C')])
        self.assertIs(c.seat_plays[0],old)
        play=dict(kind='单张',cards=[dict(rank=4,suit='H')],ranks=[4],order=1)
        c.display_action(0,play)
        self.assertEqual(actor()['play'],play)
        self.assertEqual(len(actor()['judgments']),1)
        c.judge(0,dict(rank=8,suit='D'))
        self.assertEqual(len(actor()['judgments']),2)
        c.resources[0]['turns']+=1
        c.enter_turn()
        self.assertEqual(actor()['judgments'],[])

    def test_timed_status_sources(self):
        c=self.game('money','blood','show','party').core
        c.disable_skill(0,1,source='阴影')
        c.disable_skill(0,3,source='施压')
        r=c.resources[0]
        self.assertEqual(r['sources']['skillBan'],[['阴影',1],['施压',3]])
        c.tick_effects(0,{'skillBan'})
        self.assertEqual(r['sources']['skillBan'],[['施压',3]])
        self.assertEqual(r['skillBan'],3)

    def test_rm_releases_exactly_one_oldest_batch(self):
        from conveyor_skills import rotate_rm
        keys=list(SKILLS)
        room={'players':[],'options':{'rmBan':True}}
        rotate_rm(room,[keys[0]]*4)
        for i in range(1,33,4):rotate_rm(room,keys[i:i+4])
        rotate_rm(room,keys[33:35])
        self.assertEqual(len(available(room['options'])),6)
        rotate_rm(room,keys[35:39])
        self.assertEqual({s['id'] for s in available(room['options'])},{keys[0],*keys[39:]})
        rotate_rm(room,[keys[0]]*4)
        self.assertEqual({s['id'] for s in available(room['options'])},{*keys[1:5],*keys[39:]})
        other={'players':[],'options':{}}
        rotate_rm(other,keys[:4])
        self.assertEqual(len(available(other['options'])),41)

    def test_coerce_charge_cap_and_immunity(self):
        g=self.game('coerce','anchor','balance','gift')
        c=self.table(g,[[7],[9],[8],[10]])
        c.resources[0]['coerce']=2
        g.action(0,'skill')
        self.assertEqual([r['ban'] for r in c.resources],[0,0,1,1])
        self.assertEqual(c.resources[0]['coerce'],1)
        for x in c.pile[:3]:x['rank']=18
        c.gain(0,3)
        self.assertEqual(c.resources[0]['coerce'],5)
        self.conservation(g)

    def test_performance_all_judgments(self):
        for rank,suit in [(18,'U'),(16,'J'),(7,'H'),(7,'S'),(7,'C'),(7,'D')]:
            g=self.game('show','balance','anchor','gift')
            c=self.table(g,[[7,8],[9],[8],[10]])
            c.pile[0].update(rank=rank,suit=suit)
            g.action(0,'skill')
            if rank==18:self.assertEqual(len(c.hands[0]),1)
            if rank==16:self.assertEqual({x['suit'] for x in c.hands[0]},{'X'})
            if suit=='H':self.assertEqual(c.effective_rank(0,7),8)
            if suit=='S':self.assertEqual(c.effective_rank(0,7),10)
            if suit=='C':self.assertEqual([r['skillBan'] for r in c.resources],[0,4,0,4])
            if suit=='D':self.assertEqual(c.resources[0]['ban'],4)
            self.conservation(g)

    def test_blaze_bomb_and_four_misses(self):
        g=self.game('blaze','balance','anchor','gift')
        c=self.table(g,[[7]*4+[8],[9],[8],[10]])
        g.action(0,'auto',[x['id'] for x in c.hands[0][:4]])
        self.assertEqual(c.effective_rank(0,8),10)
        before=len(c.pile)
        for _ in range(4):
            c.resources[0]['normalPass']=True
            c.deal_after_action(0,False,set())
        self.assertEqual(len(c.pile),before-4)
        self.assertEqual((c.resources[0]['joy'],c.resources[0]['loss']),(0,0))

    def test_harvest_bot_allocates_pool(self):
        g=self.game('extra','balance','anchor','money')
        c=self.table(g,[[7,7,7,13],[9,10],[8],[10,11]])
        for card,rank in zip(c.pile,[7,5,8,8,15,17]): card['rank']=rank
        c.end_deal(0)
        move=g.bot_action(0)
        self.assertIn('pile-0',move['ids'])
        g.action(0,**move)
        move=g.bot_action(0)
        self.assertEqual(move['target'],2)
        self.assertEqual(set(move['ids']),{'pile-1','pile-2'})
        g.action(0,**move)
        self.assertFalse(c.pending)
        self.assertIn('pile-4',[x['id'] for x in c.discard])
        self.conservation(g)

    def test_harvest_bot_completes_special_and_preserves_final_hand(self):
        for hand, expected in [([4,4,14], [0,1]), ([9,9], []), ([], [2])]:
            with self.subTest(hand=hand):
                g=self.game('extra','balance','anchor','money')
                c=self.table(g,[hand,[9],[8],[10]])
                for card,rank in zip(c.pile,[4,14,17,5,6,7]): card['rank']=rank
                c.end_deal(0)
                self.assertEqual(g.bot_action(0)['ids'],['pile-'+str(i) for i in expected])

    def test_harvest_urgent_must_be_kept_or_given(self):
        from game_ai import choice_moves
        g=self.game('extra','balance','anchor','money')
        c=self.table(g,[[7],[9],[8],[10]])
        for card in c.pile[:2]: card.update(rank=18,suit='U')
        c.end_deal(0)
        g.action(0,'choice',['pile-0'])
        with self.assertRaisesRegex(RuleError,'急牌'):
            g.action(0,'choice',['pile-2'],target=1)
        moves=list(choice_moves(c,0,c.pending[0]))
        self.assertTrue(moves)
        self.assertTrue(all('pile-1' in move['ids'] for move in moves))
        move=g.bot_action(0)
        g.action(0,**move)
        self.assertEqual(c.hands[0][-1]['id'],'pile-0')
        self.assertIn('pile-1',[x['id'] for x in c.hands[move['target']]])
        self.conservation(g)

    def test_harvest_pools_and_pressure_quota(self):
        g=self.game('pressure','extra','balance','money')
        c=self.table(g,[[15,9],[7],[8],[10]])
        c.urgent_uses=3
        g.action(0,'skill',[c.hands[0][0]['id']],target=1,effect='draw')
        self.assertEqual(c.urgent_uses,3)
        self.assertEqual(len(c.pending[0]['cards']),11)
        g.action(1,'choice',[c.pending[0]['cards'][0]['id']])
        g.action(1,'choice',[c.pending[0]['cards'][0]['id']],target=2)
        self.assertEqual((len(c.hands[1]),len(c.hands[2]),len(c.discard)),(2,2,10))
        c.end_deal(1)
        self.assertEqual(len(c.pending[0]['cards']),6)
        g.action(1,'choice',[])
        g.action(1,'choice',[])
        self.conservation(g)

    def test_blind_and_wild_king(self):
        g=self.game('reflux','wild','money','anchor')
        c=self.table(g,[[4,4,4,9],[13,8],[9],[11]])
        c.turn=1
        self.assertEqual(g.preview_play(1,[x['id'] for x in c.hands[1]],{c.hands[1][0]['id']:8}),'对子')
        c.turn=0
        g.action(0,'play',[x['id'] for x in c.hands[0][:3]])
        self.assertTrue(all(x.get('blind') and 'rank' not in x for x in g.view(1)['hand']))
        self.assertTrue(all(x.get('blind') for x in g.view(3)['hand']))
        self.assertEqual(c.resources[3]['skillBan'],0)
        g.action(1,'pass')
        self.assertTrue(all('rank' in x for x in g.view(1)['hand']))

    def test_party_cycle_protection_and_bombs(self):
        g=self.game('party','balance','anchor','gift')
        c=self.table(g,[[7,7,7,8],[18,9],[8],[10]])
        self.assertEqual(c.resources[0]['ban'],0)
        with self.assertRaises(RuleError):g.action(1,'urgent',[c.hands[1][0]['id']],effect='ban',target=0)
        c.pile[0]['rank']=10
        c.play_number=1;c.free_lead()
        self.assertEqual([r['party'] for r in c.resources],[1]*4)
        for n,power in ((1,1),(2,2),(3,4)):
            self.assertEqual(c.validate_play(0,c.hands[0][:n])[0]['power'],power)
        c.turn=1;c.free_lead()
        self.assertFalse(any(r['party'] for r in c.resources))
        c.discard.extend(c.pile);c.pile=[]
        c.turn=0;c.free_lead()
        self.assertEqual(len(c.judgment_cards[0]),2)
        self.conservation(g)

    def test_airplane_surplus_wings(self):
        sample=[8]*5+[9]*4+[10]*4+[5,5,13,13,11]
        g=self.game('balance','gift','show','anchor')
        c=self.table(g,[sample,[4,6],[5,8],[6,7]])
        move=c.bot_action(0)
        self.assertEqual(len(set(move['ids'])),18)
        g.action(0,move['action'],move['ids'])
        self.assertEqual(c.seat_plays[0]['kind'],'四张飞机带六单')
        self.assertIn(0,c.finished)

    def test_mutation_draw_and_disposal(self):
        g=self.game('mutation','balance','gift','anchor')
        self.assertEqual(len(g.core.hands[0]),12)
        self.assertTrue(SKILLS['mutation']['testing'])
        c=self.table(g,[[4,8],[6,9],[7,11],[10,12]])
        c.main=8
        pile=c.pile[:]
        with patch('conveyor.random.randint',return_value=8),patch('conveyor.random.choice',return_value='H') as suit:
            c.end_deal(0)
            suit.assert_called_once_with('SHCD')
        blue=c.hands[0][-1]
        self.assertEqual(c.pile,pile)
        self.assertEqual(tuple(c.judge(0,blue)),(16,'H','深蓝色'))
        c.take(0,[blue])
        self.assertNotIn(blue,c.discard)
        self.assertIn(blue,c.destroyed)
        self.conservation(g)
        c.pile=[]
        for value in (0,1):
            size=len(c.hands[0])
            c.end_deal(0)
            self.assertEqual(c.pending[0]['kind'],'mutation-draw')
            g.action(0,'choice',value=value)
            self.assertEqual(len(c.hands[0]),size+value)

    def test_ban_skips_only_play(self):
        for skill in ('stars','show','trade','balance','gift','scavenge','stash','coerce'):
            with self.subTest(skill=skill):
                g=self.game(skill,'leap','anchor','money')
                c=self.table(g,[[15,8,9],[6,9,10],[7,11],[10,12]])
                c.play_number=1
                c.ban(0,1,'异变')
                c.enter_turn()
                card=c.hands[0][0]['id']
                self.assertEqual(g.view(0)['conveyor']['playSkillBlocked'],skill in ('coerce','stars'))
                self.assertEqual(c.candidates(0),[])
                with self.assertRaises(RuleError): g.action(0,'play',[card])
                if skill=='stars':
                    self.assertFalse(c.forced_pass())
                    g.action(0,'choice',value=4);g.action(0,'choice',[x['id'] for x in c.pending[0]['cards']])
                elif skill=='coerce':
                    with self.assertRaises(RuleError):g.action(0,'skill')
                elif skill=='gift':
                    g.action(0,'skill',target=1)
                    g.action(0,'choice',[card])
                elif skill=='scavenge':
                    g.action(0,'skill',target=1,value=1)
                elif skill in ('show','trade','balance'):
                    self.assertFalse(g.forced_pass())
                    move=g.bot_action(0)
                    self.assertEqual(move['action'],'skill')
                    g.action(0,**move)
                if c.turn==0:
                    self.assertTrue(c.forced_pass(ordinary=True))
                    g.action(0,'pass')
                    self.assertEqual(c.seat_plays[0]['kind'],'禁手')
                if skill=='trade':self.assertFalse(c.pending)
                if skill=='stash':
                    self.assertEqual(c.pending[0]['kind'],'stash')
                    g.action(0,'choice',[card])
                    self.assertEqual(c.zones[0],[])
                self.assertEqual(c.resources[0]['ban'],0)
                self.assertEqual(c.turn,1)
                self.conservation(g)

    def test_ban_allows_out_of_turn_skills_but_silence_does_not(self):
        g=self.game('leap','pressure','show','mutation')
        c=self.table(g,[[8,9],[15,7],[6,8],[10,11]])
        c.ban(1,1);c.ban(3,1)
        g.action(1,'skill',[c.hands[1][0]['id']],target=0)
        self.assertEqual(len(c.hands[0]),7)
        g.action(3,'skill')
        self.assertEqual(c.resources[2]['ban'],1)
        c.turn=2;c.disable_skill(2)
        with self.assertRaises(RuleError):g.action(2,'skill')
        self.assertEqual(c.resources[2]['ban'],1)

    def test_mutation_response(self):
        for response in ('play','use','skip','expire'):
            with self.subTest(response=response):
                g=self.game('balance','gift','show','mutation')
                c=self.table(g,[[4,8],[6,9],[7,11],[10,12]])
                self.assertEqual(g.view(3)['conveyor']['mutationTargets'],[1,2])
                if response=='play': g.action(3,'skill')
                g.action(0,'play',[c.hands[0][0]['id']])
                if response!='play':
                    self.assertEqual(len(c.hands[0]),1)
                    q=g.view(3)['conveyor']['choice']
                    self.assertEqual(q['kind'],'mutation-window')
                    self.assertTrue(9000 < q['remainingMs'] <= 10000)
                    self.assertEqual(q['targets'],[1,2])
                    if response=='expire':
                        import server
                        room=dict(game=g,revision=1)
                        with patch.object(server,'persist_result'):
                            self.assertFalse(server.expire_mutation(room))
                            c.pending[0]['expires']=0
                            self.assertTrue(server.expire_mutation(room))
                    else: g.action(3,'choice',value=int(response=='use'))
                self.assertEqual(len(c.hands[0]),2)
                used=response in ('play','use')
                self.assertEqual([r['ban'] for r in c.resources],[0,int(used),int(used),0])
                self.assertEqual(bool(c.resources[3].get('mutationUsed')),used)
                if used:
                    with self.assertRaises(RuleError):g.action(3,'skill')
                self.conservation(g)

    def test_catalog_and_selection(self):
        self.assertEqual(len(SKILLS),41)
        self.assertEqual(len({s['name'] for s in SKILLS.values()}),41)
        self.assertEqual(len(available({})),41)
        self.assertEqual(len(available({'disabledSkills':['balance']})),41)
        g=self.game('balance','anchor','leap','stars')
        for owner in range(4):
            c=g.core;s=g.actor(owner);keep=SKILLS[c.skills[s]]['keep']
            self.assertEqual(len(c.hands[s]),SKILLS[c.skills[s]]['deal'])
            g.action(owner,'keep',[x['id'] for x in c.hands[s][:keep]])
        self.assertIn(g.phase,('setup','play'));self.conservation(g)
        with self.assertRaises(RuleError):g.action(0,'promote',rank=7)

    def test_repeated_skills_and_multiple_twins_keep_independent_actors(self):
        for key in ('balance', 'twins'):
            g = self.game(*([key] * 4))
            self.assertEqual(len(g.core.players), 8 if key == 'twins' else 4)
            for owner in range(4):
                seat = g.actor(owner)
                keep = SKILLS[key]['keep'] // (2 if key == 'twins' else 1)
                g.action(owner, 'keep', [c['id'] for c in g.core.hands[seat][:keep]])
            self.assertIn(g.phase, ('setup','play'))
            if key == 'twins': self.assertEqual(list(map(len, g.core.hands)), [9] * 8)
            self.conservation(g)

    def test_all_scavenge_cannot_start_without_a_legal_opener(self):
        for skills in (['scavenge']*4,['redirect','scavenge','redirect','scavenge']):
            with self.subTest(skills=skills), self.assertRaisesRegex(RuleError, '首出'):
                self.game(*skills)

    def test_stars_requires_ordering_and_counts_each_active_identity(self):
        g=self.game('stars','twins','twins','anchor')
        c=self.table(g,[[4,5],[7,8,9],[10],[11,12],[13],[14]])
        c.play_number=1;c.enter_turn();self.assertEqual(c.pending[0]['maximum'],12);g.action(0,'choice',value=6)
        self.assertEqual(len(c.pending[0]['cards']),6)
        with self.assertRaisesRegex(RuleError,'当前选择'):
            g.action(0,'play',[c.hands[0][0]['id']])
        ordered = [card['id'] for card in reversed(c.pending[0]['cards'])]
        g.action(0,'choice',ordered)
        self.assertEqual([card['id'] for card in c.pile[:6]],ordered)
        self.conservation(g)

    def test_rotation_only_adds_two_levels(self):
        g=self.game('chase_force','balance','balance','balance')
        c=self.table(g,[[7,8],[18,9],[8],[10]])
        g.action(1,'urgent',[c.hands[1][0]['id']],effect='rotate')
        self.assertEqual(c.resources[0]['chase'],2)
        self.assertEqual(c.effective_rank(0,7),6)
        self.conservation(g)

    def test_chase_uses_urgent_and_low_pile(self):
        g=self.game('chase_force','balance','balance','balance')
        c=self.table(g,[[7,18],[8],[9],[10]])
        self.assertEqual(c.effective_rank(0,7),4)
        g.action(0,'urgent',[c.hands[0][1]['id']],effect='shield')
        self.assertEqual(c.effective_rank(0,7),6)
        c.pile=c.pile[:10];c.draw_card()
        self.assertEqual([r['ban'] for r in c.resources],[0,0,0,0])

    def test_chase_force_unaffected_by_twins(self):
        g=self.game('chase_force','twins','anchor','balance')
        c=self.table(g,[[7,18],[8],[9],[10],[11]])
        self.assertEqual(c.effective_rank(0,7),4)
        self.assertEqual(c.effective_rank(0,18),18)
        c.take(1, c.hands[1][:]);c.finish(1)
        self.assertEqual(c.finished,[1,2])
        self.assertEqual(c.effective_rank(0,7),4)

    def test_chase_urgent_cannot_demote_but_other_cards_cannot_become_urgent(self):
        g=self.game('chase_force');c=self.table(g,[[18],[7],[8],[9]])
        card=c.hands[0][0]
        self.assertEqual(c.effective_rank(0,18),18)
        g=self.game('chase_force');c=self.table(g,[[17,7],[8],[9],[10]])
        c.take(3, c.hands[3][:]);c.finish(3)
        card=c.hands[0][0];self.assertEqual(c.effective_rank(0,17),17)
        with self.assertRaises(RuleError):g.action(0,'urgent',[card['id']],effect='ban',target=1)
        g.action(0,'auto',[card['id']])
        self.assertEqual(c.seat_plays[0]['ranks'],[17])
        self.conservation(g)

    def test_request_empty_stash_hand_finishes_and_discards_zone(self):
        g=self.game('request','stash');c=self.table(g,[[7],[8],[9],[10]])
        c.zones[1]=[c.pile.pop()]
        c.offer(1,'give','窃取',recipient=0,count=1)
        g.action(1,'choice',[c.hands[1][0]['id']])
        self.assertIn(1,c.finished);self.assertFalse(c.zones[1]);self.conservation(g)

    def test_equilibrium_stacks_and_locks_at_eight(self):
        g=self.game('equilibrium','money','stars','gift')
        c=self.table(g,[[9],[7]*9,[8,8],[10]])
        self.assertEqual(c.effective_rank(0,7),13)
        self.assertIsNone(c.active_skill(1))
        c.hands[1]=c.hands[1][:3]
        self.assertIsNone(c.active_skill(1))
        c.hands[1]=c.hands[1][:1]
        self.assertEqual(c.active_skill(1),'money')
        self.assertEqual(len(c.gain(1,4)),4)

    def test_imprison_batch_gain_marks_and_ordinary_end_exemption(self):
        g=self.game('imprison');c=self.table(g,[[4],[7],[8],[9]])
        c.gain(1,1);self.assertEqual(c.resources[1]['prison'],1)
        c.gain(1,3);self.assertEqual(c.resources[1]['prison'],0);self.assertEqual(c.resources[1]['ban'],6);self.assertEqual(c.resources[1]['skillBan'],6)
        c.gain(2,4,end=True);self.assertEqual(c.resources[2]['prison'],0)
        self.conservation(g)

    def test_shadow_suppresses_target_skills_until_skipped_action_ends(self):
        g=self.game('shadow','leap','balance','ascend');c=self.table(g,[[4,5],[7,7,7],[8],[9,9]])
        c.play_number=1;c.resources[0]['covered']=3;c.free_lead()
        self.assertEqual(c.resources[1]['skillBan'],1);self.assertEqual(c.resources[3]['skillBan'],1)
        self.assertFalse(c.skill(1,'leap'));self.assertEqual(c.effective_rank(1,7),6)
        c.turn=1;g.action(1,'pass')
        self.assertEqual(c.resources[1]['skillBan'],0);self.assertTrue(c.skill(1,'leap'))
        self.assertEqual(len(c.hands[1]),3)
        self.assertEqual(c.resources[3]['skillBan'],1)

    def test_shadow_stacks_each_disable_but_deduplicates_targets_per_trigger(self):
        g=self.game('shadow','pursuit','shadow','balance');c=self.table(g,[[4,5],[7,7,7],[8],[9,9]])
        c.play_number=1;c.resources[0]['covered']=1;c.free_lead()
        self.assertEqual((c.resources[1]['skillBan'],c.resources[1]['ban']),(1,1))
        c.turn=2;c.resources[2]['covered']=1;c.free_lead()
        self.assertEqual((c.resources[1]['skillBan'],c.resources[1]['ban']),(2,2))
        for remaining in (1,0):
            c.turn=1
            with self.assertRaises(RuleError): g.action(1,'auto',[c.hands[1][0]['id']])
            before=len(c.hands[1]);g.action(1,'pass')
            self.assertEqual((c.resources[1]['skillBan'],c.resources[1]['ban']),(remaining,remaining))
            self.assertEqual(len(c.hands[1]),before+1)
        self.assertTrue(c.skill(1,'pursuit'))

    def test_shadow_skip_from_cross_consumes_both_bans(self):
        g=self.game('shadow','pursuit','money','balance');c=self.table(g,[[7,8],[12,13],[7,7,11],[9,10]])
        g.action(0,'auto',[c.hands[0][0]['id']]);self.assertEqual(c.turn,1)
        c.disable_skill(1)
        before=len(c.hands[1]);g.action(2,'auto',[x['id'] for x in c.hands[2][:2]])
        self.assertEqual((c.resources[1]['skillBan'],c.resources[1]['ban']),(0,0))
        self.assertEqual(len(c.hands[1]),before+1)
        self.assertEqual(c.seat_plays[1]['kind'],'禁手')

    def test_off_turn_urgent_silence_triggers_one_shadow_ban_and_respects_anchor(self):
        g=self.game('shadow','money','anchor','trade');c=self.table(g,[[4],[7,7],[8],[18,18,9]])
        c.turn=2
        c.resources[1]['money']=3
        for target in (1,2): g.action(3,'urgent',[c.hands[3][0]['id']],effect='silence',target=target)
        self.assertEqual(c.turn,2)
        self.assertEqual((c.resources[1]['skillBan'],c.resources[1]['ban'],c.resources[1]['money']),(4,1,3))
        self.assertEqual((c.resources[2]['skillBan'],c.resources[2]['ban']),(0,0))
        c.turn=1;g.action(1,'pass')
        self.assertEqual((c.resources[1]['skillBan'],c.resources[1]['ban']),(3,0))
        c.turn=1;g.action(1,'play',[c.hands[1][0]['id']])
        self.assertEqual((c.resources[1]['skillBan'],c.resources[1]['ban'],c.resources[1]['money']),(2,0,3))
        self.conservation(g)

    def test_silenced_binding_owner_temporarily_disables_both_views_and_mirroring(self):
        g=self.game('bond','money');c=self.table(g,[[4],[7],[8],[9]])
        c.bonds=[dict(owner=0,seats=[0,1])]
        c.disable_skill(1)
        c.gain(1,1);self.assertEqual(len(c.hands[0]),2)
        self.assertTrue(g.view(1)['conveyor']['boundHands'])
        c.disable_skill(0)
        c.gain(1,1);self.assertEqual(len(c.hands[0]),2)
        self.assertFalse(g.view(1)['conveyor']['boundHands'])

    def test_judgment_marks_stack_and_consume_once_per_judgment(self):
        g=self.game('trade');c=self.table(g,[[18,18,18,8],[7],[8],[9]])
        for effect in ('judge-boost',)*3:
            g.action(0,'urgent',[c.hands[0][0]['id']],effect=effect)
        self.assertEqual(c.judge(0,dict(rank=17,suit='J')),(30,None,'红色'))
        self.assertEqual(c.judge(0,dict(rank=16,suit='J')),(25,None,'黑色'))
        self.assertEqual(c.judge(0,dict(rank=8,suit='C')),(13,'S','黑色'))
        self.assertEqual(c.judge(0,dict(rank=8,suit='C')),(8,'C','黑色'))

    def test_delta_and_urgent_judgments_keep_distinct_color_and_suit(self):
        g=self.game('trade')
        c=self.table(g,[[4,9],[7],[8],[11]])
        self.assertEqual(c.judge(0,dict(rank=8,suit='T')),(8,'T','紫色'))
        self.assertEqual(c.judge(0,dict(rank=18,suit='U')),(2,None,'彩色'))
        self.assertEqual(c.judge(0,dict(rank=17,suit='J')),(25,None,'红色'))

    def test_redemption_clears_physical_zones_and_counts_unique_mark_types(self):
        g=self.game('redemption','seven','stash','money');c=self.table(g,[[4,5,6],[7,8],[9,10],[11,12]])
        c.resources[1]['marks']=1;c.resources[1]['markCards']=[c.hands[1].pop()]
        c.resources[2]['money']=2;c.resources[3]['money']=3
        c.zones[2]=[c.hands[2].pop()]
        c.play_number=1;c.free_lead();self.assertEqual(c.pending[0]['kind'],'redemption')
        self.assertEqual(c.pending[0]['maximum'],4)
        self.assertFalse(c.zones[2]);self.assertFalse(c.resources[1]['marks'])
        self.conservation(g)
        g.action(0,'choice',[c.hands[0][0]['id']])
        self.assertEqual(len(c.hands[0]),2);self.conservation(g)

    def test_encourage_accumulates_from_first_gain_and_can_spend_partially(self):
        g=self.game('encourage');c=self.table(g,[[4,5,6],[7],[8],[9]])
        c.enter_turn();c.gain(0,1);self.assertEqual(c.resources[0]['inspire'],1)
        c.gain(0,3);self.assertEqual(c.resources[0]['inspire'],4)
        c.play_number=1;c.free_lead();self.assertEqual(c.pending[0]['kind'],'inspire')
        g.action(0,'choice',[c.hands[0][0]['id']])
        self.assertEqual(c.resources[0]['inspire'],3)
        c.turn=1;c.enter_turn();c.turn=0;c.resources[0]['turns']+=1;c.enter_turn()
        c.gain(0,1);self.assertEqual(c.resources[0]['inspire'],4)
        self.conservation(g)

    def test_initial_filtering_and_no_infinite_rejection(self):
        g=self.game('clean','gather')
        self.assertTrue(all(g.core.effective_rank(0,n)==4 for n in (4,5,6)))
        self.assertTrue(all(c['rank'] not in (3,15,16,17) for c in g.core.hands[1]))
        c=self.table(g,[[8],[9],[10],[11]])
        c.pile=[dict(id='forbidden',rank=15,suit='S')];c.discard=[]
        self.assertEqual(c.gain(1,2),[])
        self.assertEqual(len(c.discard),1)

    def test_clean_always_keeps_main_without_a_choice(self):
        g = self.game('clean')
        c = self.table(g, [[8], [7], [8], [9]])
        c.pile[0]['rank'] = c.main
        drawn = c.pile[0]['id']
        c.gain(0, 1)
        self.assertIn(drawn, [card['id'] for card in c.hands[0]])
        self.assertFalse(c.pending)
        c.receive(0, [dict(id='received-main', rank=c.main, suit='S')])
        self.assertFalse(c.pending)

    def test_trade_normal_draw(self):
        g=self.game('trade');c=self.table(g,[[8],[7],[8],[9]])
        c.end_deal(0)
        self.assertFalse(c.pending)
        self.assertEqual(len(c.hands[0]),2)
        self.conservation(g)

    def test_rank_mapping_and_no_temporary_maximum(self):
        g=self.game('leap','ascend');c=g.core;c.main=5
        self.assertEqual(c.effective_rank(0,3),6)
        self.assertEqual(c.effective_rank(0,13),5)
        self.assertEqual(c.effective_rank(0,14),5)
        self.assertEqual(c.effective_rank(0,5),5)
        self.assertEqual(c.effective_rank(0,16),16)
        self.assertEqual(c.effective_rank(1,4),3)
        c.resources[1]['boost']=20
        self.assertEqual(c.effective_rank(1,3),5)
        self.assertEqual(c.effective_rank(1,15),5)

    def test_play_then_deal_and_pass_then_deal(self):
        g=self.game();c=self.table(g,[[4,6],[7,9],[8,10],[5,11]])
        g.action(0,'auto',[c.hands[0][0]['id']])
        self.assertEqual(len(c.hands[0]),2)
        self.assertEqual(c.turn,1)
        g.action(1,'pass')
        self.assertEqual(len(c.hands[1]),3)
        self.assertEqual(c.turn,2)

    def test_free_for_all_waits_for_third_finisher_and_rewards_first_two(self):
        g=self.game();c=self.table(g,[[4],[7],[8],[9]])
        before=len(c.pile)
        g.action(0,'auto',[c.hands[0][0]['id']])
        self.assertIn(0,g.finished);self.assertEqual(len(c.pile),before)
        self.assertEqual(c.scores,[2,0,0,0])
        c.take(2,c.hands[2][:]);c.finish(2)
        self.assertEqual(g.phase,'play');self.assertEqual(c.scores,[2,0,1,0])
        c.take(1,c.hands[1][:]);c.finish(1)
        self.assertEqual(g.phase,'over');self.assertEqual(g.winner,[0])
        self.assertEqual(c.scores,[2,0,1,0]);self.assertEqual(c.next_main,5)
        self.assertEqual(g.view(0)['remainingHands'][3][0]['rank'],9)

    def test_first_out_option_awards_only_winner_and_preserves_other_hands(self):
        g=self.game('twins','money',first_out=True)
        c=self.table(g,[[4],[6],[7],[8],[9]])
        c.resources[2]['money']=4
        before=[hand[:] for hand in c.hands[1:]]
        g.action(0,'auto',[c.hands[0][0]['id']],actor=0)
        self.assertEqual(g.phase,'over')
        self.assertEqual(g.winner,[0])
        self.assertEqual(c.scores,[2,0,0,0])
        self.assertEqual(c.hands[1:],before)
        self.assertEqual(c.finished,[0,1])
        self.assertEqual(c.pending,[])
        self.assertIsNone(c.priority)
        self.assertTrue(c.round_complete)
        self.assertEqual(c.next_main,3)
        self.conservation(g)

    def test_first_out_option_still_requires_the_third_action(self):
        g=self.game(first_out=True);c=self.table(g,[[4],[7],[8],[9]])
        c.resources[0].update(turns=0,turnStart=0)
        g.action(0,'auto',[c.hands[0][0]['id']])
        self.assertEqual(g.phase,'play')
        self.assertEqual(c.scores,[0,0,0,0])
        self.assertEqual(len(c.hands[0]),1)

    def test_individual_grades_follow_every_finish_order_and_persist(self):
        for order in itertools.permutations(range(4)):
            g=self.game();c=self.table(g,[[7],[8],[9],[10]])
            c.scores=[0,3,6,8];c.initial_scores=c.scores[:]
            expected=c.scores[:]
            expected[order[0]]=min(11,expected[order[0]]+2)
            expected[order[1]]=min(11,expected[order[1]]+1)
            for index,owner in enumerate(order[:3]):
                c.take(owner,c.hands[owner][:]);c.finish(owner)
                self.assertEqual(g.phase,'over' if index==2 else 'play')
            self.assertEqual(c.scores,expected)
            self.assertEqual(g.winner,[order[0]])
            self.assertEqual(c.next_main,expected[order[0]]+3)
            self.assertEqual(g.view(0)['conveyor']['gradeChanges'],[expected[i]-[0,3,6,8][i] for i in range(4)])
            c.take(order[3],c.hands[order[3]][:]);c.finish(order[3])
            self.assertEqual(c.scores,expected)
            following=ConveyorGame('conveyor',g.players,{},previous={'first':order[0],'main':c.next_main,'scores':c.scores})
            self.assertEqual(following.scores,expected)
            self.assertEqual(following.main,expected[order[0]]+3)

    def test_individual_grade_caps_at_ace_and_requires_an_ace_round(self):
        g=self.game();c=self.table(g,[[7],[8],[9],[10]])
        c.scores=[10,11,5,2];c.main=13
        for owner in (0,1,2):c.take(owner,c.hands[owner][:]);c.finish(owner)
        self.assertEqual(c.scores,[11,11,5,2]);self.assertEqual(c.next_main,14)
        self.assertFalse(c.round_complete)
        g=self.game();c=self.table(g,[[7],[8],[9],[10]])
        c.scores=[11,11,5,2];c.main=14
        for owner in (0,2,1):c.take(owner,c.hands[owner][:]);c.finish(owner)
        self.assertTrue(c.round_complete);self.assertEqual(c.next_main,3)
        self.assertEqual(c.scores,[11,11,6,2])

    def test_finished_free_for_all_lead_goes_to_next_seat(self):
        g=self.game('balance','anchor','leap','money');c=self.table(g,[[17],[7,8],[9,10],[11,12]])
        g.action(0,'auto',[c.hands[0][0]['id']])
        for owner in (1,2,3):g.action(owner,'pass')
        self.assertIsNone(c.last);self.assertEqual(c.turn,1)

    def test_twins_share_one_individual_grade_and_one_finish_place(self):
        g=self.game('twins');c=g.core;c.phase='play';c.pending=[]
        for r in c.resources:r.update(turns=2,turnStart=2)
        for owner in (0,1,2):
            actor=next(s for s,o in enumerate(c.owners) if o==owner)
            c.take(actor,c.hands[actor][:]);c.finish(actor)
        self.assertEqual(g.finished,[0,1,2]);self.assertEqual(g.winner,[0])
        self.assertEqual(c.scores,[2,1,0,0]);self.assertEqual(len(c.finished),4)
        self.conservation(g)

    def test_rule_ai_targets_former_opposite_player_as_an_opponent(self):
        g=self.game('pressure');c=self.table(g,[[15,7,8],[6,7,8,9],[10],[6,7,8,9]])
        self.assertEqual(c.bot_action(0)['target'],2)
        g=self.game('balance');c=self.table(g,[[18,7,8,9],[6,7,8,9],[10],[6,7,8,9]])
        self.assertEqual(c.bot_action(0)['target'],2)

    def test_special_chain_keeps_urgent_options_instead_of_auto_skipping(self):
        for skill,hand in [('balance',[18,7,8]),('balance',[(14,'S'),7,8]),('chase_force',[18,7,8])]:
            twins = skill == 'chase_force'
            g=self.game(skill,'gift','anchor','twins' if twins else 'formless')
            hands=[hand,[5,8],[5,5,9],[6,9]]
            if twins: hands.append([8,9])
            c=self.table(g,hands)
            c.turn=1
            g.action(1,'play',[c.hands[1][0]['id']]);g.action(2,'cross',[x['id'] for x in c.hands[2][:2]]);g.action(3,'pass')
            if twins: c.action(4,'pass')
            self.assertEqual(c.turn,0);self.assertFalse(c.forced_pass(),skill)
            c.resources[0]['ban']=1;self.assertTrue(c.forced_pass())

    def test_unplayed_stash_blocks_finish_marks_do_not(self):
        g=self.game('stash');c=self.table(g,[[],[7],[8],[9]])
        c.zones[0]=[dict(id='zone',rank=4,suit='S')]
        c.finish(0);self.assertNotIn(0,g.finished)
        c.zones[0]=[];c.resources[0]['money']=8;c.finish(0)
        self.assertIn(0,g.finished)

    def test_urgent_alone_can_finish_and_choice_of_effect(self):
        for effect in ('draw','ban','shield','maximum','rotate'):
            with self.subTest(effect=effect):
                g=self.game();c=self.table(g,[[18],[7,9],[8,10],[11,12]])
                args={'effect':effect}
                if effect in ('draw','ban','maximum'):args['target']=1
                g.action(0,'urgent',[c.hands[0][0]['id']],**args)
                if effect!='rotate':self.assertIn(0,g.finished)
                if effect=='rotate':self.assertEqual(c.destroyed[0]['rank'],18)
                else:self.assertEqual(c.pile[-1]['rank'],18)

    def test_urgent_limit_shared_until_rotation(self):
        g=self.game();c=self.table(g,[[18,18,8],[9],[10],[11]])
        first,second=[card['id'] for card in c.hands[0][:2]]
        for key in (first,second,first):
            g.action(0,'urgent',[key],effect='shield')
            card=next(card for card in c.pile if card['id']==key);c.pile.remove(card);c.hands[0].append(card)
        self.assertEqual(c.urgent_uses,3)
        with self.assertRaises(RuleError):g.action(0,'urgent',[second],effect='shield')
        with self.assertRaises(RuleError):g.action(0,'urgent',[first],effect='shield')
        g.action(0,'urgent',[first],effect='rotate')
        self.assertEqual(c.urgent_uses,0)
        g.action(0,'urgent',[second],effect='shield')
        self.assertEqual(c.urgent_uses,1)
        self.assertEqual([card['id'] for card in c.destroyed],[first])
        self.assertNotIn(first,[card['id'] for hand in c.hands for card in hand]+[card['id'] for card in c.pile+c.discard])
        self.conservation(g)

    def test_urgent_discard_may_finish_and_maximum_cannot_take_last(self):
        g=self.game();c=self.table(g,[[18,7,8],[9],[10],[11]])
        ids=[card['id'] for card in c.hands[0]]
        g.action(0,'urgent',ids,effect='discard')
        self.assertIn(0,c.finished)
        g=self.game();c=self.table(g,[[18,7],[9],[10],[11]])
        g.action(0,'urgent',[c.hands[0][0]['id']],effect='maximum',target=1)
        self.assertEqual([card['rank'] for card in c.hands[1]],[9]);self.assertFalse(c.pending)

    def test_formation_adds_one_four_and_ace_before_original_grading(self):
        for rr,expected in [([4,4,14],103),([4,4,4,14],104),([4,4,4,14,14],105)]:
            g=self.game('formation');c=self.table(g,[rr+[9],[7],[8],[10]])
            g.action(0,'auto',[card['id'] for card in c.hands[0][:len(rr)]])
            self.assertEqual(c.last['kind'],'4A4');self.assertEqual(c.last['power'],expected)

    def test_formation_candidates_include_reduced_combos_in_large_hands(self):
        g=self.game('formation');c=self.table(g,[[4,4,14]+[9]*10,[7],[8],[10]])
        ids={card['id'] for card in c.hands[0][:3]}
        self.assertTrue(any(set(move['ids'])==ids and move['power']==103 for move in g.candidates(0)))

    def test_formation_uses_printed_ranks_when_aces_are_declared(self):
        g=self.game('formation');c=self.table(g,[[4,4,(14,'S'),9],[7],[8],[10]])
        cards=c.hands[0][:3]
        g.action(0,'auto',[card['id'] for card in cards],wildcard={cards[2]['id']:4})
        self.assertEqual(c.last['kind'],'4A4');self.assertEqual(c.last['ranks'],[4,4,14])

    def test_auto_highest_4a4_uses_printed_wildcards(self):
        for skill,hand in [('balance',[4,4,14,14,(14,'S')]),
                           ('balance',[4,4,4,14,14,(14,'S'),(14,'S')]),
                           ('wild',[4,4,4,4,4,13,13,13,14])]:
            g=self.game(skill)
            c=self.table(g,[hand+[9],[7],[8],[10]])
            ids=[x['id'] for x in c.hands[0][:-1]]
            self.assertEqual(g.preview_play(0,ids),'4A4')
            g.action(0,'auto',ids)
            self.assertEqual(c.last['kind'],'4A4')
            self.assertEqual(c.last['power'],100+len(hand))
            self.assertEqual(c.last['ranks'].count(14),len(hand)//2)

    def test_highest_4a4_beats_smaller_unless_declared_lower(self):
        g=self.game('balance','wild')
        c=self.table(g,[[4,4,4,14,14,9],[4,4,4,4,13,13,14,9],[8],[10]])
        g.action(0,'play',[x['id'] for x in c.hands[0][:-1]])
        ids=[x['id'] for x in c.hands[1][:-1]]
        with self.assertRaises(RuleError):
            g.preview_play(1,ids,{ids[4]:4,ids[5]:14})
        g.action(1,'auto',ids)
        self.assertEqual(c.last['power'],107)

    def test_4a4_uses_printed_ranks_in_previews_and_actual_play(self):
        for ranks, expected in [([4,4,4,14,14], '4A4'), ([3,3,3,13,13], '三带一对')]:
            with self.subTest(ranks=ranks):
                g=self.game('ascend');c=self.table(g,[ranks+[9],[7],[8],[10]])
                c.main=7
                ids=[card['id'] for card in c.hands[0][:5]]
                self.assertEqual(g.preview_play(0,ids),expected)
                g.action(0,'auto',ids)
                self.assertEqual(c.last['kind'],expected)

    def test_pressure_is_usable_outside_own_turn(self):
        g=self.game('balance','pressure');c=self.table(g,[[7,8],[15,9],[10],[11]])
        before=len(c.hands[2]);g.action(1,'skill',[c.hands[1][0]['id']],target=2)
        g.action(2,'choice',value=4)
        self.assertEqual(len(c.hands[2]),before+4);self.assertEqual(c.turn,0)

    def test_pressure_can_interrupt_a_choice_and_refreshes_maximum_choices(self):
        g=self.game('pressure');c=self.table(g,[[15,9],[8],[10],[11]]);c.turn=2
        old=c.hands[1][0]['id'];c.offer(1,'maximum','最大牌',cards=c.hands[1][:],left=1)
        g.action(0,'skill',[c.hands[0][0]['id']],target=1)
        self.assertEqual(c.pending[0]['cards'],c.maximum(1))
        self.assertNotIn(old,[card['id'] for card in c.pending[0]['cards']])
        g.action(1,'choice',[c.pending[0]['cards'][0]['id']]);self.assertFalse(c.pending)

    def test_pressure_cannot_spend_a_card_already_committed_to_duel(self):
        g=self.game('pressure','duel');c=self.table(g,[[15,9],[13,8],[10],[11]])
        card=c.hands[0][0];c.duel=dict(owner=1,choices={0:card});c.offer(2,'duel','死斗')
        with self.assertRaisesRegex(RuleError,'死斗判定'):g.action(0,'skill',[card['id']],target=1)
        self.assertIn(card,c.hands[0]);self.conservation(g)

    def test_numeric_values_and_growth_through_original_main_position(self):
        g=self.game('leap','ascend');c=g.core;c.main=5
        self.assertEqual(c.effective_rank(0,3),6);self.assertEqual(c.effective_rank(1,4),3)
        for rank,value,judgment in [(11,11,11),(12,12,12),(13,13,13),(14,14,14),(15,15,15),(5,16,16),(16,17,20),(17,18,25),(18,0,2)]:
            card=dict(rank=rank,suit='S')
            self.assertEqual(c.card_value(2,card),value)
            self.assertEqual(c.judge(2,card)[0],judgment)
        self.assertEqual(c.judge(0,dict(rank=16,suit='J'),rank_only=True)[0],30)

    def test_judgment_can_raise_a_normal_bomb_but_not_royals(self):
        g=self.game('judgment');c=self.table(g,[[4],[7,7,7,7,9],[8],[10]])
        c.turn=1;g.action(1,'auto',[card['id'] for card in c.hands[1][:4]]);c.turn=0
        c.pile.insert(0,dict(id='judge-bomb',rank=8,suit='S'))
        old_suits=c.last['suits'][:]
        with patch('conveyor.random.choice',return_value=dict(rank=8,suit='S')):g.action(0,'skill')
        self.assertEqual(c.last['kind'],'炸弹');self.assertEqual(c.last['ranks'],[8]*4);self.assertEqual(c.last['suits'],old_suits)
        c.last.update(kind='王炸',power=4.5,ranks=[16,17]);self.assertEqual(c.higher_combos(),[])

    def test_urgent_anchor_immune(self):
        g=self.game('balance','anchor');c=self.table(g,[[18,18,4],[7],[8],[9]])
        for _ in range(2):g.action(0,'urgent',[c.hands[0][0]['id']],effect='ban',target=1)
        self.assertEqual(c.resources[1]['ban'],0)
        self.assertEqual(c.turn,0)

    def test_rotation_does_not_count_as_acquisition(self):
        g=self.game('encourage','imprison','coerce','gift')
        c=self.table(g,[[18,4],[7,7],[8,18],[9,10]])
        before=c.resources[2]['coerce']
        g.action(0,'urgent',[c.hands[0][0]['id']],effect='rotate',direction='clockwise')
        self.assertEqual(g.view(0)['conveyor']['rotation']['source'],c.name(3))
        self.assertEqual(c.resources[0]['inspire'],0)
        self.assertEqual(c.resources[2]['coerce'],before)
        self.assertFalse(any(r['prison'] or r['ban'] for r in c.resources))
        self.conservation(g)

    def test_trade_ignores_rank_adjustment(self):
        g=self.game('trade');c=self.table(g,[[15,14,4],[7],[8],[9]])
        c.resources[0]['bonus']=1
        with self.assertRaises(RuleError):g.action(0,'skill',[c.hands[0][1]['id']])
        g.action(0,'skill',[c.hands[0][0]['id']])
        self.assertEqual(len(c.hands[0]),7)

    def test_boosted_rotation_swaps_opposite_owners(self):
        g=self.game('anchor','balance','pressure','extra')
        c=self.table(g,[[18,4],[7],[8,18],[9]])
        g.action(0,'urgent',[c.hands[0][0]['id']],effect='rotate',direction='clockwise')
        self.assertEqual([sorted(x['rank'] for x in hand) for hand in c.hands],[[8],[9],[4,18],[7]])

    def test_urgent_rotation_excludes_anchor_and_held_urgent(self):
        g=self.game('balance','anchor');c=self.table(g,[[18,4],[7],[8,18],[9]])
        held=c.hands[2][1]['id']
        g.action(0,'urgent',[c.hands[0][0]['id']],effect='rotate',direction='counterclockwise')
        self.assertEqual([x['rank'] for x in c.hands[1]],[7])
        self.assertIn(held,[x['id'] for x in c.hands[2]])
        self.assertEqual([x['rank'] for x in c.hands[3]],[4])

    def test_urgent_rotation_returns_a_random_half_of_non_urgent_discards(self):
        g=self.game();c=self.table(g,[[18,4],[7],[8,18],[9]])
        returned = [c.pile.pop() for _ in range(5)]
        other_urgent = c.hands[2].pop()
        c.discard.extend(returned + [other_urgent])
        urgent = c.hands[0][0]
        sampled = [returned[1], returned[4]]
        original=c.pile[:]
        with patch('conveyor.random.sample', return_value=sampled) as sample, patch('conveyor.random.shuffle',side_effect=lambda cards:cards.reverse()):
            g.action(0,'urgent',[urgent['id']],effect='rotate')
        sample.assert_called_once_with(returned, 2)
        self.assertCountEqual(c.pile,original+sampled)
        self.assertEqual(c.pile[-1],original[0])
        self.assertEqual(c.discard, [other_urgent])
        self.assertCountEqual(c.destroyed, [urgent,returned[0],returned[2],returned[3]])
        self.conservation(g)

    def test_recycle_checkbox(self):
        for enabled in (True,False):
            g=self.game(recycle=enabled);c=self.table(g,[[4],[7],[8],[9]])
            c.pile=[];c.discard=[dict(id='old',rank=10,suit='S')]
            gained=c.gain(0,1)
            self.assertEqual(len(gained),0)

    def test_balance_replaces_ordinary_deal(self):
        g=self.game('balance');c=self.table(g,[[4,5,6],[7],[8],[9]])
        g.action(0,'skill',[c.hands[0][0]['id']])
        self.assertEqual(len(c.hands[0]),3);self.assertEqual(len(c.pile)+sum(len(q.get('cards',[])) for q in c.pending if q['kind']=='stars'),39);self.assertEqual(c.turn,1)

    def test_balance_requires_enough_pile_cards_for_a_full_exchange(self):
        g=self.game('balance','equilibrium','anchor','anchor')
        c=self.table(g,[[4,5,6],[7],[8],[9]])
        selected = [card['id'] for card in c.hands[0][:2]]
        pile = c.pile[:]
        before = c.hands[0][:]
        for remaining in (0,1):
            with self.subTest(remaining=remaining):
                c.pile, c.discard = pile[:remaining], pile[remaining:]
                with self.assertRaisesRegex(RuleError,'牌堆不足'):
                    g.action(0,'skill',selected)
                self.assertEqual(c.hands[0],before)
        c.pile, c.discard = pile[:2], pile[2:]
        draw=c.pile[0];g.action(0,'skill',selected)
        self.assertIn(draw,c.hands[0])
        self.assertEqual(len(c.hands[0]),3)
        self.conservation(g)

    def test_empty_pile_gift_finish_visible_to_spectators(self):
        for skill,expected in [('anchor',2),('gather',1)]:
            with self.subTest(skill=skill):
                g=self.game('gift',skill,'balance','anchor')
                c=self.table(g,[[15],[7],[8],[9]])
                c.discard,c.pile=c.pile,[]
                card=c.hands[0][0]
                g.action(0,'skill',target=1)
                g.action(0,'choice',[card['id']])
                actors=g.view(None)['conveyor']['actors']
                self.assertTrue(actors[0]['finished'])
                self.assertEqual(actors[1]['count'],expected)
                self.assertIn(card,c.hands[1] if skill=='anchor' else c.discard)
                self.assertEqual(any('无牌可补' in line for line in c.log),skill=='gather')
                self.conservation(g)

    def test_gift_retargets_after_recipient_finishes(self):
        g=self.game('gift','balance','anchor','anchor')
        c=self.table(g,[[7],[(18,'U')],[8],[10]])
        g.action(0,'skill',target=1)
        g.action(1,'urgent',[c.hands[1][0]['id']],effect='shield')
        self.assertIn(1,c.finished)
        self.assertEqual(c.pending[0]['targets'],[2,3])
        with self.assertRaises(RuleError):g.action(0,'choice',[c.hands[0][0]['id']],target=1)
        move=g.bot_action(0)
        g.action(0,**move)
        self.assertEqual(len(c.hands[move['target']]),2)
        self.assertEqual(c.hands[1],[])
        self.conservation(g)

    def test_gift_last_card_after_rotation_is_announced(self):
        g=self.game('gift','balance','anchor','anchor')
        c=self.table(g,[[7],[(18,'U'),9],[8],[10]])
        g.action(0,'skill',target=1)
        g.action(1,'urgent',[c.hands[1][0]['id']],effect='rotate')
        card,=c.hands[0]
        g.action(0,'choice',[card['id']])
        self.assertIn(card,c.hands[1])
        self.assertIn(0,c.finished)
        self.assertTrue(any('恩赐，赠给玩家1' in line for line in c.log))
        self.assertFalse(any('不出' in line for line in c.log))
        self.conservation(g)

    def test_gift_replaces_ordinary_deal(self):
        g=self.game('gift');c=self.table(g,[[4,5],[7],[8],[9]])
        g.action(0,'skill',[c.hands[0][0]['id']],target=1)
        self.assertEqual(len(c.hands[0]),3)
        g.action(0,'choice',[c.hands[0][-1]['id']])
        self.assertEqual(len(c.hands[0]),2);self.assertEqual(len(c.hands[1]),2);self.assertEqual(len(c.pile),39)

    def test_pressure_uses_actual_two(self):
        g=self.game('pressure');c=self.table(g,[[15,4],[7],[8],[9]])
        g.action(0,'skill',[c.hands[0][0]['id']],target=1)
        self.assertEqual(len(c.hands[1]),6);self.assertEqual(c.turn,0)

    def test_four_reports_each_time_hand_reaches_four(self):
        g=self.game('stash','anchor','anchor','anchor')
        c=self.table(g,[[4,5,6,7,8],[7],[8],[9]])
        for _ in range(2):
            c.offer(0,'stash','存牌',effects=[])
            ids=[c.hands[0][0]['id']]
            g.action(0,'choice',ids)
            self.assertEqual(c.four_reports,{0})
            c.gain(0,1);c.four_reports.clear()
            self.assertFalse(c.four_reports)
        self.conservation(g)

    def test_stash_and_retrieve(self):
        g=self.game('stash');c=self.table(g,[[4,5,6],[7],[8],[9]])
        g.action(0,'auto',[c.hands[0][0]['id']])
        self.assertEqual(c.pending[0]['kind'],'stash')
        ids=[x['id'] for x in c.hands[0]];g.action(0,'choice',ids)
        self.assertEqual(len(c.zones[0]),1);self.assertEqual(c.hands[0],[]);self.assertNotIn(0,g.finished)
        g.action(0,'skill',[c.zones[0][0]['id']],effect='retrieve');self.assertEqual(len(c.hands[0]),1)

    def test_reflux_silences_every_other_non_immune_player(self):
        g=self.game('reflux','balance','anchor','gift');c=self.table(g,[[4,4,4,6],[7],[8],[9]])
        g.action(0,'auto',[x['id'] for x in c.hands[0][:3]])
        self.assertEqual([r['skillBan'] for r in c.resources],[0,3,0,3])
        self.assertFalse(c.pending)
        self.conservation(g)

    def test_shifted_ace_specials(self):
        for amount,target in ((1,15),(-1,13)):
            for action,chain in [('dot','play'),('hook','cross')]:
                g=self.game('show','anchor','anchor','anchor')
                c=self.table(g,[[14,8],[5],[6],[7]])
                c.resources[0].update(bonus=int(amount>0),lower=int(amount<0))
                c.play_number=1;c.last_seat=1
                c.last=dict(kind='对子',n=2,ranks=[14,14],special=chain,power=0,value=14)
                with self.assertRaises(RuleError):c.validate_play(0,c.hands[0][:1],action)
                c.last.update(ranks=[target,target],value=target)
                combo,_=c.validate_play(0,c.hands[0][:1],action)
                self.assertEqual(combo['ranks'],[target])

    def test_repeat_pairs_in_conveyor(self):
        g=self.game('anchor','money','blood','show')
        c=self.table(g,[[6]*6+[17]*4+[7]*4+[9],[8],[9],[10]])
        g.action(0,'play',[card['id'] for card in c.hands[0][:-1]])
        self.assertEqual(c.last['kind'],'六带四对')

    def test_money_multiple_and_joker_wings(self):
        g=self.game('anchor','money','anchor','anchor')
        c=self.table(g,[[5,5,5,16,17,8],[7],[8],[9]])
        ids=[card['id'] for card in c.hands[0][:5]]
        c.resources[1]['money']=55
        g.action(0,'play',ids)
        self.assertEqual(c.last['kind'],'三带一对')
        g.action(1,'choice',ids[-2:])
        self.assertEqual(c.resources[1]['money'],0)
        self.assertTrue(set(ids[-2:]) <= {x['id'] for x in c.hands[1]})
        self.assertEqual(len(c.seat_plays[0]['cards']),5)

    def test_money_buy_removes_entity_keeps_display(self):
        g=self.game('balance','money');c=self.table(g,[[4,6],[7],[8],[9]])
        c.resources[1]['money']=4;id=c.hands[0][0]['id'];g.action(0,'auto',[id])
        self.assertEqual(c.pending[0]['kind'],'buy')
        g.action(1,'choice',[id])
        self.assertEqual(c.resources[1]['money'],0)
        self.assertIn(id,[x['id'] for x in c.hands[1]])
        self.assertIn(id,[x['id'] for x in c.seat_plays[0]['cards']])
        self.assertNotIn(id,[x['id'] for x in c.discard])

    def test_money_buys_cross_then_hook_and_can_interrupt_before_free_lead(self):
        g=self.game('money','anchor','anchor','anchor')
        c=self.table(g,[[11,12],[5,10],[5,5,9],[5,8]])
        c.interactive=True
        c.turn=3
        c.resources[0]['money']=10
        g.action(3,'play',[c.hands[3][0]['id']])
        g.action(0,'choice')
        g.action(2,'auto',[card['id'] for card in c.hands[2] if card['rank']==5])
        first=c.pending[0]['cards'][0]['id']
        g.action(0,'choice',[first])
        self.assertTrue(any(m['action']=='hook' for m in c.priority_moves(0)))
        g.action(1,'auto',[c.hands[1][0]['id']])
        second=c.pending[0]['cards'][0]['id']
        self.assertTrue(c.direct_passes)
        g.action(0,'choice',[second])
        self.assertIn(0,c.priority['bots'])
        self.assertTrue(c.direct_passes)
        self.assertNotIn(c.name(1)+'获得自由牌权。',c.log)
        g.action(0,'auto',[first,second])
        self.assertEqual(c.last['kind'],'叉')
        self.assertEqual(c.resources[0]['money'],10)

    def test_scavenge_three_skips_both_phases(self):
        g=self.game('scavenge','balance','anchor','gift')
        c=self.table(g,[[8],[7,6,5,4],[10],[9]])
        c.play_number=1
        g.action(0,'skill',target=1,value=3)
        self.assertEqual((len(c.hands[0]),len(c.hands[1]),c.turn,len(c.pile)),(4,1,1,40))
        self.conservation(g)

    def test_split_single_source_two_or_three(self):
        for count in (2,3):
            g=self.game('double','balance','anchor','gift')
            c=self.table(g,[[14,4,9],[7],[8],[9]])
            c.main=3
            ids=[x['id'] for x in c.hands[0][:2]]
            pair=dict(id=ids[0],ranks=[4]*count,suits=['H','C','S'][:count])
            with self.assertRaises(RuleError):g.action(0,'auto',ids,double=[pair,pair])
            g.action(0,'skill',ids[:1],ranks=pair['ranks'],suits=pair['suits'])
            self.assertEqual(len(c.hands[0]),2+count)
            g.action(0,'play',[x['id'] for x in c.hands[0] if x['rank']==4])
            self.assertEqual(c.last['n'],count+1)
            self.conservation(g)
            self.conservation(g)

    def test_anchor_any_draw(self):
        g=self.game('anchor','balance','pressure','gift')
        c=self.table(g,[[7,8],[18,9],[15,7],[7]])
        g.action(1,'urgent',[c.hands[1][0]['id']],effect='draw',target=0)
        self.assertEqual(c.pending[0]['maximum'],5)
        g.action(0,'choice',value=3)
        self.assertEqual(len(c.hands[0]),5)
        g.action(2,'skill',[c.hands[2][0]['id']],target=0)
        self.assertEqual(c.pending[0]['maximum'],5)
        g.action(0,'choice',value=1)
        self.assertEqual(len(c.hands[0]),6)
        c.ban(0,4)
        self.assertEqual(c.resources[0]['ban'],0)
        self.assertEqual(c.resources[0]['skillBan'],0)
        self.conservation(g)

    def test_proxy_plays_own_card(self):
        g=self.game('redirect','balance','anchor','gift')
        c=self.table(g,[[8,7],[9,5],[7,6],[8,9]])
        c.play_number=1
        with self.assertRaisesRegex(RuleError,'自由牌权'):g.action(0,'skill',target=1)
        c.last=dict(kind='单张',special='play',ranks=[7],n=1,value=7,power=0,cards=[dict(rank=7,suit='C')])
        c.last_seat=1
        g.action(0,'skill',target=1)
        with self.assertRaises(RuleError):g.action(1,'auto',[c.hands[1][1]['id']])
        g.action(1,'auto',[c.hands[1][0]['id']])
        self.assertEqual(len(c.hands[0]),3)
        self.assertEqual(len(c.hands[1]),1)
        self.assertEqual(c.last['ranks'],[9])
        self.conservation(g)

    def test_dot_seven_can_be_pressed(self):
        g=self.game('balance','anchor','gift','double')
        c=self.table(g,[[7,7,9],[7,9],[16,9],[9]])
        c.main=3
        for seat,n in enumerate([2,1,1]):
            g.action(seat,'auto',[x['id'] for x in c.hands[seat][:n]])
            if seat==1:self.assertFalse(c.last['direct'])
        self.assertEqual(c.seat_plays[2]['special'],'press')

    def test_split_survives_turn_and_rejects_second_source(self):
        g=self.game('double');c=self.table(g,[[13,14,15,6],[7],[8],[9]])
        ids=[x['id'] for x in c.hands[0]]
        def split(i):g.action(0,'skill',[ids[i]],ranks=[17,12],suits=['S','D'])
        with self.assertRaises(RuleError):split(0)
        split(1)
        with self.assertRaises(RuleError):split(2)
        g.action(0,'play',[ids[3]])
        self.assertTrue({17,12} <= {x['rank'] for x in c.hands[0]})
        self.conservation(g)

    def test_seven_store_and_release(self):
        g=self.game('seven');c=self.table(g,[[4]*7+[9],[6],[7],[8]])
        g.action(0,'skill',[x['id'] for x in c.hands[0][:7]],effect='store')
        with self.assertRaises(RuleError):g.action(0,'skill',effect='release',ranks=[4,6,8,10,14,16,18])
        g.action(0,'skill',effect='release',ranks=[4,6,8,10,14,16,17])
        self.assertEqual(len(c.hands[0]),8)
        self.assertEqual(c.resources[0]['marks'],0)
        self.assertIsNone(c.last)
        self.conservation(g)

    def test_seven_bot_finishes_with_wings_or_saves_marks(self):
        for remaining in ([9,10,12],[9,9]):
            g=self.game('seven')
            c=self.table(g,[[5]*7+remaining,[8],[9],[10]])
            g.action(0,'skill',[x['id'] for x in c.hands[0][:7]],effect='store')
            if len(remaining)==3:
                move=g.bot_action(0)
                self.assertEqual(move['effect'],'release')
                g.action(0,**move)
            move=g.bot_action(0)
            self.assertEqual(len(move['ids']),len(c.hands[0]))
            g.action(0,**move)
            self.assertIn(0,c.finished)

    def test_seven_bot_reclaims_lead_without_restoring_fours(self):
        g=self.game('seven')
        c=self.table(g,[[5]*7+[7,9],[8],[9],[17,8]])
        g.action(0,'skill',[x['id'] for x in c.hands[0][:7]],effect='store')
        c.turn=3
        g.action(3,'play',[c.hands[3][0]['id']])
        g.action(0,**g.bot_action(0))
        move=g.bot_action(0)
        self.assertEqual(move['action'],'play')
        g.action(0,**move)
        self.assertEqual(c.last['kind'],'4A4')

    def test_seven_can_create_a_bomb(self):
        g=self.game('seven');c=self.table(g,[[4]*7+[9],[6],[7],[8]])
        g.action(0,'skill',[x['id'] for x in c.hands[0][:7]],effect='store')
        g.action(0,'skill',effect='release',ranks=[9]*7)
        self.assertEqual([x['rank'] for x in c.hands[0]],[9]*8)
        self.conservation(g)

    def test_keep_one_skills_cannot_reveal_or_open(self):
        g=self.game('redirect','scavenge','anchor','anchor')
        c=self.table(g,[[(3,'S')],[(3,'S')],[8,9],[7,8]])
        c.phase='setup'
        for seat in (0,1):
            self.assertFalse(c.can_reveal(seat))
            with self.assertRaises(RuleError):g.action(seat,'reveal')
        with patch('conveyor.random.choice',side_effect=lambda seats:seats[-1]) as choose:
            c.finish_setup()
        choose.assert_called_once_with([2,3])
        self.assertEqual(c.turn,3)
        with self.assertRaisesRegex(RuleError,'不能首出'):
            c.validate_play(0,c.hands[0])
        g.action(3,'play',[c.hands[3][0]['id']])
        self.assertEqual(c.turn,0)
        self.assertTrue(c.candidates(0))

    def test_opening_advances_past_keep_one_seats_if_starter_uses_a_skip_skill(self):
        g=self.game('balance','anchor','scavenge','redirect')
        c=self.table(g,[[7,9],[8,10],[11],[13]])
        g.action(0,'skill',[c.hands[0][0]['id']])
        self.assertEqual(c.play_number,0)
        self.assertEqual(c.turn,1)
        self.assertEqual([c.resources[s]['turns'] for s in (2,3)],[2,2])

    def test_inherited_opening_advances_past_consecutive_keep_one_seats(self):
        players=self.game('redirect','scavenge','anchor','anchor').players
        g=ConveyorGame('conveyor',players,{'skillDlc':[1,3]},previous={'first':0})
        self.assertEqual(g.core.first,2)

    def test_scavenge_two_keeps_play_but_skips_draw(self):
        g=self.game('scavenge','balance','anchor','gift')
        c=self.table(g,[[8],[7,6,5,4],[10],[9]])
        c.play_number=1
        g.action(0,'skill',target=1,value=2)
        self.assertEqual(c.turn,0)
        g.action(0,'auto',[c.hands[0][0]['id']])
        self.assertEqual((len(c.hands[0]),len(c.pile)),(2,40))
        self.conservation(g)

    def test_wild_all_aces_cannot_become_urgent(self):
        g=self.game('wild');c=self.table(g,[[(14,'S'),(14,'D'),8],[7],[8],[9]])
        for card in c.hands[0][:2]:
            with self.assertRaises(RuleError):g.action(0,'urgent',[card['id']],wildcard={card['id']:18},effect='shield')

    def test_pursuit_passing_has_no_end_draw(self):
        g=self.game('balance','pursuit');c=self.table(g,[[5,8],[7,10],[8],[9]])
        g.action(0,'auto',[c.hands[0][0]['id']]);c.turn=1
        before=len(c.pile);g.action(1,'pass')
        self.assertEqual(len(c.pile),before)

    def test_blood_draws_from_others_do_not_change_marks(self):
        g=self.game('blood');c=self.table(g,[[4,6],[7],[8],[9]])
        c.resources[0]['blood']=2;g.action(0,'auto',[c.hands[0][0]['id']])
        self.assertEqual(c.resources[0]['blood'],1)
        c.turn=1;c.gain(0,3);self.assertEqual(c.resources[0]['blood'],1)

    def test_blood_balances_hand_without_regular_draw_or_recursive_marks(self):
        g=self.game('blood');c=self.table(g,[[4,6,8,10],[7],[8],[9]]);c.resources[0]['blood']=3
        before=len(c.pile);g.action(0,'auto',[c.hands[0][0]['id']])
        self.assertEqual(c.resources[0]['blood'],2);self.assertEqual(len(c.pile),before)
        self.assertEqual(c.pending[0]['count'],1)
        g.action(0,'choice',[c.hands[0][0]['id']])
        self.assertEqual(len(c.hands[0]),2)
        c.resources[0]['blood']=5;c.end_deal(0,False)
        self.assertEqual(len(c.hands[0]),6);self.assertEqual(c.resources[0]['blood'],6)
        self.assertEqual(len(c.pile),before-4)

    def test_blood_draft_awards_one_mark_per_rejected_card(self):
        g=self.game('blood');c=g.core
        g.action(0,'keep',[x['id'] for x in c.hands[0][:5]])
        self.assertEqual(c.resources[0]['blood'],5)
        self.assertEqual(len(c.hands[0]),5);self.assertFalse(c.pending)
        self.conservation(g)

    def test_blood_shield_skips_draw_but_not_trim(self):
        g=self.game('blood');c=self.table(g,[[4,6,8],[7],[8],[9]]);c.resources[0].update(blood=2,shield=1)
        before=len(c.pile);g.action(0,'auto',[c.hands[0][0]['id']])
        self.assertEqual(len(c.pile),before);self.assertEqual(c.pending[0]['count'],1)
        self.assertEqual(c.resources[0]['shield'],1)
        g.action(0,'choice',[c.hands[0][0]['id']])
        self.assertEqual(c.resources[0]['shield'],0)

    def test_blood_early_empty_refills_and_does_not_leak_into_next_action(self):
        g=self.game('blood');c=self.table(g,[[7,9],[7],[8],[10]]);c.resources[0]['turns']=0
        g.action(0,'auto',[c.hands[0][0]['id']]);self.assertEqual(c.pending[0]['count'],1)
        g.action(0,'choice',[card['id'] for card in c.hands[0]])
        self.assertNotIn(0,g.finished);self.assertEqual(len(c.hands[0]),1)
        self.assertNotIn('earlyRefill',c.resources[0])

    def test_second_turn_pending_discard_cannot_finish_before_third_turn(self):
        g=self.game('blood');c=self.table(g,[[7,7,7,8],[9,10],[11,12],[13,14]])
        c.resources[0].update(turns=1,blood=1)
        c.enter_turn()
        g.action(0,'auto',[card['id'] for card in c.hands[0][:3]])
        self.assertEqual(c.resources[0]['turns'],2)
        self.assertEqual(c.pending[0]['kind'],'discard')
        before=len(c.pile)
        g.action(0,'choice',[card['id'] for card in c.hands[0]])
        self.assertNotIn(0,c.finished)
        self.assertEqual(c.scores,[0,0,0,0])
        self.assertEqual(len(c.hands[0]),1)
        self.assertEqual(len(c.pile),before-1)
        c.turn=0;c.start_turn=None;c.last=None;c.priority=None
        c.enter_turn()
        g.action(0,'auto',[c.hands[0][0]['id']])
        self.assertIn(0,c.finished)
        self.assertEqual(c.scores,[2,0,0,0])

    def test_ascend_marks_change_future_actual_values(self):
        g=self.game('ascend');c=self.table(g,[[15,4,6],[7],[8],[9]])
        g.action(0,'skill',[c.hands[0][0]['id']]);self.assertEqual(c.resources[0]['boost'],1)
        self.assertEqual(c.effective_rank(0,4),4)
        self.assertEqual(g.view(0)['hand'][0]['effective'],4)

    def test_extra_gather_redirect_request_and_trade_deal_choices(self):
        for skill in ('gather','request'):
            with self.subTest(skill=skill):
                g=self.game(skill);c=self.table(g,[[4,6],[7,9,10],[8],[9]])
                if skill=='redirect':
                    c=self.table(g,[[7,9],[4,9,10],[8],[7,9]])
                    c.turn=1
                    g.action(1,'auto',[c.hands[1][0]['id']])
                    g.action(2,'pass')
                    g.action(3,'pass')
                g.action(0,'auto',[c.hands[0][0]['id']])
                self.assertEqual(c.pending[0]['kind'],'deal')
                if skill=='redirect':
                    count=len(c.hands[1])
                    g.action(0,'choice',effect='redirect',target=1)
                    self.assertEqual(len(c.hands[1]),count+1)
                elif skill=='request':
                    g.action(0,'choice',effect='request');self.assertEqual(c.pending[0]['kind'],'give')
                else:g.action(0,'choice',value=3 if skill in ('extra','gather') else 1)

    def test_all_aces_wild(self):
        g=self.game('wild');c=self.table(g,[[(14,'D'),5,5,8],[7],[8],[9]])
        ids=[x['id'] for x in c.hands[0][:3]]
        with self.assertRaises(RuleError):g.action(0,'auto',ids,wildcard={ids[0]:16})
        g.action(0,'auto',ids)
        self.assertEqual(c.last['ranks'],[5,5,5])
        self.assertEqual(c.last['suits'],['D','H','H'])

    def test_undeclared_ace_keeps_its_printed_suit_when_returning(self):
        g=self.game('wild');c=self.table(g,[[(14,'H'),8],[7,9],[8],[9]])
        c.turn=1;g.action(1,'play',[c.hands[1][0]['id']])
        c.turn=0;g.action(0,'hui',[c.hands[0][0]['id']])
        self.assertEqual(c.last['kind'],'回')
        self.assertEqual(c.last['suits'],['H'])

    def test_twins_independent_order_targeting_and_finish(self):
        g=self.game('twins');c=self.table(g,[[4,6],[7,8],[9],[10],[11]])
        self.assertEqual(c.owners,[0,0,1,2,3]);self.assertEqual(c.next_seat(0),1)
        g.action(0,'auto',[c.hands[0][0]['id']],actor=0);self.assertEqual(c.turn,1)
        c.hands[1]=[];c.finish(1);self.assertIn(0,g.finished)
        self.assertIn(0,c.finished);self.assertIn(1,c.finished)
        with self.assertRaises(RuleError):g.action(1,'focus',actor=0)

    def test_pursuit_draw_to_response_and_no_end_deal(self):
        g=self.game('balance','pursuit');c=self.table(g,[[7,6],[(4,'D')],[8],[9]])
        g.action(0,'auto',[c.hands[0][0]['id']]);c.turn=1;c.start_turn=None;c.enter_turn()
        self.assertGreater(len(c.hands[1]),1)
        move=c.candidates(1)[0];before=len(c.pile);g.action(1,move['action'],move['ids'])
        self.assertEqual(len(c.pile),before)

    def test_debt_marks_resolve_on_free_lead(self):
        g=self.game('debt');c=self.table(g,[[5,7],[4,8],[9],[10]])
        c.turn=1;g.action(1,'auto',[c.hands[1][0]['id']]);c.turn=0
        g.action(0,'play',[c.hands[0][0]['id']]);self.assertEqual(c.resources[1]['debt'],1)
        c.turn=0;c.last=None;c.free_lead();self.assertEqual(c.resources[1]['debt'],0)

    def test_judgment_virtual_success_and_discard(self):
        g=self.game('judgment');c=self.table(g,[[(4,'D')],[7,8],[9],[10]])
        c.turn=1;g.action(1,'play',[c.hands[1][0]['id']]);c.turn=0
        c.pile.insert(0,dict(id='judge',rank=8,suit='S'))
        with patch('conveyor.random.choice',return_value=dict(rank=8,suit='S')):g.action(0,'skill');self.assertEqual(c.last['ranks'],[8]);self.assertEqual(c.last['suits'],['H'])
        self.assertNotIn('judge',[card['id'] for card in c.discard])

    def test_trade_card_cost_and_no_ordinary_deal(self):
        g=self.game('trade');c=self.table(g,[[17,4],[7],[8],[9]])
        g.action(0,'skill',[c.hands[0][0]['id']]);self.assertEqual(len(c.hands[0]),9);self.assertEqual(c.turn,0)

    def test_bond_both_directions_no_recursion_and_private_hands(self):
        g=self.game('bond');c=self.table(g,[[4,6],[7,8,9],[10],[11]])
        c.play_number=1;c.free_lead();self.assertEqual(c.pending[0]['kind'],'bond')
        g.action(0,'choice',target=1);g.action(0,'choice',[])
        g.action(0,'auto',[c.hands[0][0]['id']])
        g.action(0,'choice',value=1)
        self.assertEqual(c.bonds[0]['seats'], [0,1])
        before=len(c.hands[0]);c.gain(1,2);self.assertEqual(len(c.hands[0]),before+2)
        count=len(c.hands[0]);c.take(1,[c.hands[1][0]]);self.assertEqual(c.pending,[]);self.assertEqual(len(c.hands[0]),count)
        self.assertEqual(g.view(0)['conveyor']['boundHands'][0]['name'],c.name(1))
        self.assertEqual(g.view(2)['conveyor']['boundHands'],[])

    def test_bond_draft_requires_target_and_switch_replaces_only_own_link(self):
        g = self.game('bond', 'bond', 'stash', 'balance')
        c = g.core
        for seat in (0, 1, 3):
            g.action(seat, 'keep', [card['id'] for card in c.hands[seat][:c.keep_counts[seat]]])
            self.assertFalse(c.pending)
            self.assertEqual(c.phase, 'draft')
        g.action(2, 'keep', [card['id'] for card in c.hands[2][:c.keep_counts[2]]])
        self.assertEqual([choice['seat'] for choice in c.pending], [0, 1])
        self.assertTrue(c.pending[0]['required'])
        with self.assertRaises(RuleError): g.action(0, 'choice')
        g.action(0, 'choice', target=2)
        self.assertEqual(c.phase, 'draft')
        g.action(1, 'choice', target=2)
        g.action(0,'choice',[]);g.action(1,'choice',[])
        self.assertIn(c.phase, ('setup', 'play'))
        c.phase = 'play'; c.turn = 0
        c.zones[2] = [c.hands[2].pop()]
        self.assertEqual(g.view(0)['conveyor']['boundHands'][0]['zone'], c.zones[2])
        self.assertEqual(g.view(3)['conveyor']['boundHands'], [])
        c.play_number=1;c.free_lead()
        g.action(0, 'choice', target=3)
        self.assertEqual(c.bonds, [dict(owner=1,seats=[1,2]),dict(owner=0,seats=[0,3])])
        self.conservation(g)

    def test_duel_simultaneous_reveal_and_refill(self):
        g=self.game('duel','balance','balance','balance');c=self.table(g,[[13,4],[5,6],[7,8],[9,10]])
        c.play_number=1;c.free_lead();g.action(0,'choice',value=True)
        for owner in range(4):g.action(owner,'choice',[c.hands[owner][0]['id']])
        self.assertTrue(any('死斗：' in s for s in c.log))
        self.assertEqual(list(map(len,c.hands)),[1,5,5,5])
        self.assertEqual([r['ban'] for r in c.resources],[0,2,2,2])
        self.conservation(g)

    def test_formation_reduced_pattern_and_triple_bomb(self):
        g=self.game('formation');c=self.table(g,[[4,4,14,6],[7],[8],[9]])
        g.action(0,'auto',[x['id'] for x in c.hands[0][:3]])
        self.assertEqual(c.last['kind'],'4A4')
        g=self.game('formation');c=self.table(g,[[5,5,5]+[7]*10,[7],[8],[9]])
        pair=[x['id'] for x in c.hands[0][:2]]
        triple=pair+[c.hands[0][2]['id']]
        self.assertEqual(g.preview_play(0,pair),'对子')
        self.assertEqual(g.preview_play(0,triple),'三张')
        c.discard,c.pile=c.pile,[]
        self.assertEqual(g.preview_play(0,pair),'炸弹')
        self.assertEqual(g.preview_play(0,triple),'炸弹')
        c.bottom_cards([c.discard[0]])
        self.assertEqual(g.preview_play(0,pair),'对子')
        c.resources[0]['reinforced']=True
        self.assertEqual(g.preview_play(0,triple),'炸弹')
        self.assertEqual(g.preview_play(0,pair),'对子')

    def test_suitmark_triggers_on_single_suit_normal_play_and_special_reply(self):
        for prior,reply,kind in (([6],[(8,'S')],'play'),([8],[(8,'S'),(8,'S')],'cross')):
            g=self.game('suitmark','anchor','anchor','anchor');c=self.table(g,[reply+[9],[11],[10],prior+[10]])
            c.turn=3
            g.action(3,'play',[c.hands[3][0]['id']])
            g.action(0,'auto',[card['id'] for card in c.hands[0][:len(reply)]])
            self.assertEqual(c.last['special'],kind)
            self.assertEqual(c.resources[3]['suits'],['S'])
            self.assertFalse(c.pending)

    def test_suitmark_joker_without_suit_still_offers_a_mark(self):
        g=self.game('suitmark','anchor','anchor','anchor');c=self.table(g,[[(17,'J'),9],[11],[10],[7,10]])
        c.turn=3;g.action(3,'play',[c.hands[3][0]['id']])
        g.action(0,'auto',[c.hands[0][0]['id']])
        self.assertEqual(c.pending[0]['suits'],list('SHCD'))
        g.action(0,'choice',suit='C')
        self.assertEqual(c.resources[3]['suits'],['C'])

    def test_suitmark_choice_is_from_played_suits_and_resolves_immediately(self):
        g=self.game('suitmark','anchor','anchor','anchor');c=self.table(g,[[(8,'S'),(8,'H'),9],[11],[10],[7,7,10]])
        c.turn=3
        g.action(3,'play',[x['id'] for x in c.hands[3][:2]])
        g.action(0,'play',[x['id'] for x in c.hands[0][:2]])
        self.assertEqual(c.pending[0]['kind'],'suitmark')
        with self.assertRaises(RuleError):g.action(0,'choice',suit='D')
        g.action(0,'choice',suit='H');self.assertEqual(c.resources[3]['suits'],['H'])
        c.offer(0,'suitmark','烙印',target=3,suits=['S','H'])
        before=len(c.hands[3]);g.action(0,'choice',suit='S')
        self.assertEqual(c.resources[3]['suits'],[])
        if c.pending: g.action(3,'choice',[c.pending[0]['cards'][0]['id']])
        self.assertEqual(len(c.hands[3]),before-1)

    def test_binding_partners_are_public_but_their_hands_remain_private(self):
        g=self.game('bond');g.core.bonds=[dict(owner=0,seats=[0,1])]
        for viewer in (None,2):
            view=g.view(viewer)['conveyor']
            self.assertEqual(view['actors'][0]['boundTo'],['玩家1'])
            self.assertEqual(view['actors'][1]['boundTo'],['玩家0'])
            self.assertEqual(view['boundHands'],[])

    def test_bound_hand_matches_the_owners_order_and_effective_ranks(self):
        g=self.game('bond','leap','anchor','money')
        c=self.table(g,[[5,8],[(13,'S'),(7,'H'),(7,'C'),(3,'S')],[9],[10]])
        c.bonds=[dict(owner=0,seats=[0,1])]
        other=g.view(1)['hand']
        self.assertEqual(g.view(0)['conveyor']['boundHands'][0]['cards'],other)
        self.assertEqual([card['rank'] for card in other],[7,7,13,3])
        self.assertEqual([card['effective'] for card in other],[10,10,3,3])

    def test_spectators_never_receive_hands_choices_or_zone_cards(self):
        g=self.game('twins');c=g.core
        c.offer(0,'retain','private',cards=[c.pile.pop(0)])
        view=g.view(None)
        self.assertEqual(view['hand'],[]);self.assertIsNone(view['conveyor']['choice'])
        self.assertEqual(view['conveyor']['zone'],[])
        self.assertNotIn('markCards',view['conveyor']['actors'][0]['resources'])

    def test_formless_ignores_suits_repeats_and_allows_two_cards(self):
        g=self.game('formless');c=self.table(g,[[(5,'C'),(5,'D'),9],[(7,'S'),(7,'H'),8],[10],[11]])
        c.turn=1;g.action(1,'play',[x['id'] for x in c.hands[1][:2]]);c.turn=0
        c.hui_used=True
        combo,_=c.validate_play(0,c.hands[0][:2],'hui')
        self.assertEqual(combo['kind'],'回')
        c.hands[0]=c.hands[0][:2]
        self.assertEqual(c.validate_play(0,c.hands[0],'hui')[0]['kind'],'回')

    def test_lifted_small_joker_can_be_played_and_announced(self):
        g=self.game('leap');c=self.table(g,[[(16,'J'),4],[7],[8],[9]])
        g.action(0,'auto',[c.hands[0][0]['id']])
        self.assertEqual(c.last['ranks'],[16])
        self.assertEqual(c.last['value'],30)
        self.assertEqual(c.last['cards'][0]['rank'],16)

    def test_urgent_finish_keeps_intervening_players_in_order(self):
        g=self.game();c=self.table(g,[[15,4],[7],[8],[18]])
        g.action(0,'auto',[c.hands[0][0]['id']])
        g.action(3,'urgent',[x['id'] for x in c.hands[3]],effect='shield')
        self.assertEqual(c.turn,1)
        g.action(1,'pass');g.action(2,'pass')
        self.assertEqual(c.turn,0);self.assertIsNone(c.last)
        g.action(0,'auto',[c.hands[0][0]['id']])

    def test_urgent_finish_after_everyone_else_passed_restores_free_lead(self):
        g=self.game();c=self.table(g,[[15,4],[7],[8],[18]])
        g.action(0,'auto',[c.hands[0][0]['id']]);g.action(1,'pass');g.action(2,'pass')
        g.action(3,'urgent',[x['id'] for x in c.hands[3]],effect='shield')
        self.assertEqual(c.turn,0);self.assertIsNone(c.last)
        g.action(0,'auto',[c.hands[0][0]['id']])

    def test_spade_ace_cannot_be_used_as_urgent_with_chosen_effect(self):
        from game_ai import urgent_moves
        g=self.game();c=self.table(g,[[(14,'S'),4],[7],[8],[9]])
        card_id=c.hands[0][0]['id']
        for action in ('auto','urgent'):
            with self.assertRaises(RuleError):
                g.action(0,action,[card_id],wildcard={card_id:18},effect='shield')
        self.assertEqual(c.resources[0]['shield'],0)
        self.assertEqual(list(urgent_moves(c,0,True)),[])
        self.assertEqual(c.hands[0][0]['id'],card_id)

    def test_filtering_also_applies_to_gifts_and_rotation(self):
        g=self.game('gift','clean');c=self.table(g,[[4,9],[7],[8],[10]])
        g.action(0,'skill',[c.hands[0][0]['id']],target=1)
        g.action(0,'choice',[c.hands[0][0]['id']])
        self.assertTrue(any(x['rank']==4 for x in c.hands[1]))
        self.assertEqual(len(c.hands[1]),2)

    def test_spent_resource_can_finish_and_advances_turn(self):
        g=self.game('ascend');c=self.table(g,[[15],[7],[8],[9]])
        g.action(0,'skill',[c.hands[0][0]['id']])
        self.assertIn(0,g.finished);self.assertNotEqual(c.turn,0)

    def test_finish_returns_suspended_reveal_cards(self):
        g=self.game('stars');c=self.table(g,[[4],[7],[8],[9]])
        c.play_number=1;c.enter_turn();g.action(0,'choice',value=4);before=len(c.pile)+len(c.pending[0]['cards'])
        c.hands[0]=[];c.finish(0)
        self.assertEqual(len(c.pile),before);self.assertEqual(c.pending,[])

    def test_priority_play_consumes_one_shield_turn(self):
        g=self.game('balance','anchor','money','stars');c=self.table(g,[[7,8],[9,10],[7,7,11],[12,13]])
        c.resources[2]['shield']=3
        g.action(0,'play',[c.hands[0][0]['id']])
        g.action(2,'cross',[card['id'] for card in c.hands[2][:2]])
        self.assertEqual(len(c.hands[2]),1)
        self.assertEqual(c.resources[2]['shield'],2)
        self.conservation(g)

    def test_opening_lead_does_not_trigger_shadow_or_other_lead_skills(self):
        for skill in ('shadow', 'stars', 'duel'):
            with self.subTest(skill=skill):
                c = self.table(self.game(skill,'money','money','money'), [[4,5],[7],[8],[9]])
                c.settle()
                self.assertEqual([q['kind'] for q in c.pending], ['star-count'] if skill=='stars' else [])
                self.assertFalse(any(r['ban'] or r['skillBan'] for r in c.resources))
                self.assertFalse(any('自由牌权' in line for line in c.log))

    def test_off_turn_press_and_hook_draw_for_every_other_active_actor(self):
        for kind, starter, actor_cards, actor in (
            ('press', [6,6], [15,9], 2),
            ('hook', [6], [6,9], 3),
            ('dead', [6,6], [6,6,6,9], 2),
        ):
            with self.subTest(kind=kind):
                hands = [starter+[8], [6,6,14], [12,13], [10,11]]
                hands[actor] = actor_cards
                g = self.game(*['anchor']*4)
                c = self.table(g,hands)
                g.action(0,'play',[card['id'] for card in c.hands[0][:len(starter)]])
                if kind == 'press':
                    g.action(1,'dot',[c.hands[1][0]['id']])
                    with self.assertRaises(RuleError):
                        c.validate_play(2,[dict(id=str(i),rank=9,suit='H') for i in range(4)],'play')
                if kind == 'hook':
                    g.action(1,'cross',[card['id'] for card in c.hands[1][:2]])
                before = [r['turns'] for r in c.resources]
                g.action(actor,kind,[card['id'] for card in c.hands[actor][:-1]])
                self.assertEqual(c.turn,actor)
                self.assertIsNone(c.last)
                self.assertEqual(c.seat_plays[actor]['special'],kind)
                self.assertEqual([r['turns'] for r in c.resources],[n+1 for n in before])
                self.conservation(g)

    def test_finishing_with_press_keeps_the_play_and_deals_to_survivors(self):
        g = self.game(*['anchor']*4)
        c = self.table(g,[[6,6,8],[6,13],[15],[10]])
        g.action(0,'play',[card['id'] for card in c.hands[0][:2]])
        g.action(1,'dot',[c.hands[1][0]['id']])
        before = len(c.pile)
        g.action(2,'press',[c.hands[2][0]['id']])
        self.assertEqual(c.finished,[2])
        self.assertEqual(c.seat_plays[2]['kind'],'压')
        self.assertEqual(len(c.pile),before-3)
        self.assertEqual(c.turn,3)
        self.conservation(g)

    def test_hook_keeps_recross_window_and_only_draws_full_ring_on_closure(self):
        g = self.game(*['anchor']*4)
        c = self.table(g,[[6,6,6,8],[6,6,12],[6,9],[11]])
        c.interactive = True
        g.action(0,'play',[c.hands[0][0]['id']])
        g.action(1,'auto',[card['id'] for card in c.hands[1][:2]])
        g.action(2,'auto',[c.hands[2][0]['id']])
        self.assertIn(0,c.priority['bots'])
        self.assertEqual(c.seat_plays[2]['kind'],'勾')
        g.action(0,'priority-decline')
        self.assertIsNone(c.last)
        self.assertEqual([r['turns'] for r in c.resources],[4,4,3,3])
        self.conservation(g)

    def test_original_spade_a_only_and_all_aces_are_natural(self):
        g = self.game('leap','wild','anchor','anchor')
        c = self.table(g,[[(12,'S'),(14,'S'),7],[(14,'H'),(14,'C'),9],[8],[9]])
        a, b, seven = [card['id'] for card in c.hands[0]]
        with self.assertRaises(RuleError):
            g.preview_play(0,[a,seven],{a:9})
        self.assertEqual(g.preview_play(0,[b,seven],{b:10}),'对子')
        c.turn = 1
        ids = [card['id'] for card in c.hands[1][:2]]
        self.assertEqual(g.preview_play(1,ids),'对子')
        with self.assertRaises(RuleError):
            g.preview_play(1,ids,{card_id:9 for card_id in ids})

    def test_only_active_wild_can_pair_spade_ace_with_joker(self):
        for skill, banned in [('balance',0), ('wild',1), ('wild',0)]:
            for joker in (16,17):
                with self.subTest(skill=skill,banned=banned,joker=joker):
                    g=self.game(skill,'anchor','anchor','anchor')
                    c=self.table(g,[[(14,'S'),(joker,'J')],[7],[8],[9]])
                    c.resources[0]['skillBan']=banned
                    ids=[card['id'] for card in c.hands[0]]
                    declaration={ids[0]:joker}
                    if skill=='wild' and not banned:
                        self.assertEqual(g.preview_play(0,ids,declaration),'王炸')
                        self.assertEqual(g.preview_play(0,ids),'王炸')
                    else:
                        for wildcard in (None,declaration):
                            with self.assertRaises(RuleError):g.preview_play(0,ids,wildcard)
                        self.assertFalse(any(m['label']=='王炸' for m in c.candidates(0)))

    def test_wild_requires_natural_anchor(self):
        g=self.game('wild')
        c=self.table(g,[[13,14,9,17],[8],[9],[10]])
        k,a,n,j=[card['id'] for card in c.hands[0]]
        for value in (9,17,dict(rank=13,suit='C')):
            with self.assertRaises(RuleError):
                g.preview_play(0,[k,a],{k:value,a:value})
        self.assertEqual(g.preview_play(0,[k,a],{a:13}),'对子')
        self.assertEqual(g.preview_play(0,[k,a,n],{k:9,a:9}),'三张')
        self.assertEqual(g.preview_play(0,[k,j],{k:17}),'王炸')
        from engine import interpretations
        self.assertEqual({m['value'] for m in interpretations(c.hands[0][:2],'standard',3,all_aces=True)}, {13,14})

    def test_urgent_judgments_return_to_bottom(self):
        for skill in ('show','party','blaze'):
            with self.subTest(skill=skill):
                g=self.game(skill,'anchor','anchor','anchor')
                c=self.table(g,[[7,8],[8],[9],[10]])
                urgent=c.pile[0]
                urgent.update(rank=18,suit='U')
                if skill=='show': c.performance(0)
                elif skill=='party': c.party_lead(0)
                else:
                    c.resources[0]['normalPass']=True
                    c.end_deal(0,played=False)
                self.assertEqual(c.judgment_cards[0][-1]['rank'],18)
                self.assertEqual(c.pile[-1],urgent)
                self.conservation(g)

    def test_redirect_replaces_urgent_only_in_initial_deal(self):
        g=self.game('redirect','anchor','anchor','anchor')
        c=self.table(g,[[7],[8],[9],[10]])
        c.pile[0].update(rank=18,suit='U')
        c.pile[2].update(rank=18,suit='U')
        self.assertNotEqual(c.gain(0,1,initial=True)[0]['rank'],18)
        self.assertEqual(c.pile[-1]['id'],'pile-0')
        self.assertEqual(c.gain(0,1)[0]['rank'],18)
        self.conservation(g)

    def test_ascend_used_twos_never_return_in_rotation(self):
        g=self.game('ascend','anchor','anchor','anchor')
        c=self.table(g,[[15,6],[8],[9],[18,10]])
        used=c.hands[0][0]
        g.action(0,'skill',[used['id']])
        g.action(3,'urgent',[c.hands[3][0]['id']],effect='rotate')
        self.assertIn(used,c.destroyed)
        self.assertNotIn(used,c.pile)
        self.conservation(g)

    def test_duel_anchor_chooses_refill(self):
        g=self.game('duel','anchor','anchor','anchor')
        c=self.table(g,[[17,4],[5,3,15,15,15],[7,8],[9,10]])
        c.play_number=1;c.free_lead()
        g.action(0,'choice',value=True)
        for owner in range(4):g.action(owner,'choice',[c.hands[owner][0]['id']])
        for owner in (1,2,3):
            self.assertEqual(c.pending[0]['maximum'],4)
            g.action(c.pending[0]['seat'],'choice',value=2)
        self.assertEqual(list(map(len,c.hands)),[1,3,3,3])
        self.conservation(g)

    def test_dead_dot_draws_before_automatic_passes_and_then_grants_free_lead(self):
        for rank in (15,3):
            with self.subTest(rank=rank):
                g=self.game('anchor','anchor','anchor','anchor')
                c=self.table(g,[[rank,rank,8],[10,11],[rank,9,10],[11,12]])
                c.interactive=True
                g.action(0,'play',[card['id'] for card in c.hands[0][:2]])
                first_draws=[card['id'] for card in c.pile[:5]]
                before=len(c.log)
                g.action(2,'auto',[c.hands[2][0]['id']])
                self.assertEqual(c.seat_plays[2]['kind'],'死点')
                self.assertEqual([c.hands[s][-1]['id'] for s in (2,1,3,0)],first_draws[:4])
                self.assertEqual(c.log[before+1:],[
                    '玩家2获得1张牌。',
                    '玩家1：不出（自动）。','玩家1获得1张牌。',
                    '玩家3：不出（自动）。','玩家3获得1张牌。',
                    '玩家0：不出（自动）。','玩家0获得1张牌。',
                    '玩家2获得自由牌权。',
                ])
                self.assertEqual(c.turn,2)
                self.assertIsNone(c.priority)
                with self.assertRaises(RuleError): g.action(3,'press',[c.hands[3][0]['id']])
                g.action(2,'play',[c.hands[2][0]['id']])
                self.assertEqual(c.hands[2][-1]['id'],first_draws[4])
                self.conservation(g)

    def test_dead_dot_waits_for_its_draw_choice_before_other_draws(self):
        g=self.game('anchor','anchor','gather','gather')
        c=self.table(g,[[15,15,8],[10,11],[15,9],[11,12]])
        g.action(0,'play',[card['id'] for card in c.hands[0][:2]])
        before=len(c.pile)
        g.action(2,'dot',[c.hands[2][0]['id']])
        self.assertEqual((c.pending[0]['seat'],c.pending[0]['kind']),(2,'deal'))
        self.assertEqual(len(c.pile),before)
        g.action(2,'choice',value=2)
        self.assertEqual((c.pending[0]['seat'],c.pending[0]['kind']),(3,'deal'))
        self.assertEqual(len(c.pile),before-3)
        self.assertNotIn('玩家2获得自由牌权。',c.log)
        g.action(3,'choice',value=2)
        self.assertEqual(len(c.pile),before-6)
        self.assertEqual(c.log[-1],'玩家2获得自由牌权。')
        self.conservation(g)

    def test_next_round_bonus_deals_and_keeps_one_extra_for_first_and_next(self):
        players=[dict(id=i,name=str(i),bot=True,skill=k) for i,k in enumerate(['balance','anchor','leap','stars'])]
        g=ConveyorGame('conveyor',players,{},previous={'first':1,'main':4,'scores':[0,1]})
        self.assertEqual(g.core.deal_counts,[20,8,10,9])
        self.assertEqual(g.core.keep_counts,[7,6,8,6])
        for owner in range(4):
            actor=g.actor(owner)
            g.action(owner,'keep',[card['id'] for card in g.core.hands[actor][:g.core.keep_counts[actor]]])
        self.assertEqual(g.phase,'play')
        self.assertIn('选牌完成。',g.log)

    def test_all_ten_suit_pairs_resolve_and_clear(self):
        for pair in itertools.combinations_with_replacement('SHCD',2):
            with self.subTest(pair=pair):
                g=self.game();c=self.table(g,[[4,5,6,7,8],[9],[10],[11]])
                c.resources[0]['suits']=[pair[0]];c.offer(1,'suitmark','烙印',target=0,suits=[pair[1]])
                g.action(1,'choice',suit=pair[1])
                self.assertEqual(c.resources[0]['suits'],[])
                while c.pending and c.phase!='over':
                    q=c.pending[0];owner=c.owners[q['seat']]
                    move=g.bot_action(owner);self.assertIsNotNone(move);g.action(owner,**move)

    def test_invalid_choice_rolls_back_everything(self):
        g=self.game('stars');c=self.table(g,[[4],[7],[8],[9]])
        c.play_number=1;c.free_lead();before=copy.deepcopy(c.__dict__)
        with self.assertRaises(RuleError):g.action(0,'choice',['invalid'])
        self.assertEqual(g.core.pile,before['pile']);self.assertEqual(g.core.pending,before['pending'])

    def test_buy_multiple_cards_by_value(self):
        g=self.game('balance','money');c=self.table(g,[[4,4,4,4,8],[7],[9],[10]])
        c.resources[1]['money']=8
        ids=[x['id'] for x in c.hands[0][:4]]
        g.action(0,'auto',ids)
        with self.assertRaises(RuleError):g.action(1,'choice',ids)
        g.action(1,'choice',ids[:2])
        self.assertEqual(c.resources[1]['money'],0)
        self.assertEqual(len(c.hands[1]),3)
        self.conservation(g)

    def test_physical_conservation_through_bot_actions(self):
        random.seed(24)
        g=self.game('reflux','money','twins','stars');self.conservation(g)
        for _ in range(65):
            for owner in range(4):
                move=g.bot_action(owner)
                if move:
                    g.action(owner,**move);self.conservation(g);break
            else:self.fail('bots stalled')
            if g.phase=='over':break

    def test_normal_candidates_never_include_urgent_cards(self):
        g=self.game('gift','bond','debt','formless')
        c=self.table(g,[[7,8],[18,7,8,9,10,11,12],[7,8],[7,8]])
        c.turn=1
        for move in c.candidates(1):
            chosen=c.select(1,move['ids'])
            self.assertFalse(any(card['rank']==18 for card in chosen))
        move=g.bot_action(1)
        self.assertEqual(move['action'],'urgent')
        self.assertIn(move['effect'],('ban','discard'))
        g.action(1,**move)

    def test_first_two_empty_hands_refill_once_third_can_finish(self):
        for turns in (0,1,2):
            g=self.game();c=self.table(g,[[7],[8,9],[10,11],[12,13]])
            c.resources[0]['turns']=turns
            before=len(c.pile)
            g.action(0,'auto',[c.hands[0][0]['id']])
            if turns<2:
                self.assertNotIn(0,c.finished);self.assertEqual(len(c.hands[0]),1)
                self.assertEqual(len(c.pile),before-1)
            else:self.assertIn(0,c.finished)

    def test_twins_keep_nine_assigns_remaining_nine_to_second(self):
        g=self.game('twins','anchor','leap','stars');c=g.core
        ids=[x['id'] for x in c.hands[0][:9]];other=[x['id'] for x in c.hands[0][9:]]
        g.action(0,'keep',ids)
        self.assertEqual([x['id'] for x in c.hands[0]],ids)
        self.assertEqual([x['id'] for x in c.hands[1]],other)
        self.assertFalse(any(q['kind']=='split' for q in c.pending))

    def test_special_interrupt_deals_to_skipped_actor(self):
        g=self.game('balance','anchor','money','stars');c=self.table(g,[[7,8],[9,10],[7,11],[11,12]])
        g.action(0,'auto',[c.hands[0][0]['id']]);before=len(c.hands[1])
        # Actor 2 interrupts actor 1 with a cross.
        c.hands[2][1]['rank']=7
        turns=c.resources[2]['turns']
        g.action(2,'auto',[x['id'] for x in c.hands[2] if x['rank']==7])
        self.assertEqual(len(c.hands[1]),before+1)
        self.assertEqual(c.resources[2]['turns'],turns+1)

    def test_priority_cannot_rewind_a_newer_play(self):
        g=self.game('balance','anchor','money','stars')
        c=self.table(g,[[5,8],[6,10],[7],[5,5,9]])
        for player in g.players: player['bot']=False
        c.interactive=True
        g.action(0,'play',[c.hands[0][0]['id']])
        g.action(1,'play',[c.hands[1][0]['id']])
        with self.assertRaises(RuleError):
            g.action(3,'auto',[card['id'] for card in c.hands[3][:2]])
        view=json.loads(json.dumps(g.view(3)))
        self.assertIsNone(view['response'])
        self.assertNotIn('negotiation',view)
        self.assertEqual(view['lastSeat'],1)

    def test_three_group_airplane_hint_with_effective_ranks(self):
        g=self.game('leap','balance','anchor','money')
        c=self.table(g,[[6]*3+[7]*3+[8]*3+[10,11,15,12],[5]*3+[6]*3+[7]*3+[10,11,12,13],[10],[9]])
        c.turn=1;g.action(1,'play',[card['id'] for card in c.hands[1][:-1]])
        for seat in (2,3): g.action(seat,'pass')
        self.assertEqual(c.turn,0)
        move=next(m for m in g.candidates(0) if m['label']=='飞机带单' and m['n']==12)
        g.action(0,'auto',move['ids'])
        self.assertEqual(c.last['value'],11)

    def test_newly_drawn_card_can_dot_on_own_turn_after_priority_window(self):
        g=self.game('balance','balance','money','anchor');c=self.table(g,[[3,3,8],[9],[10],[11]])
        g.action(0,'play',[card['id'] for card in c.hands[0][:2]])
        self.assertFalse(any(move['action']=='dot' for move in g.candidates(3)))
        c.pile[0]['rank']=3
        drawn=c.gain(3,1)[0]
        g.action(1,'pass');g.action(2,'pass')
        self.assertEqual(c.turn,3)
        self.assertIsNone(c.priority)
        self.assertTrue(any(move['action']=='dot' for move in g.candidates(3)))
        g.action(3,'auto',[drawn['id']])
        self.assertEqual(c.seat_plays[3]['kind'],'死点')
        self.assertEqual(c.turn,3)

    def test_empty_pile_early_empty_turn_advances_without_stalling(self):
        g=self.game();c=self.table(g,[[],[7,8],[9,10],[11,12]])
        c.pile=[];c.resources[0]['turns']=0
        c.enter_turn()
        self.assertEqual(c.resources[0]['turns'],1)
        self.assertNotIn(0,c.finished)
        self.assertEqual(c.turn,1)
        c.turn=0;c.start_turn=None;c.enter_turn()
        self.assertEqual(c.resources[0]['turns'],2)
        c.turn=0;c.start_turn=None;c.enter_turn()
        self.assertIn(0,c.finished)

    def test_brawl_stacking_draw_order_and_secondary_action(self):
        groups=[['leap','equilibrium','coerce'],['mutation','extra','balance'],
                ['extra','mutation','balance'],['balance','seven','double']]
        players=[dict(id=i,name=str(i),skill=keys[0],skillSet=keys) for i,keys in enumerate(groups)]
        g=ConveyorGame('conveyor',players,{'skillCount':3},interactive=False)
        c=self.table(g,[[4],[6,7],[8],[10]])
        self.assertEqual(c.effective_rank(0,4),10)
        with self.assertRaises(RuleError):g.action(0,'skill',skillKey='show')
        c.resources[0]['coerce']=3
        g.action(0,'skill',skillKey='coerce')
        self.assertEqual(c.resources[0]['coerce'],2)
        c.end_deal(1)
        self.assertTrue(c.hands[1][-1].get('deepBlue'))
        c.end_deal(2,responded=True)
        self.assertEqual(c.pending[0]['kind'],'harvest')

    def test_brawl_pressure_uses_effective_rank_for_ai(self):
        players=[dict(id=i,name=str(i),skill='ascend',skillSet=['ascend','pressure']) for i in range(4)]
        g=ConveyorGame('conveyor',players,{'skillCount':2},interactive=False)
        c=self.table(g,[[15,8],[6,7],[8],[10]])
        self.assertIsNone(c.bot_skill_action(0,'pressure',c.hands[0],[]))
        c.resources[0]['boost']=1
        self.assertTrue(c.bot_skill_action(0,'pressure',c.hands[0],[]))

    def test_brawl_twins_trim_before_split(self):
        players=[dict(id=i,name=str(i),skill='balance',skillSet=['balance','twins']) for i in range(4)]
        g=ConveyorGame('conveyor',players,{'skillCount':2},interactive=False)
        c=g.core
        self.assertEqual(len(c.hands[0]),20)
        for n in (18,9):
            self.assertEqual(g.view(0)['conveyor']['keep'],n)
            g.action(0,'keep',[card['id'] for card in c.hands[0][:n]])
        self.assertEqual([len(h) for h in c.hands[:2]],[9,9])

    def test_bot_holds_urgent_until_threat_or_finish(self):
        g=self.game('money','balance','anchor','balance')
        c=self.table(g,[[18,5,5,7,9],[6,7,8,9],[4],[5,6,7]])
        for uses in (0,3):
            c.urgent_uses=uses
            self.assertNotEqual(g.bot_action(0)['action'],'urgent')
        c.urgent_uses=0
        c.hands[3].pop()
        move=g.bot_action(0)
        self.assertEqual((move['effect'],move['target']),('ban',3))
        c.hands[0]=c.hands[0][:3]
        c.resources[0].update(turns=3,turnStart=3)
        move=g.bot_action(0)
        self.assertEqual((move['effect'],len(move['ids'])),('discard',3))
        g.action(0,**move)
        self.assertIn(0,c.finished)

    def test_bot_with_two_urgent_cards_discards_only_ordinary_card(self):
        g=self.game();c=self.table(g,[[18,7,18],[8,9],[10,11],[12,13]])
        move=g.bot_action(0)
        self.assertEqual(move['effect'],'discard')
        self.assertEqual(len([x for x in c.select(0,move['ids']) if x['rank']==18]),1)
        g.action(0,**move)


if __name__=='__main__':unittest.main()
