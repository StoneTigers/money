/* ===== 희석주의보 로고: 비커에 스포이드 방울이 떨어지면 액체 색이 옅어지다가 끝내 투명해진다 =====
   뜻: 새 주식이 들어오면 주식 수는 늘고(수위가 올라감) 기존 주주의 지분은 묽어진다(색이 빠짐).
   색은 위에서부터 빠진다. 마지막에는 수면 선만 남는다.
   멈춘 모습(마지막 장면)이 기본값이고 움직임은 그 위에 얹는다. '동작 줄이기'를 켠 기기에서는 완성된 로고가 바로 보인다.
   쓰는 법
     beakerLogo.mount(el)               el 안에 로고를 넣고 한 번 움직인다. 누르면 다시 움직인다.
     beakerLogo.mount(el,{play:false})  멈춘 로고만 (작은 상표 자리)
     글자에 class="bk-word" 를 달고 mount(el,{word:글자요소}) 로 넘기면 액체와 같이 색이 빠져 테두리만 남는다.
   색 (바꾸려면 .bk 에 변수로): --bk-line 선, --bk-deep 진한 액체, --bk-drop 방울.
   작게 줄여 상표 옆에 두지 않는다(사용자 2026-12-25). 시작 화면처럼 크게 보이는 자리에만 쓴다.
   보라 머리띠 위에서는 class 에 bk-band 를 더한다. */
(function(){
'use strict';
const CSS=`
.bk{--bk-line:currentColor;--bk-deep:var(--eq,#c4559f);--bk-drop:var(--mute,#8b86a3);display:block;width:100%;height:100%;overflow:visible}
.bk.bk-band{--bk-line:#fff;--bk-deep:#f43f9e;--bk-drop:#fff}
.bk-btn{display:block;width:100%;aspect-ratio:1;margin:0;padding:0;border:0;background:none;line-height:0;cursor:pointer;-webkit-tap-highlight-color:transparent}
.bk-glass,.bk-tube{fill:none;stroke:var(--bk-line);stroke-linecap:round;stroke-linejoin:round}
.bk-glass{stroke-width:24}.bk-tube{stroke-width:12}
.bk-tick{fill:none;stroke:var(--bk-line);stroke-width:9;stroke-linecap:round;opacity:.5}
.bk-rub{fill:var(--bk-line)}
.bk-bulb{transform-box:fill-box;transform-origin:50% 100%}
.bk-deep{fill:var(--bk-deep)}
.bk-top,.bk-low{opacity:0}
.bk-p0{stop-color:var(--bk-deep);stop-opacity:0}.bk-p1{stop-color:var(--bk-deep)}
.bk-c0{stop-color:var(--bk-drop);stop-opacity:.6}.bk-c1{stop-color:var(--bk-drop);stop-opacity:0}
.bk-surf{fill:none;stroke:var(--bk-line);stroke-width:7;stroke-linecap:round;opacity:.8}.bk-wavy{opacity:0}
.bk-cap,.bk-wavy{transform-origin:0 236px;transform:scaleY(0)}
.bk-drop{fill:var(--bk-drop);transform-box:fill-box;transform-origin:50% 0}
.bk-fall,.bk-cloud,.bk-ring,.bk-bead{opacity:0}
.bk-cloud{transform-box:fill-box;transform-origin:50% 50%}
.bk-ring{fill:none;stroke:var(--bk-line);stroke-width:5;transform-box:fill-box;transform-origin:50% 50%}
.bk-bead{fill:var(--bk-line)}
.bk-word{color:transparent;-webkit-text-stroke:max(1.2px,.035em) var(--bk-word-line,#fff)}
`;
let seq=0,styled=false;
const crest='M-90 236'+'c16 0 32 -11 48 -11s32 11 48 11'.repeat(6),wave=crest+'V238H-90Z';
const drop=y=>`M200 ${y}c9 13 14 20 14 28a14 14 0 0 1 -28 0c0 -8 5 -15 14 -28Z`;
function svg(cls){
 const u='bk'+(++seq);
 return `<svg class="bk${cls?' '+cls:''}" viewBox="-26 -84 452 452" aria-hidden="true" focusable="false"><defs>
<clipPath id="${u}i"><path d="M106 90V318a26 26 0 0 0 26 26H268a26 26 0 0 0 26-26V90Z"/></clipPath>
<linearGradient id="${u}p" gradientUnits="userSpaceOnUse" x1="0" y1="236" x2="0" y2="344"><stop offset="0" class="bk-p0"/><stop offset=".12" class="bk-p0"/><stop offset=".9" class="bk-p1"/></linearGradient>
<radialGradient id="${u}c"><stop offset="0" class="bk-c0"/><stop offset=".45" class="bk-c0"/><stop offset="1" class="bk-c1"/></radialGradient></defs>
<g clip-path="url(#${u}i)"><g class="bk-lvl">
<rect class="bk-low" x="100" y="236" width="200" height="200" fill="url(#${u}p)"/>
<g class="bk-top"><rect class="bk-deep" x="100" y="236" width="200" height="200"/><path class="bk-deep bk-cap" d="${wave}"/></g>
<path class="bk-surf bk-flat" d="M96 236H304"/><path class="bk-surf bk-wavy" d="${crest}"/>
<circle class="bk-cloud" cx="200" cy="262" r="26" fill="url(#${u}c)"/>
<ellipse class="bk-ring" cx="200" cy="237" rx="30" ry="7"/>
<circle class="bk-bead bk-b1" cx="190" cy="232" r="6"/><circle class="bk-bead bk-b2" cx="210" cy="232" r="5"/>
</g></g>
<path class="bk-tick" d="M292 206h-24M292 240h-24M292 274h-24"/>
<path class="bk-glass" d="M60 158c20 0 34 10 34 30V318a38 38 0 0 0 38 38H268a38 38 0 0 0 38-38V160h14"/>
<path class="bk-drop bk-fall bk-d1" d="${drop(98)}"/><path class="bk-drop bk-fall bk-d2" d="${drop(98)}"/><path class="bk-drop bk-fall bk-d3" d="${drop(98)}"/>
<path class="bk-drop bk-hang" d="${drop(98)}"/>
<g transform="translate(200 92) rotate(36) scale(1.2)"><g class="bk-pip">
<path class="bk-tube" d="M-5 0L-15 -44V-104H15V-44L5 0Z"/>
<rect class="bk-rub" x="-29" y="-122" width="58" height="20" rx="10"/>
<rect class="bk-rub bk-bulb" x="-21" y="-180" width="42" height="64" rx="21"/>
</g></g></svg>`}

/* rgb(…) 두 색을 섞는다 */
const rgb=s=>(s.match(/[\d.]+/g)||[0,0,0]).slice(0,3).map(Number);
const mix=(a,b,t)=>'rgb('+a.map((v,i)=>Math.round(v+(b[i]-v)*t)).join(',')+')';

/* root 안의 로고를 처음부터 재생한다. 돌려주는 함수는 '바로 끝내기'. 2초 안에 끝난다 */
function play(root,word){
 if(!root||!root.animate||(window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches))return()=>{};
 const L=[],T=1960,HIT=[540,930,1320],UP=[42,28,14,0],TOP=[1,.5,.14,0],LOW=[0,.55,.78,0],INK=[1,.58,.26,0];   // 방울이 닿는 때, 수위(아래로 내린 값), 위쪽 색·아래쪽 색·글자 색이 남은 정도
 const go=(s,kf,delay,duration,easing='linear',fill='both')=>root.querySelectorAll(s).forEach(e=>L.push(e.animate(kf,{delay,duration,easing,fill})));
 /* 때(ms)와 값을 적은 줄을 전체 길이 T 의 장면으로 바꾼다 */
 const tl=(rows,f)=>rows.map(r=>Object.assign({offset:Math.min(1,r[0]/T),easing:r[2]||'ease-out'},f(r[1])));
 const yy=n=>({transform:`translateY(${n}px)`});
 /* 1. 수위: 방울이 닿을 때마다 살짝 넘쳤다가 한 칸씩 올라선다 */
 const lv=[[0,UP[0]]];HIT.forEach((t,i)=>{lv.push([t,UP[i]],[t+150,UP[i+1]-4],[t+330,UP[i+1]+1,'ease-in-out'],[t+390,UP[i+1],'ease-in-out'])});lv.push([T,0]);
 go('.bk-lvl',tl(lv,yy),0,T);
 /* 2. 색: 닿을 때마다 위에서부터 빠진다. 마지막 방울에서 아래쪽까지 다 빠져 투명해진다 */
 const fade=(V,d,late)=>{const r=[[0,V[0]]];HIT.forEach((t,i)=>{r.push([t+(i>1?late:0),V[i]],[t+(i>1?late:0)+(i>1?d:380),V[i+1]])});r.push([T,V[3]]);return r};
 go('.bk-top',tl(fade(TOP,360,0),o=>({opacity:o})),0,T);
 go('.bk-low',tl(fade(LOW,470,120),o=>({opacity:o})),0,T);
 if(word){const a=rgb(getComputedStyle(root.querySelector('.bk-deep')).fill),b=rgb(getComputedStyle(word).webkitTextStrokeColor||'rgb(255,255,255)');
  L.push(word.animate(tl(fade(INK,520,0),o=>({color:`rgba(${a.join(',')},${o})`,webkitTextStrokeColor:mix(b,a,o)})),{duration:T,fill:'both'}))}
 HIT.forEach((t,i)=>{
  const far=236+UP[i]-126-34;                                   // 방울 끝이 수면에 닿을 때까지의 거리
  /* 3. 고무를 누르면 방울이 맺혔다가 떨어진다 */
  go('.bk-bulb',[{transform:'scale(1,1)'},{transform:'scale(.76,.95)',offset:.45,easing:'ease-out'},{transform:'scale(1,1)'}],t-460,380,'ease-in-out','none');
  go('.bk-d'+(i+1),[{transform:'translateY(0px) scale(0,0)',opacity:1,easing:'cubic-bezier(.3,.9,.4,1)'},{transform:'translateY(0px) scale(1,1)',opacity:1,offset:.46,easing:'cubic-bezier(.55,0,.9,.5)'},{transform:`translateY(${far}px) scale(.88,1.16)`,opacity:1,offset:.985},{transform:`translateY(${far}px) scale(.88,1.16)`,opacity:0}],t-470,476,'linear','none');
  /* 4. 닿는 순간: 물결, 튀는 물, 번지는 옅은 구름 */
  go('.bk-ring',[{transform:'scale(.3)',opacity:.9},{transform:'scale(2.5)',opacity:0}],t,520,'cubic-bezier(.2,.7,.3,1)','none');
  go('.bk-b1',[{transform:'translate(0px,4px)',opacity:1,easing:'ease-out'},{transform:'translate(-20px,-30px)',opacity:1,offset:.5,easing:'ease-in'},{transform:'translate(-34px,8px)',opacity:1,offset:.95},{transform:'translate(-34px,8px)',opacity:0}],t,400,'linear','none');
  go('.bk-b2',[{transform:'translate(0px,4px)',opacity:1,easing:'ease-out'},{transform:'translate(18px,-22px)',opacity:1,offset:.5,easing:'ease-in'},{transform:'translate(30px,8px)',opacity:1,offset:.95},{transform:'translate(30px,8px)',opacity:0}],t+20,340,'linear','none');
  go('.bk-cloud',[{transform:'translateY(-14px) scale(.4)',opacity:.95},{transform:'translateY(26px) scale(2.2)',opacity:.75,offset:.5},{transform:'translateY(46px) scale(3.6)',opacity:0}],t,680,'cubic-bezier(.2,.6,.4,1)','none');
  go('.bk-cap',[{transform:'translateX(0px) scaleY(0)'},{transform:'translateX(-24px) scaleY(1)',offset:.22},{transform:'translateX(-66px) scaleY(.5)',offset:.6},{transform:'translateX(-96px) scaleY(0)'}],t,640,'linear','none');
  go('.bk-wavy',[{transform:'translateX(0px) scaleY(0)',opacity:.8},{transform:'translateX(-24px) scaleY(1)',opacity:.8,offset:.22},{transform:'translateX(-66px) scaleY(.5)',opacity:.8,offset:.6},{transform:'translateX(-96px) scaleY(0)',opacity:.8}],t,640,'linear','none');
  go('.bk-flat',[{opacity:.8},{opacity:0,offset:.06},{opacity:0,offset:.9},{opacity:.8}],t,640,'linear','none')});
 /* 5. 다음 방울이 맺힌 채로 멈춘다: 이 모습이 곧 로고다 */
 go('.bk-hang',[{transform:'scale(0,0)'},{transform:'scale(0,0)',offset:.72,easing:'cubic-bezier(.3,.9,.4,1)'},{transform:'scale(1.08,1.08)',offset:.93,easing:'ease-in-out'},{transform:'scale(1,1)'}],0,T);
 /* 화면에 실제로 그려진 다음에 시작한다 (느린 폰에서 앞부분이 잘려 보이지 않게) */
 L.forEach(a=>a.pause());let on=true;requestAnimationFrame(()=>requestAnimationFrame(()=>{if(on)L.forEach(a=>a.play())}));
 Promise.all(L.map(a=>a.finished)).then(()=>L.forEach(a=>a.cancel())).catch(()=>{});   // 끝나면 걷어 낸다: 남는 것은 멈춘 로고뿐
 return()=>{on=false;L.forEach(a=>{try{a.finish()}catch(e){}})}}

function mount(el,opt){
 opt=opt||{};
 if(!styled){styled=true;const s=document.createElement('style');s.textContent=CSS;document.head.appendChild(s)}
 const cls=opt.band?'bk-band':'';
 if(opt.play===false){el.innerHTML=svg(cls);return()=>{}}
 el.innerHTML=`<button type="button" class="bk-btn" aria-label="로고 다시 움직이기">${svg(cls)}</button>`;
 let stop=play(el,opt.word);
 el.firstChild.addEventListener('click',()=>{stop();stop=play(el,opt.word)});
 return()=>stop()}

window.beakerLogo={mount,play,svg,css:CSS};
})();
