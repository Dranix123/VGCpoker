"""Conveyor rounds and skills; shared 4A4A4 patterns stay in engine.py.

A physical card exists in exactly one hand, zone, draw pile, discard pile, or
pending reveal. Table displays are snapshots and never own physical cards.
"""
import copy
import itertools
import random
import time
from collections import Counter
from typing import NamedTuple, Optional
from engine import Game, RuleError, LABELS, RANKS, PLAIN_RANK_OFFSET, PRIORITY_ACTIONS, deck, strength, printed_rank, classifications, interpretations, wildcard_rank, valid_wildcard, has_natural_card
from conveyor_skills import SKILLS, available, can_open
from game_ai import reaction_move, rule_choice, skill_moves

SPECIALS = ('cross', 'hook', 'dot', 'press', 'dead', 'dead4')
SUITS = {'S': '黑桃', 'H': '红桃', 'C': '梅花', 'D': '方片', 'J': '', 'U': '', 'X':'★','T':'Δ'}
JUDGMENT_SUITS = {**SUITS, 'T': 'Delta', None: '无花色'}
JUDGMENT_COLORS = {'S': '黑色', 'C': '黑色', 'H': '红色', 'D': '红色', 'T': '紫色','X':'紫色'}


class Judgment(NamedTuple):
    value: int
    suit: Optional[str]
    color: Optional[str]


def card_name(card):
    return SUITS.get(card['suit'], '') + LABELS[card['rank']]


def judgment_name(card, judgment):
    name = ('Delta' if card['suit'] == 'T' else SUITS.get(card['suit'], '')) + LABELS[card['rank']]
    return f'{name}（{judgment.color or "无颜色"}，{JUDGMENT_SUITS[judgment.suit]}）'


class ConveyorRound(Game):
    def __init__(self, players, options=None, previous=None, interactive=True):
        options = {**(options or {}), 'tribute': False}
        super().__init__('standard', players, options, previous, interactive)
        self.owners = [p['owner'] for p in players]
        scores = (previous or {}).get('scores', [0, 0, 0, 0])
        self.scores = [scores[owner % 2] for owner in range(4)] if len(scores) == 2 else scores[:]
        self.initial_scores = self.scores[:]
        self.skills = [p['skill'] for p in players]
        self.secondary = [tuple(p.get('skillSet',[])[1:]) for p in players]
        self.turn_order = list(range(len(players)))
        self.pile = deck('standard', options.get('dlc', False))
        self.all_cards = {c['id']: c for c in self.pile}
        self.mutation_serial = 0
        self.discard = []
        self.destroyed = []
        self.urgent_uses = 0
        self.rotations = {}
        self.hands = [[] for _ in players]
        self.zones = [[] for _ in players]
        self.four_reports = set()
        self.resources = [dict(money=0, blood=0, boost=0, ban=0, shield=0, turns=0, turnStart=0, debt=0, suits=[], skillBan=0, prison=0, inspire=0, cycleGains=0) for _ in players]
        for seat,key in enumerate(self.skills):
            self.resources[seat].update(coerce=3 if 'coerce' in self.keys_for(seat) else 0, ban=0,
                blind=0, watch=0, party=0, bonus=0, flash=0, joy=0, loss=0, energy=0, reveal=0, lower=0)
        self.pending = []
        self.ai_reactions = {}
        self.ai_model_reactions = False
        self.bonds = []
        self.complete_owners = []
        self.drafted = set()
        self.split = set()
        self.lead_key = None
        self.direct_passes = []  # Opponents draw after the direct play's response window closes.
        self.start_turn = None
        self.judgment_cards = [[] for _ in players]
        self.previous_plays = [None for _ in players]
        self.duel_display_owner = None
        self.start_effects = {}
        self.phase = 'draft'
        self.log = []
        self.ai_current_round = []
        self.last_effective = None
        self.defer_finish = False
        self.extra_args = {}
        self._generating = False
        bonus = set()
        self.deal_counts = [0 if p.get('second') else max(SKILLS[key]['deal'] for key in self.keys_for(i)) + int(p['owner'] in bonus) for i,p in enumerate(players)]
        self.keep_counts = [0 if p.get('second') else max(SKILLS[key]['keep'] for key in self.keys_for(i)) + int(p['owner'] in bonus) for i,p in enumerate(players)]
        order = self.turn_order[:]
        if self.first is not None:
            start = order.index(self.first); order = order[start:] + order[:start]
        for index in range(max(self.deal_counts)):
            for s in order:
                if index < self.deal_counts[s]: self.gain(s, 1, initial=True)
        self.initial_counts = [len(h) for h in self.hands]
        if self.first is not None:
            self.first = self.next_opening_seat(self.first)
        self.announce('请选择开局保留的牌。')

    def announce(self, text):
        super().announce(text)
        if hasattr(self, 'action_reports'): self.action_reports.append(text)

    def playing_for_other(self, seat):
        return self.turn==seat and 'actingFor' in self.resources[seat]

    def report(self, seat):
        if self.phase=='play' and len(self.hands[seat])==4:
            self.four_reports.add(seat)

    def solo(self):
        return len({self.owners[s] for s, p in enumerate(self.players) if not p.get('bot')}) <= 1

    def name(self, seat):
        return self.players[seat]['name']

    def active(self):
        return [s for s in range(len(self.players)) if s not in self.finished]

    def next_opening_seat(self, start):
        index = self.turn_order.index(start)
        seats = self.turn_order[index:] + self.turn_order[:index]
        return next((seat for seat in seats if seat not in self.finished and all(map(can_open,self.keys_for(seat)))), None)

    def random_opening_seat(self):
        return random.choice([seat for seat in self.active() if all(map(can_open,self.keys_for(seat)))])

    def keys_for(self, seat):
        return (self.skills[seat], *self.secondary[seat])

    def skill(self, seat, key):
        return key in self.keys_for(seat) and self.active_skill(seat,key) == key

    def draw_skill(self, seat):
        replacements = {'mutation','blood','pursuit','extra','gather','request'}
        if len(self.hands[seat]) < 5: replacements.add('stash')
        if self.resources[seat].get('normalPass'): replacements.add('blaze')
        return next((k for k in self.keys_for(seat) if k in replacements and self.skill(seat,k)), None)

    def next_seat(self, seat):
        pos = self.turn_order.index(seat)
        for i in range(1, len(self.turn_order) + 1):
            nxt = self.turn_order[(pos + i) % len(self.turn_order)]
            if nxt not in self.finished: return nxt
        return seat

    def inherit_lead(self, seat):
        return self.next_seat(seat)

    def recycle(self):
        # Only urgent hand rotation returns the played cards to the pile.
        return

    def draw_card(self):
        self.recycle()
        return self.pile.pop(0) if self.pile else None

    def bottom_cards(self, cards):
        ids = {c['id'] for c in cards}
        self.discard = [c for c in self.discard if c['id'] not in ids]
        cards = list(cards)
        random.shuffle(cards)
        self.pile.extend(cards)

    def active_skill(self, seat, key=None):
        if key is None: key = self.skills[seat]
        if key not in self.keys_for(seat): return None
        if key == 'anchor' or self.protected(seat): return key
        if self.phase == 'play' and key != 'equilibrium':
            targets = [i for i in self.active() if 'equilibrium' in self.keys_for(i) and not self.resources[i]['skillBan']]
            if any(len(self.hands[seat])-len(self.hands[i])>=8 for i in targets):
                self.resources[seat]['lockedBy'] = min(targets,key=lambda i:len(self.hands[i]))
            source = self.resources[seat].get('lockedBy')
            if source in targets and len(self.hands[seat])>len(self.hands[source]): return None
            self.resources[seat].pop('lockedBy',None)
        return key if not self.resources[seat]['skillBan'] else None

    def protected(self, seat):
        r = self.resources[seat]
        return 'party' in self.keys_for(seat)

    def add_duration(self, seat, key, turns, source):
        if turns <= 0: return
        state = self.resources[seat]
        queue = state.setdefault('sources', {}).setdefault(key, [])
        if queue and queue[-1][0] == source:
            queue[-1][1] += turns
        else:
            queue.append([source, turns])
        state[key] += turns

    def ban(self, seat, turns, source=''):
        if 'anchor' not in self.keys_for(seat) and not self.protected(seat):
            self.add_duration(seat, 'ban', turns, source)

    def must_scavenge(self, seat):
        return False

    def draw_limit(self, seat, number):
        return number

    def effective_rank(self, seat, rank):
        r = self.resources[seat]
        if rank >= 16: return rank
        if self.skill(seat,'clean') and rank in (3,4,5,6) and rank!=self.main: rank=4
        amount = r['bonus'] + r['flash'] + (3 if r['party'] and r.get('partyMode')=='rank' else 0)
        if self.skill(seat,'leap'): amount += 3
        if self.skill(seat,'ascend'): amount += r['boost'] - 1
        if self.skill(seat,'chase_force'): amount += r.get('chase',0)-3+2*len(r.get('pursuitTimers',[]))
        if self.skill(seat,'equilibrium'): amount += 3*sum(len(self.hands[i])>len(self.hands[seat]) for i in self.active())
        if self.skill(seat,'blaze'): amount += r['joy']
        if not self.skill(seat,'anchor') and not self.protected(seat): amount -= int(bool(r['lower']))
        value = min(16,max(3,(16 if rank==self.main else rank)+amount))
        return self.main if value==16 else value+PLAIN_RANK_OFFSET if value==self.main else value

    def charge(self,seat,cards):
        if self.skill(seat,'coerce'):
            r=self.resources[seat]
            r['coerce']=min(5,r['coerce']+2*sum(c['rank']==18 for c in cards))

    def gained(self, seat, number, end=False, mirror=True, drawn=True):
        if not number: return
        if 'formation' in self.keys_for(seat) and len(self.hands[seat])>30:self.resources[seat]['reinforced']=True
        state = self.resources[seat]
        if hasattr(self, 'action_gains'): self.action_gains.append((seat, number))
        if drawn:
            self.announce(self.name(seat) + '获得%d张牌。' % number)
        if (not end or state['ban']) and self.skill(seat, 'encourage'):
            state['inspire'] += number
        if not end:
            for other in self.active():
                if other != seat and self.skill(other, 'imprison'):
                    state['prison'] += number
                    if state['prison'] >= 2:
                        self.ban(seat, 2*(state['prison']-1),source='禁锢')
                        self.disable_skill(seat,2*(state['prison']-1),source='禁锢')
                        self.announce(self.name(seat) + '禁锢：封禁技能并禁手%d回合。' % (2*(state['prison'] - 1)))
                        state['prison'] = 0
        if mirror: self.mirror(seat, number, end=end)
        self.report(seat)

    def maximum(self, seat):
        cards = self.hands[seat]
        value = max((self.card_value(seat, c) for c in cards), default=None)
        return [c for c in cards if self.card_value(seat, c) == value]

    def rank_value(self, rank):
        return 16 if rank == self.main else {16: 17, 17: 18, 18: 0}.get(rank, printed_rank(rank))

    def visible_hand(self, seat):
        return [{**card, 'effective':self.effective_rank(seat, card['rank']), 'urgentUses':self.urgent_uses if card['rank']==18 else 0} for card in super().visible_hand(seat)]

    def card_value(self, seat, card):
        return self.rank_value(self.effective_rank(seat, card['rank']))

    def visible_play(self, seat):
        play = self.seat_plays[seat]
        if self.judgment_cards[seat] and play is self.previous_plays[seat]:
            return None
        return play

    def judge(self, seat, card, rank_only=False):
        # Keep the public face only. A judgment is not a played or purchasable card.
        self.judgment_cards[seat].append(dict(rank=card['rank'], suit=card['suit'], **({'deepBlue':True} if card.get('deepBlue') else {})))
        rank, suit = self.effective_rank(seat, card['rank']) if rank_only else card['rank'], card['suit']
        if card['rank'] in (16, 17, 18): suit = None
        value = {16: 20, 17: 25, 18: 2}.get(rank, self.rank_value(rank))
        state = self.resources[seat]
        if self.skill(seat,'leap') and rank in (16,17): value=30
        if state.get('judgeBoost'):
            value += 5
            state['judgeBoost'] -= 1
            if suit in ('S', 'C', 'H', 'D'):
                suit = 'S' if suit in ('S', 'C') else 'H'
        color = {16: '黑色', 17: '红色', 18: '彩色'}.get(card['rank'], JUDGMENT_COLORS.get(suit))
        return Judgment(value, suit, '深蓝色' if card.get('deepBlue') else color)

    def allowed_card(self, seat, card):
        if self.skill(seat, 'gather'):
            return card['rank'] not in (15, self.main, 16, 17) and (card['rank']!=14 or card['suit']=='S')
        return True

    def harvest(self,seat,count,end=True,mirror=True):
        cards=[self.draw_card() for _ in range(min(count,len(self.pile)))]
        if cards:
            self.offer(seat,'harvest','丰收：选择自己保留的牌',cards=cards,end=end,mirror=mirror)
        return cards

    def gain(self, seat, number, initial=False, mirror=True, end=False, confirmed=False):
        if seat in self.finished or self.phase == 'over': return []
        if not initial and number>0 and self.skill(seat,'extra') and (not end or self.draw_skill(seat)=='extra'):
            return self.harvest(seat, number+6, end, mirror)
        if not initial and not confirmed and self.skill(seat,'anchor') and number>1 and self.pile:
            self.offer(seat,'anchor-draw',f'稳阵：自选抓 1 至 {number} 张',maximum=number,mirror=mirror,end=end)
            return []
        obtained = []
        rejected = []
        # Rejected cards cannot recur within this batch, even with recycling.
        for _ in range(number if initial else self.draw_limit(seat, number)):
            while True:
                card = self.draw_card()
                if card is None: break
                if not self.allowed_card(seat, card) or initial and self.skill(seat, 'redirect') and card['rank'] == 18:
                    rejected.append(card)
                    continue
                obtained.append(card)
                break
            if card is None: break
        self.discard_cards(rejected)
        self.charge(seat, obtained)
        self.hands[seat].extend(obtained)
        if not initial and obtained:
            self.gained(seat, len(obtained), end=end, mirror=mirror)
        return obtained

    def receive(self, seat, cards, mirror=True, end=False, exchange=False):
        if not exchange and self.phase == 'play' and len(cards) > self.draw_limit(seat, len(cards)): raise RuleError('平衡限制：一次最多获得一张牌。')
        accepted = [c for c in cards if self.allowed_card(seat, c)]
        rejected = [c for c in cards if not self.allowed_card(seat, c)]
        self.charge(seat, accepted)
        self.hands[seat].extend(accepted)
        self.discard_cards(rejected)
        replacements = self.gain(seat, len(rejected), mirror=False, end=end) if rejected else []
        self.gained(seat, len(accepted), end=end, mirror=False, drawn=False)
        if mirror: self.mirror(seat, len(accepted) + len(replacements), end=end)
        self.report(seat)

    def discard_cards(self, cards):
        for card in cards:
            if card['rank'] == 18:
                self.pile.append(card)
            else:
                (self.destroyed if card.get('deepBlue') else self.discard).append(card)

    def take(self, seat, cards, destination='discard', mirror=True):
        ids = {c['id'] for c in cards}
        self.hands[seat] = [c for c in self.hands[seat] if c['id'] not in ids]
        if destination == 'discard': self.discard_cards(cards)
        elif destination == 'zone': self.zones[seat].extend(cards)
        elif destination == 'bottom': self.bottom_cards(cards)
        if mirror: self.mirror(seat, -len(cards))
        self.report(seat)

    def remove(self, seat, cards):
        physical = self.select(seat, [c['id'] for c in cards])
        self.take(seat, physical)

    def mirror(self, seat, delta, end=False):
        for bond in self.active_bonds():
            if seat not in bond['seats']: continue
            other = next(s for s in bond['seats'] if s != seat)
            if other in self.finished: continue
            if delta > 0: self.gain(other, delta, mirror=False, end=end)

    def active_bonds(self):
        return [b for b in self.bonds if self.skill(b['owner'], 'bond')]

    def offer(self, seat, kind, title, **data):
        if seat not in self.finished and self.phase != 'over':
            self.pending.append(dict(seat=seat, kind=kind, title=title, **data))

    def finishing_turn(self, seat):
        resource = self.resources[seat]
        return min(resource['turns'], resource['turnStart']) >= 2

    def finish(self, seat):
        if self.phase == 'over' or self.defer_finish or self.hands[seat] or self.zones[seat] or seat in self.finished: return
        # Pending choices resolve after turns advances; the third turn must actually have started.
        if any(q['seat']==seat and q['kind'] in ('harvest','harvest-gift') for q in self.pending):return
        if not self.finishing_turn(seat):
            if self.skill(seat, 'mutation'): self.mutation_draw(seat)
            elif self.skill(seat,'extra') and self.pile:
                self.hands[seat].append(self.draw_card())
                self.gained(seat,1,end=True)
            else: self.gain(seat, 1, end=True)
            self.resources[seat]['earlyRefill'] = True
            return
        owner = self.owners[seat]
        if owner in self.complete_owners: return
        self.complete_owners.append(owner)
        place = len(self.complete_owners)
        if place <= 2: self.scores[owner] = min(11, self.scores[owner] + 3 - place)
        for s, o in enumerate(self.owners):
            if o == owner and s not in self.finished: self.finished.append(s)
        self.cancel_choices(lambda q: q['seat'] in self.finished)
        if self.priority:
            for group in ('pending', 'bots'): self.priority[group] = [s for s in self.priority[group] if s not in self.finished]
            if not self.priority['pending'] and not self.priority['bots']: self.priority = None
        self.announce(self.name(seat) + '完成出牌，第%d名。' % len(self.complete_owners))
        active_owners = [o for o in range(4) if o not in self.complete_owners]
        first_out_ends_round = self.options.get('firstOutEndsRound', False)
        if first_out_ends_round or len(active_owners) <= 1 or not self.play_number and self.next_opening_seat(self.turn) is None:
            first = self.complete_owners[0]
            self.winner = [s for s, owner in enumerate(self.owners) if owner == first]
            self.round_complete = first_out_ends_round or self.main == 14
            self.next_main = 3 if self.round_complete else RANKS[self.scores[first]]
            self.captured = []
            self.phase = 'over'
            self.priority = None
            self.cancel_choices(lambda q: True)
            self.announce('本局结束。')

    def cancel_choices(self, predicate):
        kept = []
        for q in self.pending:
            if not predicate(q): kept.append(q); continue
            if q['kind'] in ('harvest','harvest-gift'):
                self.hands[q['seat']].extend(c for c in q['cards'] if c['rank']==18)
                self.discard_cards(c for c in q['cards'] if c['rank']!=18)
            elif q['kind'] == 'stars': self.pile = q['cards'] + self.pile
            elif q['kind'] == 'retain': self.bottom_cards(q['cards'])
        self.pending = kept

    def transformed(self, seat, cards, args=None):
        result = [{**c, 'printedRank': c['rank'], 'rank': self.effective_rank(seat, c['rank'])} for c in cards]
        if (args or {}).get('double'):raise RuleError('请先拆解加入手牌，再选择出牌。')
        return result

    def validate_play(self, seat, cards, action='play', wildcard=None):
        if self.direct_passes and action == 'play':
            raise RuleError('请先完成特殊出牌的响应和摸牌。')
        if not self.play_number and not all(map(can_open,self.keys_for(seat))):
            raise RuleError('开局只保留一张牌的技能不能首出。')
        self._validating_seat = seat
        transformed = self.transformed(seat, cards, self.extra_args)
        if any(c['rank'] == 18 for c in transformed): raise RuleError('急牌请单独选择效果使用。')
        old_hui, old_pattern = self.hui_used, self.pattern
        old_advanced = self.options.get('advancedHui', False)
        state=self.resources[seat]
        declaration = wildcard
        wild_skill = self.skill(seat,'wild')
        if wild_skill and isinstance(wildcard,dict):
            wildcard=wildcard.copy()
            if not has_natural_card(transformed, wildcard):
                raise RuleError('使用赖子时至少保留一张原点数、原花色的牌。')
            for card in transformed:
                v=wildcard.get(card['id'])
                if v is not None and wildcard_rank(v) in (16,17):
                    if card['printedRank'] not in (13,14) or len(cards)<2:raise RuleError('赖子指定无效。')
                    card['rank']=card['printedRank']=wildcard_rank(v)
                    card['suit']='J'
                    del wildcard[card['id']]
            wildcard=wildcard or None
        if self.skill(seat,'formless') and action=='hui' and not state.get('freeForm'):
            self.hui_used = False
            self.options['advancedHui'] = True
        try:
            old = self.last
            natural = [c['rank'] for c in cards]
            aces = natural.count(14)
            # Grade 4A4 on printed faces before any skill-based rank shifts.
            if (action == 'play' and seat == self.turn and len(cards) >= 3
                    and set(natural) <= ({4,13,14} if wild_skill else {4,14})
                    and (not old or old.get('direct') and seat == self.last_seat
                         or old.get('special') in ('play','hui'))):
                best = None
                if len(cards) >= 5 and (aces or wild_skill):
                    options = interpretations(cards, 'standard', self.main, declaration, all_aces=wild_skill)
                    best = max((c for c in options if c['kind']=='4A4'), key=lambda c:c['power'], default=None)
                elif self.skill(seat,'formation') and aces==1 and len(cards) in (3,4):
                    best = classifications([4,4,4,14,14], 'standard', self.main)[0]
                    best.update(power=100+len(cards), n=len(cards), ranks=natural)
                if best and (not old or old.get('direct') and seat == self.last_seat or
                             (best['power'],best['value']) > (old['power'],old['value'])):
                    best.setdefault('suits', [c['suit'] for c in cards])
                    return best, False
            self.pattern = None
            if action=='play' and seat==self.turn and (self.skill(seat,'formation') or state.get('partyMode')=='bomb' and state['party'] or self.protected(seat) or state.get('bomb')):
                eligible = {c['id'] for c in transformed if c.get('printedRank') == 14 and c['suit'] == 'S'} if aces < len(cards) else set()
                if isinstance(wildcard, dict) and (not set(wildcard) <= eligible or any(not valid_wildcard(v) for v in wildcard.values())): raise RuleError('赖子指定无效。')
                if wildcard is not None and not isinstance(wildcard, dict) and not valid_wildcard(wildcard): raise RuleError('赖子指定无效。')
                declared = [wildcard.get(c['id'], 14) if isinstance(wildcard, dict) else wildcard or 14 for c in transformed]
                rr = [wildcard_rank(v) if c['id'] in eligible else c['rank'] for c, v in zip(transformed, declared)]
                suits = [v.get('suit', c['suit']) if c['id'] in eligible and isinstance(v, dict) else c['suit'] for c, v in zip(transformed, declared)]
                inspired=len(rr)==1 and state.get('bomb') and self.skill(seat,'encourage')
                formation=self.skill(seat,'formation') and (not self.pile or state.get('reinforced'))
                triple=formation or self.protected(seat) or (state['party'] and state.get('partyMode')=='bomb')
                pair=(self.skill(seat,'formation') and not self.pile) or (self.protected(seat) and state['party'])
                if (inspired or len(rr)==1 and self.protected(seat) and state['party'] or len(rr)==2 and pair or len(rr)==3 and triple or self.protected(seat) and len(rr)>=4) and len(set(rr))==1:
                    old = self.last if not (self.last and self.last.get('direct') and seat == self.turn) else None
                    power=4 if inspired else len(rr)+int(bool(self.protected(seat) and len(rr)>=3))
                    combo=dict(kind='炸弹',n=len(rr),value=strength(rr[0],self.main),power=power,ranks=rr,suits=suits,inspired=bool(inspired))
                    if not old or old.get('special') in ('play','hui') and (power,combo['value'])>(old['power'],old['value']):
                        return combo,False
            leading = not old or old.get('direct') and self.last_seat==seat
            if self.skill(seat,'leap') and len(transformed)==1 and transformed[0]['rank'] in (16,17) and action=='play' and seat==self.turn:
                if leading or old.get('special') in ('play','hui') and old['kind']=='单张' and old['value']<30:
                    return dict(kind='单张',n=1,value=30,power=0,ranks=[transformed[0]['rank']],suits=['J']),False
            try:
                combo,direct=super().validate_play(seat,transformed,action,wildcard,all_aces=self.skill(seat,'wild'))
            except RuleError:
                if not self.skill(seat,'formless') or seat!=self.turn or leading or old.get('special') not in ('play','hui'):raise
                probe=copy.copy(self)
                probe.last=None
                combo,direct=Game.validate_play(probe,seat,transformed,'play',wildcard)
                if state.get('freeForm') and action=='play':
                    combo['irregular']=True
                elif not state.get('freeForm') and action=='hui' and combo['kind']==old.get('baseKind',old['kind']) and combo['n']==old['n']:
                    combo['baseKind']=combo['kind'];combo['kind']='回'
                else:raise
            combo.setdefault('suits', [c['suit'] for c in transformed])
            combo['displayCards'] = [dict(c) for c in transformed]
            return combo, direct
        finally:
            self.hui_used, self.pattern = old_hui, old_pattern
            self.options['advancedHui'] = old_advanced

    def hui_profile(self, combo, cards):
        profile = super().hui_profile(combo, cards)
        if profile is not None and self.skill(getattr(self, '_validating_seat', self.turn), 'formless') and not self.resources[self._validating_seat].get('freeForm'):
            return sum(n for _, n in profile)
        return profile

    def lead_shape(self, seat, cards):
        # Hand size can change effective ranks. Evaluate with that remainder and
        # with free lead, preserving the current round's options and play state.
        probe = copy.copy(self)
        probe.hands = self.hands[:]
        probe.hands[seat] = cards
        probe.options = self.options.copy()
        probe.turn, probe.last, probe.priority = seat, None, None
        probe.direct_passes, probe.extra_args = [], {}
        try:
            return probe.validate_play(seat, cards)[0]['kind']
        except RuleError:
            return None

    def candidates(self, seat):
        if self.phase != 'play' or seat in self.finished or self.resources[seat]['ban']: return []
        if self._generating: return []
        previous_args = self.extra_args
        self._generating = True
        self._validating_seat = seat
        try:
            moves = [m for m in super().candidates(seat) if m['action'] != 'urgent']
            # Generate using effective rank groups too; candidate validation still
            # reads physical cards and applies the transform exactly once.
            hand = self.hands[seat]
            transformed = self.transformed(seat, hand)
            groups = {}
            for c in transformed:
                if c['rank'] != 18: groups.setdefault(c['rank'], []).append(c['id'])
            sets = []
            shifted = any(a['rank'] != b['rank'] for a, b in zip(hand, transformed))
            for rank,group in groups.items():
                if shifted and len(group)>=3:
                    wings=[ids for r,ids in groups.items() if r!=rank and r not in (16,17)]
                    wings.append([i for r in (16,17) if r!=rank for i in groups.get(r,[])])
                    pairs=[ids[i:i+2] for ids in wings for i in range(0,len(ids)-1,2)]
                    for size in range(3,len(group)+1):
                        for n in range(1,min(size-2,len(pairs))+1):
                            sets.append(group[:size]+[i for pair in pairs[:n] for i in pair])
                if len(group)>=3 and rank not in (16,17) and groups.get(16) and groups.get(17):
                    sets.append(group[:3]+groups[16][:1]+groups[17][:1])
                sets.extend(group[:n] for n in range(1, len(group) + 1))
            fours = [c['id'] for c in hand if c['rank'] == 4]
            aces = [c['id'] for c in hand if c['rank'] == 14]
            minimum_aces = 1 if self.skill(seat, 'formation') else 2
            for n in range(minimum_aces + 1, len(fours) + 1):
                for a in range(minimum_aces, min(n - 1, len(aces)) + 1):
                    sets.append(fours[:n] + aces[:a])
            max_group = max(map(len, groups.values()), default=0)
            for multiple, minimum in [(1, 5), (2, 3), (3, 2)] + ([(size, 2) for size in range(4, max_group + 1)] if shifted else []):
                for start in range(3, 15):
                    ids = []
                    for end in range(start, 15):
                        group = groups.get(end, []) + (groups.get(end + PLAIN_RANK_OFFSET, []) if end == self.main else [])
                        if len(group) < multiple: break
                        ids += group[:multiple]
                        width = end - start + 1
                        if width < minimum: continue
                        sets.append(ids[:])
                        if shifted and multiple >= 3:
                            used = set(ids)
                            others = [[cid for cid in cards if cid not in used] for cards in groups.values()]
                            singles = [card for cards in others for card in cards]
                            pairs = [cards[i:i+2] for cards in others for i in range(0,len(cards)-1,2)]
                            for units in range(1, multiple - 1):
                                count = width * units
                                if len(singles) >= count: sets.append(ids + singles[:count])
                                if len(pairs) >= count: sets.append(ids + [card for pair in pairs[:count] for card in pair])
            if len(hand) <= 8:
                for n in range(1, len(hand) + 1):
                    sets.extend([c['id'] for c in part] for part in itertools.combinations(hand, n))
            seen = {(m['action'], tuple(sorted(m['ids']))) for m in moves}
            for ids in sets:
                for action in ('play', 'hui') + SPECIALS:
                    if (action, tuple(sorted(ids))) in seen: continue
                    try:
                        combo, _ = self.validate_play(seat, self.select(seat, ids), action)
                        moves.append(dict(action=action, ids=ids, label=combo['kind'], n=combo['n'], value=combo['value'], power=combo['power']))
                        seen.add((action, tuple(sorted(ids))))
                    except RuleError: pass
            return sorted(moves, key=lambda m: (m['power'], -m['n'], m['value']))
        finally:
            self.extra_args = previous_args
            self._generating = False

    def play_skill_blocked(self, seat, key=None):
        # Only abilities that replace or modify a play require a playable turn.
        return bool(self.resources[seat]['ban'] and (key or self.skills[seat]) in
                    ('stars','ascend', 'coerce', 'encourage', 'judgment', 'redirect', 'double'))

    def forced_pass(self, ordinary=False):
        if self.pending or self.direct_passes: return False
        if self.phase == 'play' and self.resources[self.turn]['ban']: return True
        if self.phase == 'play' and any(self.effective_rank(self.turn, card['rank']) == 18 or card['rank'] == 14 and card['suit'] == 'S' and not self.skill(self.turn, 'wild') for card in self.hands[self.turn]): return False
        if not super().forced_pass(ordinary):
            return False
        return not any(skill_moves(self, self.turn, []))

    def priority_paused(self):
        return bool(self.pending and not (self.players[self.pending[0]['seat']].get('bot') or self.players[self.pending[0]['seat']].get('autoplay'))) or super().priority_paused()

    def open_priority(self):
        if getattr(self, '_defer_priority', False): return
        super().open_priority()
        if self.priority:
            start = self.turn_order.index(self.last_seat)
            order = self.turn_order[start:] + self.turn_order[:start]
            for group in ('pending', 'bots'):
                eligible = set(self.priority[group])
                self.priority[group] = [s for s in order if s in eligible and not self.resources[s]['ban']]
            if not self.priority['pending'] and not self.priority['bots']: self.priority = None

    def priority_paused(self):
        return not self.pending and super().priority_paused()

    def announce_free_lead(self, seat):
        # Conveyor announces in free_lead after the draw queue is settled.
        pass

    def free_lead(self, previous=None):
        if self.phase != 'play' or not self.play_number or not (self.last is None or self.last.get('direct') and self.last_seat == self.turn): return
        key = (self.turn, self.play_number)
        if key == self.lead_key: return
        self.lead_key = key
        seat = self.turn
        super().announce_free_lead(seat)
        for mark in self.resources[seat]['suits'][:]:
            if mark in 'SH' and 'anchor' not in self.keys_for(seat) and not self.protected(seat): self.add_duration(seat,'lower',2 if mark=='S' else 1,'烙印')
            if mark in 'HC': self.disable_skill(seat,2 if mark=='C' else 1,source='烙印')
        if getattr(self,'party_owner',None)!=seat:
            self.party_lead(seat)
            if self.party_owner == seat:
                self.duel_display_owner = seat
        if self.skill(seat, 'redemption'): self.clear_display(seat)
        if self.skill(seat, 'encourage') and self.resources[seat]['inspire']:
            self.offer(seat, 'inspire', '激励：每消耗一枚印记可弃置一张牌', maximum=self.resources[seat]['inspire'])
        if self.skill(seat, 'shadow'):
            targets = {self.next_seat(seat), self.resources[seat].get('covered')} - {None, seat}
            for target in targets & set(self.active()):
                if 'anchor' not in self.keys_for(target) and not self.protected(target):
                    self.add_duration(target,'reveal',1,'阴影')
                    self.add_duration(target,'lower',1,'阴影')
                self.disable_skill(target,source='阴影')
        if self.skill(seat,'bond'):
            self.offer(seat,'bond','灵魂绑定：是否更换绑定对象？')
        if self.skill(seat, 'duel'):
            self.offer(seat, 'duel-start', '是否发起死斗？')
        if self.skill(seat, 'debt'):
            for target in self.active():
                number = self.resources[target]['debt']
                self.resources[target]['debt'] = 0
                if target != seat and number:
                    self.gain(target, number); self.disable_skill(target, number,source='奉还')

    def clear_display(self, seat):
        kinds = set()
        fields = ('money', 'blood', 'boost', 'debt', 'suits', 'marks', 'prison', 'inspire', 'judgeBoost','coerce','loss','joy')
        for other in self.active():
            state = self.resources[other]
            for key in fields:
                if key == 'blood' and state[key]:
                    if state[key] > 1: kinds.add(key)
                    state[key] = 1
                    continue
                if state.get(key): kinds.add('judgment' if key.startswith('judge') else key)
                state[key] = [] if key == 'suits' else 0
            self.discard_cards(state.pop('markCards', []))
            self.discard_cards(self.zones[other]); self.zones[other] = []
        self.announce(self.name(seat) + '清除了展示区与%d种印记。' % len(kinds))
        if kinds: self.offer(seat, 'redemption', '救赎：可自选弃置至多%d张牌' % (2*len(kinds)), maximum=2*len(kinds))
        elif len(self.active())>2:self.offer(seat,'redeem-ban','救赎：选择禁手目标',targets=[x for x in self.active() if x!=seat],count=len(self.active())-2)
        order = [seat] + [other for other in self.turn_order if other != seat]
        for other in order:
            if self.phase == 'over': break
            self.finish(other)

    def disable_skill(self, seat, turns=1, source=''):
        if self.skill(seat, 'anchor') or self.protected(seat):
            self.announce(self.name(seat) + '以稳阵免疫技能封禁。')
            return
        shadow = any(self.skill(other, 'shadow') for other in self.active())
        self.add_duration(seat, 'skillBan', turns, source)
        if shadow:
            self.ban(seat,1,source='阴影')
            if self.hands[seat]:
                self.take(seat,[random.choice(self.hands[seat])])
                self.finish(seat)
        self.announce(self.name(seat) + '技能封禁%d回合' % turns + ('，并禁手一回合。' if shadow else '。'))
        if shadow and self.priority:
            for group in ('pending', 'bots'):
                self.priority[group] = [s for s in self.priority[group] if s != seat]
            if not self.priority['pending'] and not self.priority['bots']: self.priority = None

    def enter_turn(self):
        if self.phase != 'play': return
        if not self.play_number and not all(map(can_open,self.keys_for(self.turn))):
            self.turn = self.next_opening_seat(self.turn)
        if self.playing_for_other(self.turn): return
        if self.start_turn == (self.turn, self.resources[self.turn]['turns']): return
        self.start_turn = (self.turn, self.resources[self.turn]['turns'])
        seat = self.turn
        # A free-lead duel resolves before enter_turn.
        if self.duel_display_owner != seat:
            self.judgment_cards[seat].clear()
        self.duel_display_owner = None
        self.previous_plays[seat] = self.seat_plays[seat]
        self.start_effects[seat] = self.turn_effects(seat)
        self.resources[seat]['turnStart'] = self.resources[seat]['turns']
        self.resources[seat]['cycleGains'] = 0
        if not self.hands[seat] and not self.zones[seat]:
            self.finish(seat)
            if self.phase == 'over': return
            if seat in self.finished or not self.resources[seat]['ban']:
                if seat not in self.finished: self.resources[seat]['turns'] += 1
                self.turn = self.next_seat(seat); self.enter_turn()
                return
        if self.skill(seat,'stars') and self.pile:
            self.offer(seat,'star-count','守望：选择查看张数，0 为跳过',maximum=min(len(self.pile),2*len(self.active())))
        if self.skill(seat, 'pursuit') and not self.resources[seat]['ban']:
            if self.last and not (self.last.get('direct') and self.last_seat == seat) and not self.candidates(seat):
                for _ in range(5):
                    if not self.gain(seat, 1) or self.candidates(seat): break

    def add_suit_mark(self, seat, suit):
        if seat not in self.active(): return
        marks = self.resources[seat]['suits']
        marks.append(suit)
        self.announce(self.name(seat) + '获得' + SUITS[suit] + '烙印。')
        while len(marks) >= 2:
            pair = sorted(marks[:2]); del marks[:2]
            self.suit_effect(seat, pair)

    def suit_effect(self, seat, pair):
        code = ''.join(pair)
        self.announce(self.name(seat) + '结算烙印。')
        if self.protected(seat): return
        self.ban(seat,{'SS':2,'HS':1,'CS':1,'DS':3}.get(code,0),source='烙印')
        if code=='DD': self.gain(seat,1)
        count={'HH':2,'HS':1,'CH':1,'DH':3}.get(code,0)
        if count: self.discard_max(seat,count)
        turns={'CC':3,'CS':2,'CH':2,'CD':5}.get(code,0)
        if turns: self.disable_skill(seat,turns,source='烙印')

    def discard_max(self, seat, count):
        if count <= 0 or seat in self.finished: return
        maximum = self.maximum(seat)
        if not maximum: return
        if len(maximum) > 1:
            self.offer(seat, 'maximum', '选择弃置的一张最大牌', cards=copy.deepcopy(maximum), left=count)
            return
        self.take(seat, maximum)
        self.finish(seat)
        if seat not in self.finished: self.discard_max(seat, count - 1)

    def turn_effects(self, seat):
        return {key for key in ('ban', 'shield', 'skillBan','blind','reveal','lower') if self.resources[seat][key]}

    def mutation_draw(self, seat):
        self.mutation_serial += 1
        card = dict(id=f'mut-{self.mutation_serial}', rank=random.randint(3, 15),
                    suit=random.choice('SHCD'), deepBlue=True)
        self.all_cards[card['id']] = card
        self.hands[seat].append(card)
        self.gained(seat, 1, end=True)

    def mutation_targets(self, seat, acting):
        if (seat not in self.active() or self.owners[seat] == self.owners[acting]
                or self.resources[seat].get('mutationUsed')
                or not self.skill(seat, 'mutation')):
            return []
        order = self.turn_order
        i = order.index(acting)
        ring = order[i+1:] + order[:i]
        return [s for s in ring[:ring.index(seat)] if s in self.active()
                and self.owners[s] != self.owners[acting]]

    def mutate(self, seat, acting):
        targets = self.mutation_targets(seat, acting)
        if not targets: raise RuleError('异变无法发动或中间没有玩家。')
        self.resources[seat]['mutationUsed'] = True
        for target in targets: self.ban(target, 1, source='异变')
        self.announce(self.name(seat) + '发动异变，目标：' + '、'.join(map(self.name, targets)) + '。')

    def end_deal(self, seat, played=True, immediate=False, effects=None, draw=True, responded=False):
        if effects is None: effects = self.turn_effects(seat)
        if self.pending and not immediate:
            self.pending.append(dict(seat=seat, kind='_end-deal', played=played, effects=effects, draw=draw))
            return
        if seat in self.finished or self.phase == 'over': return
        state = self.resources[seat]
        if draw and not responded and not state.get('skipDraw') and not state.get('earlyRefill'):
            for other in self.active():
                if 'mutation' not in self.keys_for(other): continue
                targets = self.mutation_targets(other, seat)
                if targets:
                    self.offer(other, 'mutation-window', self.name(seat)+'抽牌前 · 异变（10 秒）',
                               acting=seat, targets=targets)
            if self.pending:
                self.pending.append(dict(kind='_end-deal', seat=seat, played=played,
                                         effects=effects, draw=draw, responded=True))
                return
        if draw: self.deal_after_action(seat, played, effects)
        if self.pending:
            self.pending.append(dict(seat=seat, kind='_turn-end', effects=effects, draw=draw))
        else:
            self.complete_action(seat, effects, draw)

    def complete_action(self, seat, effects, draw):
        if draw and self.skill(seat, 'stash') and self.hands[seat]:
            self.offer(seat, 'stash', '藏拙：选择存入展示区的手牌', effects=sorted(effects))
        else:
            self.tick_effects(seat, effects)

    def tick_effects(self, seat, effects):
        r=self.resources[seat]
        for key in effects:
            r[key]=max(0,r[key]-1)
            queue=r.get('sources',{}).get(key)
            if queue:
                queue[0][1]-=1
                if not queue[0][1]: queue.pop(0)
        if r.get('pursuitTimers'): r['pursuitTimers']=[n-1 for n in r['pursuitTimers'] if n>1]
        if r.get('freeForm'):
            r['energy']=max(0,r['energy']-8)
            r['freeForm']=bool(r['energy'])

    def party_lead(self,seat):
        self.party_owner=seat if self.skill(seat,'party') else None
        for state in self.resources:
            state['party']=0
            state.pop('partyMode',None)
        if self.skill(seat,'party'):
            card=self.draw_card()
            virtual=card is None
            if virtual:
                card=random.choice(deck('standard'))
            else:
                self.discard_cards([card])
            self.judge(seat,card)
            n=card['rank']
            mode='rank' if n<=4 or card['rank'] in (14,15) else 'extra' if n<=8 else 'bomb' if n<=12 else 'refresh'
            if card['rank']>=16:mode='refresh'
            for other in self.active():
                if not self.resources[other]['party']:self.resources[other].update(party=1,partyMode=mode)
            effect={'rank':'手牌增加3级','extra':'额外抽4张','bomb':'三张起炸','refresh':'换手牌'}[mode]
            self.announce(self.name(seat)+'狂欢判定：'+('（虚拟牌）' if virtual else '')+card_name(card)+'，'+effect+'，直到其他玩家取得自由牌权。')

    def deal_after_action(self, seat, played, effects):
        state, key = self.resources[seat], self.draw_skill(seat)
        skip=state.pop('skipDraw',False)
        if state.pop('earlyRefill', False) or skip: return
        if 'shield' in effects and key!='blood':
            self.announce(self.name(seat)+'免本次发牌。')
            return
        if key == 'mutation':
            if self.pile: self.mutation_draw(seat)
            else: self.offer(seat, 'mutation-draw', '异变：牌堆已空，是否生成一张深蓝色牌？')
            return
        if state.pop('normalPass',False) and key=='blaze' and not played:
            state['joy']=max(0,state['joy']-1)
            card=self.draw_card()
            if not card:return
            self.discard_cards([card])
            judgment=self.judge(seat,card)
            self.announce(self.name(seat)+'爆燃判定：'+judgment_name(card,judgment))
            if judgment.color!='红色':return
        if state['party']:
            mode=state.get('partyMode')
            if mode=='extra':
                if self.skill(seat,'anchor'):self.gain(seat,5,end=True);return
                self.gain(seat,4,end=True)
            if mode=='refresh':
                old=self.hands[seat][:]
                if self.gain(seat,len(old)+1,end=True):self.take(seat,old);self.finish(seat)
                return
        if key == 'blood':
            if not played: state['blood'] += 1
            self.trim_blood(seat)
            return
        if key == 'pursuit': return
        if key == 'extra':
            self.harvest(seat,6)
            return
        if key == 'stash' and len(self.hands[seat]) < 5: return
        bound = any(seat in b['seats'] for b in self.active_bonds())
        if self.pile and (key in ('gather', 'request') or bound) or key == 'request':
            maximum = 6 if key == 'gather' else 2 if bound else 1
            self.offer(seat, 'deal', '选择结束发牌方式', maximum=maximum, skill=key)
        else: self.gain(seat, 1, end=True)

    def trim_blood(self, seat):
        count = len(self.hands[seat]) - self.resources[seat]['blood']
        if count < 0:
            self.gain(seat, -count, end=True)
        if count > 0:
            self.offer(seat, 'discard', '嗜血：弃置%d张，保留%d张' % (count, self.resources[seat]['blood']), count=count)

    def price(self, card):
        rank=card['rank']
        return 20 if rank==self.main else {16:25,17:30,18:0}.get(rank,printed_rank(rank))

    def after_action(self, seat, old_last, old_play, ordinary, effects):
        play = self.seat_plays[seat] if self.play_number != old_play else None
        if play:
            # Expanded representations retain their originals for display.
            if play and play.get('displayCards'):
                physical = {c['id']: c for c in self.discard + self.pile}
                play['cards'] = [{**physical.get(c['id'].split(':')[0], c), 'id': c['id']} for c in play['displayCards']]
                if self.last is not None: self.last['cards'] = play['cards']
            if self.skill(seat, 'blood'): self.resources[seat]['blood'] = max(0, self.resources[seat]['blood'] - 1)
            r=self.resources[seat]
            r['flash']=0
            if self.skill(seat,'formless') and play.get('special')=='hui' and old_last and not r.get('freeForm'):
                def profile(p):
                    suits=p.get('suits') or [c['suit'] for c in p['cards']]
                    return Counter(suits[i] for group in self.body_groups(p) for i in group)
                r['energy']=min(100,r['energy']+(50 if profile(play)==profile(old_last) else 20))

            if play.get('irregular'):r['energy']=max(0,r['energy']-8)
            if play.get('power') and self.skill(seat,'blaze'):r['joy']+=2
            if play.get('inspired'):r['bomb']=False
            if self.skill(seat, 'money'): self.resources[seat]['money'] += sum(map(self.price,play['cards']))
            self.resources[seat]['covered'] = old_last['seat'] if old_last else None
            if old_last and self.skill(seat, 'debt'): self.resources[old_last['seat']]['debt'] += 1
            if (self.phase == 'play' and old_last and not (ordinary and old_last.get('direct') and play['special'] == 'play')
                    and old_last['seat'] != seat and old_last['seat'] in self.active() and self.skill(seat, 'suitmark')):
                suits = list(dict.fromkeys(s for s in play.get('suits', []) if s in ('S', 'H', 'C', 'D'))) or list('SHCD')
                if not any(s in ('S','H','C','D') for s in play.get('suits',[])) and not all(x['rank'] in (16,17) for x in play['cards']): suits=[random.choice(suits)]
                if len(suits) == 1 or seat in self.finished:
                    self.add_suit_mark(old_last['seat'], suits[0])
                else:
                    self.offer(seat, 'suitmark', '烙印：选择赋予对方的花色', target=old_last['seat'], suits=suits)
            if self.skill(seat,'reflux') and play['n']>=3:
                for target in self.active():
                    if target!=seat:
                        self.disable_skill(target,3,source='回收')
                        if not self.protected(target):self.add_duration(target,'blind',1,'回收')
            for other in self.active():
                if other != seat and self.skill(other, 'money') and self.resources[other]['money'] >= 1:
                    cards = [c for c in self.discard if c['id'] in {x['id'].split(':')[0] for x in play['cards']}]
                    budget=self.resources[other]['money']
                    cards=[c for c in cards if 0<self.price(c)<=budget]
                    if cards:self.offer(other,'buy',f'聚宝：余额 {budget}，可多选或放弃', cards=copy.deepcopy(cards),prices={c['id']:self.price(c) for c in cards},maximum=len(cards))
        proxy=self.resources[seat].pop('actingFor',None)
        if proxy is not None:
            self.resources[proxy].pop('proxy',None)
            if not play:
                self.discard_max(seat,1);self.disable_skill(seat,source='替身')
            self.resources[proxy]['turns']+=1
            self.end_deal(proxy,played=bool(play))
            if not play:self.turn=self.next_seat(proxy)
            elif not play.get('direct'):
                # The substitute plays in the owner's turn slot.
                self.last_seat=proxy
                self.turn=self.next_seat(proxy)
            return
        if ordinary or self.play_number != old_play:
            self.resources[seat]['turns'] += 1
            if self.resources[seat]['turns'] >= 3: self.finish(seat)
            self.end_deal(seat, played=self.play_number != old_play, effects=effects)

    def action(self, seat, action, ids=None, **args):
        if getattr(self, '_in_action', False): return Game.action(self, seat, action, ids, **args)
        self._in_action = True
        self._acting = seat
        try:
            result = self.execute_action(seat, action, ids, **args)
            self.settle()
            return result
        finally:
            self._in_action = False
            self._acting = None
            for target, resource in enumerate(self.resources):
                if 'formation' in self.keys_for(target) and len(self.hands[target])>30:resource['reinforced']=True
                if not any(q['kind'] == '_end-deal' and q['seat'] == target for q in self.pending): resource.pop('earlyRefill', None)

    def reaction_key(self):
        return self.turn, self.play_number, self.resources[self.turn]['turns']

    def settle(self):
        if self.phase == 'play' and self.last and set(self.active()) - {self.last_seat} <= self.passes:
            self.turn = self.last_seat if self.last_seat not in self.finished else self.inherit_lead(self.last_seat)
            self.last = None; self.passes.clear(); self.priority = None; self.hui_used = False
        if self.phase == 'play' and self.turn in self.finished: self.turn = self.next_seat(self.turn)
        while self.pending and self.pending[0]['kind'] in ('_end-deal', '_reflux-draw', '_turn-end', '_auto-pass'):
            q = self.pending.pop(0)
            remaining, self.pending = self.pending, []
            if q['kind'] == '_end-deal':
                self.end_deal(q['seat'], q['played'], immediate=True, effects=q['effects'], draw=q['draw'], responded=q.get('responded', False))
            elif q['kind'] == '_turn-end':
                self.complete_action(q['seat'], q['effects'], q['draw'])
            elif q['kind'] == '_auto-pass':
                self.end_skipped_turn(q['seat'])
            else:
                for other in self.active():
                    if other != q['seat']: self.gain(other, q['count'])
            self.pending.extend(remaining)
            self.cancel_choices(lambda item: self.phase == 'over' or item['seat'] in self.finished)
        if self.pending and self.pending[0]['kind'] == 'mutation-window':
            self.pending[0].setdefault('expires', time.monotonic() + 10)
        if self.pending and self.pending[0]['kind'] == 'gift-card':
            q = self.pending[0]
            if q['recipient'] in self.finished:
                q['targets'] = [s for s in self.active() if s != q['seat']]
                q['title'] = '恩赐：原目标已走完，请重新选择收牌人和赠牌'
        if self.pending and self.pending[0]['kind'] == 'give':
            q = self.pending[0]
            q['count'] = min(q['count'], self.draw_limit(q['recipient'], q['count']), len(self.hands[q['seat']]))
        if self.pending and self.pending[0]['kind'] in ('maximum', 'urgent-max'):
            q = self.pending[0]
            q['cards'] = copy.deepcopy(self.maximum(q['seat']))
            if not q['cards'] or q['kind'] == 'urgent-max' and len(self.hands[q['seat']]) <= 1:
                self.pending.pop(0); self.settle(); return
        if self.pending and self.pending[0]['kind'] in ('buy', 'scavenge', 'reflux'):
            q = self.pending[0]
            live = {c['id'] for c in self.discard}
            q['cards'] = [c for c in q['cards'] if c['id'] in live]
            if not q['cards']:
                self.pending.pop(0)
                if q['kind'] == 'scavenge': self.skip_action(q['seat'])
                self.settle()
                return
        if not self.pending and self.phase == 'play':
            if self.direct_passes:
                if self.priority: return
                self.pending.extend(dict(kind='_auto-pass', seat=target) for target in self.direct_passes if target not in self.finished)
                self.direct_passes = []
                self.last = None
                self.passes.clear()
                self.hui_used = False
                self.settle()
                return
            self.free_lead()
            if not self.pending: self.enter_turn()

    def execute_action(self, seat, action, ids=None, **args):
        ids = ids or []
        if seat not in range(len(self.players)): raise RuleError('玩家不存在。')
        if self.phase == 'over': raise RuleError('本局已结束。')
        if seat in self.finished: raise RuleError('你已完成出牌。')
        if self.phase == 'play' and action == 'reaction-decline':
            if not self.players[seat].get('bot') or reaction_move(self, seat) != {'action': 'reaction-decline'}:
                raise RuleError('当前没有可放弃的插入机会。')
            self.ai_reactions[seat] = self.reaction_key()
            return
        selected_key = args.get('skillKey', self.skills[seat])
        if self.phase=='play' and action=='skill' and selected_key=='seven' and self.skill(seat,'seven') and args.get('effect')=='release':
            self.use_skill(seat,ids,**args)
            return
        if self.phase=='play' and action=='skill' and selected_key=='stash' and self.skill(seat,'stash') and args.get('effect')=='retrieve':
            self.use_skill(seat,ids,**args)
            return
        if self.phase=='play' and 'actingFor' in self.resources[seat] and action=='skill':
            raise RuleError('替身只能出牌或不出。')
        if self.phase == 'play' and action == 'skill' and selected_key=='pressure' and self.skill(seat, 'pressure'):
            if seat != self.turn: self.ai_reactions[seat] = self.reaction_key()
            self.use_skill(seat, ids, **args)
            return
        if self.phase=='play' and action=='urgent':
            if seat!=self.turn:self.ai_reactions[seat]=self.reaction_key()
            self.urgent(seat,ids,**args)
            return
        if self.pending:
            if action != 'choice' or self.pending[0]['seat'] != seat: raise RuleError('请等待当前选择完成。')
            self.resolve(seat, ids, **args)
            return
        if self.phase == 'draft':
            if action != 'keep' or self.players[seat].get('second') or seat in self.drafted: raise RuleError('请选择开局保留的牌。')
            cards = self.select(seat, ids)
            keep = self.keep_counts[seat] // 2 if self.splitting_hands(seat) else self.keep_counts[seat]
            if len(cards) != min(keep, len(self.hands[seat])): raise RuleError('需保留%d张牌。' % min(keep, len(self.hands[seat])))
            rejected = [c for c in self.hands[seat] if c not in cards]
            if self.skill(seat,'twins') and not self.splitting_hands(seat):
                self.take(seat,rejected,'bottom',mirror=False)
                return
            if self.skill(seat, 'twins'):
                second = next(i for i,p in enumerate(self.players) if p.get('second') and self.owners[i] == self.owners[seat])
                self.hands[seat] = cards
                self.hands[second] = rejected
                self.split.add(seat)
            else: self.take(seat, rejected, 'bottom', mirror=False)
            self.drafted.add(seat)
            if self.skill(seat, 'blood'):
                self.resources[seat]['blood'] = len(rejected)
            self.draft_ready()
            return
        if action == 'promote': raise RuleError('传送带不使用升变。')
        if self.phase in ('setup', 'rps'):
            super().action(seat, action, ids, **args)
            self.enter_opening_play()
            return
        if action == 'skill':
            if self.play_skill_blocked(seat,args.get('skillKey')): raise RuleError('禁手期间跳过出牌阶段，无法发动出牌阶段技能。')
            self.use_skill(seat, ids, **args)
            return
        if self.phase != 'play': raise RuleError('尚未开始出牌。')
        if action == 'auto' and any(self.effective_rank(seat, c['rank']) == 18 for c in self.select(seat, ids)):
            action = 'urgent'
        if action == 'urgent':
            if seat != self.turn: self.ai_reactions[seat] = self.reaction_key()
            self.urgent(seat, ids, **args)
            return
        if (action == 'pass' and self.priority and seat in self.priority['pending']
                and (self.direct_passes or self.priority_paused() or seat != self.turn)):
            action = 'priority-decline'
        if action == 'priority-decline':
            super().action(seat, action)
            return
        if self.direct_passes and (action == 'pass' or self.last_seat == seat and action != 'priority-play'):
            raise RuleError('请等待其他玩家回应特殊出牌。')
        if self.resources[seat]['ban']:
            if seat != self.turn or action != 'pass': raise RuleError('禁手期间只能结束行动。')
            self.passes.add(seat)
            self.end_skipped_turn(seat)
            self.advance_pass(seat)
            return
        if action=='pass' and 'actingFor' in self.resources[seat] and seat==self.turn:
            owner=self.resources[seat].pop('actingFor')
            self.resources[owner].pop('proxy',None)
            self.discard_max(seat,1)
            self.disable_skill(seat,source='替身')
            self.turn=owner
            self.resources[owner]['turns']+=1
            self.end_deal(owner,False)
            if self.last and self.last_seat!=owner:
                self.passes.add(owner);self.advance_pass(owner)
            else:self.turn=self.next_seat(owner)
            return
        old_last = {**self.last, 'seat': self.last_seat} if self.last else None
        if action=='pass' and seat==self.turn and self.skill(seat,'blaze'):self.resources[seat]['normalPass']=True
        old_play = self.play_number
        prior_turn = self.turn
        effects = self.turn_effects(seat)
        if seat == prior_turn:
            effects = (effects - {'shield'}) | (self.start_effects.get(seat, effects) & {'shield'} & effects)
        else:
            self.resources[seat]['turnStart'] = self.resources[seat]['turns']
        ordinary = seat == self.turn and action != 'priority-play'
        self.extra_args = args
        self._defer_priority = True
        self._validating_seat = seat
        try:
            # The shared auto dispatcher treats an untransformed urgent card as urgent.
            # A lowered urgent card must instead follow its current ordinary pattern.
            if action == 'auto' and any(c['rank'] == 18 for c in self.select(seat, ids)):
                action = self.infer_action(seat, self.select(seat, ids), args.get('wildcard'))
                if self.priority and action in PRIORITY_ACTIONS and seat in self.priority['pending'] + self.priority['bots']:
                    args['special'] = action; action = 'priority-play'
                elif self.priority and self.solo() and seat in self.priority['pending']:
                    self.priority = None
            super().action(seat, action, ids, **{k: v for k, v in args.items() if k != 'double'})
        finally:
            self.extra_args = {}
            self._defer_priority = False
        played = self.play_number != old_play
        if played:
            prior_turn = self.direct_passes[0] if self.direct_passes else prior_turn
            self.direct_passes = []
        play = self.seat_plays[seat] if played else None
        if play and play.get('direct') and self.phase == 'play':
            start = self.turn_order.index(prior_turn if prior_turn != seat else self.next_seat(seat))
            self.direct_passes = [target for target in self.turn_order[start:] + self.turn_order[:start]
                                  if target != seat and target not in self.finished]
        elif play and self.phase == 'play' and play.get('special') in SPECIALS:
            cursor = prior_turn
            visited = set()
            while cursor != seat and cursor not in visited:
                visited.add(cursor)
                if cursor not in self.finished:
                    self.end_skipped_turn(cursor)
                cursor = self.next_seat(cursor)
        self.after_action(seat, old_last, old_play, ordinary, effects)
        if played: self.open_priority()

    def end_skipped_turn(self, seat):
        state = self.resources[seat]
        effects = self.turn_effects(seat)
        if state['ban']:
            self.announce(self.name(seat) + '：不出（禁手）。')
        else:
            self.announce(self.name(seat) + '：不出（自动）。')
        kind = '禁手' if state['ban'] else '不出'
        self.display_action(seat, dict(kind=kind, cards=[], ranks=[], passed=True, order=self.play_number))
        state['turns'] += 1
        self.end_deal(seat, False, effects=effects)

    def advance_pass(self, seat):
        active = set(self.active()) - {self.last_seat}
        if self.last and active <= self.passes:
            self.turn = self.last_seat if self.last_seat not in self.finished else self.inherit_lead(self.last_seat)
            self.last = None; self.passes.clear(); self.priority = None; self.hui_used = False
        else: self.turn = self.next_seat(seat)

    def splitting_hands(self, seat):
        return self.skill(seat,'twins') and len(self.hands[seat]) <= self.keep_counts[seat]

    def draft_ready(self):
        primary = {s for s, p in enumerate(self.players) if not p.get('second')}
        if primary <= self.drafted and not self.pending:
            bound = {bond['owner'] for bond in self.bonds}
            for seat in self.turn_order:
                if seat in primary and seat not in bound and self.skill(seat, 'bond'):
                    self.offer(seat, 'bond', '灵魂绑定：选择绑定对象', required=True)
            if self.pending: return
            self.phase = 'setup'
            self.initial_counts = [len(h) for h in self.hands]
            self.announce('选牌完成。')
            self.finish_setup()
            self.enter_opening_play()

    def enter_opening_play(self):
        if self.phase == 'play':
            self.free_lead(); self.enter_turn()

    def expire_opening(self):
        self.action_reports = []; self.action_gains = []
        super().expire_opening()
        self.enter_opening_play()

    def can_reveal(self, seat):
        return all(map(can_open,self.keys_for(seat))) and super().can_reveal(seat)

    def confirmation_seats(self):
        return [s for s in self.active() if self.can_reveal(s)] if self.phase == 'setup' else []

    def urgent(self, seat, ids, *, simulated=False, **args):
        chosen = self.select(seat, ids)
        if args.get('wildcard') is not None: raise RuleError('使用急牌时无需指定赖子。')
        urgent = [c for c in chosen if self.effective_rank(seat, c['rank']) == 18]
        effect = args.get('effect')
        labels = {'draw':'加牌','discard':'弃牌','ban':'禁手','shield':'免发牌','maximum':'弃最大牌','silence':'封禁技能','judge-boost':'判定点数与花色强化','rotate':'轮换并销毁'}
        factor=2 if self.skill(seat,'anchor') else 1
        if any(q['kind']=='duel' for q in self.pending) and any(c['id'] in ids for c in self.duel['choices'].values()):
            raise RuleError('不能使用已提交死斗判定的牌。')
        if simulated:
            if effect=='rotate' or not chosen or self.effective_rank(seat,chosen[0]['rank'])!=15:raise RuleError('施压需要一张实际点数为 2 的牌。')
            urgent=chosen[:1]
            if any(c['rank']==18 for c in chosen): raise RuleError('施压不能弃置急牌。')
        if len(urgent) != 1 or effect not in labels: raise RuleError('选择一张急牌并选择效果。')
        rest = [c for c in chosen if c not in urgent]
        if not simulated and self.urgent_uses >= 3 and effect != 'rotate': raise RuleError('急牌共享额度已用完，必须轮换并销毁。')
        target = args.get('target')
        targeted = effect in ('draw', 'ban', 'maximum', 'silence')
        if targeted and target not in self.active(): raise RuleError('请选择在场目标。')
        if effect != 'discard' and rest or effect == 'discard' and len(rest) > 2*factor: raise RuleError('附带弃牌数量不符。')
        if targeted and self.protected(target): raise RuleError('狂欢期间无法指定该玩家。')
        direction = args.get('direction', 'counterclockwise')
        if effect == 'rotate' and direction not in ('clockwise', 'counterclockwise'): raise RuleError('轮换方向无效。')
        self.take(seat, urgent, 'discard' if simulated else None if effect == 'rotate' else 'bottom')
        if effect == 'rotate':
            self.destroyed.extend(urgent)
            self.urgent_uses = 0
        elif not simulated:
            self.urgent_uses += 1
        if rest: self.take(seat, rest)
        for s in self.active():
            if self.skill(s,'chase_force'):
                if effect=='rotate': self.resources[s]['chase']=self.resources[s].get('chase',0)+2
                else: self.resources[s].setdefault('pursuitTimers',[]).append(5)
        self.announce(self.name(seat) + '使用急牌：' + labels[effect] + ('，目标' + self.name(target) if targeted else '') + ('，弃置' + '、'.join(map(card_name, rest)) if rest else '') + '。')
        if effect == 'draw': self.gain(target,5*factor)
        elif effect == 'ban': self.ban(target,2*factor,source='急牌')
        elif effect == 'shield': self.resources[seat]['shield'] += 4*factor
        elif effect == 'silence': self.disable_skill(target, 4*factor,source='急牌')
        elif effect == 'judge-boost':
            self.resources[seat]['judgeBoost'] = self.resources[seat].get('judgeBoost', 0) + factor
        elif effect == 'maximum':
            cards = self.maximum(target)
            for _ in range(min(factor,len(self.hands[target])-1)): self.offer(target, 'urgent-max', '急牌：选择一张最大牌放回牌堆底', cards=copy.deepcopy(cards))
        elif effect == 'rotate':
            ring = [s for s in self.turn_order if s in self.active() and not self.skill(s, 'anchor')]
            step = 1 if direction == 'clockwise' else -1
            transfers = [(source, ring[(i + step) % len(ring)]) for i,source in enumerate(ring)]
            if factor == 2 and len({self.owners[s] for s in self.active()}) == 4:
                # Pair opposite owners, matching A to A and B to B when present.
                groups = [[s for s in self.active() if self.owners[s] == owner
                           and (s == seat or not self.skill(s, 'anchor'))] for owner in range(4)]
                transfers = [(a,b) for owner in range(4)
                             for a,b in zip(groups[owner],groups[(owner+2)%4])]
                ring = [source for source,_ in transfers]
            before = {s: self.hands[s][:] for s in ring}
            fixed_hands = {s: [c for c in before[s] if self.effective_rank(s,c['rank']) == 18] for s in ring}
            for source, destination in transfers:
                prior = self.rotations.get(destination, {})
                self.rotations[destination] = dict(number=prior.get('number',0)+1, source=self.name(source))
                fixed = fixed_hands[destination]
                self.hands[destination] = fixed + [c for c in before[source] if c not in fixed_hands[source]]
            eligible = [card for card in self.discard if card['rank'] != 18]
            self.bottom_cards(random.sample(eligible, len(eligible) // 2))
            random.shuffle(self.pile)
            self.destroyed.extend(c for c in self.discard if c['rank']!=18)
            self.discard=[c for c in self.discard if c['rank']==18]
            for s in ring:
                # Rotation moves existing hands without triggering acquisition skills.
                self.finish(s)
        self.finish(seat)
        if self.turn in self.finished and self.phase != 'over': self.turn = self.next_seat(self.turn)
        if self.priority: self.open_priority()

    def performance(self,seat):
        card=self.draw_card()
        if not card: raise RuleError('牌堆已空。')
        self.discard_cards([card])
        self.judge(seat,card)
        effect = ('抓1张并弃置原手牌' if card['rank']==18 else '手牌花色全部变为X' if card['rank'] in (16,17) or card['suit']=='X'
                  else {'S':'下次出牌增加3级','H':'本局手牌增加1级','C':'其他玩家禁用技能4回合','D':'自己禁手4回合'}.get(card['suit'],'无额外效果'))
        self.announce(self.name(seat)+'演出判定：'+card_name(card)+'，'+effect+'。')
        state=self.resources[seat]
        if card['rank']==18:
            old=self.hands[seat][:]
            if self.gain(seat,1): self.take(seat,old)
        elif card['rank'] in (16,17) or card['suit']=='X':
            self.hands[seat]=[dict(c,suit='X') for c in self.hands[seat]]
        elif card['suit']=='S':state['flash']+=3
        elif card['suit']=='H':state['bonus']+=1
        elif card['suit']=='C':
            for other in self.active():
                if other!=seat:self.disable_skill(other,4,source='演出')
        elif card['suit']=='D':self.ban(seat,4,source='演出')

    def exchange_batch(self,seat,cards):
        if not cards:raise RuleError('请选择要转换的牌。')
        if not self.can_draw(len(cards)):raise RuleError('牌堆不足。')
        if self.draw_limit(seat,len(cards))<len(cards):raise RuleError('平衡限制：一次一张。')
        drawn=self.gain(seat,len(cards))
        self.take(seat,cards)
        if len(drawn)>1 and self.pile:
            self.offer(seat,'again','转换：可继续换部分新牌，空选结束',cards=drawn,maximum=len(drawn)-1)
        else:self.skip_action(seat)

    def use_skill(self, seat, ids, **args):
        key, effect = self.active_skill(seat,args.get('skillKey')), args.get('effect')
        if not key: raise RuleError('未持有该技能或技能已禁用。')
        effects = self.turn_effects(seat)
        if seat == self.turn and 'shield' not in self.start_effects.get(seat, effects): effects.discard('shield')
        if key == 'stash' and effect == 'retrieve':
            by_id = {c['id']: c for c in self.zones[seat]}
            if not ids or len(set(ids)) != len(ids) or any(i not in by_id for i in ids): raise RuleError('请选择展示区中的牌。')
            cards = [by_id[i] for i in ids]
            self.zones[seat] = [c for c in self.zones[seat] if c['id'] not in ids]
            self.hands[seat].extend(cards)
            self.announce(self.name(seat) + '从展示区取回%d张牌。' % len(cards))
            return
        if key == 'mutation':
            if self.phase != 'play' or self.pending: raise RuleError('当前无法发动异变。')
            self.mutate(seat, self.turn)
            return
        if seat != self.turn and key != 'pressure' and not (key=='seven' and effect=='release'): raise RuleError('只能在自己的行动阶段使用此技能。')
        cards = self.select(seat, ids)
        state=self.resources[seat]
        target=args.get('target')
        if key in ('coerce','show','scavenge','redirect','bond'):
            stamp = 'usedAt' if key==self.skills[seat] else 'usedAt_'+key
            if state.get(stamp)==state['turns']: raise RuleError('本回合已发动。')
            state[stamp]=state['turns']
        if key=='double':
            if len(cards)!=1 or cards[0]['rank'] not in (14,15,self.main):raise RuleError('请选择一张 A、2 或主牌。')
            if state.get('splitAt')==state['turns']:raise RuleError('本回合已经拆解。')
            ranks,suits=args.get('ranks'),args.get('suits')
            if (not isinstance(ranks,list) or len(ranks) not in (2,3) or not isinstance(suits,list)
                    or len(suits)!=len(ranks) or any(type(n)!=int or not 3<=n<=17 for n in ranks)
                    or any(s not in SUITS or s in ('J','U') for s in suits)):raise RuleError('指定两张或三张非急牌。')
            state['splitAt']=state['turns']
            self.take(seat,cards,None,mirror=False)
            self.destroyed.extend(cards)
            for rank,suit in zip(ranks,suits):
                self.mutation_serial+=1
                card=dict(id=f'split-{self.mutation_serial}',rank=rank,suit='J' if rank>=16 else suit)
                self.all_cards[card['id']]=card
                self.hands[seat].append(card)
            self.announce(self.name(seat)+f'拆解一张牌，获得{len(ranks)}张手牌。')
            self.gained(seat,len(ranks),drawn=False)
        elif key=='stars':
            if not state.get('watch') or target not in self.active() or target==seat: raise RuleError('请选择其他在场玩家并消耗守望印记。')
            state['watch']-=1
            if not self.protected(target) and 'anchor' not in self.keys_for(target):self.add_duration(target,'reveal',1,'守望')
        elif key=='formless':
            if state['energy']!=100 or state.get('freeForm'): raise RuleError('万化尚未就绪。')
            state['freeForm']=True
        elif key=='coerce':
            if not state['coerce']: raise RuleError('胁迫印记不足。')
            state['coerce']-=1
            for other in self.active():
                if other!=seat:self.ban(other,1,source='胁迫')
        elif key=='show':self.performance(seat)
        elif key=='encourage':
            if state['inspire']<4 or state.get('bomb'):raise RuleError('需要四枚激励印记。')
            state['inspire']-=4;state['bomb']=True
        elif key in ('scavenge','redirect','gift'):
            if target not in self.active() or target==seat:raise RuleError('请选择另一名玩家。')
            if key=='scavenge':
                n=args.get('value',1)
                if type(n)!=int or not 1<=n<=len(self.hands[target]):raise RuleError('取牌数超出目标手牌。')
                stolen=random.sample(self.hands[target],n)
                self.take(target,stolen,None);self.receive(seat,stolen);self.finish(target)
                if n>2:self.skip_action(seat)
                else:state['skipDraw']=True
            elif key=='redirect':
                if not self.last or self.last_seat==seat or self.last.get('direct'):
                    raise RuleError('自由牌权时不能发动替身。')
                if self.resources[target]['ban']:raise RuleError('目标正在禁手。')
                if 'actingFor' in state or self.pending or self.priority_paused():raise RuleError('替身不能再次指定替身。')
                self.announce(self.name(seat)+'指定'+self.name(target)+'代为跟牌。')
                state['proxy']=target
                self.turn=target
                self.resources[target]['actingFor']=seat
            else:
                if self.pile:
                    self.gain(seat,1)
                elif not self.hands[seat]:
                    raise RuleError('没有可赠送的手牌。')
                self.offer(seat,'gift-card','恩赐：选一张手牌赠送',recipient=target,count=1)
        elif key=='bond':
            raise RuleError('获得自由牌权时才可更换绑定。')
        elif key=='balance': self.exchange_batch(seat,cards)
        elif key == 'pressure':
            self.urgent(seat,ids,simulated=True,effect=effect or 'draw',target=target)
            self.announce(self.name(seat)+'使用施压。')
        elif key == 'ascend':
            if not cards or any(c['rank'] != 15 for c in cards): raise RuleError('请选择印面为 2 的牌。')
            self.take(seat, cards, None)
            self.resources[seat]['boost'] += len(cards)
            self.destroyed.extend(cards)
            self.announce(self.name(seat) + '增加%d级实际牌值。' % len(cards))
            self.finish(seat)
        elif key == 'seven':
            if effect == 'store':
                if not cards or any(c['rank'] not in (3, 4, 5, 6) for c in cards): raise RuleError('仅可储存 3、4、5、6。')
                if self.resources[seat].get('marks', 0) + len(cards) > 7: raise RuleError('至多存七枚印记。')
                self.take(seat, cards,None)
                # Mark cards remain owned resources until spent, but do not count
                # towards the unplayed obligation.
                self.resources[seat].setdefault('markCards', []).extend(cards)
                used = {c['id'] for c in cards}; self.discard = [c for c in self.discard if c['id'] not in used]
                self.resources[seat]['marks'] = len(self.resources[seat]['markCards'])
                self.finish(seat)
            elif effect == 'release':
                rr = args.get('ranks'); suits = args.get('suits', ['S'] * 7)
                marks = self.resources[seat].get('markCards', [])
                if len(marks) != 7 or not isinstance(rr, list) or len(rr) != 7 or any(type(r)!=int or r not in RANKS + [16, 17] for r in rr) or len(suits) != 7 or any(s not in ('S','H','C','D','T','X') for s in suits): raise RuleError('需七枚印记并指定七张非急牌。')
                self.hands[seat].extend(dict(c,rank=r,suit=su) for c,r,su in zip(marks,rr,suits))
                self.resources[seat]['markCards']=[]; self.resources[seat]['marks']=0
            else: raise RuleError('请选择储存或使用七音。')
        elif key == 'judgment':
            if state['ban']: raise RuleError('禁手期间不能代为出牌。')
            combos = self.higher_combos()
            if not combos: raise RuleError('此牌型不能通过投骰提高一级。')
            card = random.choice(deck('standard'))
            judgment = self.judge(seat, card)
            effect = '按上一手牌型升一级出牌' if judgment.suit in ('S','H') else '未成功，可选择抓牌数量'
            if judgment.suit=='S' and (card['rank']==15 or 3<=card['rank']<=9): effect+='，全场禁手1回合'
            self.announce(self.name(seat) + '投骰判定：' + judgment_name(card, judgment) + '，'+effect+'。')
            if judgment.suit in ('S','H'):
                if judgment.suit=='S' and (card['rank']==15 or 3<=card['rank']<=9):
                    for other in self.active():self.ban(other,1,source='投骰')
                self.virtual_play(seat, combos, combos[0]['ranks'], self.last.get('suits', [c['suit'] for c in self.last['cards']])[:])
            else:
                self.offer(seat,'miss','投骰失败：选择抓牌数',maximum=5)
        elif key == 'trade':
            if len(cards) != 1: raise RuleError('请选择一张王、主牌或 2。')
            rank = cards[0]['rank']
            count = 8 if rank in (16, 17) else 6 if rank == self.main else 5 if rank == 15 else 0
            if not count: raise RuleError('请选择一张王、主牌或 2。')
            if not self.can_draw(self.draw_limit(seat, count)): raise RuleError('牌堆不足，无法换牌。')
            self.take(seat, cards); self.gain(seat, count); self.finish(seat)
            self.announce(self.name(seat) + '使用献祭。')
        else: raise RuleError('此技能在对应时机自动提示。')

    def can_draw(self, number):
        return len(self.pile) >= number

    def skip_action(self, seat, effects=None):
        if self.phase == 'over': return
        self.resources[seat]['turns'] += 1
        self.announce(self.name(seat) + '：不出（跳过出牌）。')
        self.display_action(seat, dict(kind='跳过', cards=[], ranks=[], passed=True, order=self.play_number))
        self.end_deal(seat, False, effects=effects, draw=False)
        if self.last:
            self.passes.add(seat)
            self.advance_pass(seat)
        else:
            self.turn = self.next_seat(seat)

    def higher_combos(self):
        old = self.last
        if not old or old['power'] and old['kind'] != '炸弹' or old.get('special') not in ('play', 'hui'): return []
        kind = old.get('baseKind', old['kind'])
        body = self.body_groups(old)
        body_ids = {i for group in body for i in group}
        body_ranks = ({old['ranks'][i] for i in body_ids})
        sequence = len(body) > 1
        if sequence: body_ranks = {printed_rank(rank) for rank in body_ranks}
        body_ranks = sorted(body_ranks)
        for step in range(1, 15):
            if len(body_ranks) == 1:
                ladder = [r for r in RANKS if r != self.main] + [self.main]
                choices = ([r for r in ladder if strength(r, self.main) > strength(body_ranks[0], self.main)]
                           if printed_rank(body_ranks[0]) <= 15 else [])
                if step > len(choices): return []
                mapping = {body_ranks[0]: choices[step - 1]}
            else:
                if max(body_ranks) + step >= 15: return []
                mapping = {r: r + step for r in body_ranks}
            rr = [mapping[printed_rank(r) if sequence else r] if i in body_ids else r for i, r in enumerate(old['ranks'])]
            combos = [c for c in classifications(rr, 'standard', self.main) if c['kind'] == kind and c['n'] == old['n'] and c['value'] > old['value'] and c['power'] == old['power']]
            if combos: return combos
        return []

    def virtual_play(self, seat, combos, ranks, suits):
        old = self.last
        if self.direct_passes: raise RuleError('请先完成特殊出牌的响应和摸牌。')
        if old and old.get('special') in SPECIALS and not (old.get('direct') and self.last_seat == seat): raise RuleError('勾叉流程不能用此技能管牌。')
        combo = next((c for c in combos if not old or old.get('direct') and self.last_seat == seat or c['power'] and (c['power'], c['value']) > (old['power'], old['value']) or not c['power'] and not old['power'] and c['kind'] == old.get('baseKind', old['kind']) and c['n'] == old['n'] and c['value'] > old['value']), None)
        if not combo: raise RuleError('此牌型不能管住上一手。')
        cards = [dict(id='virtual-%d-%d' % (self.play_number + 1, i), rank=r, suit=s) for i, (r, s) in enumerate(zip(ranks, suits))]
        self.last = {**combo, 'cards': cards, 'suits': suits, 'special': 'play', 'direct': False}
        self.last_seat = seat; self.passes.clear(); self.play_number += 1
        self.last_voice_play = dict(kind=combo['kind'], ranks=ranks, seat=seat)
        self.display_action(seat, {**self.last, 'order': self.play_number})
        self.announce(self.name(seat) + '：' + combo['kind'] + '。')
        self.turn = self.next_seat(seat)
        effects = self.turn_effects(seat)
        self.resources[seat]['turns'] += 1
        self.finish(seat)
        self.end_deal(seat, effects=effects); self.open_priority()

    def resolve(self, seat, ids, **args):
        q = self.pending[0]
        kind, value = q['kind'], args.get('value')
        chosen = []
        if 'cards' in q:
            by_id = {c['id']: c for c in q['cards']}
            if len(set(ids)) != len(ids) or any(i not in by_id for i in ids): raise RuleError('请选择窗口中提供的牌。')
            chosen = [by_id[i] for i in ids]
        if kind=='harvest-gift' and any(c['rank']==18 and c not in chosen for c in q['cards']):
            raise RuleError('丰收的急牌必须自留或赠送。')
        self.pending.pop(0)
        existing = {id(item) for item in self.pending}
        if kind in ('mutation-window', 'mutation-draw'):
            if type(value) != int or value not in (0,1): raise RuleError('请选择发动或跳过。')
            if kind == 'mutation-window':
                if value and time.monotonic() < q['expires']: self.mutate(seat, q['acting'])
            elif value: self.mutation_draw(seat)
        elif kind=='harvest':
            rest=[c for c in q['cards'] if c not in chosen]
            self.hands[seat].extend(chosen)
            self.gained(seat,len(chosen),end=q['end'],mirror=q['mirror'])
            if rest:
                self.pending.insert(0,dict(seat=seat,kind='harvest-gift',title='丰收：选择赠送的牌，其余弃置',cards=rest))
            else:self.finish(seat)
        elif kind=='harvest-gift':
            target=args.get('target')
            if chosen and (target not in self.active() or target==seat):raise RuleError('请选择其他在场玩家。')
            self.discard_cards(c for c in q['cards'] if c not in chosen)
            if chosen:self.receive(target,chosen)
            self.finish(seat)
        elif kind=='star-count':
            if type(value)!=int or not 0<=value<=q['maximum']: raise RuleError('守望张数无效。')
            if value and self.pile:
                cards,self.pile=self.pile[:value],self.pile[value:]
                self.resources[seat]['watch']=self.resources[seat].get('watch',0)+1
                self.offer(seat,'stars','守望：排列牌堆顶部',cards=cards)
        elif kind=='anchor-draw':
            if type(value)!=int or not 1<=value<=q['maximum']:raise RuleError('抓牌数量超出范围。')
            self.gain(seat,value,mirror=q['mirror'],end=q['end'],confirmed=True)
        elif kind=='again':
            if len(chosen)>q['maximum']:raise RuleError('不能再次全部转换。')
            if chosen:self.exchange_batch(seat,self.select(seat,ids))
            else:self.skip_action(seat)
        elif kind=='miss':
            if type(value)!=int or not 1<=value<=5:raise RuleError('选择一至五张。')
            self.gain(seat,value);self.skip_action(seat)
        elif kind=='gift-card':
            cards=self.select(seat,ids)
            if len(cards)!=1:raise RuleError('选择一张牌。')
            recipient = args.get('target') if 'targets' in q else q['recipient']
            if recipient not in self.active() or recipient == seat:
                raise RuleError('请选择仍在场的其他玩家。')
            self.take(seat,cards,None)
            filtered = not self.allowed_card(recipient,cards[0])
            before = len(self.hands[recipient])
            self.receive(recipient,cards)
            note = '，触发取舍，弃置后补牌' if filtered else ''
            if filtered and len(self.hands[recipient]) == before:
                note = '，触发取舍，无牌可补'
            self.announce(self.name(seat)+'发动恩赐，赠给'+self.name(recipient)+'一张牌'+note+'。')
            self.finish(seat)
            if seat not in self.finished: self.skip_action(seat)
        elif kind=='redeem-ban':
            target=args.get('target')
            if target not in q['targets']:raise RuleError('请选择未禁手的目标。')
            self.ban(target,1,source='救赎')
            if q['count']>1:self.offer(seat,kind,q['title'],targets=[x for x in q['targets'] if x!=target],count=q['count']-1)
        elif kind=='swap':
            mine=self.select(seat,ids)
            if len(mine)>q['maximum']:raise RuleError('交换数量超限。')
            if mine:self.offer(seat,'swap-other','选择对方等量的牌',cards=self.hands[q['target']][:],mine=ids,target=q['target'],count=len(mine))
        elif kind=='swap-other':
            mine=self.select(seat,q['mine']);other=q['target']
            if len(chosen)!=len(mine):raise RuleError('双方交换数量必须相同。')
            self.take(seat,mine,None,mirror=False);self.take(other,chosen,None,mirror=False)
            self.receive(seat,chosen,mirror=False,exchange=True);self.receive(other,mine,mirror=False,exchange=True)
        elif kind == 'split':
            cards = self.select(seat, ids)
            if not cards or len(cards) == len(self.hands[seat]): raise RuleError('两手都必须至少有一张牌。')
            second = next(s for s, p in enumerate(self.players) if p.get('second') and p['owner'] == self.owners[seat])
            self.take(seat, cards, destination=None, mirror=False); self.hands[second] = cards
            self.split.add(seat)
        elif kind == 'discard':
            cards = self.select(seat, ids)
            count = min(q['count'], len(self.hands[seat]))
            if len(cards) != count: raise RuleError('请选择%d张牌。' % count)
            self.take(seat, cards, mirror=q.get('mirror', True)); self.finish(seat)
        elif kind in ('redemption', 'inspire'):
            cards = self.select(seat, ids)
            maximum = q['maximum'] if kind == 'redemption' else min(q['maximum'], self.resources[seat]['inspire'])
            if len(cards) > maximum: raise RuleError('弃牌数量超过可用印记。')
            self.take(seat, cards)
            if kind == 'inspire': self.resources[seat]['inspire'] -= len(cards)
            self.finish(seat)
        elif kind == 'suitmark':
            suit = args.get('suit')
            if suit not in q['suits']: raise RuleError('请选择可用的烙印花色。')
            self.add_suit_mark(q['target'], suit)
        elif kind in ('maximum', 'urgent-max'):
            if len(chosen) != 1 or chosen[0] not in self.maximum(seat): raise RuleError('请选择一张最大牌。')
            self.take(seat, chosen, 'bottom' if kind == 'urgent-max' else 'discard')
            self.announce(self.name(seat) + '弃置' + card_name(chosen[0]) + '。')
            self.finish(seat)
            if kind == 'maximum': self.discard_max(seat, q['left'] - 1)
        elif kind == 'stars':
            if set(ids) != {c['id'] for c in q['cards']}: raise RuleError('请排列全部牌。')
            self.pile = chosen + self.pile
        elif kind == 'retain':
            if len(chosen) > 1: raise RuleError('至多保留一张。')
            self.discard_cards(c for c in q['cards'] if c not in chosen)
            for c in chosen:
                if self.allowed_card(seat, c): self.hands[seat].append(c); self.mirror(seat, 1)
                else: self.discard_cards([c]); self.gain(seat, 1)
        elif kind in ('reflux', 'buy', 'scavenge'):
            live = {c['id'] for c in self.discard}
            if kind == 'buy' and len(chosen)>q.get('maximum',len(chosen)): raise RuleError('超过本次可购买张数。')
            if any(c['id'] not in live for c in chosen): raise RuleError('牌已经被取走。')
            if kind == 'reflux': self.bottom_cards(chosen)
            else:
                if kind == 'buy' and sum(map(self.price,chosen))>self.resources[seat]['money']: raise RuleError('金钱不足。')
                if kind == 'scavenge':
                    if not chosen: raise RuleError('顺手牵羊至少取一张。')
                    sources = [p for s, p in enumerate(self.seat_plays) if s != seat and p and {c['id'] for c in chosen} <= {c['id'] for c in p['cards']}]
                    if not sources: raise RuleError('必须来自同一名玩家的最近一手。')
                if chosen:
                    if kind == 'buy': self.resources[seat]['money'] -= sum(map(self.price,chosen))
                    ids_set = set(ids); self.discard = [c for c in self.discard if c['id'] not in ids_set]
                    self.receive(seat, chosen)
                    self.announce(self.name(seat) + ('买入' if kind == 'buy' else '拾取') + '、'.join(map(card_name, chosen)) + '。')
                    if kind == 'buy': self.open_priority()
                if kind == 'scavenge': self.skip_action(seat)
        elif kind == 'stash':
            cards = self.select(seat, ids); self.take(seat, cards, 'zone', mirror=False)
            if self.zones[seat]:
                removed=random.choice(self.zones[seat])
                self.zones[seat].remove(removed)
                self.discard_cards([removed])
                self.announce(self.name(seat)+'藏拙：随机弃置一张展示区牌。')
                self.finish(seat)
            self.tick_effects(seat, q.get('effects', ()))
        elif kind == 'bond':
            target = args.get('target')
            if target is None and q.get('required'): raise RuleError('请选择绑定对象。')
            if target is not None:
                if target not in self.active() or self.owners[target] == self.owners[seat]: raise RuleError('请选择另一名玩家的手牌。')
                self.bonds = [b for b in self.bonds if b['owner'] != seat]
                self.bonds.append(dict(owner=seat, seats=[seat, target]))
                self.offer(seat,'swap','灵魂绑定：选择要交换的手牌，空选跳过',maximum=min(len(self.hands[seat]),len(self.hands[target])),target=target)
                self.announce(self.name(seat) + '与' + self.name(target) + '绑定。')
        elif kind == 'duel-start':
            if value:
                self.duel = dict(owner=seat, choices={})
                for s in self.active():
                    if self.hands[s]: self.offer(s, 'duel', '死斗：选择一张牌，全部选择后公开')
        elif kind == 'duel':
            cards = self.select(seat, ids)
            if len(cards) != 1: raise RuleError('请选择一张判定牌。')
            self.duel['choices'][seat] = cards[0]
            if not any(p['kind'] == 'duel' for p in self.pending):
                owner = self.duel['owner']; choices = self.duel['choices']
                self.duel_display_owner = owner
                for s in choices:
                    self.judgment_cards[s].clear()
                    self.previous_plays[s] = self.seat_plays[s]
                judgments = {s: self.judge(s, c, rank_only=True) for s, c in choices.items()}
                self.announce('死斗：判定结果 · ' + '；'.join(self.name(s) + ' ' + judgment_name(c, judgments[s]) +
                    ('（发起者）' if s==owner else '，弃至多3张、禁手2回合并补至5张' if judgments[s].value<=judgments[owner].value else '，禁用技能2回合') for s,c in choices.items()) + '。')
                threshold = judgments[owner].value
                for s, c in choices.items(): self.take(s, [c]); self.finish(s)
                for s, c in choices.items():
                    if s != owner and judgments[s].value <= threshold:
                        hand = self.hands[s]
                        count=min(3,max(0,len(hand)-1))
                        if count:self.take(s,random.sample(hand,count))
                        self.ban(s,2,source='死斗')
                        if len(self.hands[s])<5:self.gain(s,5-len(self.hands[s]))
                    elif s!=owner:self.disable_skill(s,2,source='死斗')
        elif kind == 'pursuit':
            if not isinstance(value, int) or not 0 <= value <= 10: raise RuleError('请选择零至十张。')
            self.gain(seat, value)
        elif kind == 'deal':
            effect = args.get('effect', 'normal')
            if effect == 'redirect' and self.skill(seat, 'redirect'):
                target = args.get('target')
                if target not in self.active() or target == seat: raise RuleError('请选择另一名玩家。')
                self.gain(target, 1, end=True)
            elif effect == 'request' and self.skill(seat, 'request'):
                for target in self.active():
                    if target != seat: self.offer(target, 'give', '窃取：选一张最大牌及另一张牌交给' + self.name(seat) + '的牌', recipient=seat, count=min(self.draw_limit(seat, 2), len(self.hands[target])))
            else:
                if not isinstance(value, int) or not (2 if q.get('skill')=='extra' else 1) <= value <= q['maximum']: raise RuleError('发牌数量无效。')
                self.gain(seat, value, end=True,confirmed=True)
        elif kind == 'give':
            cards = self.select(seat, ids)
            if len(cards)==2 and not any(c in self.maximum(seat) for c in cards): raise RuleError('窃取必须包含一张最大牌。')
            if len(cards) != min(q['count'], len(self.hands[seat])): raise RuleError('请选择需要交出的牌。')
            self.take(seat, cards, destination=None)
            self.receive(q['recipient'], cards, end=True)
            if not self.hands[seat]:
                self.discard_cards(self.zones[seat]); self.zones[seat] = []
            self.announce(self.name(seat) + '交给' + self.name(q['recipient']) + '：' + '、'.join(map(card_name, cards)) + '。')
            self.finish(seat)
        else: raise RuleError('未知选择。')
        if kind in ('deal', 'give','anchor-draw') and any(item['kind'] == '_turn-end' for item in self.pending):
            self.pending.sort(key=lambda item: id(item) in existing)
        if self.phase == 'draft': self.draft_ready()

    def bot_skill_action(self,seat,key,hand,normal_moves):
        stamp = 'usedAt' if key==self.skills[seat] else 'usedAt_'+key
        if key=='formless' and self.resources[seat]['energy']==100 and not self.resources[seat].get('freeForm'):
            return dict(action='skill')
        if key=='stars' and self.resources[seat].get('watch'):
            target=next((i for i in self.active() if i!=seat and not self.resources[i]['reveal'] and not {'anchor','party'}.intersection(self.keys_for(i))),None)
            if target is not None:return dict(action='skill',target=target)
        if key=='coerce' and self.resources[seat]['coerce'] and self.resources[seat].get(stamp)!=self.resources[seat]['turns']:
            return dict(action='skill')
        if key=='show' and self.pile and self.resources[seat].get(stamp)!=self.resources[seat]['turns']:
            return dict(action='skill')
        if key == 'seven' and not self.priority and not self.direct_passes:
            move = self.seven_move(seat, hand, normal_moves)
            if move: return move
        if key=='double' and self.resources[seat].get('splitAt')!=self.resources[seat]['turns']:
            source=next((c for c in hand if c['rank'] in (14,15,self.main)),None)
            if source and not normal_moves and self.last and self.last.get('kind')=='对子':
                return dict(action='skill',ids=[source['id']],ranks=[17,17],suits=['S','S'])
        if key == 'ascend' and self.resources[seat]['boost'] < 3:
            twos = [c for c in hand if c['rank'] == 15]
            if twos: return dict(action='skill', ids=[twos[0]['id']])
        targets = [s for s in self.active() if self.owners[s] != self.owners[seat]]
        if key == 'pressure' and targets and self.pile:
            twos = [c for c in hand if self.effective_rank(seat,c['rank']) == 15]
            target = min((i for i in targets if not self.protected(i)), key=lambda s: len(self.hands[s]), default=None)
            if target is not None and twos and (len(self.hands[target]) <= 5 or len(hand) == 1): return dict(action='skill', ids=[twos[0]['id']], target=target)
        if not normal_moves and self.last:
            if key == 'trade':
                move = next(skill_moves(self, seat, [], key), None)
                if move: return move
            if key == 'balance':
                counts = Counter(c['rank'] for c in hand)
                count = min(len(self.pile), self.draw_limit(seat, 3))
                swap = sorted((c for c in hand if counts[c['rank']] == 1), key=lambda c: strength(c['rank'], self.main))[:count]
                if swap: return dict(action='skill', ids=[c['id'] for c in swap])
            if key == 'gift' and targets and hand:
                card = min(hand, key=lambda c: strength(c['rank'], self.main))
                return dict(action='skill', ids=[card['id']], target=max(targets,key=lambda s:len(self.hands[s])))
        if key=='judgment' and self.last and not self.candidates(seat) and self.higher_combos(): return dict(action='skill')

    def banned_skill_move(self, seat):
        state = self.resources[seat]
        if 'actingFor' in state: return None
        for key in self.keys_for(seat):
            stamp = 'usedAt' if key==self.skills[seat] else 'usedAt_'+key
            if state.get(stamp)==state['turns'] or not self.skill(seat,key): continue
            move = self.before_pass_skill(seat,key)
            if move:
                if self.secondary[seat]: move['skillKey']=key
                return move

    def before_pass_skill(self,seat,key):
        if key == 'show' and self.pile: return dict(action='skill')
        if key == 'trade': return next(skill_moves(self, seat, [], key), None)
        if key == 'scavenge':
            targets = [s for s in self.active() if s != seat and len(self.hands[s]) > 2]
            if targets: return dict(action='skill', target=max(targets,key=lambda s:len(self.hands[s])), value=1)
        if key == 'balance' and self.pile and self.hands[seat]:
            card = min(self.hands[seat], key=lambda c:self.card_value(seat,c))
            return dict(action='skill', ids=[card['id']])
        return None

    def seven_move(self, seat, hand, moves):
        marks = self.resources[seat].get('markCards', [])
        counts = Counter(c['rank'] for c in hand)
        if self.finishing_turn(seat) and hand:
            # Large carried combinations need not appear in the candidate shortlist.
            try:
                self.validate_play(seat, hand)
            except RuleError:
                pass
            else:
                return dict(action='play', ids=[c['id'] for c in hand])
        if len(marks) < 7:
            small = [c for c in hand if c['rank'] in (3,4,5,6)]
            small.sort(key=lambda c: (counts[c['rank']], self.card_value(seat,c)))
            store = small[:7-len(marks)]
            if store and len(store)==len(hand) and self.finishing_turn(seat):
                return dict(action='skill', effect='store', ids=[c['id'] for c in store])
            special = max((m for m in moves if m['label']=='4A4'), key=lambda m:m['n'], default=None)
            if special:
                if self.last and self.last_seat != seat: return special
                store = [c for c in store if c['id'] not in special['ids']]
            if store: return dict(action='skill', effect='store', ids=[c['id'] for c in store])
            return None
        if self.last and self.last.get('special') in SPECIALS and not self.last.get('direct'):
            return None
        # A matching bomb can absorb the remaining cards as wings on a free lead.
        if self.finishing_turn(seat):
            for rank in sorted(range(7,16), key=lambda r: counts[r], reverse=True):
                created = [dict(c,rank=rank,suit='H') for c in marks]
                try:
                    self.validate_play(seat, hand + created)
                except RuleError:
                    continue
                return dict(action='skill', effect='release', ranks=[rank]*7, suits=['H']*7)
        if self.last and not moves and self.last_seat != seat:
            ranks = [4]*4 + [14]*3
            created = [dict(c,rank=r,suit='H') for c,r in zip(marks,ranks)]
            try:
                self.validate_play(seat, created)
            except RuleError:
                return None
            return dict(action='skill', effect='release', ranks=ranks, suits=['H']*7)

    def harvest_move(self, seat, hand, choice):
        cards = choice['cards']
        if choice['kind'] == 'harvest-gift':
            opponents = [s for s in self.active() if self.owners[s] != self.owners[seat]]
            if opponents:
                target = min(opponents, key=lambda s: len(self.hands[s]))
                # Avoid sending pairs, wildcards or high cards to the closest rival.
                gifts = {}
                urgent = [c['id'] for c in cards if c['rank']==18]
                for card in cards:
                    if card['rank'] not in (4, 14) and 3 <= self.card_value(target, card) <= 10 and self.allowed_card(target, card):
                        gifts.setdefault(card['rank'], card['id'])
                if urgent or gifts:
                    return dict(action='choice', ids=urgent+list(gifts.values()), target=target)
            return dict(action='choice', ids=[])

        ranks = Counter(c['rank'] for c in hand)
        missing = Counter({4:3, 14:2}) - ranks
        if ranks[4] + ranks[14] and missing and not (missing - Counter(c['rank'] for c in cards)):
            keep = []
            for card in cards:
                if missing[card['rank']]:
                    keep.append(card['id'])
                    missing[card['rank']] -= 1
            return dict(action='choice', ids=keep)
        keep = []
        for card in cards:
            rank = card['rank']
            if rank != 18 and ranks[rank] == 3:
                keep.append(card['id'])
                ranks[rank] += 1
        # Avoid adding loose cards to an already playable final hand.
        if not keep and (not hand or not classifications(list(ranks.elements()), 'standard', self.main)):
            best = max(cards, key=lambda c: (c['rank']==14 and c['suit']=='S', self.card_value(seat,c)))
            if not hand or self.card_value(seat,best) >= 16 or (best['rank']==14 and best['suit']=='S'):
                keep.append(best['id'])
        return dict(action='choice', ids=keep)

    def bot_action(self, seat):
        if self.pending:
            q = self.pending[0]
            if q['seat'] != seat: return None
            kind = q['kind']; ids = []; args = {}
            hand = sorted(self.hands[seat], key=lambda c: self.card_value(seat, c))
            if kind in ('harvest','harvest-gift'):
                return self.harvest_move(seat, hand, q)
            if kind in ('mutation-window','mutation-draw'):
                return dict(action='choice', value=int(kind=='mutation-window' and bool(self.mutation_targets(seat,q['acting']))))
            if kind in ('split', 'discard', 'give', 'duel', 'stash'):
                count = len(hand) // 2 if kind == 'split' else 0 if kind == 'stash' else 1 if kind == 'duel' else min(q['count'], len(hand))
                ids = [c['id'] for c in hand[:count]]
                if kind=='give' and count==2: ids=[hand[0]['id'],hand[-1]['id']]
            elif kind in ('maximum', 'urgent-max'): ids = [q['cards'][0]['id']]
            elif kind=='star-count': args=dict(value=q['maximum'])
            elif kind == 'stars': ids = [c['id'] for c in sorted(q['cards'], key=lambda c: -strength(c['rank'], self.main))]
            elif kind == 'scavenge': ids = [q['cards'][0]['id']]
            elif kind in ('redemption', 'inspire'):
                ids = [c['id'] for c in hand[:q['maximum']]]
            elif kind == 'retain': ids = []
            elif kind == 'suitmark': args = dict(suit=q['suits'][0])
            elif kind == 'bond': args = dict(target=next(s for s in self.active() if self.owners[s] != self.owners[seat]))
            elif kind == 'deal': args = dict(value=2 if q.get('skill')=='extra' else 1)
            elif kind=='gift-card':
                ids=[hand[0]['id']]
                if q.get('targets'): args['target']=min(q['targets'],key=lambda s:len(self.hands[s]))
            elif kind=='swap-other':ids=[c['id'] for c in q['cards'][:q['count']]]
            elif kind=='redeem-ban':args=dict(target=q['targets'][0])
            elif kind in ('miss','anchor-draw'):args=dict(value=1)
            elif kind == 'pursuit': args = dict(value=0)
            elif kind == 'duel-start': args = dict(value=False)
            return rule_choice(self, seat, q, dict(action='choice', ids=ids, **args))
        if self.phase == 'draft':
            if self.players[seat].get('second') or seat in self.drafted: return None
            keep = self.keep_counts[seat] // 2 if self.splitting_hands(seat) else self.keep_counts[seat]
            # Preserve groups, controls and easy urgent exits in the opening hand.
            counts = Counter(self.effective_rank(seat, c['rank']) for c in self.hands[seat])
            chosen = sorted(self.hands[seat], key=lambda c: (counts[self.effective_rank(seat, c['rank'])], strength(self.effective_rank(seat, c['rank']), self.main)), reverse=True)[:keep]
            return dict(action='keep', ids=[c['id'] for c in chosen])
        if self.phase == 'setup':
            if seat in self.rps or not self.can_reveal(seat): return None
            if seat not in self.reveals: return {'action':'reveal'}
            return {'action':'confirm'}
        if self.phase == 'rps': return super().bot_action(seat)
        if self.phase != 'play' or seat in self.finished: return None
        if seat == self.turn:
            if self.resources[seat]['ban']: return self.banned_skill_move(seat) or {'action':'pass'}
            if self.must_scavenge(seat): return {'action':'pass'}
            urgent = next((c for c in self.hands[seat] if self.effective_rank(seat, c['rank']) == 18), None)
            if urgent:
                hand = self.hands[seat]
                ordinary = [c for c in hand if self.effective_rank(seat,c['rank']) != 18]
                threats = [s for s in self.active() if self.owners[s] != self.owners[seat]
                           and len(self.hands[s]) <= 2 and not self.resources[s]['ban']
                           and not self.protected(s) and 'anchor' not in self.keys_for(s)]
                closing = len(hand) <= 3 and self.finishing_turn(seat) and not self.zones[seat]
                if self.urgent_uses >= 3:
                    if not ordinary or (threats and len(hand) > 3):
                        return dict(action='urgent', ids=[urgent['id']], effect='rotate')
                elif closing or not ordinary or (len(hand) <= 3 and threats):
                    discard = ordinary if closing else ordinary[:max(0,len(hand)-2)]
                    return dict(action='urgent', ids=[urgent['id']] + [c['id'] for c in discard], effect='discard')
                elif threats:
                    return dict(action='urgent', ids=[urgent['id']], effect='ban',
                                target=min(threats,key=lambda s:len(self.hands[s])))
            if self.skill(seat, 'stash') and self.zones[seat] and len(self.hands[seat]) < 3:
                return dict(action='skill', skillKey='stash', effect='retrieve', ids=[c['id'] for c in self.zones[seat]])
            hand = self.hands[seat]
            normal_moves = self.candidates(seat)
            if self.finishing_turn(seat) and not self.zones[seat] and not self.priority and not self.direct_passes:
                finish = next((m for m in normal_moves if len(m['ids']) == len(hand)), None)
                if finish:
                    return finish
                if self.skill(seat,'ascend') and hand and all(c['rank'] == 15 for c in hand):
                    return dict(action='skill', skillKey='ascend', ids=[c['id'] for c in hand])
            if 'actingFor' in self.resources[seat]:
                return normal_moves[0] if normal_moves else dict(action='pass')
            for key in self.keys_for(seat):
                if not self.skill(seat,key): continue
                move = self.bot_skill_action(seat,key,hand,normal_moves)
                if move:
                    if self.secondary[seat] and move['action']=='skill': move['skillKey']=key
                    return move
        if self.priority:
            group = 'bots' if self.players[seat].get('bot') else 'pending'
            if seat in self.priority[group] and (not self.priority['pending'] or group == 'pending' and self.players[seat].get('autoplay')):
                moves = self.priorities_worth_taking(seat, self.priority_moves(seat))
                if moves:
                    best = moves[0]
                    return {**best, 'action':'auto'}
                return dict(action='priority-decline')
        if self.direct_passes and seat == self.turn: return None
        if seat != self.turn: return reaction_move(self, seat)
        moves = self.candidates(seat)
        if not moves: return dict(action='pass')
        hand = self.hands[seat]
        if not any(len(m['ids']) == len(hand) for m in moves):
            bomb = self.bomb_only_move(self.transformed(seat, hand), moves)
            if bomb:
                return bomb
        counts = Counter(c['rank'] for c in hand)
        visible = self.visible_hand(seat)
        reserve_openers = {tuple(moves[i]['ids']) for i in self.opening_reserves(seat, moves)}
        def cost(move):
            left = [c for c in self.hands[seat] if c['id'] not in move['ids']]
            remaining = Counter(c['rank'] for c in left)
            split = sum(2 for r, n in remaining.items() if n < counts[r])
            damage = sum(self.play_damage(visible, move).values())
            chosen = [c for c in hand if c['id'] in move['ids']]
            damage += self.tactical_cost(seat, move, chosen, [c for c in visible if c['id'] not in move['ids']])
            if reserve_openers and tuple(move['ids']) not in reserve_openers:
                damage += 10
            finished = not left and not self.zones[seat] and self.finishing_turn(seat)
            return (not finished, len(remaining) * 6 + split + damage + min(move['power'], 12) * .6 + move['value'] * .08 - move['n'])
        return min(moves, key=cost)

class ConveyorGame:
    """Translate four account seats to independent internal actors (twins = two)."""
    def __init__(self, mode, players, options=None, previous=None, interactive=True):
        self.players = players
        self.mode = 'conveyor'
        self.options = {**(options or {}), 'tribute':False}
        choices = {s['id'] for s in available(self.options)}
        groups = [p.get('skillSet') or [p.get('skill')] for p in players]
        if any(len(group)!=self.options.get('skillCount',1) or len(set(group))!=len(group)
               or group[0]!=p.get('skill') for group,p in zip(groups,players)):
            raise RuleError('每位玩家须选满不同的技能。')
        chosen = [k for group in groups for k in group]
        if any(s not in choices for s in chosen): raise RuleError('每位玩家须选择一个已启用的技能。')
        if not any(all(map(can_open,group)) for group in groups): raise RuleError('至少一名玩家须选择可以首出的技能。')
        actors = []
        for owner, p in enumerate(players):
            actors.append({**p, 'owner':owner})
            if 'twins' in groups[owner]:
                actors[-1]['name'] += '（A）'
                actors.append({**p, 'owner':owner, 'name':p['name'] + '（B）', 'second':True})
        prev = copy.deepcopy(previous)
        if prev and prev.get('first') is not None:
            prev['first'] = next(s for s, p in enumerate(actors) if p['owner'] == prev['first'])
        self.core = ConveyorRound(actors, self.options, prev, interactive)
        self.viewing = {}
        self.focus = {o: next(s for s, p in enumerate(actors) if p['owner'] == o) for o in range(4)}

    def __getattr__(self, key):
        core = self.__dict__.get('core')
        if core is None: raise AttributeError(key)
        if key == 'turn': return core.owners[core.turn]
        if key == 'finished': return core.complete_owners
        if key == 'winner': return sorted({core.owners[s] for s in core.winner}) if core.winner else core.winner
        if key == 'last_seat': return core.owners[core.last_seat] if core.last_seat is not None else None
        if key == 'priority':
            if not core.priority: return None
            return {k:sorted({core.owners[s] for s in v}) for k, v in core.priority.items()}
        return getattr(core, key)

    @property
    def phase(self): return self.core.phase
    @phase.setter
    def phase(self, value): self.core.phase = value
    @property
    def winner(self): return sorted({self.core.owners[s] for s in self.core.winner}) if self.core.winner else self.core.winner
    @winner.setter
    def winner(self, value): self.core.winner = [s for s, o in enumerate(self.core.owners) if o in value]

    def sync_players(self):
        for p in self.core.players:
            source = self.players[p['owner']]
            for key in ('bot', 'autoplay', 'connected'): p[key] = source.get(key, False)

    def actor(self, seat, requested=None):
        candidates = [s for s, o in enumerate(self.core.owners) if o == seat]
        if requested is not None:
            if requested not in candidates: raise RuleError('不能操作其他玩家的手牌。')
            return requested
        if self.core.pending and self.core.pending[0]['seat'] in candidates: return self.core.pending[0]['seat']
        if self.core.phase == 'setup':
            eligible = [s for s in self.core.confirmation_seats() if s not in self.core.reveals]
            return next((s for s in candidates if s in eligible), self.focus[seat])
        if self.core.phase == 'rps':
            return next((s for s in candidates if s in self.core.reveals and s not in self.core.rps), self.focus[seat])
        if self.core.turn in candidates: return self.core.turn
        return self.focus[seat]

    def action(self, seat, action, ids=None, actor=None, **args):
        self.sync_players()
        selected = self.actor(seat, actor)
        if action == 'focus':
            self.core.four_reports.clear()
            self.focus[seat] = selected
            self.viewing[seat] = (self.core.phase, self.core.play_number, selected)
            return
        state = copy.deepcopy(self.core.__dict__)
        try:
            self.core.action_reports = []; self.core.action_gains = []
            self.core.four_reports.clear()
            old_turn = self.core.turn
            if action == 'confirm' and self.core.phase == 'setup':
                for target in self.core.confirmation_seats():
                    if self.core.owners[target] == seat and target not in self.core.rps: self.core.action(target, action, ids, **args)
            else: self.core.action(selected, action, ids, **args)
            if self.core.phase=='play':
                for i,hand in enumerate(self.core.hands):
                    if len(state['hands'][i])!=4 and len(hand)==4:self.core.report(i)
            self.viewing.pop(seat, None)
            self.focus[seat] = selected
            turn_owner = self.core.owners[self.core.turn]
            if old_turn != self.core.turn or action == 'priority-decline' and turn_owner == seat:
                self.focus[turn_owner] = self.core.turn
        except (RuleError, ValueError, TypeError, KeyError, IndexError) as e:
            self.core.__dict__ = state
            if isinstance(e, RuleError): raise
            raise RuleError('技能参数无效，请重新选择。') from e

    def expire_opening(self):
        self.core.expire_opening()
        if self.phase == 'play':
            self.focus[self.core.owners[self.core.turn]] = self.core.turn

    def candidates(self, seat):
        actor = self.actor(seat, self.focus[seat])
        return [{**m, 'actor':actor} for m in self.core.candidates(actor)]

    def preview_play(self, seat, ids, wildcard=None, actor=None, double=None):
        actor = self.actor(seat, actor)
        if self.core.pending: raise RuleError('请先完成当前选择。')
        if self.core.resources[actor]['ban']: raise RuleError('禁手期间不能出牌。')
        if self.core.must_scavenge(actor): raise RuleError('前两次轮到你时须取牌并跳过。')
        # Validation uses temporary rule flags and wildcard/split arguments.
        preview = copy.copy(self.core)
        preview.options = self.core.options.copy()
        preview.extra_args = {'double': double} if double else {}
        return preview.preview_play(actor, ids, wildcard)

    def priority_moves(self, seat):
        return [m for m in self.candidates(seat) if m['action'] in PRIORITY_ACTIONS]

    def priority_paused(self):
        self.sync_players()
        return self.core.priority_paused()

    def forced_pass(self):
        c = self.core
        if not c.forced_pass(): return False
        # A bot can still take a pre-play action before the server passes for it.
        return not (c.resources[c.turn]['ban'] and c.banned_skill_move(c.turn))
    def solo(self): return self.core.solo()

    def bot_action(self, seat):
        self.sync_players()
        actors = [s for s, o in enumerate(self.core.owners) if o == seat]
        if self.core.priority: actors.sort(key=lambda s: s not in self.core.priority['pending'])
        for actor in actors:
            move = self.core.bot_action(actor)
            if move: return {**move, 'actor':actor}
        return None

    def view(self, seat, priority_actor=None):
        self.sync_players()
        actor = self.actor(seat, None if self.core.phase in ('setup', 'rps') else self.focus[seat]) if seat is not None else None
        if seat is not None and self.core.pending and self.core.owners[self.core.pending[0]['seat']] == seat: actor = self.core.pending[0]['seat']
        if seat is not None and self.core.priority and actor not in self.core.priority['pending']:
            actor = next((s for s in self.core.priority['pending'] if self.core.owners[s] == seat), actor)
        if priority_actor is not None and not self.core.pending:
            actor = priority_actor
        viewing = self.viewing.get(seat)
        if viewing and viewing[:2] == (self.core.phase, self.core.play_number):
            actor = viewing[2]
        view = self.core.view(actor)
        if priority_actor is not None and actor != priority_actor: view['response'] = None
        c = self.core
        view.update(mode='conveyor', turn=c.owners[c.turn], finished=c.complete_owners, winner=self.winner,
                    counts=[sum(len(h) for s, h in enumerate(c.hands) if c.owners[s] == o) for o in range(4)],
                    initialCounts=[sum(n for s, n in enumerate(c.initial_counts) if c.owners[s] == o) for o in range(4)],
                    remainingHands=[sum((h for s, h in enumerate(c.hands) if c.owners[s] == o), []) for o in range(4)] if c.phase == 'over' else None,
                    seatPlays=[next((c.seat_plays[s] for s in reversed(range(len(c.players))) if c.owners[s] == o and c.seat_plays[s]), None) for o in range(4)],
                    reveals=list(dict.fromkeys(c.owners[s] for s in c.reveals)), ready=list(dict.fromkeys(c.owners[s] for s in c.rps)),
                    openingFirst=c.owners[c.first] if c.first is not None else None, priority=self.priority)
        if view['response']: view['response']['key'] = str(actor) + '/' + str(view['response']['key'])
        q = c.pending[0] if c.pending else None
        own_q = q if q and q['seat'] == actor else None
        view['conveyor'] = dict(rotation=c.rotations.get(actor), gradeChanges=[c.scores[owner] - c.initial_scores[owner] for owner in range(4)], actor=actor, turnActor=c.turn, confirmationActors=c.confirmation_seats(), revealActors=c.reveals, skill=c.skills[actor] if actor is not None else None, skillSet=c.keys_for(actor) if actor is not None else [],
            pile=len(c.pile), discard=len(c.discard), directPending=bool(c.direct_passes), drafted=actor in c.drafted if actor is not None else False,
            splittingHands=actor is not None and c.splitting_hands(actor),
            keep=min(c.keep_counts[actor] // 2 if c.splitting_hands(actor) else c.keep_counts[actor], len(c.hands[actor])) if actor is not None else 0,
            zone=copy.deepcopy(c.zones[actor]) if actor is not None else [],
            blockedSkills=[k for k in c.keys_for(actor) if c.play_skill_blocked(actor,k)] if actor is not None else [],
            playSkillBlocked=actor is not None and c.play_skill_blocked(actor),
            mutationTargets=c.mutation_targets(actor,c.turn) if actor is not None and c.phase=='play' and 'mutation' in c.keys_for(actor) and not q else [],
            resources=copy.deepcopy(c.resources[actor]) if actor is not None else None, destroyed=len(c.destroyed),
            destroyedUrgent=sum(x['rank']==18 for x in c.destroyed), destroyedNormal=sum(x['rank']!=18 for x in c.destroyed),
            mustScavenge=actor is not None and c.must_scavenge(actor),
            actors=[dict(id=s, owner=o, confirmed=s in c.rps, drafted=s in c.drafted, name=c.name(s), count=len(c.hands[s]), initialCount=c.initial_counts[s], zoneCount=len(c.zones[s]),
                         finished=s in c.finished, skill=c.skills[s], skillSet=c.keys_for(s), boundTo=[c.name(target) for bond in c.active_bonds() if s in bond['seats'] for target in bond['seats'] if target != s], resources={k:v for k,v in c.resources[s].items() if k not in ('markCards',)}, play=c.visible_play(s), judgments=copy.deepcopy(c.judgment_cards[s])) for s, o in enumerate(c.owners)],
            choice=copy.deepcopy(own_q), waiting=c.name(q['seat']) if q else None, waitingActor=q['seat'] if q else None,
            remainingActorHands=[copy.deepcopy(h) for h in c.hands] if c.phase == 'over' else None,
            boundHands=[dict(name=c.name(s), cards=c.visible_hand(s), zone=copy.deepcopy(c.zones[s])) for b in c.active_bonds() if actor in b['seats'] for s in b['seats'] if s != actor] if actor is not None else [])
        if own_q and own_q['kind']=='mutation-window':
            choice=view['conveyor']['choice']
            choice['remainingMs']=max(0,round((choice.pop('expires')-time.monotonic())*1000))
        if own_q is None and q:
            view['response'] = None
        if actor is not None and c.players[actor].get('second'): view['conveyor']['drafted'] = True
        if seat is not None and 'twins' in c.keys_for(actor):
            view['conveyor']['ownHands'] = {s:c.visible_hand(s) for s,o in enumerate(c.owners) if o == seat}
        if actor is not None and c.resources[actor]['blind'] and c.phase=='play':
            hidden=[dict(id=x['id'],blind=True) for x in c.hands[actor]]
            view['hand']=hidden
            if 'ownHands' in view['conveyor']:view['conveyor']['ownHands'][actor]=hidden
        return view
