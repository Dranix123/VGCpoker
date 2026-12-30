import unittest
import itertools
from collections import Counter
from unittest.mock import patch
from engine import Game, MODES, RuleError, classify, deck, interpretations


def cards(ranks, suit='H', prefix='c'):
    return [{'id': prefix + str(i), 'rank': r, 'suit': suit} for i, r in enumerate(ranks)]


def table(mode='standard', options=None):
    g = Game(mode, [{'name': str(i)} for i in range(MODES[mode])], options)
    g.phase = 'play'
    g.hands = [cards([6, 7, 8, 9, 10], prefix=str(i)) for i in range(MODES[mode])]
    return g


class Rules(unittest.TestCase):
    def test_alternate_dot_press(self):
        for rank,press in itertools.product((13,14),(15,16,17,3)):
            g=table(options={'_alternate':True})
            g.main=3
            g.hands[0]=cards([rank,rank,8],prefix='a')
            g.hands[1]=cards([rank,8],prefix='b')
            g.hands[2]=cards([press,8])
            g.action(0,'auto',['a0','a1'])
            g.action(1,'auto',['b0'])
            self.assertEqual(g.last['special'],'dot')
            g.action(2,'auto',['c0'])
            self.assertEqual(g.last['special'],'press')

    def test_table_history_ten_rounds(self):
        g=table()
        for i in range(12):
            g.play_number=i+1
            g.announce_free_lead(0)
            for j in range(8):g.announce(f'round {i} entry {j}')
        self.assertNotIn('round 1 entry 7',g.log)
        self.assertIn('round 2 entry 0',g.log)
        self.assertIn('round 11 entry 7',g.log)

    def test_alternate_pattern_is_limited_to_selected_game(self):
        g=table(options={'_alternate':True,'advancedHui':True})
        g.hands[0]=cards([6,6,6,8,8,9],prefix='a')
        self.assertEqual(g.pattern,(6,8))
        combo=g.validate_play(0,g.hands[0][:5])[0]
        self.assertEqual((combo['kind'],combo['power']),('4A4',105))
        self.assertEqual(g.validate_play(0,cards([4,4,4,14,14]))[0]['power'],0)
        self.assertTrue(any(m['power']==105 and set(m['ids'])=={'a'+str(i) for i in range(5)} for m in g.candidates(0)))
        g.action(0,'auto',['a'+str(i) for i in range(5)]);self.assertEqual(g.last['power'],105)
        self.assertNotIn('_alternate',g.view(0)['options'])
        normal=table();self.assertEqual(normal.validate_play(0,cards([6,6,6,8,8]))[0]['power'],0)
        self.assertEqual(normal.validate_play(0,cards([4,4,4,14,14]))[0]['power'],105)

    def test_alternate_pattern_wildcards_and_core_ranking(self):
        g=table(options={'_alternate':True,'advancedHui':True})
        chosen=cards([6,6,8,8],prefix='a')+cards([14],'S','w')
        g.hands[0]=chosen+cards([10],prefix='z')
        self.assertEqual(g.validate_play(0,chosen,wildcard=6)[0]['power'],105)
        self.assertTrue(any(m['power']==105 and set(m['ids'])=={c['id'] for c in chosen} for m in g.candidates(0)))
        self.assertEqual(g.validate_play(0,cards([6]*5+[8]*2))[0]['power'],105)
        self.assertEqual(g.validate_play(0,cards([6]*4+[8]*3))[0]['power'],107)
        g.hands[0]=cards([8,8,10],'H','a');g.hands[1]=cards([5,5,9],'H','b')
        g.action(0,'play',['a0','a1']);g.action(1,'hui',['b0','b1']);self.assertEqual(g.last['special'],'hui')

    def test_next_deal_extra_cards_go_to_first_finisher_and_next_seat(self):
        for mode in ('basic', 'standard'):
            for first in range(4):
                g = Game(mode, [{'name': str(i)} for i in range(4)], previous={'first': first})
                minimum = len(g.cards) // 4
                expected = [minimum] * 4
                expected[first] += 1
                expected[(first + 1) % 4] += 1
                self.assertEqual(g.initial_counts, expected)
                self.assertEqual(sum(g.initial_counts), len(g.cards))
        self.assertEqual(Game('basic', [{'name': str(i)} for i in range(4)]).initial_counts, [14,14,13,13])

    def test_4a4a4_level_counts_only_complete_core(self):
        for mode in ('standard','trio'):
            core=classify([4]*3+[14]*2,mode)
            for extra in (1,2,5):
                combo=classify([4]*(3+extra)+[14]*2,mode)
                self.assertEqual((combo['power'],combo['value']),(core['power'],core['value']))
            self.assertGreater(classify([4]*4+[14]*3,mode)['power'],core['power'])
            self.assertIsNone(classify([4]*2+[14]*2,mode))
            g=table(mode);g.hands[0]=cards([4]*3+[14]*2+[8],prefix='a');g.hands[1]=cards([4]*5+[14]*2+[9],prefix='d')
            g.action(0,'auto',['a'+str(i) for i in range(5)])
            with self.assertRaises(RuleError):g.action(1,'auto',['d'+str(i) for i in range(7)])

    def test_main_rank_participates_in_sequences(self):
        for mode in ('basic','standard','trio'):
            for ranks,kind in (([3,4,5,6,7],'顺子'),([3,3,4,4,5,5],'连对'),([3]*3+[4]*3,'飞机')):
                self.assertEqual(classify(ranks,mode,3)['kind'],kind)
                g=table(mode);g.hands[0]=cards(ranks+[12],prefix='a')
                ids=[c['id'] for c in g.hands[0][:-1]]
                self.assertTrue(any(set(m['ids'])==set(ids) for m in g.candidates(0)))
                g.action(0,'auto',ids);self.assertEqual(g.last['kind'],kind)

    def test_tribute_is_opt_in_and_disabled_for_alternate_rooms(self):
        players=[{'name':str(i)} for i in range(4)]
        previous={'first':0,'main':5,'scores':[2,0],'captured':[1,3]}
        for mode in ('basic','standard'):
            for options in ({},{'tribute':False},{'tribute':True,'_alternate':True}):
                g=Game(mode,players,options=options,previous=previous)
                self.assertEqual(g.phase,'setup');self.assertIsNone(g.tribute)
                self.assertEqual([len(h) for h in g.hands],g.initial_counts)

    def test_tribute_single_and_double_before_setup(self):
        for mode in ('basic','standard'):
            for caught in ([1],[1,3]):
                g=Game(mode,[{'name':str(i)} for i in range(4)],options={'tribute':True},previous={'first':0,'main':5,'scores':[2,0],'captured':caught})
                self.assertEqual(g.phase,'tribute')
                with self.assertRaises(RuleError):g.action(0,'confirm')
                for offer in g.tribute['offers']:
                    donor=offer['donor'];maximum=max([offer['card']]+[c for c in g.hands[donor] if c['rank']!=18],key=lambda c: (15.5 if c['rank']==5 else c['rank']))
                    self.assertEqual(offer['card']['rank'],maximum['rank'])
                    self.assertNotEqual(offer['card']['rank'],18)
                if len(caught)==2:
                    g.action(2,'tribute-pick',target=3)
                    with self.assertRaises(RuleError):g.action(0,'tribute-pick',target=3)
                    g.action(0,'tribute-pick',target=1)
                offers=list(g.tribute['offers'])
                for offer in offers:
                    recipient=offer['recipient'];donor=offer['donor'];card=g.hands[recipient][0]
                    with self.assertRaises(RuleError):g.action(donor,'tribute-return',[card['id']])
                    g.action(recipient,'tribute-return',[card['id']])
                    self.assertIn(card,g.hands[donor])
                self.assertEqual(g.phase,'setup');self.assertIsNone(g.tribute)
                self.assertEqual([len(h) for h in g.hands],g.initial_counts)

    def test_capture_persists_and_ai_completes_tribute(self):
        for order,captured in (((0,2,1,3),[1,3]),((0,3,2,1),[1]),((0,1,3,2),[])):
            g=table()
            for seat in order:
                g.hands[seat]=[];g.finish(seat)
                if g.phase=='over':break
            self.assertEqual(g.captured,captured)
            following=Game('standard',[{'name':str(i),'bot':True} for i in range(4)],options={'tribute':True},previous={'first':0,'main':g.next_main,'scores':g.scores,'captured':captured})
            for _ in range(5):
                if following.phase!='tribute':break
                for seat in range(4):
                    move=following.bot_action(seat)
                    if move:following.action(seat,**move);break
            self.assertEqual(following.phase,'setup')

    def test_grade_caps_at_ace_then_completes_round(self):
        g=table();g.main=13;g.scores=[10,0]
        g.hands[0]=[];g.finish(0);g.hands[2]=[];g.finish(2)
        self.assertEqual(g.scores,[11,0]);self.assertEqual(g.next_main,14);self.assertFalse(g.round_complete)
        following=Game('standard',g.players,previous={'first':0,'main':14,'scores':g.scores})
        following.phase='play';following.hands[0]=[];following.finish(0);following.hands[2]=[];following.finish(2)
        self.assertTrue(following.round_complete);self.assertEqual(following.next_main,3)

    def test_landlord_keeps_two_play_exit_after_bomb(self):
        g=table('landlord');g.landlord=0;g.hands[0]=cards([12]*4+[3,4,5,6,7,8,8,9,9,10,10],prefix='a')
        g.action(0,'play',['a0','a1','a2','a3'])
        g.action(1,'pass');g.action(2,'pass')
        first=g.bot_action(0);self.assertIn(first['label'],('顺子','连对'))
        g.action(0,**first);g.action(1,'pass');g.action(2,'pass')
        second=g.bot_action(0);g.action(0,**second)
        self.assertEqual(g.phase,'over');self.assertEqual(g.winner,[0])

    def test_basic_short_sequences_and_hints(self):
        for ranks,kind in (([6,7,8],'顺子'),([6,6,7,7],'连对')):
            self.assertEqual(classify(ranks,'basic')['kind'],kind)
            for mode in ('standard','trio','landlord'):self.assertIsNone(classify(ranks,mode))
            g=table('basic');g.hands[0]=cards(ranks+[12],prefix='a')
            ids=[c['id'] for c in g.hands[0][:-1]]
            self.assertTrue(any(set(m['ids'])==set(ids) for m in g.candidates(0)))
            g.action(0,'auto',ids);self.assertEqual(g.last['kind'],kind)
            g=table('basic');g.hands[0]=cards(ranks,prefix='a')
            self.assertEqual(set(g.bot_action(0)['ids']),set(ids))
        for ranks in ([6,7],[6,6],[14,15,16],[6,6,8,8]):
            combo=classify(ranks,'basic')
            self.assertTrue(combo is None or combo['kind'] not in ('顺子','连对'))

    def test_initial_hand_counts_survive_play_for_music_threshold(self):
        g=Game('standard',[{'name':str(i)} for i in range(4)])
        counts=[len(hand) for hand in g.hands]
        g.hands[0]=g.hands[0][:3]
        self.assertEqual(g.view(0)['initialCounts'],counts)
        g=Game('landlord',[{'name':str(i)} for i in range(3)])
        g.action(0,'bid',value=3)
        self.assertEqual(g.view(0)['initialCounts'],[20,17,17])

    def test_auto_recognizes_normal_and_special_plays(self):
        for mode in ('basic','standard'):
            g=table(mode);g.hands[0]=cards([5,8],prefix='a');g.hands[1]=cards([5,5,9],prefix='d');g.hands[3]=cards([5,10],prefix='b')
            g.action(0,'auto',['a0']);self.assertEqual(g.last['special'],'play')
            g.action(1,'auto',['d0','d1']);self.assertEqual(g.last['special'],'cross')
            g.action(3,'auto',['b0']);self.assertEqual(g.last['special'],'hook')
        g=table(options={'advancedDead':True});g.hands[0]=cards([7,7,9],prefix='a');g.hands[1]=cards([7,10],prefix='d');g.hands[3]=cards([7]*3+[10],prefix='b');g.hands[2]=cards([7]*4+[10],prefix='c')
        g.action(0,'auto',['a0','a1'])
        g.action(3,'auto',['b0','b1','b2']);self.assertEqual(g.last['special'],'dead')
        g.action(2,'auto',['c0','c1','c2','c3']);self.assertEqual(g.last['special'],'dead4')
        g=table();g.hands[0]=cards([7,7,9],prefix='a');g.hands[1]=cards([7,10],prefix='d');g.hands[2]=cards([15,9],prefix='c')
        g.action(0,'auto',['a0','a1']);g.action(1,'auto',['d0']);g.action(2,'auto',['c0']);self.assertEqual(g.last['special'],'press')
        g=table();g.action(0,'auto',['01']);g.action(1,'auto',['12']);self.assertEqual(g.last['special'],'play')
        g=table();g.action(0,'auto',['01']);g.action(1,'auto',['10']);self.assertEqual(g.last['special'],'hui')
        g=table();g.hands[0]=cards([18,6,9],prefix='a');g.action(0,'auto',['a0','a1'],target=3)
        self.assertEqual(g.turn,0);self.assertIsNone(g.last);self.assertTrue(any(c['id']=='a1' for c in g.hands[3]))
        g=table('landlord');g.action(0,'auto',['00']);self.assertEqual(g.last['special'],'play')

    def test_auto_priority_before_any_followup_plays_immediately(self):
        g=table();g.interactive=True;g.hands[0]=cards([5,8],prefix='a');g.hands[3]=cards([5,5,9],prefix='b')
        g.action(0,'auto',['a0']);g.action(3,'auto',['b0','b1'])
        self.assertEqual(g.last['special'],'cross');self.assertEqual(len(g.hands[3]),1)

    def test_previous_priority_selection_can_follow_as_a_normal_bomb(self):
        g=table(options={'advancedDead':True});g.interactive=True;g.turn=1
        g.hands[1]=cards([7,7,8],prefix='d');g.hands[0]=cards([7]*3+[6]*4+[9],prefix='a');g.hands[3]=cards([7]*4+[9],prefix='b')
        g.action(1,'auto',['d0','d1']);g.action(0,'auto',['a0','a1','a2'])
        self.assertEqual(g.last['special'],'dead')
        g.action(0,'auto',['a3','a4','a5','a6'])
        g.action(1,'pass');g.action(2,'pass')
        g.action(3,'auto',['b0','b1','b2','b3'])
        self.assertEqual(g.last['special'],'play')
        self.assertEqual(len(g.hands[0]),1)

    def test_solo_can_choose_normal_single_instead_of_cross(self):
        for mode in ('basic','standard'):
            for cross in (False,True):
                g=table(mode);g.interactive=True;g.turn=3
                for seat in (1,2,3):g.players[seat]['bot']=True
                g.hands[3]=cards([5,9],prefix='b');g.hands[0]=cards([5,5,8],prefix='a')
                g.action(3,'auto',['b0']);self.assertEqual(g.priority['pending'],[0]);self.assertFalse(g.priority_paused())
                with self.assertRaises(RuleError):g.action(0,'auto',['a0','a2'])
                self.assertEqual(g.priority['pending'],[0])
                g.action(0,'auto',['a0','a1'] if cross else ['a2'])
                self.assertEqual(g.last['special'],'cross' if cross else 'play');self.assertEqual(g.last['ranks'],[5,5] if cross else [8])
                self.assertIsNone(g.view(0)['response'])

    def test_rules_ai_weighs_breaking_formations_against_priority_gain(self):
        for mode, lead, original, expected in (
            ('basic', 4, [4,4,7,9,14], '拆顶级组合'),
            ('standard', 5, [5,5,5,5,8,11,13], '拆同点炸弹'),
            ('basic', 5, [5,5,6,7,9,13], '拆顺子'),
            ('basic', 5, [5,5,6,6,9,13], '拆连对'),
        ):
            with self.subTest(mode=mode, lead=lead, expected=expected):
                g = table(mode)
                g.interactive = True
                g.players[3]['bot'] = True
                g.turn = 2
                g.hands[3] = cards(original,prefix='bot')
                g.hands[2] = cards([lead,8,9,11],prefix='leader')
                g.action(2,'play',['leader0'])
                cross = next(m for m in g.priority_moves(3) if m['action']=='cross')
                self.assertIn(expected,g.play_damage(g.visible_hand(3),cross))
                self.assertEqual(g.bot_action(3),{'action':'priority-decline'})
                g.action(3,'priority-decline')
                self.assertNotEqual(g.bot_action(3)['action'],'cross')
        for hand, leader in (([4,4,7,9,14],[4,8]), ([4,4,14,14],[4,8,9,11]),
                             ([4,4,4,4,14],[4,8,9,11])):
            g = table('basic')
            g.interactive = True
            g.players[3]['bot'] = True
            g.turn = 2
            g.hands[3] = cards(hand,prefix='bot')
            g.hands[2] = cards(leader,prefix='leader')
            g.action(2,'play',['leader0'])
            self.assertEqual(g.bot_action(3)['special'],'cross')

    def test_solo_priority_does_not_pause_when_human_is_normal_next(self):
        g=table('basic');g.interactive=True;g.turn=3
        for seat in (1,2,3):g.players[seat]['bot']=True
        g.hands[3]=cards([5,9],prefix='b');g.hands[0]=cards([5,5,8],prefix='a');g.hands[1]=cards([5,5,10],prefix='d')
        g.action(3,'auto',['b0']);self.assertEqual(g.turn,0);self.assertIn(0,g.priority['pending']);self.assertFalse(g.priority_paused())
        self.assertIsNone(g.bot_action(1))
        g.action(0,'pass')
        move=g.bot_action(1);self.assertEqual(move['action'],'priority-play')
        g.action(1,**move);self.assertEqual(g.last['special'],'cross');self.assertEqual(g.turn,2)
        self.assertTrue(g.priority_paused());self.assertIsNone(g.bot_action(2))

    def test_solo_pass_declines_priority_through_normal_controls(self):
        g=table('basic');g.interactive=True
        for seat in (1,2,3):g.players[seat]['bot']=True
        g.hands[0]=cards([5,5,8],prefix='a');g.hands[1]=cards([5,5,9],prefix='d')
        g.action(0,'auto',['a0']);g.action(1,'priority-play',['d0','d1'],special='cross')
        self.assertEqual(g.priority['pending'],[0]);self.assertIsNone(g.bot_action(2))
        g.action(0,'pass');self.assertIsNone(g.priority);self.assertEqual(g.turn,2)
        self.assertEqual(len(g.hands[0]),2)

    def test_multiplayer_priority_expires_after_one_new_play(self):
        for mode in ('basic','standard'):
            def start():
                g=table(mode);g.interactive=True
                g.hands[0]=cards([5,9],prefix='a');g.hands[3]=cards([5,5,10],prefix='b')
                g.hands[1]=cards([6]*4+[9],prefix='d');g.hands[2]=cards([7]*4+[10],prefix='c')
                g.action(0,'auto',['a0']);return g
            g=start();g.action(1,'auto',['d0','d1','d2','d3'])
            self.assertIsNone(g.view(3)['response'])
            with self.assertRaises(RuleError):g.action(3,'auto',['b0','b1'])
            self.assertEqual(g.last_seat,1)
            self.assertEqual(len(g.hands[1]),1)

    def test_multiplayer_decline_does_not_stop_normal_turn(self):
        g=table('basic');g.interactive=True;g.hands[0]=cards([5,8],prefix='a');g.hands[3]=cards([5,5,9],prefix='b')
        g.action(0,'auto',['a0']);self.assertIsNotNone(g.view(3)['response'])
        g.action(3,'pass');self.assertIsNone(g.view(3)['response']);self.assertEqual(g.turn,1)
        g.action(1,'auto',['10']);self.assertEqual(g.last_seat,1)

    def test_basic_opening_spade_three_and_random_fallback(self):
        players=[{'name':str(i),'bot':i!=0} for i in range(4)]
        g=Game('basic',players);self.assertEqual(g.phase,'setup')
        g.hands=[cards([6],prefix=str(i)) for i in range(4)]
        g.hands[2]=cards([3],'S','s')
        self.assertEqual(g.bot_action(2),{'action':'reveal'})
        g.action(2,'reveal')
        g.finish_setup()
        for seat in g.confirmation_seats():g.action(seat,'confirm')
        self.assertEqual(g.turn,2);self.assertEqual(g.phase,'play')
        for chosen in range(4):
            g=Game('basic',players)
            with patch('engine.random.randrange',return_value=chosen) as choose:
                g.finish_setup()
                for seat in g.confirmation_seats():g.action(seat,'confirm')
                choose.assert_called_once_with(4)
            self.assertEqual(g.turn,chosen)
        g=Game('basic',players,previous={'first':3})
        g.finish_setup()
        for seat in g.confirmation_seats():g.action(seat,'confirm')
        self.assertEqual(g.turn,3)
        g=Game('basic',players);g.hands[0]=cards([7]*6,prefix='a')
        with self.assertRaises(RuleError):g.action(0,'promote',rank=7)

    def test_finished_lead_passes_to_opposite_partner(self):
        for mode in ('basic', 'standard'):
            g=table(mode);g.hands[0]=cards([6],prefix='a')
            g.action(0,'play',['a0'])
            for seat in (1,2,3):g.action(seat,'pass')
            self.assertEqual(g.turn,2);self.assertIsNone(g.last)
            self.assertIsNotNone(g.seat_plays[0])
            self.assertTrue(all(g.seat_plays[s]['passed'] for s in (1,2,3)))
            g.action(2,'play',['20'])
        g=table();g.turn=1;g.hands[1]=cards([15,15,9],prefix='d');g.hands[0]=cards([15],prefix='a')
        g.action(1,'play',['d0','d1']);g.action(0,'dot',['a0'])
        self.assertEqual(g.turn,2);self.assertIsNone(g.last);self.assertEqual(g.seat_plays[0]['kind'],'死点')

    def test_bot_bombs_for_bulk_lead_and_preserves_partner(self):
        for tail in ([7,7,7,8,8,8],[7,7,8,8,9,9]):
            for leader in (2,3):
                g=table();g.turn=leader
                g.hands[0]=cards([5]*4+tail,prefix='a')
                g.hands[leader]=cards([15,9,8,7],prefix='d')
                g.action(leader,'play',['d0'])
                g.turn=0
                move=g.bot_action(0)
                if leader==2:self.assertEqual(move['action'],'pass')
                else:self.assertEqual(move.get('label'),'炸弹')

    def test_bot_uses_spade_ace_for_pattern_and_runs(self):
        for ranks,label in [([4,4,14,14],'4A4'),([5,6,8,9],'顺子'),
                            ([5,5,5,6,6],'飞机'),([5,5,6,6,7],'连对')]:
            g=table();g.turn=0
            g.hands[0]=cards(ranks+[14,11],prefix='a')
            for card in g.hands[0]:card['suit']='H'
            g.hands[0][-2]['suit']='S'
            move=g.bot_action(0)
            self.assertEqual(move.get('label'),label)
            self.assertIn(g.hands[0][-2]['id'],move['ids'])
            g.action(0,**move)
            self.assertEqual(g.last['kind'],label)

    def test_standard_memory_tracks_gift_and_printed_wildcard(self):
        g=table();g.turn=0
        g.hands[0]=cards([18,14,8],prefix='a')
        g.hands[0][1]['suit']='S'
        g.action(0,'urgent',['a0','a1'],target=1)
        self.assertEqual(g.public_gifts['a1'],(1,'wild'))
        self.assertEqual(g.unplayed_faces['wild'],2)
        g.turn=1
        g.action(1,'play',['10','a1'],wildcard={'a1':6})
        self.assertNotIn('a1',g.public_gifts)
        self.assertEqual((g.unplayed_faces['wild'],g.unplayed_faces[6]),(1,7))

    def test_standard_gifts_avoid_bombs_without_reading_hidden_faces(self):
        g=table();g.turn=0
        g.hands[0]=cards([4,6,9,9,18],prefix='a')
        for card in g.hands[1][:3]:
            card['rank']=4
            g.public_gifts[card['id']]=(1,4)
        move=g.bot_action(0)
        self.assertEqual(move['action'],'urgent')
        self.assertFalse(move['target']==1 and 'a0' in move['ids'])
        g.hands[3]=cards([6]*5,prefix='other')
        self.assertEqual(g.bot_action(0),move)
        g.hands[1]=cards([16],prefix='joker')
        g.public_gifts={'joker0':(1,16)}
        g.hands[0]=cards([17,6,9,9,18],prefix='a')
        move=g.bot_action(0)
        self.assertEqual((move['action'],move['target']),('urgent',1))
        self.assertIn('a1',move['ids'])

    def test_standard_exhausted_rank_lowers_gift_risk(self):
        g=table();g.turn=0
        g.hands[0]=cards([7,9,18],prefix='a')
        g.hands[3]=cards([7]*7+[8],prefix='d')
        before=g.gift_risks(0,g.hands[0][:2],[1])
        g.turn=3
        g.action(3,'play',['d'+str(i) for i in range(7)])
        after=g.gift_risks(0,g.hands[0][:2],[1])
        self.assertGreater(before[1,7],after[1,7])
        self.assertEqual(after[1,7],0)

    def test_bot_saves_urgent_until_loose_card_or_enemy_close(self):
        g=table();g.turn=0
        g.hands[2]=cards([7],prefix='mate')
        g.hands[0]=cards([6,6,9,9,18],prefix='a')
        self.assertEqual(g.bot_action(0)['action'],'play')
        g.hands[1]=cards([5],prefix='b')
        move=g.bot_action(0)
        self.assertEqual((move['action'],move['target']),('urgent',1))
        g=table();g.turn=0
        g.hands[0]=cards([4,8,8,9,9,18],prefix='a')
        self.assertEqual(set(g.bot_action(0)['ids']),{'a0','a5'})
        g.hands[0]=cards([6,18],prefix='a')
        self.assertEqual(g.bot_action(0)['action'],'urgent')

    def test_bot_reserves_cards_for_urgent_gifts(self):
        g=table();g.interactive=True
        for p in g.players:p['bot']=True
        g.turn=2;g.hands[2]=cards([5,9],prefix='c');g.hands[3]=cards([5,5,8],prefix='d');g.hands[0]=cards([5,18,18],prefix='a')
        g.action(2,'play',['c0']);g.action(3,'priority-play',['d0','d1'],special='cross')
        self.assertEqual(g.bot_action(0),{'action':'priority-decline'})
        g=table();g.hands[0]=cards([6,7,18,18,18],prefix='a')
        move=g.bot_action(0);self.assertEqual(move['action'],'urgent');g.action(0,**move)
        self.assertEqual(sum(c['rank']!=18 for c in g.hands[0]),1)

    def test_basic_rejects_three_with_single_but_standard_allows_it(self):
        self.assertIsNone(classify([6,6,6,8],'basic'))
        self.assertEqual(classify([6,6,6,8],'standard')['kind'],'三带一')
        g=table('basic');g.hands[0]=cards([6,6,6,8,9],prefix='a')
        with self.assertRaises(RuleError):g.action(0,'auto',['a0','a1','a2','a3'])
        self.assertFalse(any(set(m['ids'])=={'a0','a1','a2','a3'} for m in g.candidates(0)))
        g=table();g.hands[0]=cards([6,6,6,8,9],prefix='a')
        g.action(0,'auto',['a0','a1','a2','a3']);self.assertEqual(g.last['kind'],'三带一')

    def test_custom_carried_units(self):
        for mode in ('standard', 'trio'):
            for size in range(3, 11):
                for count in range(1, size - 1):
                    for unit in (1, 2):
                        ranks = [6] * size + [r for r in range(7, 7 + count) for _ in range(unit)]
                        combo = classify(ranks, mode)
                        self.assertIsNotNone(combo, (mode, size, count, unit))
                        self.assertEqual(combo['power'], 0)
                        self.assertEqual(combo['value'], 6)
            self.assertIsNone(classify([6]*4 + [8,8,9], mode))
            self.assertIsNone(classify([6]*5 + [8,8,9,10], mode))
            self.assertIsNone(classify([6]*4 + [8,9,10], mode))
        self.assertIsNone(classify([6]*4 + [8], 'landlord'))
        self.assertIsNone(classify([6]*5 + [8,9], 'landlord'))

    def test_basic_rejects_all_carried_cards(self):
        for ranks in ([6,6,6,8], [6,6,6,8,8], [6]*4+[8,9], [6]*4+[8,8,9,9], [6]*3+[7]*3+[9,10], [6]*3+[7]*3+[9,9,10,10]):
            self.assertIsNone(classify(ranks, 'basic'), ranks)
            g=table('basic');g.hands[0]=cards(ranks+[12],prefix='a')
            ids=[c['id'] for c in g.hands[0][:-1]]
            with self.assertRaises(RuleError):g.action(0,'auto',ids)
            self.assertFalse(any(set(m['ids'])==set(ids) for m in g.candidates(0)))
        self.assertIsNotNone(classify([4,4,14], 'basic'))
        self.assertEqual(classify([6]*3+[7]*3, 'basic')['kind'], '飞机')

    def test_carried_shapes_and_candidates(self):
        for ranks, label in (([6]*3+[8], '三带一'), ([6]*3+[8,8], '三带一对'), ([6]*4+[8,9], '四带二'), ([6]*4+[8,8,9,9], '四带两对')):
            self.assertEqual(classify(ranks,'standard')['kind'],label)
        g=table();g.hands[0]=cards([6]*5+[8,8,9,9,10,10,12],prefix='a')
        moves=g.candidates(0)
        for kind in ('五带一', '五带二', '五带三', '五带一对', '五带两对', '五带三对'):
            self.assertTrue(any(m['label']==kind for m in moves),kind)
        g.action(0,'auto',['a'+str(i) for i in range(9)])
        self.assertEqual(g.last['kind'],'五带两对')
        with self.assertRaises(RuleError):g.validate_play(1,cards([7]*6+[10,11,12]),'play')
        self.assertEqual(g.validate_play(1,cards([7]*5+[10,10,11,11]),'play')[0]['kind'],'五带两对')

    def test_wildcard_carried_units(self):
        chosen=cards([6]*4+[8,8,9,9])+cards([14],'S','w')
        self.assertTrue(any(c['kind']=='五带两对' for c in interpretations(chosen,'standard',3)))
        chosen=cards([6]*5+[8,9])+cards([14],'S','w')
        self.assertTrue(any(c['kind']=='五带三' for c in interpretations(chosen,'standard',3)))
        g=table();g.hands[0]=cards([6]*4+[8,8,9,9,12])+cards([14],'S','w')
        self.assertTrue(any(m['label']=='五带两对' for m in g.candidates(0)))

    def test_unanswered_play_gives_unrestricted_fresh_lead(self):
        for mode in ('basic','standard','landlord'):
            g=table(mode);g.interactive=True
            g.hands[0]=cards([12,6,6,7],prefix='a')
            if mode != 'landlord':
                g.players[1]['bot']=True
                g.hands[1]=cards([12,12,8],prefix='d')
            g.action(0,'auto',['a0'])
            if mode != 'landlord':self.assertIsNotNone(g.priority)
            for seat in range(1,len(g.players)):g.action(seat,'pass')
            self.assertEqual(g.turn,0)
            self.assertIsNone(g.last)
            self.assertIsNone(g.priority)
            g.action(0,'auto',['a1','a2'])
            self.assertEqual(g.last['kind'],'对子')

    def test_cross_only_hook_and_unanswered_cross_keeps_lead(self):
        for mode in ('basic','standard','trio'):
            g=table(mode);last=len(g.players)-1
            g.hands[0]=cards([5,8],prefix='a');g.hands[last]=cards([5,5,9],prefix='d')
            g.action(0,'auto',['a0']);g.action(last,'auto',['d0','d1'])
            target=g.turn;g.hands[target]=cards([10]*4+[11],prefix='x')
            with self.assertRaises(RuleError):g.action(target,'auto',['x0','x1','x2','x3'])
            with self.assertRaises(RuleError):g.action(target,'auto',['x4'])
            for _ in range(len(g.players)-1):g.action(g.turn,'pass')
            self.assertEqual(g.turn,last);self.assertIsNone(g.last)
            g.action(last,'auto',['d2']);self.assertEqual(g.last['ranks'],[9])

    def test_hook_can_be_crossed_and_hooked_repeatedly(self):
        for mode in ('basic','standard'):
            g=table(mode);g.interactive=True
            g.hands[0]=cards([5,5,8],prefix='a');g.hands[3]=cards([5,5,9],prefix='d');g.hands[1]=cards([5,4],prefix='b');g.hands[2]=cards([5,5]+[10]*4+[11],prefix='c')
            g.action(0,'auto',['a0']);g.action(3,'auto',['d0','d1']);g.action(1,'auto',['b0'])
            self.assertEqual(g.turn,1);self.assertIn(2,g.priority['pending'])
            with self.assertRaises(RuleError):g.action(2,'play',['c2','c3','c4','c5'])
            g.action(2,'auto',['c0','c1']);self.assertEqual(g.last['special'],'cross')
            g.action(0,'auto',['a1']);self.assertEqual(g.last['special'],'hook')
            self.assertIsNone(g.priority)
            g.action(0,'auto',['a2']);self.assertEqual(g.last['ranks'],[8]);self.assertEqual(g.last['special'],'play')

    def test_five_carries_pair_as_two_single_cards(self):
        for mode in ('standard','trio'):
            combo=classify([6]*5+[8,8,9],mode)
            self.assertEqual(combo['kind'],'五带三')
            self.assertIsNone(classify([6]*4+[8,8,9],mode))
            g=table(mode);g.hands[0]=cards([6]*5+[8,8,9,12],prefix='a')
            self.assertTrue(any(m['label']=='五带三' and set(m['ids'])=={'a'+str(i) for i in range(8)} for m in g.candidates(0)))
            g.action(0,'auto',['a'+str(i) for i in range(8)]);self.assertEqual(g.last['kind'],'五带三')
            chosen=cards([6]*4+[8,8,9],prefix='a')+cards([14],'S','w')
            self.assertTrue(any(c['kind']=='五带三' for c in interpretations(chosen,mode,3)))
            g=table(mode);g.hands[0]=chosen+cards([12],prefix='z')
            self.assertTrue(any(m['label']=='五带三' and set(m['ids'])=={c['id'] for c in chosen} for m in g.candidates(0)))

    def test_large_carried_singles_allow_repeated_attachment_ranks(self):
        for mode in ('standard','trio'):
            for body, wings, label in ((6,[8,8,9,10],'六带四'),(6,[8,8,8,9],'六带四'),(7,[8,8,9,9,10],'七带五'),(8,[8,8,8,9,9,10],'八带六')):
                chosen=cards([6]*body+wings,prefix='a')
                self.assertEqual(classify([6]*body+wings,mode)['kind'],label)
                g=table(mode);g.hands[0]=chosen+cards([12],prefix='z')
                self.assertTrue(any(m['label']==label and set(m['ids'])=={c['id'] for c in chosen} for m in g.candidates(0)))
                g.action(0,'auto',[c['id'] for c in chosen]);self.assertEqual(g.last['kind'],label)
                with self.assertRaises(RuleError):g.validate_play(1,cards([7]*body+wings+[13]),'play')
            chosen=cards([6]*5+[8,8,8,9],prefix='a')+cards([14],'S','w')
            self.assertTrue(any(c['kind']=='六带四' for c in interpretations(chosen,mode,3)))

    def test_airplane_surplus_wings(self):
        sample=[8]*5+[9]*4+[10]*4+[5,5,13,13,11]
        for mode in ('standard','trio'):
            g=table(mode);g.turn=0
            for ranks,kind,size in ((sample,'四张飞机带六单',4),
                                    ([8]*6+[9]*4+[5,5],'四张飞机带二对',4),
                                    ([8]*5+[9]*3+[5,5],'飞机带对',3),
                                    ([8]*4+[9]*3+[5],'飞机带单',3),
                                    ([8]*5+[9]*5,'五张飞机',5)):
                with self.subTest(mode=mode,kind=kind):
                    g.hands[0]=cards(ranks)
                    combo=g.validate_play(0,g.hands[0])[0]
                    self.assertEqual(combo['kind'],kind)
                    self.assertTrue(all(len(group)==size for group in g.body_groups(combo)))
                    self.assertEqual(len(set(g.bot_action(0)['ids'])),len(ranks))
            old=[7]*4+[8]*4+[9]*4+[3,4,5,6,11,12]
            g.last={**classify(old,mode),'special':'play','cards':cards(old)}
            g.last_seat=1
            self.assertEqual(g.validate_play(0,cards(sample))[0]['value'],10)
            g.options['advancedHui']=True
            extra=cards(sample)
            extra[4]['suit']='D'
            self.assertEqual(g.validate_play(0,extra,'hui')[0]['baseKind'],'四张飞机带六单')
            carried=[5]*6+[9]*4
            g.last={**classify(carried,mode),'special':'play','cards':cards(carried)}
            self.assertEqual(g.validate_play(0,cards([6]*6+[7]*4))[0]['kind'],'六带两对')
        self.assertIsNone(classify([8]*4+[9]*3+[5],'landlord'))
        self.assertIsNone(classify(sample,'basic'))

    def test_airplane_precedes_repeated_pairs(self):
        for mode in ('standard','trio'):
            g=table(mode)
            ranks=[5]*4+[6]*4
            self.assertEqual(classify(ranks,mode)['kind'],'四张飞机')
            self.assertEqual(g.validate_play(0,cards(ranks))[0]['kind'],'四张飞机')
            g.last={**classify([4]*4+[8]*4,mode),'special':'play'}
            g.last_seat=1
            self.assertEqual(g.validate_play(0,cards(ranks))[0]['kind'],'四带两对')

    def test_repeated_wing_pairs_and_default_pair_priority(self):
        for mode in ('standard','trio'):
            for ranks, label in (([6]*6+[17]*4+[7]*4,'六带四对'),([6]*4+[14]*2,'四带一对'),
                                 ([6]*6+[7]*2+[8]*2,'六带两对'),([6]*4+[7]*4,'四张飞机'),([6]*4+[8]*4,'四带两对'),
                                 ([6]*6+[7]*4,'四张飞机带二单'),([6]*6+[16,17]+[7]*4,'四张飞机带二对')):
                g=table(mode)
                g.hands[0]=cards(ranks)
                self.assertEqual(g.validate_play(0,g.hands[0])[0]['kind'],label)
                self.assertTrue(any(m['n']==len(ranks) and m['label']==label for m in g.candidates(0)))
            self.assertEqual(classify([6]*3+[7]*3+[9]*4,mode)['kind'],'飞机带对')
            self.assertEqual(classify([6]*4+[7]*3+[8],mode)['kind'],'飞机带单')

    def test_pairs_can_follow_carried_singles_when_counted_as_single_cards(self):
        for mode in ('standard','trio'):
            g=table(mode);seat=1
            g.hands[0]=cards([6]*6+[8,9,10,11,12],prefix='a')
            g.hands[seat]=cards([7]*6+[12,12,13,13,10],prefix='b')
            g.action(0,'auto',['a'+str(i) for i in range(10)])
            self.assertEqual(g.last['kind'],'六带四')
            self.assertTrue(any(m['label']=='六带四' and set(m['ids'])=={'b'+str(i) for i in range(10)} for m in g.candidates(seat)))
            g.action(seat,'auto',['b'+str(i) for i in range(10)])
            self.assertEqual(g.last['kind'],'六带四')
            self.assertEqual(classify([7]*6+[12,12,13,13],mode)['kind'],'六带两对')

    def test_ai_priority_waits_for_human_in_multiplayer(self):
        for special,lead,human,bot in (('cross',[5],[5,5],[5,5]),('dot',[5,5],[5],[5]),('hook',[5,5],[5],[5])):
            g=table();g.interactive=True;g.players[3]['bot']=True
            g.hands[1]=cards(lead+[9],prefix='b');g.hands[0]=cards(human+[8],prefix='a');g.hands[3]=cards(bot+[10],prefix='d')
            g.turn=1
            if special=='hook':
                g.last={'kind':'单张','n':1,'power':0,'value':5,'ranks':[5],'cards':cards([5],prefix='x'),'special':'play'};g.last_seat=2
                g.action(1,'cross',['b0','b1'])
            else:g.action(1,'play',['b'+str(i) for i in range(len(lead))])
            self.assertIn(0,g.priority['pending']);self.assertIn(3,g.priority['bots'])
            self.assertFalse(g.priority_paused());self.assertIsNone(g.bot_action(3))
            with self.assertRaises(RuleError):g.action(3,'priority-play',['d'+str(i) for i in range(len(bot))],special=special)
            g.action(0,'pass')
            self.assertEqual(g.bot_action(3)['action'],'priority-play')

    def test_cross_then_hook_can_intercept_out_of_turn(self):
        for mode in ('basic', 'standard'):
            g=table(mode);g.hands[0]=cards([5,8],prefix='a');g.hands[1]=cards([5,5,9],prefix='d');g.hands[3]=cards([5,10],prefix='b')
            g.action(0,'play',['a0']);g.action(1,'cross',['d0','d1'])
            self.assertEqual(g.turn,2)
            g.action(3,'hook',['b0'])
            self.assertEqual(g.last['special'],'hook');self.assertEqual(g.last_seat,3)


    def test_display_pass_replaces_cards_and_finished_seat_keeps_last_play(self):
        g=table();g.hands[0]=cards([6],prefix='a')
        g.hands[1]=cards([7,10,13],prefix='d');g.hands[2]=cards([8,11,14],prefix='c');g.hands[3]=cards([9,12,15],prefix='b')
        g.action(0,'play',['a0']);g.action(1,'play',['d0']);g.action(2,'play',['c0']);g.action(3,'play',['b0'])
        self.assertIsNotNone(g.seat_plays[0])
        g.action(1,'play',['d1']);self.assertIsNotNone(g.seat_plays[0])
        g.action(2,'pass');self.assertEqual(g.seat_plays[2]['kind'],'不出');self.assertEqual(g.seat_plays[2]['cards'],[])

    def test_hui_matches_total_suits_for_straights_and_consecutive_pairs(self):
        for ranks in ([5,6,7,8,9], [5,5,6,6,7,7]):
            g=table()
            g.options['advancedHui']=True
            suits=list('SHCDD' if len(ranks)==5 else 'SSHHCC')
            g.hands[0]=[dict(id='a'+str(i),rank=rank,suit=suits[i]) for i,rank in enumerate(ranks)]
            g.hands[1]=[dict(id='b'+str(i),rank=rank-1,suit=suits[::-1][i]) for i,rank in enumerate(ranks)]
            g.action(0,'play',[card['id'] for card in g.hands[0]])
            g.action(1,'hui',[card['id'] for card in g.hands[1]])
            self.assertEqual(g.seat_plays[1]['kind'],'回')

    def test_clockwise_turns_and_bidding(self):
        for mode in MODES.keys() - {'conveyor'}:
            g=table(mode)
            g.turn=0
            g.action(0,'play',['00']);self.assertEqual(g.turn,1)
            with self.assertRaises(RuleError):g.action(2,'pass')
            for seat in range(1,len(g.players)):
                self.assertEqual(g.turn,seat);g.action(seat,'pass')
            self.assertEqual(g.turn,0);self.assertIsNone(g.last)
            g.finished=[1];self.assertEqual(g.next_seat(0),2)
        g=Game('landlord',[{'name':str(i)} for i in range(3)])
        for seat in (0,1,2):
            self.assertEqual(g.turn,seat);g.action(seat,'bid',value=0)
        self.assertEqual(g.landlord,2);self.assertEqual(g.phase,'play')

    def test_clockwise_priority_starts_after_last_player_and_wraps(self):
        game = table()
        game.interactive = True
        game.turn = 2
        game.hands = [cards([5, 5, 9], prefix=str(seat)) for seat in range(4)]
        game.action(2, 'play', ['20'])
        self.assertEqual(game.priority['pending'], [3, 0, 1])

    def test_anniversary_decks(self):
        from conveyor import ConveyorGame
        players = [dict(id=i,name=str(i),bot=True,skill='balance') for i in range(4)]
        for extras, size in [({},110),({'urgent':1},111),({'aces':5},113),
                             ({'delta':True},136),({'jokers':True},112),
                             (dict(urgent=9,aces=3,delta=True,jokers=True),148)]:
            options = dict(dlc=extras)
            standard = Game('standard',players,options)
            belt = ConveyorGame('conveyor',players,options,interactive=False)
            self.assertEqual(sum(map(len,standard.hands)),size)
            self.assertEqual(len(belt.core.all_cards),size)
            faces = lambda cards: Counter((c['rank'],c['suit']) for c in cards)
            self.assertEqual(faces(standard.cards),faces(belt.core.all_cards.values()))
            self.assertEqual(len(deck('basic',extras)),54)

    def test_decks(self):
        self.assertEqual([len(deck(m)) for m in MODES], [54, 110, 86, 54, 110, 108])
        d = deck('trio')
        self.assertFalse(any(c['suit'] == 'S' and c['rank'] <= 13 for c in d))
        self.assertEqual(Counter(c['rank'] for c in d)[17], 3)
        dlc=deck('standard',dict(urgent=7,aces=3,delta=True,jokers=True))
        self.assertEqual(len(dlc),148)
        self.assertEqual(Counter(c['rank'] for c in dlc if c['suit']=='T'),Counter({r:2 for r in range(3,16)}))
        self.assertEqual(sum(c['suit']=='S' and c['rank']==14 for c in dlc),5)
        self.assertEqual(sum(c['rank']==18 for c in dlc),9)

    def test_three_group_airplanes_can_be_led_or_used_to_follow(self):
        for mode in ('landlord', 'standard', 'trio'):
            plane=[5]*3+[6]*3+[7]*3
            self.assertEqual(classify(plane,mode)['kind'],'飞机')
            self.assertEqual(classify(plane+[9,10,11],mode)['kind'],'飞机带单')
            self.assertEqual(classify(plane+[9]*2+[10]*2+[11]*2,mode)['kind'],'飞机带对')
            g=table(mode)
            g.hands[0]=cards([3]*3+[4]*3+[5]*3+[10,11,12,13],prefix='a')
            g.action(0,'play',[c['id'] for c in g.hands[0][:-1]])
            reply=cards(plane+[8]*3,prefix='b')
            g.hands[g.turn]=reply+cards([13],prefix='spare')
            self.assertEqual(g.validate_play(g.turn,reply)[0]['kind'],'飞机带单')
            self.assertEqual(g.validate_play(g.turn,reply)[0]['value'],7)
        plane=[5]*4+[6]*4+[7]*4
        self.assertEqual(classify(plane,'standard')['kind'],'四张飞机')

    def test_four_and_higher_airplanes_with_or_without_wings(self):
        for width in (4, 5, 7):
            body = [rank for rank in range(3, 3 + width) for _ in range(3)]
            singles = [10] * width
            pairs = [rank for rank in range(10, 10 + width) for _ in range(2)]
            self.assertEqual(classify(body, 'standard')['kind'], '飞机')
            self.assertEqual(classify(body + singles, 'standard')['kind'], '飞机带单')
            self.assertEqual(classify(body + pairs, 'standard')['kind'], '飞机带对')
            wide = [rank for rank in range(3, 3 + width) for _ in range(4)]
            self.assertEqual(classify(wide, 'standard')['bodyWidth'], width)

    def test_classic_combinations(self):
        cases = [([4], '单张'), ([4,4], '对子'), ([4,4,4], '三张'), ([4,4,4,7], '三带一'),
                 ([4,4,4,7,7], '三带一对'), ([3,4,5,6,7], '顺子'), ([3,3,4,4,5,5], '连对'),
                 ([3,3,3,4,4,4], '飞机'), ([3,3,3,4,4,4,6,7], '飞机带单'),
                 ([3,3,3,4,4,4,6,6,7,7], '飞机带对'), ([4,4,4,4,5,6], '四带二'),
                 ([4,4,4,4,5,5,6,6], '四带两对'), ([4,4,4,4], '炸弹'), ([16,17], '王炸')]
        for ranks, kind in cases:
            with self.subTest(ranks=ranks): self.assertEqual(classify(ranks)['kind'], kind)
        self.assertIsNone(classify([11,12,13,14,15]))
        self.assertEqual(classify([3,4,5,6,7], 'standard', 3)['kind'],'顺子')
        self.assertGreater(classify([3], 'standard', 3)['value'], classify([15], 'standard', 3)['value'])

    def test_bomb_order(self):
        groups = [[5]*4, [16,17], [5]*5, [5]*6, [16,17,17], [5]*7, [5]*8, [16,16,17,17], [5]*9, [5]*10, [4,4,4,14,14], [4]*4+[14]*2]
        powers = [classify(r, 'standard')['power'] for r in groups]
        self.assertEqual(powers, sorted(powers));self.assertEqual(powers[-1],powers[-2])
        self.assertEqual(classify([5]*3, 'basic')['kind'], '炸弹')
        self.assertEqual(classify([4,14,4], 'basic')['kind'], '4A4')

    def test_wild_auto_max_and_manual_override(self):
        g=table('standard')
        pattern=cards([4,4,14,14],prefix='a')+cards([14],'S','w')
        self.assertEqual(g.validate_play(0,pattern)[0]['ranks'],[4,4,14,14,4])
        hand=cards([7,7,7],prefix='a')+cards([14],'S','w')
        self.assertEqual(g.validate_play(0,hand)[0]['kind'],'炸弹')
        self.assertEqual(g.validate_play(0,hand,wildcard={'w0':8})[0]['kind'],'三带一')
        run=cards([5,6,7,8],prefix='a')+cards([14],'S','w')
        self.assertEqual(g.validate_play(0,run)[0]['ranks'][-1],9)
        self.assertEqual(g.validate_play(0,run,wildcard={'w0':4})[0]['ranks'][-1],4)

    def test_wildcards(self):
        wild = cards([14,14], 'S', 'w')
        self.assertTrue(any(c['kind']=='炸弹' for c in interpretations(cards([7,7])+wild,'standard',3)))
        self.assertTrue(any(c['kind']=='顺子' for c in interpretations(cards([5,6,7])+wild,'standard',3)))
        self.assertTrue(any(c['kind']=='三带一对' for c in interpretations(cards([7,7,8])+wild,'standard',3)))
        self.assertFalse(interpretations(wild[:1], 'standard', 3, 7))
        self.assertEqual(interpretations(wild[:1], 'standard', 3)[0]['ranks'],[14])
        for mode in ('standard','trio'):
            g=table(mode);following=1;g.hands[0]=cards([13,6],prefix='a');g.hands[following]=cards([14,7],'S','b')
            g.action(0,'play',['a0']);g.action(following,'play',['b0'])
            self.assertEqual(g.last['kind'],'单张');self.assertEqual(g.last['ranks'],[14])
        self.assertFalse(interpretations(cards([17])+wild, 'standard', 3, 17))
        combo = interpretations(cards([5,6,7])+wild,'standard',3,{'w0':8,'w1':9})
        self.assertEqual(combo[0]['kind'],'顺子')

    def test_cross_hook_and_bomb(self):
        g=table()
        g.hands[0]=cards([7,8],prefix='a');g.hands[3]=cards([7,7,9],prefix='b');g.hands[2]=cards([7,10],prefix='c')
        g.action(0,'play',['a0']);g.action(3,'cross',['b0','b1']);g.action(2,'hook',['c0'])
        self.assertEqual(g.last['special'],'hook')
        with self.assertRaises(RuleError):g.action(1,'play',['10'])
        g.hands[1]=cards([9]*4+[10],prefix='d')
        with self.assertRaises(RuleError):g.action(1,'play',['d0','d1','d2','d3'])
        self.assertEqual(g.turn,2);g.action(2,'auto',['c1']);self.assertEqual(g.last['ranks'],[10])

    def test_dot_press_direct_lead(self):
        g=table();g.hands[0]=cards([7,7,9],prefix='a');g.hands[1]=cards([7,9],prefix='b');g.hands[2]=cards([15,8,9],prefix='c')
        g.action(0,'play',['a0','a1']);g.action(1,'dot',['b0'])
        self.assertEqual(g.last['kind'],'点');self.assertFalse(g.last['direct'])
        g.action(2,'press',['c0'])
        self.assertEqual(g.last['kind'],'压')
        self.assertEqual(g.turn,2)
        g.action(2,'play',['c1']);self.assertEqual(g.last['kind'],'单张')
        g=table();g.hands[0]=cards([15,15,9],prefix='a');g.hands[1]=cards([15,9],prefix='b')
        other_hands=g.hands[2:]
        g.action(0,'play',['a0','a1']);g.action(1,'dot',['b0']);self.assertEqual(g.turn,1)
        self.assertEqual(g.hands[2:],other_hands)
        self.assertEqual((len(g.hands[0]),len(g.hands[1])),(1,1))
        self.assertEqual(g.last['kind'],'死点')
        self.assertEqual(g.log[-1],g.players[1]['name']+'获得自由牌权。')

    def test_press_follows_turn_order_and_dead_requires_pair(self):
        g=table()
        g.interactive=True
        g.hands[0]=cards([7,7,9],prefix='a')
        g.hands[1]=cards([7,9],prefix='d')
        g.hands[2]=cards([15,7,7,7,8],prefix='c')
        g.hands[3]=cards([17,15,9],prefix='b')
        g.action(0,'play',['a0','a1'])
        g.action(1,'dot',['d0'])
        self.assertEqual(g.turn,2)
        self.assertIsNone(g.priority)
        with self.assertRaises(RuleError): g.action(3,'auto',['b0'])
        with self.assertRaises(RuleError): g.action(2,'auto',['c1','c2','c3'])
        with self.assertRaises(RuleError): g.action(2,'press',['c4'])
        g.action(2,'pass')
        g.action(3,'auto',['b0'])
        self.assertEqual(g.last['kind'],'压')
        self.assertEqual(g.turn,3)

    def test_next_round_allows_promotion(self):
        g=Game('standard',[{'name':str(i)} for i in range(4)],previous={'first':2,'main':5,'scores':[2,0]})
        self.assertEqual(g.phase,'setup')
        g.finish_setup()
        for s in g.confirmation_seats():g.action(s,'confirm')
        self.assertEqual(g.turn,2);self.assertEqual(g.main,5)

    def test_advanced_dead_interception(self):
        g=table(options={'advancedDead':True});g.hands[0]=cards([7,7,9],prefix='a');g.hands[3]=cards([7,7,7,9],prefix='b');g.hands[1]=cards([7]*4+[9],prefix='d')
        g.action(0,'play',['a0','a1']);g.action(3,'dead',['b0','b1','b2']);self.assertEqual(g.turn,3)
        g.action(1,'dead4',['d0','d1','d2','d3']);self.assertEqual(g.turn,1)
        g.action(1,'play',['d4']);self.assertEqual(g.last['kind'],'单张')

    def test_hui_excludes_kings_two_and_main_on_both_sides(self):
        for mode in ('standard', 'trio'):
            for advanced in (False, True):
                cases = [([5], [15]), ([15], [5]), ([5], [7]), ([7], [5]), ([16], [17]), ([17], [16])]
                if advanced:
                    cases += [([5,5], [15,15]), ([15,15], [5,5]), ([5,5], [7,7]), ([7,7], [5,5]), ([16,16], [17,17]), ([5,6,7,8,9], [3,4,5,6,7])]
                for lead, reply in cases:
                    with self.subTest(mode=mode, advanced=advanced, lead=lead, reply=reply):
                        g=table(mode, {'advancedHui':advanced});g.main=7
                        source=cards(lead, 'J' if lead[0]>=16 else 'H', 'a')
                        response=cards(reply, 'J' if reply[0]>=16 else 'H', 'b')
                        g.hands[0]=source+cards([10],prefix='x');g.hands[1]=response+cards([11],prefix='y')
                        g.action(0,'play',[c['id'] for c in source])
                        with self.assertRaises(RuleError):g.validate_play(1,response,'hui')
                        self.assertFalse(any(m['action']=='hui' and set(m['ids'])=={c['id'] for c in response} for m in g.candidates(1)))

    def test_jokers_cannot_cross_but_rocket_still_follows_as_a_normal_bomb(self):
        for mode in ('standard', 'trio'):
            game = table(mode)
            game.interactive = True
            game.hands[0] = cards([17], 'J', 'lead') + cards([8], prefix='later')
            game.hands[1] = cards([17, 17], 'J', 'reply') + cards([9], prefix='later')
            game.action(0, 'play', ['lead0'])
            self.assertEqual(game.priority_moves(1), [])
            with self.assertRaisesRegex(RuleError, '王不能参与'):
                game.action(1, 'cross', ['reply0', 'reply1'])
            game.action(1, 'auto', ['reply0', 'reply1'])
            self.assertEqual((game.last['kind'], game.last['special']), ('王炸', 'play'))

    def test_hui_cannot_use_wildcard_to_bypass_excluded_ranks(self):
        g=table(options={'advancedHui':True});g.main=7
        g.hands[0]=cards([5,5,9],'S','a');g.hands[1]=cards([14,14,9],'S','b')
        g.action(0,'play',['a0','a1'])
        for rank in (7,15):
            reply = cards([rank,14],'S','reply')
            with self.assertRaises(RuleError):g.validate_play(1,reply,'hui',rank)
        self.assertEqual(g.validate_play(1,cards([4,14],'S','reply'),'hui',4)[0]['kind'],'回')

    def test_wildcard_declared_suit_controls_hui_and_candidates(self):
        for mode in ('standard','trio'):
            g=table(mode,{'advancedHui':True});seat=1
            g.hands[0]=cards([8,8,10],'H','a')
            g.hands[seat]=cards([5,9],'H','b')+cards([14],'S','w')
            g.action(0,'play',['a0','a1'])
            selected=g.select(seat,['b0','w0'])
            with self.assertRaises(RuleError):g.validate_play(seat,selected,'hui',{'w0':{'rank':5,'suit':'S'}})
            declaration={'w0':{'rank':5,'suit':'H'}}
            self.assertEqual(g.validate_play(seat,selected,'hui',declaration)[0]['suits'],['H','H'])
            self.assertTrue(any(m['action']=='hui' and set(m['ids'])=={'b0','w0'} and m['wildcard']==declaration for m in g.candidates(seat)))
            g.action(seat,'auto',['b0','w0'],wildcard=declaration)
            self.assertEqual(g.last['special'],'hui');self.assertEqual(g.last['suits'],['H','H'])
            self.assertEqual(g.hands[seat][0]['rank'],9)

    def test_hui_uses_previous_wildcard_suit_and_validates_declarations(self):
        g=table(options={'advancedHui':True})
        g.hands[0]=cards([8,10],'H','a')+cards([14],'S','w');g.hands[1]=cards([5,5,9],'H','b')
        g.action(0,'play',['a0','w0'],wildcard={'w0':{'rank':8,'suit':'H'}})
        self.assertEqual(g.last['cards'][1]['suit'],'S')
        g.action(1,'hui',['b0','b1']);self.assertEqual(g.last['special'],'hui')
        selected=cards([5],'H','a')+cards([14],'S','w')
        for value in ({'rank':5,'suit':'J'},{'rank':17,'suit':'H'},{'rank':5,'suit':'H','extra':1}):
            self.assertFalse(interpretations(selected,'standard',3,{'w0':value}))
        self.assertFalse(interpretations(selected,'standard',3,{'a0':{'rank':5,'suit':'H'}}))

    def test_hui_once_and_follow(self):
        g=table();g.hands[0]=cards([7,9],prefix='a');g.hands[1]=cards([5,10],prefix='b');g.hands[2]=cards([8,10],prefix='c');g.hands[3]=cards([6,10],prefix='d')
        g.action(0,'play',['a0']);g.action(1,'hui',['b0']);g.action(2,'play',['c0'])
        with self.assertRaises(RuleError):g.action(3,'hui',['d0'])

    def test_finished_player_intercept_cannot_replace_a_newer_play(self):
        g=table();g.hands[0]=cards([7],prefix='a');g.hands[1]=cards([8,9],prefix='b');g.hands[2]=cards([7,7,10],prefix='c')
        g.action(0,'play',['a0']);g.action(1,'play',['b0'])
        with self.assertRaises(RuleError):g.action(2,'auto',['c0','c1'])
        self.assertEqual(g.last_seat,1)
        self.assertEqual(len(g.hands[1]),1)
        g=table();g.hands[0]=cards([7],prefix='a');g.hands[2]=cards([7,7,10],prefix='c')
        g.action(0,'play',['a0']);g.action(2,'cross',['c0','c1']);self.assertEqual(g.last_seat,2)

    def test_advanced_hui_matches_body_suits_and_ignores_wings(self):
        for mode in ('standard','trio'):
            g=table(mode,{'advancedHui':True});seat=1
            lead=[{'id':'a'+str(i),'rank':13,'suit':s} for i,s in enumerate('SHC')]+cards([3],'D','wing-a')
            reply=[{'id':'b'+str(i),'rank':12,'suit':s} for i,s in enumerate('SHC')]+cards([3],'S','wing-b')
            g.hands[0]=lead+cards([10],prefix='x');g.hands[seat]=reply+cards([9],prefix='y')
            g.action(0,'play',[c['id'] for c in lead])
            self.assertTrue(any(m['action']=='hui' and set(m['ids'])=={c['id'] for c in reply} for m in g.candidates(seat)))
            for rank in (3,15):
                changed=reply[:3]+cards([rank],'D','wing')
                self.assertEqual(g.validate_play(seat,changed,'hui')[0]['kind'],'回')
            for rank in (16,17):
                with self.assertRaisesRegex(RuleError,'王不能参与'):
                    g.validate_play(seat,reply[:3]+cards([rank],'J','wing'),'hui')
            mismatch=[dict(c) for c in reply];mismatch[2]['suit']='D'
            with self.assertRaises(RuleError):g.validate_play(seat,mismatch,'hui')
            g.action(seat,'auto',[c['id'] for c in reply]);self.assertEqual(g.last['special'],'hui')

    def test_advanced_hui_airplane_compares_aggregate_body_suits(self):
        g=table(options={'advancedHui':True})
        lead=[{'id':'a'+str(i),'rank':r,'suit':s} for i,(r,s) in enumerate(zip([11]*3+[12]*3+[3,15],'SHCSHDHD'))]
        reply=[{'id':'b'+str(i),'rank':r,'suit':s} for i,(r,s) in enumerate(zip([9]*3+[10]*3+[7,8],'SHCSHDCS'))]
        g.hands[0]=lead+cards([8],prefix='x');g.hands[1]=reply+cards([7],prefix='y')
        g.action(0,'play',[c['id'] for c in lead])
        self.assertEqual(g.validate_play(1,reply,'hui')[0]['kind'],'回')
        mismatch=[dict(c) for c in reply];mismatch[2]['suit'],mismatch[5]['suit']=mismatch[5]['suit'],mismatch[2]['suit']
        self.assertEqual(g.validate_play(1,mismatch,'hui')[0]['kind'],'回')
        mismatch[2]['suit']='H'
        with self.assertRaises(RuleError):g.validate_play(1,mismatch,'hui')

    def test_advanced_hui_wildcard_fills_body_suit_deficit(self):
        g=table(options={'advancedHui':True})
        lead=[{'id':'a'+str(i),'rank':13,'suit':s} for i,s in enumerate('SHC')]+cards([3],'D','u')
        reply=cards([12],'S','b')+cards([12],'H','c')+cards([14],'S','w')+cards([15],'D','v')
        g.hands[0]=lead+cards([10],prefix='x');g.hands[1]=reply+cards([9],prefix='y')
        g.action(0,'play',[c['id'] for c in lead])
        declaration={'w0':{'rank':12,'suit':'C'}}
        self.assertEqual(g.validate_play(1,reply,'hui',declaration)[0]['kind'],'回')
        with self.assertRaises(RuleError):g.validate_play(1,reply,'hui',{'w0':{'rank':12,'suit':'D'}})
        self.assertTrue(any(m['action']=='hui' and set(m['ids'])=={c['id'] for c in reply} and m['wildcard']==declaration for m in g.candidates(1)))

    def test_advanced_hui_and_urgent_usage_boundary(self):
        g=table(options={'advancedHui':True});g.hands[0]=cards([7,7,9],prefix='a');g.hands[1]=cards([5,5,9],prefix='b');g.hands[2]=cards([6,6,9],prefix='c')
        g.action(0,'play',['a0','a1']);g.action(1,'hui',['b0','b1']);g.action(2,'play',['c0','c1'])
        self.assertEqual(g.last['kind'],'对子')
        g=table();g.hands[0]=cards([7],prefix='a');g.hands[1]=cards([8,9],prefix='b');g.hands[2]=cards([18,6,7],prefix='c');g.hands[3]=cards([7,7,9],prefix='d')
        g.action(0,'play',['a0']);g.action(1,'play',['b0']);g.action(2,'urgent',['c0','c1'],target=1)
        with self.assertRaises(RuleError):g.action(3,'auto',['d0','d1'])
        with self.assertRaises(RuleError):g.action(2,'urgent',['c2'],target=1)

    def test_autoplay_handles_human_priority_and_can_return_to_manual(self):
        g=table('basic');g.interactive=True;g.turn=2
        for seat in (1,2,3):g.players[seat]['bot']=True
        g.hands[0]=cards([5,5,9],prefix='a');g.hands[1]=cards([6,8],prefix='b')
        g.hands[2]=cards([5,8],prefix='c');g.hands[3]=cards([6,8],prefix='d')
        g.action(2,'play',['c0']);self.assertTrue(g.priority_paused())
        g.players[0]['autoplay']=True
        self.assertFalse(g.priority_paused())
        move=g.bot_action(0);self.assertEqual(move['action'],'priority-play');self.assertEqual(move['special'],'cross')
        g.action(0,**move);self.assertEqual(g.last['special'],'cross')
        self.assertFalse(g.players[0].get('bot'));self.assertTrue(g.solo())
        g.players[0]['autoplay']=False

    def test_autoplay_waits_for_other_manual_priority_player(self):
        g=table();g.interactive=True;g.turn=1;g.players[0]['autoplay']=True
        g.hands[0]=cards([5,5,9],prefix='a');g.hands[1]=cards([5,8],prefix='b')
        g.hands[2]=cards([5,5,8],prefix='c');g.hands[3]=cards([6,8],prefix='d')
        g.action(1,'play',['b0'])
        with self.assertRaises(RuleError):g.action(0,'cross',['a0','a1'])
        move=g.bot_action(0)
        self.assertTrue(move is None or move['action'] not in ('cross','hook','priority-play'))
        g.action(2,'priority-decline')
        self.assertEqual(g.bot_action(0)['action'],'priority-play')

    def test_special_chain_skips_only_players_without_response_or_urgent(self):
        for mode in ('basic', 'standard'):
            g=table(mode); g.turn=0
            g.hands[0]=cards([5,9],prefix='a');g.hands[1]=cards([5,5,9],prefix='b')
            g.hands[2]=cards([6,7],prefix='c');g.hands[3]=cards([5,8],prefix='d')
            g.action(0,'play',['a0']);g.action(1,'cross',['b0','b1'])
            self.assertEqual(g.turn,2);self.assertTrue(g.forced_pass())
            g.action(g.turn,'pass');self.assertEqual(g.turn,3);self.assertFalse(g.forced_pass())
            g.action(3,'hook',['d0']);self.assertFalse(g.forced_pass())
            g.action(3,'play',['d1']);self.assertFalse(g.forced_pass())
        g=table();g.turn=0
        g.hands[0]=cards([5,9],prefix='a');g.hands[1]=cards([5,5,9],prefix='b')
        g.hands[2]=cards([18,7,8],prefix='c')
        g.action(0,'play',['a0']);g.action(1,'cross',['b0','b1'])
        self.assertFalse(g.forced_pass())
        g.action(2,'urgent',['c0','c1'],target=3)
        self.assertTrue(g.forced_pass())
        g.hands[2]=cards([14],'S','w')+cards([9],prefix='x')
        self.assertTrue(g.forced_pass())

    def test_declining_priority_hook_still_allows_hook_on_own_turn(self):
        for mode in ('basic', 'standard'):
            g=table(mode);g.interactive=True;g.turn=1
            for seat in (1,2,3):g.players[seat]['bot']=True
            g.hands[1]=cards([5,8],prefix='d');g.hands[2]=cards([5,5,9],prefix='c')
            g.hands[3]=cards([6,7],prefix='b');g.hands[0]=cards([5,9],prefix='a')
            g.action(1,'play',['d0']);g.action(2,'cross',['c0','c1'])
            self.assertEqual(g.priority['pending'],[0])
            g.action(0,'pass')
            with self.assertRaises(RuleError):g.action(0,'auto',['a0'])
            self.assertTrue(g.forced_pass());g.action(3,'pass')
            self.assertEqual(g.turn,0)
            self.assertFalse(g.forced_pass())
            self.assertEqual(g.priority_moves(0),[])
            g.action(0,'auto',['a0'])
            self.assertEqual(g.last['special'],'hook')

    def test_declining_cross_keeps_normal_play_and_new_hand_opportunities(self):
        for next_play in (False, True):
            g=table();g.interactive=True;g.turn=2
            for seat in (1,2,3):g.players[seat]['bot']=True
            g.hands[2]=cards([5,9],prefix='c');g.hands[3]=cards([6,8],prefix='b')
            g.hands[0]=cards([5,5,6,6,8],prefix='a')
            g.action(2,'play',['c0']);g.action(0,'pass')
            if next_play:
                g.action(3,'play',['b0'])
                self.assertTrue(any(m['action']=='cross' for m in g.candidates(0)))
            else:
                g.action(3,'pass')
                self.assertTrue(any(m['action']=='play' and m['ids']==['a4'] for m in g.candidates(0)))
                self.assertTrue(any(m['action']=='cross' for m in g.candidates(0)))
                self.assertEqual(g.priority_moves(0),[])
            self.assertEqual(g.priority_declined,{0:1})

    def test_declining_hook_keeps_urgent_gift_available(self):
        g=table();g.interactive=True;g.turn=1
        for seat in (1,2,3):g.players[seat]['bot']=True
        g.hands[1]=cards([5,8],prefix='d');g.hands[2]=cards([5,5,9],prefix='c')
        g.hands[3]=cards([6,7],prefix='b');g.hands[0]=cards([5,18,9],prefix='a')
        g.action(1,'play',['d0']);g.action(2,'cross',['c0','c1']);g.action(0,'pass');g.action(3,'pass')
        self.assertFalse(g.forced_pass())
        g.action(0,'urgent',['a1','a2'],target=3)
        self.assertFalse(g.forced_pass())
        g.action(0,'auto',['a0'])
        self.assertEqual(g.last['special'],'hook')

    def test_unanswered_cross_auto_passes_back_to_owner_or_partner(self):
        for finished in (False, True):
            g=table('basic');g.turn=0
            g.hands[0]=cards([5,9],prefix='a');g.hands[1]=cards([5,5]+([] if finished else [8]),prefix='b')
            g.hands[2]=cards([6,7],prefix='c');g.hands[3]=cards([6,8],prefix='d')
            g.action(0,'play',['a0']);g.action(1,'cross',['b0','b1'])
            skipped=[]
            while g.forced_pass():
                skipped.append(g.turn);g.action(g.turn,'pass')
            self.assertEqual(skipped,[2,3,0]);self.assertIsNone(g.last)
            self.assertEqual(g.turn,3 if finished else 1)
            self.assertFalse(g.forced_pass())
            g.action(g.turn,'play',[g.hands[g.turn][0]['id']])

    def test_dead_and_other_specials_keep_legal_responses_and_free_lead(self):
        g=table(options={'advancedDead':True});g.turn=0
        g.hands[0]=cards([5,5,8],prefix='a');g.hands[1]=cards([5,5,5,9],prefix='b')
        g.action(0,'play',['a0','a1']);g.action(1,'dead',['b0','b1','b2'])
        self.assertEqual(g.turn,1);self.assertFalse(g.forced_pass())
        g.action(1,'play',['b3']);self.assertFalse(g.forced_pass())
        g=table(options={'advancedDead':True});g.turn=0
        g.hands[0]=cards([5,5,8],prefix='a');g.hands[1]=cards([5,5,5],prefix='b')
        g.action(0,'play',['a0','a1']);g.action(1,'dead',['b0','b1','b2'])
        self.assertEqual(g.turn,3);self.assertFalse(g.forced_pass())
        g.action(3,'play',[g.hands[3][0]['id']])
        g=table();g.turn=0
        g.hands[0]=cards([5,5,8],prefix='a');g.hands[1]=cards([5,9],prefix='b')
        g.hands[2]=cards([6,7],prefix='c')
        g.action(0,'play',['a0','a1']);g.action(1,'dot',['b0'])
        self.assertTrue(g.forced_pass())
        g.hands[2]=cards([15,7],prefix='c');self.assertFalse(g.forced_pass())

    def test_four_card_airplanes_with_two_units_per_group(self):
        for mode in ('standard', 'trio'):
            for wings in ([8, 9, 10, 11], [8, 8, 9, 10], [8, 8, 9, 9, 10, 10, 11, 11]):
                ranks = [5]*4 + [6]*4 + wings
                combo = classify(ranks, mode)
                self.assertIsNotNone(combo)
                self.assertEqual((combo['bodySize'], combo['bodyWidth'], combo['power']), (4, 2, 0))
                g = table(mode); g.turn = 0
                g.hands[0] = cards(ranks, prefix='a') + cards([13], prefix='z')
                chosen = g.hands[0][:-1]
                self.assertTrue(any(set(m['ids']) == {c['id'] for c in chosen} for m in g.candidates(0)))
                g.action(0, 'auto', [c['id'] for c in chosen])
                following = cards([6]*4 + [7]*4 + wings)
                self.assertEqual(g.validate_play(g.turn, following)[0]['value'], 7)
                with self.assertRaises(RuleError): g.validate_play(g.turn, cards([5]*4 + [6]*4 + wings))
                self.assertIsNone(classify(ranks, 'landlord'))
                self.assertIsNone(classify(ranks, 'basic'))

    def test_extended_airplane_wildcards_hui_and_group_sizes(self):
        for size in (4, 5, 6):
            ranks = [5]*size + [6]*size + [9]*(2*(size-2))
            self.assertIsNotNone(classify(ranks, 'standard'))
        self.assertIsNone(classify([5]*4 + [6]*4 + [9]*5, 'standard'))
        g = table(options={'advancedHui': True})
        old = cards([7]*4 + [8]*4 + [9, 10, 11, 12])
        g.last = {**classify([c['rank'] for c in old], 'standard'), 'cards': old, 'special': 'play'}
        chosen = cards([5]*4 + [6]*3 + [9, 9, 10, 10], prefix='a') + cards([14], 'S', 'w')
        combo = g.validate_play(0, chosen, 'hui', {'w0': {'rank': 6, 'suit': 'H'}})[0]
        self.assertEqual(combo['baseKind'], '四张飞机带四单')
        g.last = None; g.hands[0] = chosen + cards([13], prefix='z')
        self.assertTrue(any(set(m['ids']) == {c['id'] for c in chosen} for m in g.candidates(0)))

    def test_rps_tie_and_4a4_equal_length_tiebreak(self):
        g=table();g.phase='rps';g.reveals=[0,1]
        g.action(0,'rps',value='rock');g.action(1,'rps',value='rock')
        self.assertEqual(g.phase,'rps');self.assertEqual(g.rps,{})
        g.action(0,'rps',value='scissors');g.action(1,'rps',value='paper')
        self.assertEqual(g.turn,0)
        self.assertEqual(g.phase,'play')
        self.assertIn('猜拳获胜：0，先出牌。', g.log)
        g.action(0,'auto',[g.hands[0][0]['id']])
        low=classify([4]*5+[14]*2,'standard');high=classify([4]*4+[14]*3,'standard')
        self.assertLess(low['power'],high['power']);self.assertLess(low['value'],high['value'])

    def test_report_announces_only_first_threshold_per_player_per_game(self):
        for mode in ('basic','standard','trio'):
            g=table(mode);g.hands[0]=cards([6]*11)
            g.report(0);self.assertNotIn(0,g.reported)
            g.hands[0].pop();g.report(0)
            g.hands[0].pop();g.report(0)
            g.hands[0]=cards([6]*12);g.report(0)
            g.hands[0]=cards([6]*8);g.report(0)
            g.report(1)
            self.assertEqual(g.report_counts[0],10)
            self.assertEqual(g.report_counts[1],len(g.hands[1]))
            self.assertEqual(g.reported,{0,1})
            fresh=table(mode);fresh.report(0);self.assertEqual(fresh.reported,{0})
        g=table('landlord');g.report(0);self.assertFalse(g.reported)


    def test_batch_urgent_gift(self):
        for mode in ('standard','trio'):
            g=table(mode)
            g.hands[1]=cards([18,6,18,7,9],prefix='b')
            before=list(g.hands[2])
            ids=[c['id'] for c in g.hands[1][:4]]
            for invalid in ([],ids[:3],ids[1:],ids+[ids[0],ids[1]]):
                with self.assertRaises(RuleError):g.action(1,'urgent',invalid,target=2)
            with self.assertRaises(RuleError):g.action(1,'urgent',ids,target=1)
            self.assertEqual(g.hands[2],before)
            g.action(1,'urgent',ids,target=2)
            self.assertEqual([c['rank'] for c in g.hands[1]],[9])
            self.assertEqual([c['rank'] for c in g.hands[2][len(before):]],[6,7])
            self.assertEqual(g.turn,0)
            self.assertTrue(any('赠送【红桃6、红桃7】' in line for line in g.log))

    def test_urgent_and_announcements(self):
        g=table();g.hands[0]=cards([18,6,9],prefix='a')
        g.action(0,'urgent',['a0','a1'],target=1)
        self.assertEqual(g.turn,0);self.assertEqual(len(g.hands[1]),6)
        self.assertEqual(g.report_counts[0],1)
        self.assertFalse(any('爆牌' in l for l in g.log))
        self.assertTrue(any('赠送【红桃6】' in l for l in g.log))
        self.assertIsNone(g.last)
        g.action(0,'play',['a2']);self.assertEqual(g.last['ranks'],[9])
        g=table();g.hands[0]=cards([8],prefix='a');g.hands[1]=cards([18,18,6,7,9],prefix='b')
        g.action(0,'play',['a0']);previous=g.last
        g.action(1,'urgent',['b0','b2'],target=2)
        g.action(1,'urgent',['b1','b3'],target=3)
        self.assertEqual(g.turn,1);self.assertEqual(g.last,previous)
        self.assertEqual(g.last_seat,0);self.assertEqual(g.passes,set())
        g.action(1,'play',['b4']);self.assertEqual(g.last['ranks'],[9])
        g=table();g.hands[0]=cards([18,6],prefix='a');g.action(0,'play',['a1'])
        self.assertIn(0,g.urgent_last);self.assertEqual(g.turn,1)
        g=table();g.hands[0]=cards([18,6],prefix='a');g.action(0,'urgent',['a0','a1'],target=1)
        self.assertEqual(g.turn,1)

    def test_off_turn_urgent_can_finish_without_taking_the_current_turn(self):
        for mode in ('standard', 'trio'):
            with self.subTest(mode=mode):
                game = table(mode)
                game.hands[2] = cards([18, 6], prefix='gift')
                game.action(0, 'play', ['00'])
                last = game.last
                game.action(2, 'urgent', ['gift0', 'gift1'], target=1)
                self.assertEqual(game.turn, 1)
                self.assertIs(game.last, last)
                self.assertEqual(game.play_number, 1)
                self.assertIn(2, game.finished)
                self.assertIn('gift1', [card['id'] for card in game.hands[1]])

    def test_urgent_finish_closes_trick_when_others_have_passed(self):
        game = table()
        game.hands[3] = cards([18, 6], prefix='gift')
        game.action(0, 'play', ['00'])
        game.action(1, 'pass')
        game.action(2, 'pass')
        game.action(3, 'urgent', ['gift0', 'gift1'], target=1)
        self.assertEqual(game.turn, 0)
        self.assertIsNone(game.last)
        game.action(0, 'play', ['01'])

    def test_each_seat_retains_only_latest_public_play(self):
        g=table();g.hands[0]=cards([6,10,11],prefix='a');g.hands[1]=cards([7,14],prefix='b');g.hands[2]=cards([8,13],prefix='c');g.hands[3]=cards([9,12],prefix='d')
        for s in range(4):g.action(s,'play',[chr(97+s)+'0'])
        g.action(0,'play',['a1'])
        self.assertEqual(g.play_number,5)
        self.assertEqual([p['order'] for p in g.seat_plays],[5,2,3,4])
        self.assertEqual(g.seat_plays[0]['cards'][0]['id'],'a1')
        for s in range(1,4):g.action(s,'pass')
        self.assertIsNone(g.last);self.assertEqual(g.play_number,5)
        view=g.view(2)
        self.assertEqual(len(view['seatPlays']),4)
        self.assertNotIn('a2',str(view['seatPlays']))
        self.assertNotIn('hands',view)
        self.assertEqual(Game('standard',g.players).seat_plays,[None]*4)

    def test_last_opposite_pair_settles_and_reveals_remaining_hands(self):
        for mode in ('basic','standard'):
            g=table(mode);g.hands[0]=cards([6],prefix='a');g.hands[2]=cards([8],prefix='c')
            self.assertIsNone(g.view(0)['remainingHands'])
            g.action(0,'auto',['a0']);g.action(1,'pass');g.action(2,'auto',['c0'])
            self.assertEqual(g.phase,'over');self.assertEqual(g.winner,[0,2]);self.assertEqual(g.scores,[2,0]);self.assertEqual(g.next_main,5)
            self.assertEqual(len(g.hands[3]),5);self.assertEqual(len(g.hands[1]),5)
            for viewer in range(4):
                revealed=g.view(viewer)['remainingHands']
                self.assertEqual([len(h) for h in revealed],[0,5,0,5])
                self.assertEqual({c['id'] for c in revealed[3]},{c['id'] for c in g.hands[3]})
            with self.assertRaises(RuleError):g.action(3,'pass')
        g=table();g.hands[0]=cards([6],prefix='a');g.hands[1]=cards([7],prefix='d')
        g.action(0,'auto',['a0']);g.action(1,'auto',['d0'])
        self.assertEqual(g.phase,'play');self.assertIsNone(g.view(0)['remainingHands'])

    def test_team_winner_and_scoring(self):
        g=table();g.hands[0]=cards([5],prefix='a');g.hands[1]=cards([6],prefix='b');g.hands[2]=cards([7],prefix='c');g.hands[3]=cards([8],prefix='d')
        for seat in (0,1,2):g.action(seat,'play',[chr(97+seat)+'0'])
        self.assertEqual(g.winner,[0,2]);self.assertEqual(g.scores,[1,0]);self.assertEqual(g.next_main,4)
        g=table();g.finished=[0,3];g.hands[0]=[];g.hands[3]=[];g.hands[1]=cards([8],prefix='d');g.turn=1
        g.action(1,'play',['d0']);self.assertEqual(g.winner,[0,2]);self.assertEqual(g.scores,[0,0]);self.assertEqual(g.next_main,3)

    def test_standard_match_points(self):
        for point in (6,9,14):
            g=table('standard')
            g.options['matchPoint']=point
            g.scores=[0,point-4]
            for seat in (1,3):
                g.hands[seat]=[]
                g.finish(seat)
            self.assertFalse(g.round_complete)
            self.assertIn('1、3进入赛点',g.match_point_notice)
            self.assertIn(g.match_point_notice,g.log)
            self.assertEqual(g.next_main,point)
            self.assertEqual(g.scores,[0,point-3])
            next_game=table('standard')
            next_game.options['matchPoint']=point
            next_game.scores=g.scores[:]
            for seat in (1,0,2):
                next_game.hands[seat]=[]
                next_game.finish(seat)
            self.assertTrue(next_game.round_complete)
            self.assertIsNone(next_game.match_point_notice)
            self.assertEqual(next_game.scores,[0,0])
            self.assertEqual(next_game.next_main,3)

    def test_ace_match_point_win_and_other_mode_promotion(self):
        for mode in ('standard', 'basic', 'trio'):
            for scores, order, complete in [
                ([10, 4, 0], [0, 1], False), ([11, 4, 0], [0, 1], True),
                ([4, 11, 0], [0, 1], mode == 'trio')]:
                g = table(mode)
                g.main = 14
                g.scores = scores[:] if mode == 'trio' else scores[:2]
                for seat in (order if mode == 'trio' else [0, 2]):
                    g.hands[seat] = []
                    g.finish(seat)
                self.assertEqual(g.round_complete, complete)
                if complete:
                    self.assertEqual(g.scores, [0] * len(g.scores))
                    self.assertEqual(g.next_main, 3)
                elif scores[0] == 10:
                    self.assertEqual(g.next_main, 14)
            if mode != 'trio':
                g = table(mode)
                g.main, g.scores = 14, [11, 4]
                for seat in [0, 1, 3]:
                    g.hands[seat] = []
                    g.finish(seat)
                self.assertEqual(g.round_complete,mode=='standard')

    def test_trio_grades_advance_as_players_finish(self):
        game = table('trio')
        game.scores = [3, 1, 5]
        game.turn = 1
        game.hands = [cards([8, 9], prefix='third'), cards([5], prefix='first'), cards([7], prefix='second')]
        game.action(1, 'play', ['first0'])
        self.assertEqual(game.view(0)['scores'], [3, 3, 5])
        game.action(2, 'play', ['second0'])
        self.assertEqual(game.view(0)['scores'], [3, 3, 6])
        self.assertEqual((game.phase, game.winner, game.next_main), ('over', [1], 6))

    def test_trio_urgent_last_does_not_give_grade_to_an_unfinished_player(self):
        game = table('trio')
        game.hands = [cards([5], prefix='first'), cards([6, 7], prefix='still-playing'), cards([18], 'U', 'urgent')]
        game.action(0, 'play', ['first0'])
        self.assertEqual(game.phase, 'over')
        self.assertEqual((game.finished, game.scores), ([0, 1, 2], [2, 0, 0]))

    def test_first_finisher_team_upgrade_all_orders(self):
        for mode in ('basic','standard'):
            for order in itertools.permutations(range(4)):
                g=table(mode);g.scores=[4,7]
                for seat in order:
                    g.hands[seat]=[];g.finish(seat)
                    if g.phase=='over':break
                team=order[0]%2
                caught=3-order.index((order[0]+2)%4)
                expected=[4,7];expected[team]+=caught
                self.assertEqual(g.winner,[s for s in range(4) if s%2==team],order)
                self.assertEqual(g.scores,expected,order)
                self.assertEqual(g.next_main, list(range(3,16))[expected[team]%13],order)
                following=Game(mode,g.players,previous={'first':order[0],'main':g.next_main,'scores':g.scores})
                self.assertEqual(following.main,g.next_main)
                self.assertEqual(following.scores,expected)

    def test_team_main_tracks_each_team_across_rounds(self):
        g=table();g.scores=[8,5]
        for order, expected, next_main in (((0,2,1,3),[10,5],13),((1,0,3,2),[10,6],9),((0,1,3,2),[10,6],13)):
            g=Game('standard',g.players,previous={'main':g.next_main,'scores':g.scores})
            g.phase='play'
            for seat in order:
                g.hands[seat]=[];g.finish(seat)
                if g.phase=='over':break
            self.assertEqual(g.scores,expected)
            self.assertEqual(g.next_main,next_main)

    def test_setup_promote_and_rps(self):
        g=Game('standard',[{'name':str(i)} for i in range(4)])
        g.hands[0]=cards([7]*6+[3],prefix='a');g.hands[0][-1]['suit']='S'
        g.hands[1]=cards([8]*6+[3],prefix='b');g.hands[1][-1]['suit']='S'
        g.action(0,'promote',rank=7);g.action(1,'promote',rank=8)
        g.action(0,'reveal');g.action(1,'reveal')
        g.finish_setup()
        for s in g.confirmation_seats():g.action(s,'confirm')
        self.assertEqual(g.phase,'rps');self.assertEqual(g.main,8)
        g.action(0,'rps',value='paper');g.action(1,'rps',value='rock')
        self.assertEqual(g.phase,'play');self.assertEqual(g.turn,0)

    def test_promotion_is_optional_for_humans_and_bots(self):
        g=table();g.phase='setup';g.hands[0]=cards([15]*6+[3,3],prefix='a')
        self.assertEqual(g.bot_action(0),{'action':'confirm'})
        g.finish_setup()
        for seat in g.confirmation_seats():g.action(seat,'confirm')
        self.assertEqual(g.main,3)
        g=table();g.phase='setup';g.hands[0]=cards([4]*6+[3],prefix='a')
        self.assertEqual(g.bot_action(0),{'action':'promote','rank':4})
        g.promotions[1]=15
        self.assertEqual(g.bot_action(0),{'action':'confirm'})
        # A human remains free to choose a legal promotion even if the bot would decline.
        g=table();g.phase='setup';g.hands[0]=cards([15]*6+[3,3],prefix='a')
        g.action(0,'promote',rank=15)
        g.finish_setup()
        for seat in g.confirmation_seats():g.action(seat,'confirm')
        self.assertEqual(g.main,15)

    def test_hint_candidates_include_wild_sequences_and_suit_responses(self):
        g=table();g.hands[0]=cards([5,6,8,9],prefix='a')+cards([14],'S','w')
        moves=g.candidates(0)
        self.assertTrue(any(m['label']=='顺子' and len(m['ids'])==5 for m in moves))
        g=table(options={'advancedHui':True});g.hands[0]=cards([7,7,9],prefix='a')
        g.hands[1]=cards([5,5],'C','b')+cards([5,5],'H','c')
        g.action(0,'play',['a0','a1'])
        self.assertTrue(any(m['action']=='hui' and set(m['ids'])=={'c0','c1'} for m in g.candidates(1)))
        g=table('landlord');g.hands[0]=cards([6,6,6,6,8,9],prefix='a')
        self.assertTrue(any(m['label']=='四带二' and len(m['ids'])==6 for m in g.candidates(0)))

    def test_only_a_real_urgent_card_can_be_used_for_gifting(self):
        from game_ai import urgent_moves
        for mode in ('standard','trio'):
            with self.subTest(mode=mode):
                g=table(mode);g.turn=0
                g.hands[0]=cards([14],'S','w')+cards([6],prefix='a')
                for action in ('auto','urgent'):
                    for declaration in (18,{'w0':18},{'w0':{'rank':18,'suit':'H'}}):
                        with self.assertRaises(RuleError):
                            g.action(0,action,['w0','a0'],target=1,wildcard=declaration)
                self.assertFalse(any(m['action']=='urgent' for m in g.candidates(0)))
                self.assertEqual(list(urgent_moves(g,0,False)),[])
                g.hands[0]+=cards([18],prefix='u')
                g.action(0,'auto',['w0','u0'],target=1)
                self.assertIn('w0',[c['id'] for c in g.hands[1]])
                self.assertEqual(g.turn,0)

    def test_full_bot_games(self):
        for mode in MODES:
            for options in ({}, {'advancedHui':True,'advancedDead':True,'dlc':dict(urgent=7,aces=3,delta=True,jokers=True)}):
                with self.subTest(mode=mode,options=options):
                    g=Game(mode,[{'name':str(i),'bot':True} for i in range(MODES[mode])],options,interactive=True)
                    initial=len(g.cards)
                    g.finish_setup()
                    for step in range(1000):
                        if g.phase=='over':break
                        for seat in range(len(g.players)):
                            move=g.bot_action(seat)
                            if move:g.action(seat,**move);break
                        else:self.fail('No legal bot action')
                        live_ids=[c['id'] for h in g.hands for c in h]
                        self.assertEqual(len(live_ids),len(set(live_ids)))
                        self.assertLessEqual(len(live_ids),initial)
                    self.assertEqual(g.phase,'over')
                    self.assertTrue(g.winner)

    def test_bot_only_bombs(self):
        for mode in ('standard','trio','basic','landlord','guandan'):
            with self.subTest(mode=mode):
                g=table(mode);g.turn=0;g.landlord=0
                n=3 if mode=='basic' else 4
                g.hands[0]=cards([6]*n+[10]*n,prefix='a')
                # 四带两对 can empty both groups in 414.
                count=2*n if mode in ('standard','trio') else n
                self.assertEqual(set(g.bot_action(0)['ids']),{f'a{i}' for i in range(count)})
                g.hands[0]=cards([8]*n+[9],prefix='b')
                g.hands[1]=cards([6]*n+[10]*n,prefix='c')
                g.action(0,'play',[f'b{i}' for i in range(n)])
                self.assertEqual(set(g.bot_action(1)['ids']),{f'c{i}' for i in range(n,2*n)})

    def test_bot_only_bombs_responds_to_single_and_respects_partner(self):
        g=table('standard');g.turn=0
        g.hands[0]=cards([5,7,8,9],prefix='lead')
        g.hands[1]=cards([6]*4+[10]*4+[15]*4,prefix='b')
        g.action(0,'play',['lead0'])
        self.assertEqual(set(g.bot_action(1)['ids']),{f'b{i}' for i in range(4)})
        g=table('guandan');g.turn=0
        g.hands[0]=cards([5,7,8,9],prefix='lead')
        g.action(0,'play',['lead0'])
        g.action(1,'pass')
        g.hands[2]=cards([6]*4+[10]*4)
        self.assertEqual(g.bot_action(2),{'action':'pass'})

    def test_bot_preserves_groups_and_uses_sufficient_responses(self):
        g=table('landlord');g.landlord=0
        g.hands[0]=cards([3,4,5,6,7,8,8,8,9,9,15],prefix='a')
        move=g.bot_action(0)
        self.assertEqual([c['rank'] for c in g.hands[0] if c['id'] in move['ids']],[3,4,5,6,7])
        g=table('landlord');g.landlord=0;g.turn=1
        g.hands[1]=cards([6,8],prefix='c');g.action(1,'play',['c0'])
        g.hands[2]=cards([7,7,9,15,16,17],prefix='b')
        # Farmers pass on a safe partner's lead, even with playable larger cards.
        self.assertEqual(g.bot_action(2),{'action':'pass'})
        g.landlord=1;g.hands[1]=cards([8,10,11,12],prefix='c')
        move=g.bot_action(2)
        self.assertEqual(move['ids'],['b2'])
        g.hands[2]=cards([7,7,7,7,9,15],prefix='b')
        self.assertEqual(g.bot_action(2)['ids'],['b4'])
        g.hands[1]=cards([8],prefix='c')
        self.assertEqual(g.bot_action(2)['ids'],['b5'])
        # Hidden opponent ranks do not affect the decision; their public count does.
        g.hands[1]=cards([17],prefix='c')
        self.assertEqual(g.bot_action(2)['ids'],['b5'])
        g.hands[2]=cards([7],prefix='b')
        self.assertEqual(g.bot_action(2)['ids'],['b0'])

if __name__=='__main__':unittest.main()
