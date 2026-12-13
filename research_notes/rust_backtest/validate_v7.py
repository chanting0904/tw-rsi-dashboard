"""V7（SRc＋衰減 S45）五項驗證：高原、安慰劑、CSCV/PBO+DSR、前進式、成本壓力。
用法（在輸出資料夾執行）：
  python validate_v7.py grids            產生 grid.csv／placebo.csv／cost.csv（固定，複審時不可修改）
  rust_backtest <資料夾> sweep <x>.csv 4 out_<x>.csv   三個都跑
  python validate_v7.py [CUT=20261002]   樣本內 2015～CUT 驗證，CUT 之後當樣本外（10/2 起實盤）
"""
import numpy as np, pandas as pd, itertools, math, sys
if len(sys.argv) > 1 and sys.argv[1] == "grids":
    import itertools
    H="name,max_hold,retention,tier1,tier2,c1,c2,c3,buffer,exp_min,exp_max,exp_aim,slip,shuffle_seed,v7,sr_top,sr_bot,sr_hi,sr_lo,age_s,age_m,sr_shuffle_seed"
    def row(nm,mh=15,ret=20,c1=2.5,slip=0,seed=0,v7=1,top=0.7,bot=0.3,hi=1.5,lo=0.5,ags=45,agm=0.1,ss=0):
        return f"{nm},{mh},{ret},5,10,{c1},1.0,0.5,0.05,0.90,0.95,0.925,{slip},{seed},{v7},{top},{bot},{hi},{lo},{ags},{agm},{ss}"
    r=[H]
    for (top,bot),(hi,lo),ags,agm,c1,mh in itertools.product([(0.6,0.4),(0.7,0.3),(0.8,0.2)],[(1.3,0.7),(1.5,0.5),(1.7,0.3)],[30,35,40,45,50,55,60,70],[0.02,0.05,0.1,0.2,0.3,0.5],[2.0,2.5,3.0,3.5],[12,15,18]):
        r.append(row("g",mh=mh,ret=mh+5,c1=c1,top=top,bot=bot,hi=hi,lo=lo,ags=ags,agm=agm))
    open("grid.csv","w").write("\n".join(r)+"\n")
    r=[H,row("V6",v7=0),row("V7"),row("SRonly",agm=1.0),row("DECAYonly",hi=1.0,lo=1.0)]
    r+=[row(f"srp{s}",ss=s) for s in range(1,1001)]          # SR 打亂代號
    r+=[row(f"rkp{s}",seed=s) for s in range(1,301)]         # V6 排名也打亂（整體）
    r+=[row(f"v6p{s}",v7=0,seed=s) for s in range(1,301)]
    open("placebo.csv","w").write("\n".join(r)+"\n")
    r=[H]
    for sl in [0,0.001,0.002,0.003,0.005]:
        r+= [row("V6",v7=0,slip=sl),row("V7",slip=sl),row("V7c3.5",c1=3.5,slip=sl)]
    open("cost.csv","w").write("\n".join(r)+"\n")
    sys.exit()
from scipy.stats import norm, skew, kurtosis
CUT=int(sys.argv[1]) if len(sys.argv)>1 else 20261002; CAP=100000.0
def load(n):
    d=pd.read_csv(f"out_{n}.csv"); dt=np.array([int(x) for x in open(f"out_{n}.dates.txt").read().split()])
    return d,np.fromfile(f"out_{n}.nav.f64",dtype='<f8').reshape(len(d),len(dt)),dt
G,GN,dt=load("grid"); P,PN,_=load("placebo"); C,CN,_=load("cost")
ins=dt<=CUT; oos=dt>CUT; yrs=sorted(set(dt[ins]//10000))
def met(N):
    n=N[:,ins]; d=dt[ins]; y=(pd.Timestamp(str(d[-1]))-pd.Timestamp(str(d[0]))).days/365.25
    cagr=(n[:,-1]/CAP)**(1/y)-1; mdd=(n/np.maximum(np.maximum.accumulate(n,1),CAP)-1).min(1)
    def seg(lo,hi):
        m=np.where((d//10000>=lo)&(d//10000<=hi))[0]; i0,i1=m[0],m[-1]
        v0=n[:,i0-1] if i0>0 else np.full(len(n),CAP); d0=d[i0-1] if i0>0 else d[0]
        return (n[:,i1]/v0)**(1/((pd.Timestamp(str(d[i1]))-pd.Timestamp(str(d0))).days/365.25))-1
    yr={Y:(lambda m:n[:,m[-1]]/(n[:,m[0]-1] if m[0]>0 else CAP)-1)(np.where(d//10000==Y)[0]) for Y in yrs}
    base=N[:,np.where(ins)[0][-1]]; o=N[:,oos]
    return dict(cagr=cagr,mdd=mdd,s1=seg(0,2020),s2=seg(2021,9999),yr=yr,oret=o[:,-1]/base-1)
g=met(GN); p=met(PN); c=met(CN); pct=lambda x:round(float(x)*100,2)
nm=P.name.values; I=lambda s:int(np.where(nm==s)[0][0])
iv6,iv7,isr,idc=I("V6"),I("V7"),I("SRonly"),I("DECAYonly")
srp=np.array([x.startswith("srp") for x in nm]); rkp=np.array([x.startswith("rkp") for x in nm]); v6p=np.array([x.startswith("v6p") for x in nm])
print(f"樣本內 2015-01-05～{CUT}；樣本外 {dt[oos][0]}～{dt[-1]}（{oos.sum()} 天）")
for k,i in [("V6",iv6),("V7",iv7),("只 SRc",isr),("只衰減",idc)]:
    print(f" {k}: 年化 {pct(p['cagr'][i])} MDD {pct(p['mdd'][i])} 兩段 {pct(p['s1'][i])}／{pct(p['s2'][i])}")
G7=((G.max_hold==15)&(G.c1==2.5)&(G.sr_top==0.7)&(G.sr_hi==1.5)&(G.age_s==45)&(G.age_m==0.1)).values; ig=int(np.where(G7)[0][0])
assert abs(g['cagr'][ig]-p['cagr'][iv7])<1e-12
print("=== 1 高原（V7 參數 5184 組）===")
print(" V7 百分位",round((g['cagr']<g['cagr'][ig]).mean()*100,1),"中位",pct(np.median(g['cagr'])),"5/95",pct(np.quantile(g['cagr'],.05)),pct(np.quantile(g['cagr'],.95)),"；±3 點內",round((abs(g['cagr']-g['cagr'][ig])<=.03).mean()*100,1),"%；低於 V6 比例",round((g['cagr']<p['cagr'][iv6]).mean()*100,2),"%")
ib=int(np.argmax(g['cagr'])); print(" 最佳",pct(g['cagr'][ib]),G.loc[ib,['max_hold','c1','sr_top','sr_hi','age_s','age_m']].tolist())
G['cg']=g['cagr']; base={'max_hold':15,'c1':2.5,'sr_top':0.7,'sr_hi':1.5,'age_s':45,'age_m':0.1}
for k in base:
    out=[]
    for v in sorted(G[k].unique()):
        m=np.logical_and.reduce([G[k2]==(v if k2==k else b) for k2,b in base.items()]); out.append(f"{v:g}:{pct(G.cg[m].iloc[0])}")
    print(f" {k} 單變",", ".join(out),"| 全掃中位",{f"{a:g}":pct(b) for a,b in G.groupby(k).cg.median().items()})
print(" 兩段秩相關",round(pd.Series(g['s1']).rank().corr(pd.Series(g['s2']).rank()),3),"；兩段都勝 V6 比例",round(((g['s1']>p['s1'][iv6])&(g['s2']>p['s2'][iv6])).mean()*100,1),"%")
print("=== 2 安慰劑 ===")
for lab,m in [("SR 打亂代號（衰減照真）",srp)]:
    for k in ['cagr','s1','s2']:
        a=p[k][m]; v=p[k][iv7]; print(f" {lab} {k}: 中位 {pct(np.median(a))} 95分位 {pct(np.quantile(a,.95))} 最大 {pct(a.max())}；V7 {pct(v)} p={((a>=v).sum()+1)/(m.sum()+1):.4f}")
    print(f"  分年 V7 高於安慰劑中位 {sum(p['yr'][Y][iv7]>np.median(p['yr'][Y][m]) for Y in yrs)}/{len(yrs)}")
a=p['cagr'][rkp]; print(f" 排名也全打亂（V7 框架）：中位 {pct(np.median(a))} 最大 {pct(a.max())}；V7 p={((a>=p['cagr'][iv7]).sum()+1)/(rkp.sum()+1):.4f}；同法 V6 框架中位 {pct(np.median(p['cagr'][v6p]))}")
print("=== 3 CSCV/PBO + DSR ===")
R=np.diff(np.log(GN[:,ins]),axis=1); T=R.shape[1]; e=np.linspace(0,T,17).astype(int); bn=np.diff(e)
bs=np.stack([R[:,e[i]:e[i+1]].sum(1) for i in range(16)],1); bq=np.stack([(R[:,e[i]:e[i+1]]**2).sum(1) for i in range(16)],1); L=[]
for comb in itertools.combinations(range(16),8):
    m=np.zeros(16,bool); m[list(comb)]=True
    def sr(mk): n=bn[mk].sum(); mu=bs[:,mk].sum(1)/n; return mu/np.sqrt(bq[:,mk].sum(1)/n-mu**2)
    a=sr(m); b=sr(~m); i=np.argmax(a); w=(b<b[i]).mean()+0.5/len(b); w=min(max(w,1e-6),1-1e-6); L.append(math.log(w/(1-w)))
L=np.array(L); print(" PBO",round((L<=0).mean(),3),"；樣本內最佳在樣本外平均百分位",round(float(np.mean(1/(1+np.exp(-L))))*100,1))
srd=R.mean(1)/R.std(1); E=0.5772156649
def dsr(r,N,var):
    s=r.mean()/r.std(); sr0=math.sqrt(var)*((1-E)*norm.ppf(1-1/N)+E*norm.ppf(1-1/(N*math.e)))
    z=(s-sr0)*math.sqrt(len(r)-1)/math.sqrt(1-skew(r)*s+(kurtosis(r,fisher=False)-1)/4*s*s); return norm.cdf(z),s*math.sqrt(252),sr0*math.sqrt(252)
for k,i in [("V7",ig),("最佳",int(np.argmax(srd)))]:
    q,s,s0=dsr(R[i],len(G),np.var(srd)); print(f" {k} 夏普 {s:.3f} 門檻 {s0:.3f} DSR={q:.3f}")
# V7 相對 V6 的超額報酬是否顯著（超額序列的 DSR，N=研究試過的候選數約 300）
Pr=np.diff(np.log(PN[:,ins]),axis=1); ex=Pr[iv7]-Pr[iv6]
t=ex.mean()/ex.std()*math.sqrt(len(ex)); print(f" V7 對 V6 每日超額 t 值 {t:.2f}（年化資訊比 {ex.mean()/ex.std()*math.sqrt(252):.3f}）")
print("=== 4 前進式（擴張視窗選最佳 V7 參數）===")
ret=np.stack([g['yr'][Y] for Y in yrs],1); rows=[]
for k in range(2,len(yrs)):
    i=np.argmax(np.log1p(ret[:,:k]).sum(1)); rows.append((yrs[k],pct(ret[i,k]),pct(ret[ig,k]),pct(p['yr'][yrs[k]][iv6]),pct(np.median(ret[:,k])),round((ret[:,k]<ret[ig,k]).mean()*100,1),"/".join(f"{G.loc[i,x]:g}" for x in ['max_hold','c1','sr_top','sr_hi','age_s','age_m'])))
wf=pd.DataFrame(rows,columns=['年','前進最佳','V7','V6','中位','V7百分位','選中(檔/c1/top/hi/age/m)']); print(wf.to_string(index=False))
gm=lambda col:pct(np.exp(np.log1p(wf[col]/100).mean())-1); print(" 幾何：前進",gm('前進最佳'),"V7",gm('V7'),"V6",gm('V6'),"中位",gm('中位'),"；V7 勝 V6",(wf.V7>wf.V6).sum(),"/",len(wf),"；前進勝 V7",(wf['前進最佳']>wf.V7).sum(),"/",len(wf))
print(" 全分年 V7−V6：",{Y:pct(p['yr'][Y][iv7]-p['yr'][Y][iv6]) for Y in yrs})
print("=== 5 成本壓力 ===")
C['cg']=c['cagr']; C['s2']=c['s2']; C['mdd_']=c['mdd']
for k in ['cg','s2','mdd_']: print(C.pivot(index='name',columns='slip',values=k).mul(100).round(2).to_string())
print("=== 樣本外 10/2 之後（參考）===")
print(" V6",pct(p['oret'][iv6]),"V7",pct(p['oret'][iv7]),"只SRc",pct(p['oret'][isr]),"只衰減",pct(p['oret'][idc]),"；V7 網格中位",pct(np.median(g['oret'])),"V7 百分位",round((g['oret']<p['oret'][iv7]).mean()*100,1),"；SR 安慰劑中位",pct(np.median(p['oret'][srp])))
