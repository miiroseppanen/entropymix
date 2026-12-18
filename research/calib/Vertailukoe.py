"""EntropyMix • paikallinen synteettinen koe. Ei laite-, verkko- tai äänirajapintaa."""
import math, random, statistics, csv, sys
from pathlib import Path
C=343.0
S=[(-9,8),(9,8),(11,-1),(7,-9),(-8,-8),(-10,1)]
# Mitat metreinä. Jokainen rivi on yksi käyttäjän merkitsemä piste.
P=[(-6,6),(6,6),(8,0),(5,-6),(-6,-5),(-7,1),(0,0),(4,3),(-4,-2),(0,-5),(-3,4),(5,-2)]
def rel(a):
    return [x-min(a) for x in a]
def times(s,p,d):
    return rel([1000*math.dist(x,p)/C+y for x,y in zip(s,d)])
def predict(method, train, p):
    expected=times(S,p,[0]*6)
    if method=='kartta': return expected
    # Mittauskohtainen aikaorigo häviää, kun kummastakin vähennetään lähtö 1.
    errors=[]
    for q,t in train:
        a=times(S,q,[0]*6)
        errors.append([(x-t[0])-(y-a[0]) for x,y in zip(t,a)])
    reducer={'keskiarvo':statistics.mean,'mediaani':statistics.median}[method]
    return rel([x+reducer(v) for x,v in zip(expected,zip(*errors))])
def example(case,seed):
    rng=random.Random(seed)
    s=S.copy()
    d=[0.0]*6
    if case in ('viive','yhdistelma','poikkeama'): d[2]=3.8
    if case in ('sijainti','yhdistelma'): s[2]=(9.5,-2)
    if case=='vaihto': s[1],s[4]=s[4],s[1]
    obs=[]
    for j,p in enumerate(P):
        q=tuple(x+rng.gauss(0,0.12) for x in p)
        t=[x+rng.gauss(0,0.10) for x in times(s,q,d)]
        if case=='poikkeama' and j==2:t[4]+=12
        obs.append((p,rel(t)))
    return obs
def score(pred,actual):
    # Suhteellinen virhe kaikille 15 kaiutinparille, ei riippuvuutta nopeimmasta.
    e=[x-y for x,y in zip(pred,actual)]
    return [abs(x-y) for i,x in enumerate(e) for y in e[:i]]
def main():
    out=Path(sys.argv[1] if len(sys.argv)>1 else 'Koeajo.csv')
    rows=[]
    for case in ('puhdas','viive','sijainti','vaihto','poikkeama','yhdistelma'):
        for method in ('kartta','keskiarvo','mediaani'):
            vals=[]
            for seed in range(20):
                obs=example(case,seed)
                for p,t in obs[8:]:
                    vals.extend(score(predict(method,obs[:8],p),t))
            rows.append([case,method,len(vals),round(statistics.median(vals),3),round(statistics.quantiles(vals,n=100,method='inclusive')[89],3)])
    with out.open('x',encoding='utf-8',newline='') as f:
        w=csv.writer(f)
        w.writerow(['tapaus','menetelma','parivirheita','mediaani_ms','p90_ms'])
        w.writerows(rows)
if __name__=='__main__':main()
