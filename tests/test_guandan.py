import unittest
from engine import Game, RuleError

PLAYERS=[dict(name=str(i),bot=True) for i in range(4)]

def cards(ranks,suits='SHCD'):
    return [dict(id=str(i),rank=r,suit=suits[i%len(suits)]) for i,r in enumerate(ranks)]

class ClassicGuandan(unittest.TestCase):
    def setUp(self):
        self.g=Game('guandan',PLAYERS)
        self.g.turn=0

    def combo(self,ranks,suits='SHCD'):
        return self.g.validate_play(0,cards(ranks,suits))[0]

    def test_shapes(self):
        self.assertEqual(len(self.g.cards),108)
        self.assertEqual(self.combo([14,15,3,4,5],'SCD')['kind'],'顺子')
        self.assertEqual(self.combo([14,14,15,15,3,3],'SC')['kind'],'三连对')
        self.assertEqual(self.combo([14]*3+[15]*3,'SC')['kind'],'钢板')
        self.assertEqual(self.combo([7]*3+[16,16])['kind'],'三带一对')
        for ranks in ([12,13,14,15,3],[16,17],[7]*3+[6],[3,3,4,4]):
            with self.assertRaises(RuleError): self.combo(ranks,'SC')

    def test_wild_and_bomb_order(self):
        self.assertEqual(self.combo([9,15,9,9])['kind'],'炸弹')
        with self.assertRaises(RuleError): self.combo([16,15])
        run=self.combo([3,15,5,6,7],'SHSSS')
        self.assertEqual(run['kind'],'同花顺')
        self.assertLess(self.combo([9]*5)['power'],run['power'])
        self.assertGreater(self.combo([9]*6)['power'],run['power'])
        self.assertEqual(self.combo([16,17,16,17])['kind'],'四大天王')

    def test_tribute(self):
        g=self.g
        g.first=g.turn=0
        g.hands[1]=cards([17,15,9])
        g.hands[3]=cards([13,15,10])
        g.collect([3,1])
        self.assertEqual(g.turn,1)
        self.assertEqual(g.tribute['offers'][0]['recipient'],0)
        self.assertEqual(g.tribute['offers'][1]['card']['rank'],13)
        self.setUp()
        g=self.g
        g.first=g.turn=0
        g.hands[1]=cards([17,17,3])
        g.collect([1])
        self.assertIsNone(g.tribute)

    def test_level_and_ace(self):
        for order,score in [([0,2],3),([0,1,2],2),([0,1,3],1)]:
            g=Game('guandan',PLAYERS)
            for i in order:
                g.hands[i]=[]
                g.finish(i)
            self.assertEqual(g.scores,[score,0])
        for partner,success in [(2,True),(3,False)]:
            g=Game('guandan',PLAYERS,previous=dict(first=0,scores=[12,5],attempts=[2,0]))
            for i in (0,1,partner):
                g.hands[i]=[]
                g.finish(i)
            self.assertEqual(g.round_complete,success)
            self.assertEqual(g.next_main,15)

    def test_teammate_inherits_and_pass_is_not_permanent(self):
        g=self.g
        g.hands[0]=cards([6])
        g.action(0,'play',['0'])
        for s in (1,2,3):g.action(s,'pass')
        self.assertEqual(g.turn,2)
        self.assertIsNone(g.last)
        g.hands[2]=cards([7,9])
        g.hands[3]=cards([10,11])
        g.hands[1]=cards([8,12])
        g.action(2,'play',['0'])
        g.action(3,'pass')
        g.action(1,'play',['0'])
        g.action(2,'pass')
        g.action(3,'play',['0'])
        self.assertEqual(g.last_seat,3)

    def test_bot_rounds(self):
        previous=None
        for _ in range(8):
            g=Game('guandan',PLAYERS,previous=previous)
            for step in range(500):
                if g.phase=='over':break
                for i in range(4):
                    move=g.bot_action(i)
                    if move:
                        g.action(i,**move)
                        break
                else:self.fail('no move')
            self.assertEqual(g.phase,'over')
            previous=None if g.round_complete else dict(first=g.finished[0],scores=g.scores,captured=g.captured,attempts=g.attempts)
