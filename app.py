import os,time,json,math,threading,statistics as st
from urllib.request import urlopen,Request
from urllib.parse import urlsplit
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
S={'status':'Запуск','total':0,'checked':0,'rows':{},'journal':[],'errors':0}
L=threading.Lock()
def get(p):
 with urlopen(Request('https://contract.mexc.com/api/v1/contract/'+p,headers={'User-Agent':'Mozilla/5.0'}),timeout=12) as r:j=json.load(r)
 if not j.get('success'):raise ValueError(str(j)[:120])
 return j['data']
def norm(a):
 m=st.mean(a);d=st.pstdev(a)
 return [(x-m)/max(d,1e-12) for x in a]
def analyze(k,tf):
 step={'Min5':300,'Min15':900,'Min60':3600}[tf]
 a=sorted(zip(k['time'],k['close'],k['high'],k['low'],k['vol']))
 a=[(int(t),float(c),float(h),float(l),float(v)) for t,c,h,l,v in a if int(t)+step<=time.time()]
 if len(a)<300:return
 # Keep contiguous suffix only
 start=0
 for i in range(1,len(a)):
  if a[i][0]-a[i-1][0]!=step:start=i
 a=a[start:]
 if len(a)<300 or time.time()-a[-1][0]-step>step*2:return
 c=[x[1] for x in a];v=[x[4] for x in a];n=len(c);w=24;h=12
 if min(c)<=0:return
 logs=[math.log(x) for x in c]
 def feature(i):
  return norm(logs[i-w:i])+[x*.35 for x in norm([math.log1p(max(0,x)) for x in v[i-w:i]])]
 q=feature(n);cand=[]
 for i in range(w,n-w-h+1,3):
  z=feature(i);dist=math.sqrt(sum((x-y)**2 for x,y in zip(q,z))/len(q))
  cand.append((dist,i,c[i+h-1]/c[i-1]-1))
 selected=[]
 for d,i,r in sorted(cand):
  if d>.65:break
  if all(abs(i-j)>=w+h for _,j,_ in selected):selected.append((d,i,r))
  if len(selected)>=30:break
 if len(selected)<8:return
 p=c[-1];atr=st.mean([max(a[i][2]-a[i][3],abs(a[i][2]-c[i-1]),abs(a[i][3]-c[i-1])) for i in range(n-14,n)])
 returns=[r for _,_,r in selected];up=sum(r>0 for r in returns)/len(returns);med=st.median(returns)
 direction=1 if up>=.7 and med>0 else -1 if up<=.3 and med<0 else 0
 risk=max(atr*1.5,p*.003);reward=abs(med)*p;fee=p*.0015;rr=(reward-fee)/(risk+fee)
 if rr<=1.2 or risk/p>.05:direction=0
 recent=c[-24:];left=min(recent[:10]);right=min(recent[14:]);top1=max(recent[:10]);top2=max(recent[14:]);middle=max(recent[10:14]);valley=min(recent[10:14])
 pattern='Исторический аналог'
 if abs(left-right)<atr and middle-max(left,right)>atr*2 and p>middle:pattern='Двойное дно'
 elif abs(top1-top2)<atr and min(top1,top2)-valley>atr*2 and p<valley:pattern='Двойная вершина'
 elif st.pstdev(recent[-8:])<st.pstdev(recent[:16])*.4:pattern='Сжатие'
 elif p>max(recent[:-1]):pattern='Пробой вверх'
 elif p<min(recent[:-1]):pattern='Пробой вниз'
 return {'tf':tf,'entry':p,'sl':p-direction*risk if direction else None,'tp':p+direction*reward if direction else None,'rr':round(rr,2),'side':{1:'LONG',-1:'SHORT',0:'WAIT'}[direction],'pattern':pattern,'count':len(selected),'up':round(up*100),'similarity':round(100/(1+st.mean([d for d,_,_ in selected]))),'change':round(med*100,3),'anchor':a[-1][0]+step,'expiry':a[-1][0]+step*(h+1),'updated':time.time(),'history':recent,'analog':c[selected[0][1]-w:selected[0][1]+h]}
def settle(symbol,tf,k):
 candles=sorted(zip(k['time'],k['high'],k['low'],k['close']))
 for j in S['journal']:
  if j['symbol']!=symbol or j['tf']!=tf or j['result']!='OPEN':continue
  step={'Min5':300,'Min15':900,'Min60':3600}[tf]
  seq=[(int(t),float(h),float(l),float(c)) for t,h,l,c in candles if j['anchor']<=int(t)<j['expiry'] and int(t)+step<=time.time()]
  if not seq:continue
  if seq[0][0]!=j['anchor'] or any(b[0]-a[0]!=step for a,b in zip(seq,seq[1:])):j['result']='NO DATA';continue
  for t,h,l,c in seq:
   stop=l<=j['sl'] if j['side']=='LONG' else h>=j['sl']
   target=h>=j['tp'] if j['side']=='LONG' else l<=j['tp']
   if stop or target:j['result']='SL' if stop else 'TP';break
  if j['result']=='OPEN' and seq[-1][0]+step>=j['expiry']:j['result']='EXPIRED';j['exit']=seq[-1][3]
def quotes():
 while True:
  try:
   tick=get('ticker')
   with L:S['quotes']={x['symbol']:float(x['lastPrice']) for x in tick if x.get('lastPrice')};S['quote_time']=time.time()
  except Exception as e:print('QUOTE ERROR',repr(e),flush=True)
  time.sleep(3)
def scan():
 cycle=0
 while True:
  try:
   detail=get('detail');active={x['symbol'] for x in detail if x.get('quoteCoin')=='USDT' and x.get('state')==0}
   tick=get('ticker');tick.sort(key=lambda x:float(x.get('amount24') or 0),reverse=True)
   symbols=[x['symbol'] for x in tick if x['symbol'] in active];S['total']=len(symbols);S['checked']=0
   for s in symbols:
    tf=['Min5','Min15','Min60'][cycle%3]
    try:
     k=get('kline/'+s+'?interval='+tf);r=analyze(k,tf)
     with L:
      settle(s,tf,k);key=s+' '+tf
      if r:
       r['symbol']=s;S['rows'][key]=r
       if r['side']!='WAIT' and not any(j['symbol']==s and j['tf']==tf and (j['anchor']==r['anchor'] or j['result']=='OPEN') for j in S['journal']):
        S['journal'].append({**{a:b for a,b in r.items() if a not in ('history','analog')},'result':'OPEN'})
        S['journal']=S['journal'][-300:]
      else:S['rows'].pop(key,None)
      S['checked']+=1;S['status']='Сканирование '+s+' '+tf
     if S['checked']%25==0:print('SCAN',S['checked'],S['total'],len(S['rows']),flush=True)
    except Exception as e:S['errors']+=1;S['error']=str(e)[:150]
    time.sleep(.35)
   cycle+=1
  except Exception as e:S['status']='Ошибка источника';S['error']=str(e)[:150];print(repr(e),flush=True);time.sleep(20)
HTML="""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>MEXC AI PATTERN SCANNER PRO</title><style>*{box-sizing:border-box}body{overflow-wrap:anywhere;background:#101827;color:#eee;font:15px system-ui;padding:12px;max-width:800px;margin:auto}article,details{background:#202d40;border-radius:12px;padding:12px;margin:9px 0}select,input{font:inherit;padding:8px;max-width:95%}small{color:#b9c5d6}svg{width:100%;height:100px}</style><h2 style='font-size:20px'>MEXC AI PATTERN SCANNER PRO</h2><h3>Новые сигналы — все таймфреймы</h3><div id='live'></div><p id="status"></p><select id="side"><option>ALL</option><option>LONG</option><option>SHORT</option><option>WAIT</option></select> <select id="tf"><option>ALL</option><option>Min5</option><option>Min15</option><option>Min60</option></select><input id="q" placeholder="Поиск токена"><div id="rows"></div><details><summary>Журнал проверки прогнозов</summary><p id="stats"></p><div id="journal"></div></details><small>Историческая частота не является вероятностью будущего результата. SL при одновременном касании SL/TP. Журнал в памяти сервера. Не реальные сделки.</small><script>
const $=x=>document.getElementById(x),f=x=>x==null?'—':Number(x).toLocaleString('ru-RU',{maximumSignificantDigits:10});let data;function render(){if(!data)return;let d=data;$('status').textContent=d.status+' | '+d.checked+'/'+d.total+' | ошибок '+d.errors;$('live').replaceChildren();let live=Object.values(d.rows).filter(x=>x.side!=='WAIT'&&Date.now()/1000<x.expiry).sort((a,b)=>b.updated-a.updated);for(let x of live.slice(0,30)){let e=document.createElement('article');let q=d.quotes?.[x.symbol];let fresh=Date.now()/1000-(d.quote_time||0)<15;let valid=fresh&&q!=null&&(x.side==='LONG'?q>x.sl&&q<x.tp:q<x.sl&&q>x.tp);e.textContent=x.symbol+' | '+x.tf+' | '+x.side;let p=document.createElement('p');p.textContent='Вход (сигнал): '+f(x.entry)+' | Сейчас: '+(fresh?f(q):'нет свежей цены')+' | SL: '+f(x.sl)+' | TP: '+f(x.tp)+' | RR: '+f(x.rr);e.append(p);let z=document.createElement('small');z.textContent='Найден: '+new Date(x.updated*1000).toLocaleTimeString()+' | '+(valid?'Цена между SL и TP — проверить вход':'Вход требует повторной проверки');e.append(z);$('live').append(e)}if(!live.length)$('live').textContent='Ожидание новых сигналов';let rows=Object.values(d.rows).filter(x=>Date.now()/1000<x.expiry&&Date.now()/1000-x.updated<1800&&($('side').value==='ALL'||x.side===$('side').value)&&($('tf').value==='ALL'||x.tf===$('tf').value)&&x.symbol.includes($('q').value.toUpperCase())).sort((a,b)=>(b.side!=='WAIT')-(a.side!=='WAIT')||b.rr-a.rr);$('rows').replaceChildren();for(let x of rows.slice(0,80)){let e=document.createElement('article');e.textContent=(x.side!=='WAIT'&&x.count>=15?'⭐ ':'')+x.symbol+' '+x.tf+' | '+x.side+' | '+x.pattern;let p=document.createElement('p');p.textContent='Вход '+f(x.entry)+' | SL '+f(x.sl)+' | TP '+f(x.tp)+' | RR '+f(x.rr)+' | Аналогов '+x.count+' | Рост в истории '+x.up+'% | Сходство '+x.similarity+' | Медиана '+x.change+'%';e.append(p);let z=document.createElement('small');z.textContent='Закрытие свечи: '+new Date(x.anchor*1000).toLocaleString();e.append(z);$('rows').append(e)}$('stats').textContent=['OPEN','TP','SL','EXPIRED','NO DATA'].map(k=>k+': '+d.journal.filter(j=>j.result===k).length).join(' | ');$('journal').replaceChildren();for(let j of d.journal.slice(-50).reverse()){let e=document.createElement('p');e.textContent=j.symbol+' '+j.tf+' '+j.side+' '+j.result+' | '+new Date(j.anchor*1000).toLocaleString();$('journal').append(e)}}async function load(){try{data=await(await fetch('/api')).json();render()}catch(e){$('status').textContent='Ошибка связи'}}for(let id of ['side','tf','q'])$(id).oninput=render;load();setInterval(load,3000)
</script></html>"""
class H(BaseHTTPRequestHandler):
 def do_HEAD(self):self.reply(False)
 def do_GET(self):self.reply(True)
 def reply(self,body):
  p=urlsplit(self.path).path
  if p=='/':d=HTML.encode();m='text/html; charset=utf-8'
  elif p=='/api':
   with L:d=json.dumps(S,allow_nan=False).encode()
   m='application/json'
  elif p=='/health':d=b'ok';m='text/plain'
  else:self.send_error(404);return
  self.send_response(200);self.send_header('Content-Type',m);self.send_header('Content-Length',str(len(d)));self.send_header('Cache-Control','no-store');self.end_headers()
  if body:self.wfile.write(d)
if __name__=='__main__':
 threading.Thread(target=quotes,daemon=True).start()
 threading.Thread(target=scan,daemon=True).start()
 ThreadingHTTPServer(('0.0.0.0',int(os.environ.get('PORT','10000'))),H).serve_forever()
