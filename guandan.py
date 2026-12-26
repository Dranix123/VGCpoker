"""Classic four-seat Guandan. Card rank 15 represents a printed two."""
from collections import defaultdict
from functools import lru_cache
import random
from engine import Game, RuleError, LABELS

LEVELS = (15, *range(3, 15))
RUN = (14, *LEVELS)


def value(rank, level):
    return 15 if rank == level else 2 if rank == 15 else rank


@lru_cache(maxsize=13)
def patterns(level):
    # (name, power, tie breaker, required ranks, required suit)
    rows = [('四大天王', 11, 17, (16, 16, 17, 17), None)]
    for rank in (*LEVELS, 16, 17):
        score = value(rank, level)
        for n, name in enumerate(('单张', '对子', '三张'), 1):
            if rank < 16 or n <= 2:
                rows.append((name, 0, score, (rank,)*n, None))
        if rank >= 16:
            continue
        for n in range(4, 11):
            rows.append(('炸弹', n, score, (rank,)*n, None))
        for pair in (*LEVELS, 16, 17):
            if pair != rank:
                rows.append(('三带一对', 0, score, (rank,)*3+(pair,)*2, None))
    for name, width, copies in [('顺子',5,1), ('三连对',3,2), ('钢板',2,3)]:
        for start in range(len(RUN)-width+1):
            ranks = tuple(r for r in RUN[start:start+width] for _ in range(copies))
            rows.append((name, 0, start, ranks, None))
            if width == 5:
                for suit in 'SHCD':
                    rows.append(('同花顺', 5.5, start, ranks, suit))
    return rows


class Guandan(Game):
    def __init__(self, mode, players, options=None, previous=None, interactive=False):
        super().__init__(mode, players, options, previous, interactive)
        self.log.clear()
        self.ai_current_round.clear()
        self.phase = 'play'
        self.main = self.next_main = LEVELS[self.scores[self.first % 2]] if self.first is not None else 15
        self.attempts = list((previous or {}).get('attempts', (0,0)))
        self.turn = self.first if self.first is not None else random.randrange(4)
        donors = (previous or {}).get('captured', [])
        if donors:
            self.collect(donors)
        self.announce('本副打'+LABELS[self.main]+'，'+players[self.turn]['name']+'先出。')

    def wild(self, card):
        return card['suit']=='H' and card['rank']==self.main

    def collect(self, donors):
        if sum(c['rank']==17 for s in donors for c in self.hands[s])==2:
            self.announce('双大王抗贡。')
            return
        offers=[]
        for donor in donors:
            hand=self.hands[donor]
            card=max((c for c in hand if not self.wild(c)),key=lambda c:value(c['rank'],self.main))
            offers.append(dict(donor=donor,card=card,returned=False))
        offers.sort(key=lambda o:(-value(o['card']['rank'],self.main),(o['donor']-self.first)%4))
        self.turn=offers[0]['donor']
        for i,o in enumerate(offers):
            receiver=(self.first+2*i)%4
            o['recipient']=receiver
            self.hands[o['donor']].remove(o['card'])
            self.hands[receiver].append(o['card'])
        self.tribute=dict(offers=offers,receivers=[o['recipient'] for o in offers],stage='return')
        self.phase='tribute'

    def returns(self,seat):
        hand=self.hands[seat]
        low=min(value(c['rank'],self.main) for c in hand)
        return [c for c in hand if value(c['rank'],self.main)<=max(10,low)]

    def action(self,seat,action,ids=None,**args):
        if self.phase=='tribute':
            if action!='tribute-return' or len(ids or [])!=1 or ids[0] not in [c['id'] for c in self.returns(seat)]:
                raise RuleError('请还不超过 10 的牌，没有时还最小牌。')
            super().action(seat,action,ids,**args)
            if not self.tribute:
                self.phase='play'
            return
        if self.phase!='play' or action not in ('auto','play','pass'):
            raise RuleError('掼蛋只能依次出牌或不出。')
        super().action(seat,action,ids,**args)

    def open_priority(self):
        return

    def inherit_lead(self,seat):
        partner=(seat+2)%4
        return partner if partner not in self.finished else self.next_seat(seat)

    def lead_shape(self,seat,cards):
        best=max(self.moves(cards,True,leading=True),key=lambda m:(m['power'],m['value']),default=None)
        return best['kind'] if best else None

    def moves(self,hand,exact=False,leading=False):
        groups=defaultdict(list)
        wild=[]
        for card in hand:
            if self.wild(card):
                wild.append(card)
            else:
                groups[card['rank'],None].append(card)
                groups[card['rank'],card['suit']].append(card)
        old=None if leading else self.last
        for name,power,score,ranks,suit in patterns(self.main):
            if len(ranks)>len(hand) or exact and len(ranks)!=len(hand):
                continue
            if old and (not power and name!=old['kind'] or (power,score)<=(old['power'],old['value'])):
                continue
            used=defaultdict(int)
            picked=[]
            missing=0
            for rank in ranks:
                pool=groups[rank,suit]
                if used[rank]<len(pool):
                    picked.append(pool[used[rank]])
                    used[rank]+=1
                elif rank<16 and missing<len(wild) and (len(hand)>len(wild) or rank==self.main):
                    picked.append(wild[missing])
                    missing+=1
                else:
                    break
            else:
                if missing==len(picked) and ranks[0]!=self.main: continue
                if name=='顺子' and len({c['suit'] for c in picked if not self.wild(c)})==1:
                    continue
                mapped={c['id']:r for c,r in zip(picked,ranks)}
                cards=[c for c in hand if c['id'] in mapped]
                yield dict(kind=name,n=len(cards),power=power,value=score,ids=[c['id'] for c in cards],
                           ranks=[mapped[c['id']] for c in cards],suits=[suit or c['suit'] for c in cards])

    def infer_play(self,seat,cards,wildcard=None):
        return 'play',self.validate_play(seat,cards)[0]

    def validate_play(self,seat,cards,action='play',wildcard=None):
        if seat!=self.turn or action!='play':
            raise RuleError('请按顺序出牌。')
        choice=max(self.moves(cards,True),key=lambda m:(m['power'],m['value']),default=None)
        if not choice:
            raise RuleError('掼蛋牌型不成立或未压过上一手。')
        return choice,False

    def candidates(self,seat):
        if self.phase!='play' or seat!=self.turn:
            return []
        moves={}
        for m in self.moves(self.hands[seat]):
            key=tuple(m['ids'])
            if key not in moves or (m['power'],m['value'])>(moves[key]['power'],moves[key]['value']):
                moves[key]=dict(m,action='play',label=m['kind'])
        return sorted(moves.values(),key=lambda m:(m['n']!=len(self.hands[seat]),m['power'],-m['n'],m['value']))

    def bot_action(self,seat):
        if self.phase=='tribute':
            if any(o['recipient']==seat and not o['returned'] for o in self.tribute['offers']):
                c=min(self.returns(seat),key=lambda x:value(x['rank'],self.main))
                return dict(action='tribute-return',ids=[c['id']])
            return None
        if self.phase!='play' or self.turn!=seat:
            return None
        moves=self.candidates(seat)
        if not moves or self.last and self.last_seat%2==seat%2 and moves[0]['n']<len(self.hands[seat]):
            return dict(action='pass')
        move=moves[0]
        if move['n']<len(self.hands[seat]):
            move=self.bomb_only_move(self.hands[seat],moves) or move
        return dict(action='play',ids=move['ids'])

    def visible_hand(self,seat):
        return sorted(self.hands[seat],key=lambda c:(value(c['rank'],self.main),c['suit']),reverse=True)

    def finish(self,seat):
        if self.hands[seat]: return
        self.finished.append(seat)
        if len(self.finished)<2: return
        first=self.finished[0]
        team=first%2
        partner=(first+2)%4
        if len(self.finished)==2 and self.finished[1]!=partner: return
        self.finished.extend(s for s in range(4) if s not in self.finished)
        self.winner=[first,partner]
        place=self.finished.index(partner)
        self.captured=self.finished[2:] if place==1 else self.finished[-1:]
        if self.main==14 and self.first is not None:
            attacking=self.first%2
            self.round_complete=team==attacking and place<3
            if not self.round_complete:
                self.attempts[attacking]+=1
                if self.attempts[attacking]>=3:
                    self.scores[attacking]=self.attempts[attacking]=0
                    self.announce('三次冲 A 未过，退回 2。')
        if self.round_complete:
            self.scores=[0,0]
            self.announce('过 A 成功，本轮结束。')
        elif self.main!=14 or self.first is None or self.first%2!=team:
            self.scores[team]=min(12,self.scores[team]+4-place)
        self.next_main=LEVELS[self.scores[team]]
        self.phase='over'
        self.announce('下一副打'+LABELS[self.next_main]+'。')
