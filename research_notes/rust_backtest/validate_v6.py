# V6 結構參數五項驗證分析（讀 rust_backtest sweep 輸出 out_grid／placebo／expo／cost）；網格產生方式見 auto_research_log.md 2026-12-13 Rust 紀錄
import numpy as np, pandas as pd, itertools, math
from scipy.stats import norm
def load(n):
    d=pd.read_csv(f"out_{n}.csv"); nd=len(open(f"out_{n}.dates.txt").read().split())
    nav=np.fromfile(f"out_{n}.nav.f64",dtype='<f8').reshape(len(d),nd); return d,nav
dates=pd.to_datetime(open("out_grid.dates.txt").read().split(),format="%Y%m%d")
G,GN=load("grid"); P,PN=load("placebo"); E,_=load("expo"); C,_=load("cost")
pct=lambda x:round(x*100,2)
isv6=(G.max_hold==15)&(G.retention==20)&(G.tier1==5)&(G.tier2==10)&(G.c1==2.5)&(G.c2==1.0)&(G.c3==0.5)
v6=G[isv6].iloc[0]; iv6=G.index[isv6][0]
yc=[c for c in G.columns if c.startswith('y20')]
print("V6",pct(v6.cagr),pct(v6.mdd),pct(v6.cagr_2015_2020),pct(v6.cagr_2021_on))
print("=== 1 高原 ===")
print("網格",len(G),"組；V6 CAGR 百分位",round((G.cagr<v6.cagr).mean()*100,1),"；最佳",pct(G.cagr.max()),G.loc[G.cagr.idxmax(),['max_hold','retention','tier1','tier2','c1','c2','c3']].to_dict())
print("CAGR 分位 5/25/50/75/95:",[pct(G.cagr.quantile(q)) for q in [.05,.25,.5,.75,.95]])
print("落在 V6±3 點內比例",round(((G.cagr-v6.cagr).abs()<=0.03).mean()*100,1),"%；比 V6 低 >5 點比例",round((G.cagr<v6.cagr-0.05).mean()*100,1),"%")
# 單一參數變一格
dims={'max_hold':[10,12,13,15,17,18,20],'ro':[0,3,5,8],'c1':[1.5,2.0,2.5,3.0,3.5],'c2':[.75,1.0,1.25],'c3':[.25,.5,.75],'tier1':[3,5,7],'tier2':[8,10,12]}
G['ro']=G.retention-G.max_hold
base={'max_hold':15,'ro':5,'c1':2.5,'c2':1.0,'c3':0.5,'tier1':5,'tier2':10}
for k,vals in dims.items():
    out=[]
    for v in vals:
        m=np.ones(len(G),bool)
        for k2,b in base.items(): m&=(G[k2]==(v if k2==k else b)).values
        out.append(f"{v}:{pct(G[m].cagr.iloc[0])}")
    marg=G.groupby(k).cagr.median()
    print(f" {k} 單變 →",", ".join(out),"| 其餘全掃中位",{a:pct(b) for a,b in marg.items()})
# 兩段相關（參數排序是否跨段一致）
print("兩段 CAGR 秩相關（全網格）",round(G.cagr_2015_2020.rank().corr(G.cagr_2021_on.rank()),3))
print("=== 2 安慰劑（隨機固定排名 1000 次）===")
for c in ['cagr','cagr_2015_2020','cagr_2021_on']:
    print(f" {c}: 安慰劑中位 {pct(P[c].median())} 95分位 {pct(P[c].quantile(.95))} 最大 {pct(P[c].max())}；V6 {pct(v6[c])}，p={((P[c]>=v6[c]).sum()+1)/(len(P)+1):.4f}")
yr_p=[(y[1:],round((P[y]>=v6[y]).mean(),3),pct(v6[y]-P[y].median())) for y in yc]
print(" 分年 V6 勝過安慰劑中位：",sum(1 for _,_,d in yr_p if d>0),"/",len(yr_p),yr_p)
print(" 網格中位 vs 安慰劑 95分位：",pct(G.cagr.median()),"vs",pct(P.cagr.quantile(.95)),"；網格勝過安慰劑最大值比例",round((G.cagr>P.cagr.max()).mean()*100,1),"%")
print("=== 3 CSCV 過擬合機率 PBO 與 DSR ===")
R=np.diff(np.log(GN),axis=1)
S_=16; T=R.shape[1]; edges=np.linspace(0,T,S_+1).astype(int)
bs=np.stack([R[:,edges[i]:edges[i+1]].sum(1) for i in range(S_)],1); bq=np.stack([(R[:,edges[i]:edges[i+1]]**2).sum(1) for i in range(S_)],1); bn=np.diff(edges)
logits=[]; deg=[]
for comb in itertools.combinations(range(S_),S_//2):
    m=np.zeros(S_,bool); m[list(comb)]=True
    def sr(mask):
        n=bn[mask].sum(); s=bs[:,mask].sum(1); q=bq[:,mask].sum(1); mu=s/n; return mu/np.sqrt(q/n-mu**2)
    a=sr(m); b=sr(~m); i=np.argmax(a)
    w=(b<b[i]).mean()+0.5/len(b); w=min(max(w,1e-6),1-1e-6); logits.append(math.log(w/(1-w))); deg.append(b[i]-np.median(b))
logits=np.array(logits); print(" 組合數",len(logits),"PBO =",round((logits<=0).mean(),3),"；樣本內最佳在樣本外的平均百分位",round(float(np.mean(1/(1+np.exp(-logits))))*100,1),"%；樣本外勝過中位的超額夏普中位",round(float(np.median(deg))*np.sqrt(252),3))
sr_d=R.mean(1)/R.std(1); from scipy.stats import skew,kurtosis
def dsr(i,N):
    r=R[i]; n=len(r); s=sr_d[i]; g3=skew(r); g4=kurtosis(r,fisher=False)
    v=np.var(sr_d); e=0.5772156649
    sr0=math.sqrt(v)*((1-e)*norm.ppf(1-1/N)+e*norm.ppf(1-1/(N*math.e)))
    return norm.cdf((s-sr0)*math.sqrt(n-1)/math.sqrt(1-g3*s+(g4-1)/4*s*s)), s*math.sqrt(252), sr0*math.sqrt(252)
ib=int(np.argmax(sr_d))
for nm,i in [("V6",iv6),("網格最佳",ib)]:
    p,s,s0=dsr(i,len(G)); print(f" {nm} 年化夏普 {s:.3f}，{len(G)} 次試驗的門檻 {s0:.3f}，DSR={p:.3f}")
# V6 vs 隨機：DSR 用安慰劑分布當 null
print("=== 4 前進式（擴張視窗，用過去年份選最佳參數，套到下一年）===")
Y=np.array([int(y[1:]) for y in yc]); ret=G[yc].values
rows=[]
for k in range(2,len(Y)):
    past=np.log1p(ret[:,:k]).sum(1); i=np.argmax(past)
    rows.append((Y[k],pct(ret[i,k]),pct(ret[iv6,k]),pct(np.median(ret[:,k])),round((ret[:,k]<ret[iv6,k]).mean()*100,1)))
wf=pd.DataFrame(rows,columns=['年','前進選最佳','V6','網格中位','V6百分位'])
print(wf.to_string(index=False))
g=lambda c:pct(np.exp(np.log1p(wf[c]/100).mean())-1)
print(" 幾何平均：前進選最佳",g('前進選最佳'),"V6",g('V6'),"網格中位",g('網格中位'),"；前進勝 V6 年數",(wf['前進選最佳']>wf['V6']).sum(),"/",len(wf))
print(" V6 各年百分位中位",wf['V6百分位'].median(),"；最低",wf['V6百分位'].min())
print("=== 5 成本壓力 ===")
C['slip']=C.slip.astype(float)
print(C.pivot(index='name',columns='slip',values='cagr').mul(100).round(2).to_string())
print(C.pivot(index='name',columns='slip',values='cagr_2021_on').mul(100).round(2).to_string())
print("=== 附：倉位帶 / 現金保留 ===")
print(E[['buffer','exp_min','exp_max','exp_aim','cagr','mdd','cagr_2015_2020','cagr_2021_on']].assign(cagr=lambda x:pct(x.cagr),mdd=lambda x:pct(x.mdd),cagr_2015_2020=lambda x:pct(x.cagr_2015_2020),cagr_2021_on=lambda x:pct(x.cagr_2021_on)).to_string(index=False))
