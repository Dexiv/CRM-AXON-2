"""Offline contract for a narrow subset of Exely Connect Search API. No HTTP."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json

from .memory.reducer import Scope, State, missing


@dataclass(frozen=True)
class Binding:
    tenant: str
    property_id: str
    currency: str
    # One server-approved public plan per mapped room type in this experiment.
    catalog: tuple[tuple[str, str, str], ...]  # local label, roomType.id, ratePlan.id
    revision: int


@dataclass(frozen=True)
class Search:
    scope: Scope
    source: Binding
    based_on: int
    arrival: str
    departure: str
    adults: int
    ages: tuple[int, ...]
    category: str | None

    def params(self):
        result = dict(arrivalDate=self.arrival, departureDate=self.departure,
                      adults=self.adults)
        if self.ages:
            result['childAges'] = list(self.ages)
        return result


@dataclass(frozen=True)
class Offer:
    query: Search
    item: str
    rate: str
    category: str
    amount: Decimal
    terms_hash: str
    expires_at: int
    evidence_hash: str


@dataclass(frozen=True)
class Result:
    state: str
    reason: str
    offers: tuple[Offer, ...] = ()


def search(state: State, binding: Binding, today: date) -> Search:
    """Call only after the profile and server have authorized search."""
    f = {k: v.value for k, v in state.fields.items()}
    if (state.adapter != 'exely' or state.mode != 'auto'
            or state.scope.tenant_id != binding.tenant or not binding.property_id
            or binding.currency != "KGS" or not binding.catalog):
        raise ValueError('scope_mismatch')
    if missing(state,'search'):
        raise ValueError('missing_fields')
    if f['rooms'] != 1:
        raise ValueError('multi_room_needs_review')
    start, end = map(date.fromisoformat, (f['check_in'], f['check_out']))
    if not (0 <= (start-today).days <= 365 and 1 <= (end-start).days <= 100):
        raise ValueError('unsupported_dates')
    ages = () if f['children_ages']=='none' else tuple(sorted(map(int, f['children_ages'].split(','))))
    if f.get('category') and not any(c==f['category'] for c, _, _ in binding.catalog):
        raise ValueError('unmapped_room_type')
    return Search(state.scope, binding, state.seq, f['check_in'], f['check_out'],
                  f['adults'], ages, f.get('category'))


def _amount(value):
    if type(value) not in (int, Decimal):
        raise ValueError
    d = Decimal(value)
    if not d.is_finite() or d<0 or d>=10**16 or d.quantize(Decimal('0.01'))!=d:
        raise ValueError
    return d.quantize(Decimal('0.01'))


def _unique(pairs):
    obj = dict(pairs)
    if len(obj)!=len(pairs):
        raise ValueError
    return obj


def _digest(data):
    return sha256(data.encode()).hexdigest()


def _reject_nonfinite(_):
    raise ValueError


def _matching_guests(row, q):
    guests = row['guestCount']
    ages = guests['childAges']
    ages = [] if ages is None else ages
    stay = row['stayDates']
    return (type(guests['adultCount']) is int and guests['adultCount']==q.adults
            and type(ages) is list and all(type(x) is int for x in ages)
            and tuple(sorted(ages))==q.ages
            and datetime.fromisoformat(stay['arrivalDateTime']).date().isoformat()==q.arrival
            and datetime.fromisoformat(stay['departureDateTime']).date().isoformat()==q.departure)


def normalize(q: Search, raw: str, *, http: int, observed: int, now: int, ttl: int) -> Result:
    """Only public room-only offers with explicit zero taxes in this lab.
    Time and binding come from the trusted worker, never the client or LLM.
    """
    if http != 200:
        return Result('unknown', 'rate_limit' if http==429 else 'upstream_error')
    if not observed <= now < observed+ttl:
        return Result('unknown','expired')
    try:
        doc = json.loads(raw, parse_float=Decimal, object_pairs_hook=_unique,
                         parse_constant=_reject_nonfinite)
        if not isinstance(doc, dict) or type(doc['roomStays']) is not list:
            raise ValueError
        if doc.get('warnings') not in (None, []):
            return Result('unknown','upstream_warning')
        offers = []
        seen = set()
        explicit_zero = False
        skipped = False
        for row in doc['roomStays']:
            if row['propertyId']!=q.source.property_id or not _matching_guests(row,q):
                return Result('unknown','query_mismatch')
            room, rate = row['roomType']['id'], row['ratePlan']['id']
            matches = [category for category, rid, pid in q.source.catalog
                       if (rid,pid)==(room,rate)]
            if not matches or (q.category and q.category not in matches):
                skipped = True
                continue
            if len(matches)!=1 or (room,rate) in seen:
                return Result('unknown','ambiguous_variant')
            seen.add((room,rate))
            available = row['availability']
            if type(available) is not int or available<0:
                raise ValueError
            if available==0:
                explicit_zero = True
                continue
            total = row['total']
            if (row['currencyCode']!=q.source.currency or row['mealPlanCode']!='RoomOnly'
                    or row['ratePlan'].get('corporateIds') not in (None,[])
                    or _amount(total['taxAmount'])!=0 or total.get('taxes') not in (None,[])
                    or any(row.get(k) not in (None,[]) for k in
                           ('availableDiscounts','includedServices','extraStays','extraServices'))):
                return Result('unknown','terms_need_review')
            amount = _amount(total['priceBeforeTax'])
            policy = row['cancellationPolicy']
            if (amount<=0 or type(policy) is not dict
                    or type(policy.get('freeCancellationPossible')) is not bool):
                raise ValueError
            if policy['freeCancellationPossible'] and not policy.get('freeCancellationDeadlineUtc'):
                return Result('unknown','incomplete_cancellation_policy')
            # Treat differences conservatively. Never turn a discount into a second deduction.
            terms = {k:v for k,v in row.items() if k not in
                     {'availability','bookingFormLink','checksum','fullPlacementsName'}}
            # Canonicalize only the two validated KGS amounts. Tax is explicitly zero.
            # Keep all other terms and the original response evidence unchanged.
            terms['total'] = {**total, 'priceBeforeTax': str(amount), 'taxAmount': '0.00'}
            digest = _digest(json.dumps(terms, sort_keys=True,default=str))
            offers.append(Offer(q,room,rate,matches[0],amount,digest,observed+ttl,_digest(raw)))
        if offers:
            return Result('available','verified',tuple(sorted(offers,key=lambda x:(x.amount,x.item,x.rate))))
        if not doc['roomStays'] or (explicit_zero and not skipped):
            return Result('unavailable','no_sellable_offer_in_channel')
        return Result('unknown','unmapped_or_filtered')
    except (ValueError,TypeError,KeyError,InvalidOperation,OverflowError,AttributeError,RecursionError):
        return Result('unknown','malformed_response')


def still_valid(old: Offer, fresh: Offer, state: State, now: int) -> bool:
    """Recheck the SAME approved offer after explicit consent; evidence can be newer."""
    from dataclasses import replace
    return (state.mode=='auto' and old.query.scope==fresh.query.scope==state.scope
            and state.seq==fresh.query.based_on and now<min(old.expires_at,fresh.expires_at)
            and old.query==replace(fresh.query,based_on=old.query.based_on)
            and (old.item,old.rate,old.amount,old.terms_hash)==
                (fresh.item,fresh.rate,fresh.amount,fresh.terms_hash))

