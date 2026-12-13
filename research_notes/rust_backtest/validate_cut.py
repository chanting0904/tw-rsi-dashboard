import numpy as np, pandas as pd, itertools, math
from scipy.stats import norm, skew, kurtosis
# 截止日驗證：樣本內 2015-01-05～CUT 做五項驗證，CUT 之後當樣本外（10/2 起 V5～V6 實盤）。
# 用法：先用 rust_backtest sweep 產生 out_grid／out_placebo／out_cost（網格與 2026-12-13 紀錄相同，不可事後改），
#       再在輸出資料夾執行 python validate_cut.py [CUT]。2027-02 複審：資料更新到 2/2 後重跑，CUT 維持 20261002。
import sys

# ---- 網格產生（固定，複審時照用）----
def make_grids():
    import itertools
    H="name,max_hold,retention,tier1,tier2,c1,c2,c3,buffer,exp_min,exp_max,exp_aim,slip,shuffle_seed"
    r=[H]
    for mh,ro,c1,c2,c3,t1,t2 in itertools.product([10,12,13,15,17,18,20],[0,3,5,8],[1.5,2.0,2.5,3.0,3.5],[0.75,1.0,1.25],[0.25,0.5,0.75],[3,5,7],[8,10,12]):
        r.append(f"g,{mh},{mh+ro},{t1},{t2},{c1},{c2},{c3},0.05,0.90,0.95,0.925,0,0")
    open("grid.csv","w").write("\n".join(r)+"\n")
    r=[H]+[f"p,15,20,5,10,{c},1.0,0.5,0.05,0.90,0.95,0.925,0,{s}" for s in range(1,1001) for c in (2.5,3.5)]
    open("placebo.csv","w").write("\n".join(r)+"\n")
    r=[H]
    for sl in [0,0.001,0.002,0.003,0.005]:
        for nm,mh,ret,c1,c2,c3 in [("V6",15,20,2.5,1.0,0.5),("c3.5",15,20,3.5,1.0,0.5),("c6",15,20,6.0,1.0,0.5),("h18c3.5",18,18,3.5,1.0,0.5),("h12",12,17,2.5,1.0,0.5)]:
            r.append(f"{nm},{mh},{ret},5,10,{c1},{c2},{c3},0.05,0.90,0.95,0.925,{sl},0")
    for c1 in [2.5,3.0,3.5,4.5,6.0]: r.append(f"c{c1},15,20,5,10,{c1},1.0,0.5,0.05,0.90,0.95,0.925,0,0")
    open("cost.csv","w").write("\n".join(r)+"\n")
if len(sys.argv)>1 and sys.argv[1]=="grids": make_grids(); sys.exit()
CUT=int(sys.argv[1]) if len(sys.argv)>1 else 20261002; CAP=100000.0
def load(n):
    d=pd.read_csv(f"out_{n}.csv"); dt=np.array([int(x) for x in open(f"out_{n}.dates.txt").read().split()])
    nav=np.fromfile(f"out_{n}.nav.f64",dtype='<f8').reshape(len(d),len(dt)); return d,nav,dt
G,GN,dt=load("grid"); P,PN,_=load("placebo"); C,CN,_=load("cost")
ins=dt<=CUT; oos=dt>CUT; yrs=sorted(set(dt[ins]//10000))
def met(N):
    n=N[:,ins]; d=dt[ins]
    y=(pd.Timestamp(str(d[-1]))-pd.Timestamp(str(d[0]))).days/365.25
    cagr=(n[:,-1]/CAP)**(1/y)-1
    pk=np.maximum(np.maximum.accumulate(n,1),CAP); mdd=(n/pk-1).min(1)
    def seg(lo,hi):
        m=(d//10000>=lo)&(d//10000<=hi); i0=np.where(m)[0][0]; i1=np.where(m)[0][-1]
        v0=n[:,i0-1] if i0>0 else np.full(len(n),CAP); d0=d[i0-1] if i0>0 else d[0]
        yy=(pd.Timestamp(str(d[i1]))-pd.Timestamp(str(d0))).days/365.25; return (n[:,i1]/v0)**(1/yy)-1
    yr={}
    for Y in yrs:
        m=np.where(d//10000==Y)[0]; prev=n[:,m[0]-1] if m[0]>0 else np.full(len(n),CAP); yr[Y]=n[:,m[-1]]/prev-1
    o=N[:,oos]; base=N[:,np.where(ins)[0][-1]]; oret=o[:,-1]/base-1
    opk=np.maximum.accumulate(np.concatenate([base[:,None],o],1),1); odd=(o/opk[:,1:]-1).min(1)
    return dict(cagr=cagr,mdd=mdd,s1=seg(0,2020),s2=seg(2021,9999),yr=yr,oret=oret,odd=odd)
g=met(GN); p=met(PN); c=met(CN)
pct=lambda x:round(float(x)*100,2)
key=lambda D,**kw:np.where(np.logical_and.reduce([D[k]==v for k,v in kw.items()]))[0][0]
iv6=key(G,max_hold=15,retention=20,tier1=5,tier2=10,c1=2.5,c2=1.0,c3=0.5)
print(f"樣本內 2015-01-05～{CUT}，樣本外 {dt[oos][0]}～{dt[-1]}（{oos.sum()} 天）")
print("V6 樣本內：年化",pct(g['cagr'][iv6]),"MDD",pct(g['mdd'][iv6]),"兩段",pct(g['s1'][iv6]),pct(g['s2'][iv6]))
print("=== 1 高原 ===")
print("V6 百分位",round((g['cagr']<g['cagr'][iv6]).mean()*100,1),"；中位",pct(np.median(g['cagr'])),"5/95分位",pct(np.quantile(g['cagr'],.05)),pct(np.quantile(g['cagr'],.95)),"；±3 點內",round((abs(g['cagr']-g['cagr'][iv6])<=.03).mean()*100,1),"%")
ib=int(np.argmax(g['cagr'])); print("樣本內最佳",pct(g['cagr'][ib]),G.loc[ib,['max_hold','retention','tier1','tier2','c1','c2','c3']].tolist())
G['ro']=G.retention-G.max_hold; G['cg']=g['cagr']
base={'max_hold':15,'ro':5,'c1':2.5,'c2':1.0,'c3':0.5,'tier1':5,'tier2':10}
for k in base:
    out=[]
    for v in sorted(G[k].unique()):
        m=np.logical_and.reduce([G[k2]==(v if k2==k else b) for k2,b in base.items()]); out.append(f"{v:g}:{pct(G.cg[m].iloc[0])}")
    print(f" {k} 單變",", ".join(out),"| 其餘全掃中位",{f"{a:g}":pct(b) for a,b in G.groupby(k).cg.median().items()})
print("兩段秩相關",round(pd.Series(g['s1']).rank().corr(pd.Series(g['s2']).rank()),3))
print("=== 2 安慰劑（1000 次）===")
pm=(P.c1==2.5).values
for nm in ['cagr','s1','s2']:
    a=p[nm][pm]; v=g[nm][iv6]; print(f" {nm}: 安慰劑中位 {pct(np.median(a))} 95分位 {pct(np.quantile(a,.95))} 最大 {pct(a.max())}；V6 {pct(v)} p={((a>=v).sum()+1)/(len(a)+1):.4f}")
print(" 分年 V6 高於安慰劑中位：",sum(g['yr'][Y][iv6]>np.median(p['yr'][Y][pm]) for Y in yrs),"/",len(yrs))
print("=== 3 CSCV/PBO + DSR ===")
R=np.diff(np.log(GN[:,ins]),axis=1); T=R.shape[1]; S_=16; e=np.linspace(0,T,S_+1).astype(int); bn=np.diff(e)
bs=np.stack([R[:,e[i]:e[i+1]].sum(1) for i in range(S_)],1); bq=np.stack([(R[:,e[i]:e[i+1]]**2).sum(1) for i in range(S_)],1)
L=[]
for comb in itertools.combinations(range(S_),8):
    m=np.zeros(S_,bool); m[list(comb)]=True
    def sr(mk): n=bn[mk].sum(); mu=bs[:,mk].sum(1)/n; return mu/np.sqrt(bq[:,mk].sum(1)/n-mu**2)
    a=sr(m); b=sr(~m); i=np.argmax(a); w=(b<b[i]).mean()+0.5/len(b); w=min(max(w,1e-6),1-1e-6); L.append(math.log(w/(1-w)))
L=np.array(L); print(" PBO",round((L<=0).mean(),3),"；樣本內最佳在樣本外平均百分位",round(float(np.mean(1/(1+np.exp(-L))))*100,1))
srd=R.mean(1)/R.std(1); E=0.5772156649; N=len(G); sr0=math.sqrt(np.var(srd))*((1-E)*norm.ppf(1-1/N)+E*norm.ppf(1-1/(N*math.e)))
for nm,i in [("V6",iv6),("最佳",int(np.argmax(srd)))]:
    r=R[i]; s=srd[i]; z=(s-sr0)*math.sqrt(len(r)-1)/math.sqrt(1-skew(r)*s+(kurtosis(r,fisher=False)-1)/4*s*s)
    print(f" {nm} 年化夏普 {s*math.sqrt(252):.3f} 門檻 {sr0*math.sqrt(252):.3f} DSR={norm.cdf(z):.3f}")
print("=== 4 前進式 ===")
ret=np.stack([g['yr'][Y] for Y in yrs],1); rows=[]
for k in range(2,len(yrs)):
    i=np.argmax(np.log1p(ret[:,:k]).sum(1)); rows.append((yrs[k],pct(ret[i,k]),pct(ret[iv6,k]),pct(np.median(ret[:,k])),round((ret[:,k]<ret[iv6,k]).mean()*100,1),G.loc[i,'c1']))
wf=pd.DataFrame(rows,columns=['年','前進最佳','V6','中位','V6百分位','選中c1']); print(wf.to_string(index=False))
gm=lambda col:pct(np.exp(np.log1p(wf[col]/100).mean())-1); print(" 幾何：前進",gm('前進最佳'),"V6",gm('V6'),"中位",gm('中位'),"前進勝",(wf['前進最佳']>wf['V6']).sum(),"/",len(wf))
print("=== 5 成本壓力（樣本內年化）===")
C['cg']=c['cagr']; C['s2']=c['s2']
cc=C.iloc[:25]; print(cc.pivot(index='name',columns='slip',values='cg').mul(100).round(2).to_string()); print(cc.pivot(index='name',columns='slip',values='s2').mul(100).round(2).to_string())
print("=== c1 前 5 名加重（樣本內）===")
for i in range(25,30): print(" c1",C.c1[i],"年化",pct(c['cagr'][i]),"差",pct(c['cagr'][i]-c['cagr'][25]),"兩段差",pct(c['s1'][i]-c['s1'][25]),pct(c['s2'][i]-c['s2'][25]),"正年數",sum(c['yr'][Y][i]>c['yr'][Y][25] for Y in yrs),"/",len(yrs))
d=p['cagr'][~pm]-p['cagr'][pm]; real=g['cagr'][key(G,max_hold=15,retention=20,tier1=5,tier2=10,c1=3.5,c2=1.0,c3=0.5)]-g['cagr'][iv6]
print(" 隨機排名下 c1 2.5→3.5 差中位",pct(np.median(d)),"；真實",pct(real),"；p=",round(((d>=real).sum()+1)/(len(d)+1),4))
print("=== 樣本外 10/2 之後 ===")
print(" V6 樣本外報酬",pct(g['oret'][iv6]),"回撤",pct(g['odd'][iv6]),"；網格中位",pct(np.median(g['oret'])),"V6 百分位",round((g['oret']<g['oret'][iv6]).mean()*100,1))
print(" 安慰劑中位",pct(np.median(p['oret'][pm])),"V6 勝過安慰劑比例",round((p['oret'][pm]<g['oret'][iv6]).mean()*100,1),"%")
print(" 樣本內最佳",pct(g['oret'][ib]),"；樣本內前 1% 組平均",pct(g['oret'][g['cagr']>=np.quantile(g['cagr'],.99)].mean()),"；樣本內/外秩相關",round(pd.Series(g['cagr']).rank().corr(pd.Series(g['oret']).rank()),3))
for i in range(25,30): print(" c1",C.c1[i],"樣本外",pct(c['oret'][i]),"回撤",pct(c['odd'][i]))
print(" 隨機排名下 c1 3.5 減 2.5 樣本外差中位",pct(np.median(p['oret'][~pm]-p['oret'][pm])))
