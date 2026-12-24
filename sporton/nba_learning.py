"""Daily learning loop for the NBA baseline: refit, compare out of sample, promote or roll back.

Every day the finished games are added, opponent-adjusted team ratings are refitted, and the
blend weight between those ratings and the incumbent baseline is chosen on older games and
accepted only if it also lowers the error on newer games it was not chosen on. Live
predictions can veto it. This improves score error; it is not evidence of a betting edge.
"""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta
import math

import httpx
import numpy as np

from .storage import digest

VERSION='ratings-blend-v1'
HALF_LIFE_DAYS=120.
RIDGE=3.
PRIOR_SEASON_WEIGHT=.3
WINDOW_DAYS=400
MIN_TRAINING_GAMES=100
MIN_HOLDOUT=100
MIN_LIVE_VETO=50  # from here on the live predictions themselves must not get worse
REQUIRED_Z=1.64
# Historical games are scored against a simple last-10 average, which is weaker than the live
# incumbent, so that evidence alone may never replace the incumbent by more than half.
GRID=(0.,.25,.5)
MAX_STATE_AGE=timedelta(days=3)
BASE='https://site.api.espn.com/apis/site/v2/sports/basketball/nba/'


def dt(v):return datetime.fromisoformat(v.replace('Z','+00:00'))
def game_day(v):return (dt(v)-timedelta(hours=6)).date().toordinal()
def season_of(now):return now.year+int(now.month>=7)


def _get(url):
    with httpx.Client(timeout=15,follow_redirects=False) as client:
        for attempt in range(3):
            try:
                response=client.get(url,headers={'User-Agent':'SPORTON research/0.4'});response.raise_for_status()
                return response.json()
            except (httpx.HTTPError,ValueError):
                if attempt==2:raise ValueError('source unavailable') from None


def finals(schedule,season):
    from .nba_quality import final_result,regular
    out=[]
    for e in schedule.get('events',[]):
        try:
            r=final_result(e) if regular(e) else None
            if not r:continue
            c=e['competitions'][0]
            out.append({'id':r['id'],'season':season,'at':r['date'],'home':r['home_id'],'away':r['away_id'],'hs':r['home_score'],'as':r['away_score'],
                'neutral':bool(c.get('neutralSite')),'periods':int(c.get('status',{}).get('period') or 4)})
        except (KeyError,TypeError,ValueError,StopIteration):continue
    return out


def stored_games(store):
    """Later batches win, so a corrected final replaces the earlier observation."""
    games={}
    for row in store.rows('team_statistics'):
        if row['payload'].get('kind')=='NBA_FINALS_BATCH':games.update({g['id']:g for g in row['payload']['games']})
    return games


def sync_results(store,now,get=_get):
    """Add new finals from all 30 team schedules. Only compact scores are stored, not response bodies."""
    known=stored_games(store);current=season_of(now)
    seasons=[current]+([current-1] if sum(g['season']==current-1 for g in known.values())<1000 else [])
    ids=[t['team']['id'] for t in get(BASE+'teams?limit=40')['sports'][0]['leagues'][0]['teams']]
    jobs=[(s,i) for s in seasons for i in ids]
    def one(job):
        s,i=job
        return finals(get(f'{BASE}teams/{i}/schedule?season={s}&seasontype=2'),s)
    found={}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for batch in pool.map(one,jobs):found.update({g['id']:g for g in batch})
    new=sorted((g for k,g in found.items() if known.get(k)!=g and dt(g['at'])<now),key=lambda g:(g['at'],g['id']))
    if new:
        payload={'kind':'NBA_FINALS_BATCH','grade':'SOURCE_OBSERVED','at':now.isoformat(),'games':new}
        store.append('team_statistics','nba-finals:'+digest(payload),payload)
    return len(new)


class Ratings:
    """Time-decayed ridge regression: points = mean + offence + opponent defence + home court + back-to-back."""
    def __init__(self,games):
        self.games=sorted(games,key=lambda g:(g['at'],g['id']));self.index={t:i for i,t in enumerate(sorted({g[s] for g in games for s in ('home','away')}))}
        n=len(self.index);N=len(self.games);last={};rows=np.arange(N);self.n=n
        self.day=np.array([game_day(g['at']) for g in self.games]);self.season=np.array([g['season'] for g in self.games])
        overtime=np.array([48/(48+5*max(0,g['periods']-4)) for g in self.games])
        self.home=np.array([self.index[g['home']] for g in self.games]);self.away=np.array([self.index[g['away']] for g in self.games])
        self.hs=np.array([g['hs'] for g in self.games])*overtime;self.as_=np.array([g['as'] for g in self.games])*overtime
        self.X=np.zeros((2*N,2*n+3));self.y=np.concatenate([self.hs,self.as_])
        for i,g in enumerate(self.games):
            back=[float(last.get(g[s])==self.day[i]-1) for s in ('home','away')]
            self.X[i],self.X[N+i]=self.design(g['home'],g['away'],g['neutral'],*back)
            last[g['home']]=last[g['away']]=self.day[i]
        self.last=last
        self.penalty=np.diag([1e-6]+[RIDGE]*(2*n)+[1.,20.])

    def design(self,home,away,neutral,home_b2b,away_b2b):
        n=self.n;h=np.zeros(2*n+3);a=np.zeros(2*n+3);court=0. if neutral else .5
        h[[0,1+self.index[home],1+n+self.index[away]]]=1;h[2*n+1]=court;h[2*n+2]=home_b2b
        a[[0,1+self.index[away],1+n+self.index[home]]]=1;a[2*n+1]=-court;a[2*n+2]=away_b2b
        return h,a

    def fit(self,day,season):
        """Coefficients from games on strictly earlier days only."""
        use=(self.day<day)&(self.day>=day-WINDOW_DAYS)
        if use.sum()<MIN_TRAINING_GAMES:return None
        w=.5**((day-self.day[use])/HALF_LIFE_DAYS)*np.where(self.season[use]==season,1.,PRIOR_SEASON_WEIGHT)
        both=np.concatenate([use,use]);w=np.concatenate([w,w]);X=self.X[both]
        return np.linalg.solve((X*w[:,None]).T@X+self.penalty,(X*w[:,None]).T@self.y[both])

    def walk_forward(self,live):
        """(day, rating margin/total, incumbent margin/total, actual margin/total, is_live) per game."""
        out=[];N=len(self.games);recent=defaultdict(list)
        by_day=defaultdict(list)
        for i,d in enumerate(self.day):by_day[int(d)].append(i)
        for d in sorted(by_day):
            b=self.fit(d,self.season[by_day[d][0]])
            for i in by_day[d]:
                g=self.games[i];forms=[[x for x in recent[g[s]] if x[0]==g['season']][-10:] for s in ('home','away')]
                incumbent=live.get(g['id'])
                if incumbent is None and min(map(len,forms))>=3:
                    (hf,ha),(af,aa)=[np.mean([x[1:] for x in f],axis=0) for f in forms]
                    incumbent=[(af+ha)/2,(hf+aa)/2]
                if b is None or incumbent is None:continue
                h,a=float(self.X[i]@b),float(self.X[N+i]@b)
                out.append((d,h-a,h+a,incumbent[1]-incumbent[0],sum(incumbent),g['hs']-g['as'],g['hs']+g['as'],float(g['id'] in live)))
            for i in by_day[d]:
                g=self.games[i];recent[g['home']].append((g['season'],self.hs[i],self.as_[i]));recent[g['away']].append((g['season'],self.as_[i],self.hs[i]))
        return np.array(out,float).reshape(-1,8)


def _gain(rows,rating,incumbent,actual,w):
    old=abs(rows[:,incumbent]-rows[:,actual]);new=abs(w*rows[:,rating]+(1-w)*rows[:,incumbent]-rows[:,actual]);d=old-new
    se=float(d.std(ddof=1)/math.sqrt(len(d))) if len(d)>1 else 0.
    return {'n':len(d),'incumbent_mae':float(old.mean()),'new_mae':float(new.mean()),'gain':float(d.mean()),'z':float(d.mean()/se) if se>0 else 0.}


def choose_weight(rows,target):
    """Pick the weight on the oldest 70% of days; accept it only on the untouched newest 30%."""
    rating,incumbent,actual={'margin':(1,3,5),'total':(2,4,6)}[target]
    days=np.unique(rows[:,0]) if len(rows) else []
    if len(days)<10:return {'weight':0.,'state':'INSUFFICIENT'}
    cut=days[int(len(days)*.7)];old=rows[rows[:,0]<cut];new=rows[rows[:,0]>=cut]
    if len(new)<MIN_HOLDOUT:return {'weight':0.,'state':'INSUFFICIENT'}
    w=min(GRID,key=lambda w:_gain(old,rating,incumbent,actual,w)['new_mae'])
    if w==0:return {'weight':0.,'state':'KEPT_INCUMBENT'}
    holdout=_gain(new,rating,incumbent,actual,w);live=rows[rows[:,7]==1]
    result={'candidate':w,'holdout':holdout,'live':_gain(live,rating,incumbent,actual,w) if len(live) else None}
    if holdout['z']<REQUIRED_Z:return {**result,'weight':0.,'state':'KEPT_INCUMBENT'}
    if len(live)>=MIN_LIVE_VETO and result['live']['gain']<0:return {**result,'weight':0.,'state':'VETOED_BY_LIVE'}
    return {**result,'weight':w,'state':'PROMOTED'}


def live_incumbents(store):
    """First pre-game scheduled prediction per game, always as the un-blended incumbent [away, home]."""
    out={}
    for row in store.rows('forecast_components'):
        p=row['payload']
        if p.get('kind')!='daily_research_prediction' or p.get('selection_class')!='SCHEDULED_OBSERVATION':continue
        if dt(p['created_at'])<dt(p['starts_at']):out.setdefault(p['game_id'],p.get('incumbent_scores') or p['scores'])
    return out


def refresh(store,now,sync=None):
    """Once per game day: ingest finals, refit, re-decide the weights and freeze the result."""
    day=game_day(now.isoformat());key='nba-ratings:'+VERSION+':'+str(day);old=store.get('training_runs',key)
    if old:return old
    (sync or sync_results)(store,now)
    games=[g for g in stored_games(store).values() if dt(g['at'])<now]
    if len(games)<MIN_TRAINING_GAMES:return None
    model=Ratings(games);rows=model.walk_forward(live_incumbents(store));coefficients=model.fit(day,season_of(now))
    if coefficients is None:return None
    state={'kind':'NBA_RATINGS_STATE','version':VERSION,'at':now.isoformat(),'day':day,'games':len(games),'last_game_at':model.games[-1]['at'],
        'teams':model.index,'coefficients':[float(x) for x in coefficients],'last_played':{k:int(v) for k,v in model.last.items()},
        'margin':choose_weight(rows,'margin'),'total':choose_weight(rows,'total')}
    store.append('training_runs',key,state,idempotent=True)
    return state


def blend(state,scores,home,away,starts_at,neutral=False):
    """Blend incumbent [away, home] with the ratings; None means keep the incumbent."""
    if not state or not scores or home not in state['teams'] or away not in state['teams']:return None
    start=dt(starts_at)
    if not timedelta(0)<start-dt(state['at'])<=MAX_STATE_AGE:return None
    wm,wt=state['margin']['weight'],state['total']['weight']
    if not wm and not wt:return None
    n=len(state['teams']);b=np.array(state['coefficients']);H,A=state['teams'][home],state['teams'][away];day=game_day(starts_at)
    back=[b[2*n+2]*(state['last_played'].get(t)==day-1) for t in (home,away)];court=0. if neutral else b[2*n+1]/2
    h=b[0]+b[1+H]+b[1+n+A]+court+back[0];a=b[0]+b[1+A]+b[1+n+H]-court+back[1]
    margin=wm*(h-a)+(1-wm)*(scores[1]-scores[0]);total=wt*(h+a)+(1-wt)*sum(scores)
    return [round(float(total-margin)/2,1),round(float(total+margin)/2,1)]


LEAGUE={'three':.36,'two':.545,'ft_rate':.25,'ft':.78,'tov':.125,'oreb':.25,'pace':100.,'per_possession':1.13}
CAUSES={'three':'3점 성공률','two':'2점 성공률','free':'자유투','turnover':'턴오버','rebound':'공격 리바운드','pace':'경기 속도'}


def _box(summary):
    out={}
    for t in summary.get('boxscore',{}).get('teams',[]):
        s={x['name']:x.get('displayValue') for x in t.get('statistics',[])};pair=lambda k:[float(x) for x in s[k].split('-')]
        fg,fga=pair('fieldGoalsMade-fieldGoalsAttempted');th,tha=pair('threePointFieldGoalsMade-threePointFieldGoalsAttempted');ft,fta=pair('freeThrowsMade-freeThrowsAttempted')
        out[t['homeAway']]=dict(fg=fg,fga=fga,th=th,tha=tha,ft=ft,fta=fta,ore=float(s['offensiveRebounds']),dre=float(s['defensiveRebounds']),to=float(s.get('totalTurnovers') or s['turnovers']))
    return out if set(out)=={'home','away'} else None


def explain(pick,result,summary):
    """Approximate points each box-score factor moved the pick, versus league-typical rates."""
    try:box=_box(summary)
    except (KeyError,TypeError,ValueError,AttributeError):box=None
    if not box:return None
    L=LEAGUE;parts={};periods=summary.get('header',{}).get('competitions',[{}])[0].get('status',{}).get('period') or 4
    poss=sum(t['fga']-t['ore']+t['to']+.44*t['fta'] for t in box.values())/2
    if poss<=0:return None
    for side,other in (('home','away'),('away','home')):
        t,o=box[side],box[other]
        parts[side]={'three':3*(t['th']-L['three']*t['tha']),'two':2*(t['fg']-t['th']-L['two']*(t['fga']-t['tha'])),
            'free':(t['ft']-L['ft']*t['fta'])+L['ft']*(t['fta']-L['ft_rate']*t['fga']),'turnover':-L['per_possession']*(t['to']-L['tov']*poss),
            'rebound':L['per_possession']*(t['ore']-L['oreb']*(t['ore']+o['dre']))}
    a,h=result['away_score'],result['home_score']
    if pick['market_type']=='total':
        sign=1 if pick['selection']=='over' else -1;effects={k:sign*(parts['home'][k]+parts['away'][k]) for k in parts['home']}
        effects['pace']=sign*2*L['per_possession']*(poss*48/(48+5*max(0,periods-4))-L['pace']);value=sign*(a+h-pick['line']) if pick.get('line') is not None else None
    else:
        sign=1 if pick['selection']=='home' else -1;effects={k:sign*(parts['home'][k]-parts['away'][k]) for k in parts['home']}
        line=pick.get('line') if pick['market_type']=='spread' else 0;value=sign*(h-a)+line if line is not None else None
    if value is None:return None
    against=sorted(((k,v) for k,v in effects.items() if v*value>0),key=lambda x:-abs(x[1]))[:2]
    shooting=bool(value) and (value-effects['three'])*value<0
    return {'cover_margin':value,'effects':{k:round(v,1) for k,v in effects.items()},'main':[[k,round(v,1)] for k,v in against],'three_point_flip':shooting,
        'size':'근소한 차이' if abs(value)<=3 else '큰 차이' if abs(value)>=10 else '중간 차이'}


def explain_text(x):
    if not x:return None
    won=x['cover_margin']>0;main=', '.join(f"{CAUSES[k]} {v:+.1f}점" for k,v in x['main']) or '두드러진 단일 요인 없음'
    text=f"기준점 대비 {abs(x['cover_margin']):g}점 {'앞서 적중' if won else '모자라 미적중' if x['cover_margin'] else '차이로 무승부'} ({x['size']}). 리그 평균 대비 가장 크게 작용한 요인: {main}"
    if x['three_point_flip']:text+='. 양 팀 3점 성공률이 평균 수준이었다면 결과가 뒤집혔을 경기라 '+('운이 따른 적중' if won else '운의 비중이 큰 미적중')+'으로 분류'
    elif not won and x['size']=='큰 차이':text+='. 3점 운으로 설명되지 않는 큰 오차라 전력 평가 자체가 빗나갔을 가능성이 큼'
    return text


def track_record(records):
    """Settled picks counted once per game/market/side, at the odds quoted when picked."""
    unique={}
    for r in sorted(records,key=lambda r:r['pick']['created_at']):
        p=r['pick']
        if r['status'] in ('W','L','Push'):unique.setdefault((p['game_id'],p['market_type'],p['selection']),r)
    def summarize(rows):
        w=sum(r['status']=='W' for r in rows);l=sum(r['status']=='L' for r in rows)
        priced=[r for r in rows if r['pick'].get('odds')]
        units=[r['pick']['odds']-1 if r['status']=='W' else -1. if r['status']=='L' else 0. for r in priced]
        return {'wins':w,'losses':l,'pushes':len(rows)-w-l,'accuracy':w/(w+l) if w+l else None,
            'break_even':1/(sum(r['pick']['odds'] for r in priced)/len(priced)) if priced else None,'roi':sum(units)/len(units) if units else None,'priced':len(priced)}
    rows=list(unique.values());losses=[r for r in rows if r['status']=='L' and r.get('result')];sizes=defaultdict(int)
    for r in losses:
        p=r['pick'];a,h=r['result']['away_score'],r['result']['home_score']
        if p['market_type']=='total':miss=abs(a+h-p['line']) if p.get('line') is not None else None
        else:miss=abs((h-a)*(1 if p['selection']=='home' else -1)+(p.get('line') or 0))
        if miss is not None:sizes['close' if miss<=3 else 'far' if miss>=10 else 'middle']+=1
    return {'all':summarize(rows),'last30':summarize(sorted(rows,key=lambda r:r['pick']['starts_at'])[-30:]),
        'by_market':{k:summarize([r for r in rows if r['pick']['market_type']==k]) for k in ('moneyline','spread','total')},'loss_sizes':dict(sizes)}
