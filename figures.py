"""Redraw report figures (SVG, Python 3.11+); --png is optional and uses Pillow/macOS fonts."""
from pathlib import Path
import csv, json, sys, math
from statistics import median
from html import escape
root=Path(__file__).resolve().parent
ink='#192c3b'; grey='#596670'; grid='#d1d8de'; blue='#11618c'; orange='#b14a0c'; dot='#6f818f'
class Chart:
 def __init__(self,h):
  self.s=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 {h}" width="1000" height="{h}"><rect width="100%" height="100%" fill="white"/>']; self.png='--png' in sys.argv
  if self.png:
   from PIL import Image, ImageDraw
   self.i=Image.new('RGB',(2000,h*2),'white'); self.d=ImageDraw.Draw(self.i)
 def text(self,x,y,s,col=ink,size=21,anchor='middle'):
  self.s.append(f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" dominant-baseline="central" font-family="Arial,Microsoft YaHei,sans-serif" fill="{col}">{escape(str(s))}</text>')
  if self.png:
   from PIL import ImageFont
   font=ImageFont.truetype('/System/Library/Fonts/Hiragino Sans GB.ttc',size*2); self.d.text((x*2,y*2),str(s),font=font,anchor={'start':'lm','end':'rm','middle':'mm'}[anchor],fill=col)
 def line(self,x,y,u,v,c=grid,w=2):
  self.s.append(f'<path d="M{x} {y} L{u} {v}" fill="none" stroke="{c}" stroke-width="{w}"/>')
  if self.png:self.d.line((2*x,2*y,2*u,2*v),fill=c,width=int(w*2))
 def mark(self,x,y,c,square=False,r=7):
  if square:self.s.append(f'<rect x="{x-r}" y="{y-r}" width="{r*2}" height="{r*2}" fill="{c}"/>')
  else:self.s.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{c}"/>')
  if self.png:(self.d.rectangle if square else self.d.ellipse)((2*(x-r),2*(y-r),2*(x+r),2*(y+r)),fill=c)
 def save(self,name):
  (root/(name+'.svg')).write_text('\n'.join(self.s+['</svg>']),encoding='utf8')
  if self.png:self.i.save(root/(name+'.png'))
def readcsv(f):
 with (root/f).open(encoding='utf-8',newline='') as s:return list(csv.DictReader(s))
if (root/'results-full').exists():
 from summarize import load_run, summarize
 c,g=load_run(root/'results-full'); rows,_=summarize(c,g); m={(r['workload'],r['case']):r for r in rows}; chart=Chart(350)
 for j,(w,title) in enumerate([('support','Support'),('aarch64','AArch64')]):
  x=92+j*490;chart.text(x+175,22,title+'  /  耗时（s）',size=23)
  for k in range(0,26,5):
   y=292-k*9.5;chart.line(x-10,y,x+366,y); chart.text(x-24,y,k,grey,anchor='end')
  last=None
  for i,key in enumerate(['batch','batch-j2','combined','batch-j8']):
   r=m[w,key]; u=x+i*115;v=292-r['median_wall_s']*9.5;hi=292-r['q3_wall_s']*9.5;lo=292-r['q1_wall_s']*9.5
   if last:chart.line(*last,u,v,blue,4)
   for yy in (hi,lo):chart.line(u-9,yy,u+9,yy,ink,3)
   chart.line(u,hi,u,lo,ink,3);chart.mark(u,v,blue);chart.text(u,hi-19 if not (j==1 and i==0) else lo+23,f"{r['median_wall_s']:.2f}"); chart.text(u,316,2**i);last=(u,v)
 chart.save('fig1')
 chunks=readcsv('results-full/layout-chunks.csv');chart=Chart(338)
 for j,(w,title) in enumerate([('support','Support'),('aarch64','AArch64')]):
  x=87+j*490; a=[int(r['output_bytes']) for r in chunks if r['workload']==w];chart.text(x+170,20,title+'  /  批次输出占比（%）',size=22)
  for k in range(0,41,10):
   y=284-k*5.65;chart.line(x-2,y,x+367,y); chart.text(x-14,y,k,grey,anchor='end')
  for i,t in enumerate(a):
   u=x+(i+.5)*363/len(a);v=284-t/sum(a)*565;chart.line(u,284,u,v,orange if t==max(a) else blue,11 if j==0 else 23)
   if t==max(a):chart.text(u,v-21,f'{100*t/sum(a):.1f}%',orange)
   if j or i in (0,4,9,14,18,21):chart.text(u,308,i+1,grey)
 chart.save('fig2')
