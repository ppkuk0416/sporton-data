"""TEST/FIXTURE only: synthetic teams with known strength."""
from datetime import datetime,timedelta,timezone
import numpy as np
from sporton import nba_learning as L

START=datetime(2026,10,20,23,tzinfo=timezone.utc)


def fixture_games(n_days=110,seed=1,noise=8.):
    rng=np.random.default_rng(seed);strength=np.linspace(-9,9,10);out=[]
    for d in range(n_days):
        order=rng.permutation(10)
        for k in range(5):
            h,a=order[2*k],order[2*k+1];m=strength[h]-strength[a]+3+rng.normal(0,noise);t=225+rng.normal(0,noise)
            out.append({'id':f'{d}-{k}','season':2027,'at':(START+timedelta(days=d)).isoformat(),'home':str(h),'away':str(a),'hs':float(round((t+m)/2)),'as':float(round((t-m)/2)),'neutral':False,'periods':4})
    return out


def save(store,games):store.append('team_statistics','batch',{'kind':'NBA_FINALS_BATCH','games':games})


def test_refit_uses_only_strictly_earlier_days():
    games=fixture_games();day=L.game_day(games[200]['at']);before=L.Ratings(games).fit(day,2027)
    changed=[{**g,'hs':g['hs']+50} if L.game_day(g['at'])>=day else g for g in games]
    assert np.allclose(before,L.Ratings(changed).fit(day,2027))


def test_better_ratings_are_promoted_and_applied(store):
    games=fixture_games();save(store,games);now=START+timedelta(days=110)
    state=L.refresh(store,now)
    assert state['margin']['state']=='PROMOTED' and state['margin']['holdout']['z']>=L.REQUIRED_Z
    away,home=L.blend(state,[110.,110.],'9','0',(now+timedelta(hours=5)).isoformat())
    assert home-away>3
    assert L.refresh(store,now)==state and len(store.rows('training_runs'))==1


def test_no_change_without_holdout_improvement_and_live_veto():
    rng=np.random.default_rng(3);n=600;actual=rng.normal(0,12,n);day=np.arange(n)//5
    def rows(rating,incumbent,live):return np.c_[day,rating,rating,incumbent,incumbent,actual,actual,live]
    good=actual+rng.normal(0,5,n);bad=actual+rng.normal(0,15,n)
    assert L.choose_weight(rows(bad,good,np.zeros(n)),'margin')['weight']==0
    # Better on old games only: chosen there, rejected on the untouched newest block.
    turned=np.where(day<84,good,bad);steady=np.where(day<84,bad,good)
    result=L.choose_weight(rows(turned,steady,np.zeros(n)),'margin')
    assert result['state']=='KEPT_INCUMBENT' and result['candidate']>0 and result['weight']==0
    live=np.zeros(n);live[:60]=1;g=good.copy();b=bad.copy();g[:60],b[:60]=bad[:60],good[:60]
    assert L.choose_weight(rows(g,b,live),'margin')['state']=='VETOED_BY_LIVE'


def test_blend_falls_back_when_stale_unknown_or_missing(store):
    save(store,fixture_games());now=START+timedelta(days=110);state=L.refresh(store,now);soon=(now+timedelta(hours=5)).isoformat()
    assert L.blend(None,[1.,2.],'0','1',soon) is None
    assert L.blend(state,[110.,110.],'0','unknown',soon) is None
    assert L.blend(state,[110.,110.],'0','1',(now+timedelta(days=9)).isoformat()) is None


def test_learning_failure_never_blocks_report(store,monkeypatch):
    from sporton import dispatch
    monkeypatch.setattr(L,'refresh',lambda *a:1/0)
    assert dispatch.refresh_learning(store,START) is None
    assert store.rows('data_quality_logs')[-1]['payload']['state']=='LEARNING_REFRESH_FAILED'


def test_live_comparison_always_uses_unblended_incumbent(store):
    at=START.isoformat();p={'kind':'daily_research_prediction','selection_class':'SCHEDULED_OBSERVATION','game_id':'g','created_at':at,'starts_at':(START+timedelta(hours=3)).isoformat()}
    store.append('forecast_components','a',{**p,'scores':[100,120],'incumbent_scores':[110,111]})
    assert L.live_incumbents(store)=={'g':[110,111]}


def box(three_home,three_away):
    def team(side,th):
        fg=30+th
        return {'homeAway':side,'statistics':[{'name':k,'displayValue':v} for k,v in {'fieldGoalsMade-fieldGoalsAttempted':f'{fg}-90','threePointFieldGoalsMade-threePointFieldGoalsAttempted':f'{th}-36',
            'freeThrowsMade-freeThrowsAttempted':'18-23','offensiveRebounds':'10','defensiveRebounds':'32','turnovers':'13'}.items()]}
    return {'boxscore':{'teams':[team('home',three_home),team('away',three_away)]},'header':{'competitions':[{'status':{'period':4}}]}}


def test_explain_names_three_point_variance():
    x=L.explain({'market_type':'spread','selection':'home','line':-5.5},{'home_score':108,'away_score':117},box(10,13))
    assert x['cover_margin']==-14.5 and x['main'][0][0]=='three' and x['effects']['three']==-9
    y=L.explain({'market_type':'moneyline','selection':'home','line':None},{'home_score':108,'away_score':117},box(9,13))
    assert y['three_point_flip'] and '운' in L.explain_text(y)
    assert L.explain({'market_type':'spread','selection':'home','line':-5.5},{'home_score':1,'away_score':2},{}) is None


def test_track_record_counts_duplicate_selection_once():
    def r(g,status,odds,h):return {'status':status,'result':{'home_score':h,'away_score':100},'pick':{'game_id':g,'market_type':'spread','selection':'home','line':-2.5,'odds':odds,'created_at':'2026-12-0'+g,'starts_at':'2026-12-0'+g}}
    t=L.track_record([r('1','W',1.9,110),r('1','W',1.9,110),r('2','L',1.9,101),r('3','L',1.9,80)])
    assert (t['all']['wins'],t['all']['losses'])==(1,2) and t['loss_sizes']=={'close':1,'far':1}
    assert abs(t['all']['roi']-(.9-2)/3)<1e-9
