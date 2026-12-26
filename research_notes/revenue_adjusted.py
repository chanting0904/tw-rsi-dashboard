# -*- coding: utf-8 -*-
"""營收加速監測的扣除版（研究用，2026-12-26 N134；只供參考，不取代 revenue_monitor.py 的固定界線與 2/2 規則）。

每日橫斷面迴歸，看營收加速排名對次日報酬的影響；依序扣掉強勢、60 日漲幅、市值、產業（d），再扣貝他與個股波動（e）。
歷史＝2015-06～2025-12。約需 1 分鐘。
  python research_notes/revenue_adjusted.py 2026-10-02 2027-02-01
"""
import sys; sys.path[:0]=['research_notes','.']
BEG,END=sys.argv[1:3]
import numpy as np,pandas as pd,shadow_revenue as SH,v5_engine.market as M
from v5_engine.config import StrategyConfig; from v5_engine.market_store import MarketStore
import revenue_monitor as RM; RM.check_data(BEG,END)
ctx=M.load_market(StrategyConfig(),'.'); idx,codes=ctx.close.index,ctx.close.columns
num=lambda x:x.reindex(index=idx,columns=codes).apply(pd.to_numeric,errors='coerce')
adj=num(ctx.adjusted_close); price=np.log(adj.ffill(limit=10)).to_numpy(); raw=num(ctx.close).ffill(limit=10).to_numpy()
v=num(MarketStore('.').get('price:成交金額')).rolling(20).mean(); liquid=v.gt(v.quantile(.4,axis=1),axis=0).shift(1,fill_value=False).to_numpy()
big=ctx.cap_ok.reindex(index=idx,columns=codes).fillna(True).astype(bool).to_numpy(); target=ctx.targetA.reindex(index=idx,columns=codes).fillna(False).astype(bool).to_numpy()
cap=pd.read_feather('local_db/capital.feather').set_index('date'); cap.index,cap.columns=pd.to_datetime(cap.index),cap.columns.astype(str)
cap=cap.reindex(columns=codes).apply(pd.to_numeric,errors='coerce').ffill(); cap=cap.reindex(idx.union(cap.index)).ffill().reindex(idx); now,prev=cap.to_numpy(float),cap.shift(1).to_numpy(float)
small=~big&(prev>0)&(prev<6e5)&(now<6e5); rma=SH.revenue_factors_daily(idx,pd.Index(codes))[1].reindex(index=idx,columns=codes).to_numpy(float); use=(big|small)&liquid&~(big&target)
d=adj.diff(); ew=lambda x:x.ewm(alpha=1/20,min_periods=20,adjust=False).mean(); rsi=100-100/(1+ew(d.clip(lower=0))/ew((-d).clip(lower=0))); score=rsi.ewm(span=5,adjust=False).mean().to_numpy(); r60=price-np.vstack([np.full((60,price.shape[1]),np.nan),price[:-60]])
b=pd.read_feather('local_db/basic_info.feather').set_index('stock_id')['產業類別']; b.index=b.index.astype(str); ind=pd.Series(codes.astype(str)).map(b).fillna('無').to_numpy(); mc=now*raw
rk=lambda x:pd.Series(x).rank(pct=True).fillna(.5).to_numpy()-.5

R1=adj.pct_change(fill_method=None).where(lambda x:x.abs()<=.11); L1=pd.DataFrame(liquid,idx,codes); mk=R1.where(L1).mean(axis=1)
def beta(W): x=mk; c=(R1.mul(x,axis=0)).rolling(W,min_periods=W*2//3).mean()-R1.rolling(W,min_periods=W*2//3).mean().mul(x.rolling(W).mean(),axis=0); return (c.div(x.rolling(W).var(ddof=0),axis=0)).to_numpy()
B={W:beta(W) for W in(60,120,250)}; sg=R1.rolling(60,min_periods=40).std().to_numpy()*100
el=np.array([k in('半導體業','電腦及週邊設備業','光電業','通信網路業','電子零組件業','電子通路業','資訊服務業','其他電子業') for k in ind]); print('電子股檔數',el.sum(),'產業名',sorted(set(ind))[:40] if el.sum()<300 else '')
out,mo={},{}
for t in range(len(idx)-1):
    day=idx[t+1]
    if day<pd.Timestamp('2015-06-01'): continue
    if pd.Timestamp('2025-12-31')<day<pd.Timestamp(BEG): continue
    ret=np.exp(price[t+1]-price[t])-1; j=np.where(use[t]&np.isfinite(ret)&np.isfinite(rma[t]))[0]; y=ret[j]*100; n=len(j); q=pd.Series(rma[t,j]).rank(pct=True).to_numpy(); hi,lo=q>=.7,q<=.3
    f=lambda X:(np.linalg.lstsq(np.column_stack(X),y,rcond=None)[0]*.7)[1]
    X=[np.ones(n),rk(rma[t,j])]; g=ind[j]; u,cn=np.unique(g,return_counts=True); D=[(g==k).astype(float) for k in u[cn>=5]]
    if sum(z.sum() for z in D)==n: D=D[1:]
    d_=X+[rk(score[t,j]),rk(r60[t,j]),rk(mc[t,j])]+D; b1,s1=rk(B[120][t,j]),rk(sg[t,j])
    out[day]=(y[hi].mean()-y[lo].mean(),(y[hi].var()/hi.sum()+y[lo].var()/lo.sum())**.5,f(X),f(d_),f(d_+[b1]),f(d_+[s1]),f(d_+[b1,s1]),f(d_+[rk(B[60][t,j]),s1]),f(d_+[rk(B[250][t,j]),s1]))
    m=lambda v:(np.nanmean(v[t,j[hi]]),np.nanmean(v[t,j[lo]])); mo[day]=(*m(B[120]),*m(sg),el[j[hi]].mean()*100,el[j[lo]].mean()*100,y.std())
df=pd.DataFrame(out,index=['前後三成','理論','a','d','d貝他','d波動','e','e60','e250']).T; df.index=pd.to_datetime(df.index)
H,L=df[:'2025-12-31'],df[BEG:END]; N=len(L); print('天數',len(H),N)
for k in df:
    if k=='理論': continue
    h=H[k].groupby(H.index.year).std(); r=L[k].std()/h.mean(); w=H[k].rolling(N); t=(w.sum()/(w.std()*N**.5)).dropna(); c=w.sum().dropna(); T=L[k].sum()/(L[k].std()*N**.5)
    print('%-6s 歷史起伏 %.2f(%.2f～%.2f) 本次 %.2f 倍數 %.2f｜累計 %+.2f 百分位 %.1f%% 逐月 %s｜t %.2f 百分位 %.1f%%'%(k,h.mean(),h.min(),h.max(),L[k].std(),r,L[k].sum(),(c<=L[k].sum()).mean()*100,L[k].groupby(L.index.month).sum().round(2).to_dict(),T,(t<=T).mean()*100))
for n_,z in(('歷史',H),('本次',L)): print(n_,'實際÷理論起伏 %.2f 理論 %.2f'%(z['前後三成'].std()/(z['理論']**2).mean()**.5,(z['理論']**2).mean()**.5))
print('逐年實際÷理論',{y:round(z['前後三成'].std()/(z['理論']**2).mean()**.5,2) for y,z in df.groupby(df.index.year)})
mo=pd.DataFrame(mo,index=['貝他高','貝他低','波動高','波動低','電子高','電子低','橫斷面離散']).T; print('歷史',mo[:'2025-12-31'].mean().round(2).to_dict()); print('本次',mo[BEG:END].mean().round(2).to_dict())
