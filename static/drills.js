// Screen-space targets driven by relative orientation or the pointer.
// The calibrated pose is never interpreted as an absolute hand position.
const hints = {
  slice:"원 안을 빠르게 가로지르세요. 궤적과 반응 시간을 표시합니다.",
  rally:"라켓을 공 아래로 옮겨 튕겨 보세요. 옆으로 스윙하면 반사각이 바뀝니다.",
  focus:"원 안에서 0.4초간 조준점을 유지하세요.",
  reel:"빠르게 휘둘러 던지고 입질 때 다시 당기세요. 장력은 25~75%로 유지하세요."
};
export const damp = (amount, dt) => 1 - (1-amount) ** (60 * dt);
export function distanceToStroke(x, y, start, end) {
  const dx = end.x-start.x, dy = end.y-start.y;
  const t = Math.max(0,Math.min(1, ((x-start.x)*dx+(y-start.y)*dy)/(dx*dx+dy*dy || 1)));
  return Math.hypot(x-start.x-dx*t,y-start.y-dy*t);
}

export function createDrill(kind, viewport) {
  const panel=document.createElement("aside");
  panel.className="drill";
  panel.innerHTML='<button type="button">연습 시작</button><strong hidden></strong><span hidden></span>';
  const [toggle,score,hint]=panel.children;
  const layer=document.createElement("canvas"), c=layer.getContext("2d");
  layer.className="drill-layer";layer.hidden=true;
  document.body.append(layer,panel);
  let running=false, points=0, started=0, target, last, control, trail, hold, state, tension, progress;
  let sensorAt=-Infinity, velocity=0, lastMove=-Infinity, swingX=0, source=null;
  function changeSource(nextSource) {
    source=nextSource;
    last=null;lastMove=-Infinity;hold=0;velocity=0;swingX=0;trail=[];
  }
  function layout(){
    layer.style.top=panel.getBoundingClientRect().bottom+8+"px";
    const hud=document.querySelector("#yawAssistHud");
    layer.style.bottom=(hud ? innerHeight-hud.getBoundingClientRect().top+8 : 75)+"px";
    layer.style.height="auto";
    const h=(hud?.getBoundingClientRect().top ?? innerHeight-75)-parseFloat(layer.style.top)-8;
    layer.style.height=Math.max(50,h)+"px";
    layer.width=layer.clientWidth*devicePixelRatio;layer.height=layer.clientHeight*devicePixelRatio;
    c.scale(devicePixelRatio,devicePixelRatio);
    trail=[];
  }
  new ResizeObserver(layout).observe(panel);
  window.addEventListener("resize",layout);
  function next(time) {
    started=time;hold=0;
    target={x:0.2+Math.random()*0.6,y:kind==="rally" ? 0.08 : 0.18+Math.random()*0.6,vx:0,vy:0.1};
    if ((kind==="slice" || kind==="focus") && Math.hypot(target.x-control.x,target.y-control.y)<0.14) {
      target.x=control.x<0.5 ? 0.78 : 0.22;
    }
    state="cast";tension=0.45;progress=0;
  }
  toggle.onclick=()=>{
    running=!running;
    layer.hidden=score.hidden=hint.hidden=!running;
    toggle.textContent=running?"연습 종료":"연습 시작";
    if (!running) return;
    points=0;score.textContent="0점";hint.textContent=hints[kind];
    control={x:0.5,y:0.65};sensorAt=-Infinity;changeSource(null);
    layout();next(performance.now());
  };
  function move(x,y,speed) {
    const now=performance.now();
    // Pointer events stop while a player waits for a bite. Idle time is not
    // part of the next swing. The first pointer sample only establishes aim.
    const dt=lastMove===-Infinity ? Infinity : Math.max(0.008,Math.min(0.08,(now-lastMove)/1000));
    const dx=(x-control.x)/dt,dy=(y-control.y)/dt;
    swingX=dx;velocity=speed ?? Math.hypot(dx,dy);
    control={x:Math.min(1,Math.max(0,x)),y:Math.min(1,Math.max(0,y))};
    lastMove=now;
  }
  viewport.addEventListener("pointermove",e=>{
    if (!running || performance.now()-sensorAt<500) return;
    if (source!=="pointer") changeSource("pointer");
    const rect=layer.getBoundingClientRect();
    move((e.clientX-rect.left)/rect.width,(e.clientY-rect.top)/rect.height);
  });
  function input(p) {
    if (!running || !p.orientation) return;
    const now=performance.now();
    if (String(p.mode_id).trim().toLowerCase()==="shortcut" || ["calibrating","error"].includes(p.firmware_calibration)) {
      if (source!==null) changeSource(null);
      sensorAt=now;
      return;
    }
    if (source!==p.board || now-sensorAt>150) changeSource(p.board);
    sensorAt=now;
    const g=p.gyro_aligned||p.gyro;
    move(0.5+(((p.orientation.yaw+540)%360+360)%360-180)/105,0.5+p.orientation.pitch/95,Math.hypot(g.x,g.y,g.z));
  }
  function circle(x,y,r,color) {
    c.beginPath();c.arc(x,y,r,0,Math.PI*2);c.fillStyle=color;c.fill();
    c.lineWidth=2;c.strokeStyle="#102736";c.stroke();
  }
  function update(now,dt) {
    if (!running) return;
    const w=layer.clientWidth,h=layer.clientHeight;
    const p={x:control.x*w,y:control.y*h},x=target.x*w,y=target.y*h;
    const radius=Math.max(18,Math.min(w,h)*0.078), speed=now-lastMove<110 ? velocity : 0;
    const active=source==="pointer" || (source!==null && now-sensorAt<=150);
    const age=(now-started)/1000;
    c.clearRect(0,0,w,h);
    let feedback="";
    if (kind==="slice" || kind==="focus") {
      const inside=Math.hypot(x-p.x,y-p.y)<=radius;
      hold=active && inside && lastMove>=started ? hold+dt : 0;
      circle(x,y,radius,"#39d3c388");
      circle(x,y,Math.max(4,Math.min(1,hold/0.4)*radius),"#ffc865");
      if (kind==="slice") {
        trail.push({...p,at:now});
        trail=trail.filter(v=>now-v.at<210);
        c.beginPath();for(const v of trail)c.lineTo(v.x,v.y);
        c.lineWidth=5;c.strokeStyle="#0a9d92";c.stroke();
      }
      const hit=kind==="focus" ? hold>=0.4 : last && lastMove>=started && speed>1.5
        && Math.hypot(last.x-p.x,last.y-p.y)>1 && distanceToStroke(x,y,last,p)<=radius;
      if (hit) {points++;hint.textContent="성공 · "+Math.round(age*1000)+" ms";next(now);}
      if(kind==="focus")feedback=" · 유지 "+Math.round(hold*1000)+" ms";
      circle(p.x,p.y,8,"#ffae4c");
    } else if (kind==="rally") {
      const paddle=0.8, oldY=target.y;
      target.vy+=1.45*dt;target.y+=target.vy*dt;target.x+=target.vx*dt;
      if (target.x<0.03 || target.x>0.97) {
        target.x=Math.max(0.03,Math.min(0.97,target.x));target.vx*=-1;
      }
      if (active && oldY<paddle && target.y>=paddle && Math.abs(target.x-control.x)<0.13) {
        target.vy=-1.38;target.y=paddle;
        target.vx=Math.max(-0.82,Math.min(0.82,(target.x-control.x)*4+(speed ? swingX*0.12:0)));
        points++;hint.textContent="반사 성공 · 스윙 "+speed.toFixed(1)+(now-sensorAt<500?" rad/s":" 화면/s");
      } else if(target.y>1.04) {next(now);hint.textContent="공을 놓쳤습니다. 다음 공을 받아 보세요.";}
      c.fillStyle="#134856";c.fillRect(p.x-0.12*w,paddle*h,0.24*w,12);
      circle(target.x*w,target.y*h,13,"#dbf051");
    } else {
      if (state==="cast" && speed>2 && age>0.3) {
        state="wait";started=now;target.delay=1.1+Math.random()*1.7;
        hint.textContent="찌가 잠길 때까지 기다리세요.";
      } else if (state==="wait" && age>target.delay) {
        state="bite";started=now;hint.textContent="입질! 지금 당기세요.";
      } else if (state==="bite" && age>1.25) {
        next(now);hint.textContent="입질을 놓쳤습니다. 다시 던지세요.";
      } else if (state==="bite" && speed>1.5 && age>0.08) {
        state="fight";started=now;hint.textContent="가볍게 움직여 장력을 초록 구간에 유지하세요.";
      } else if (state==="fight") {
        tension+=dt*(Math.min(1.5,speed*0.42)-0.36+0.13*Math.sin(5*age));
        if (active && tension>=0.25 && tension<=0.75) progress+=dt;
        if (tension<=0 || tension>=1) {next(now);hint.textContent="줄이 풀리거나 끊겼습니다. 다시 던지세요.";}
        if (progress>=3) {points++;next(now);hint.textContent="낚시 성공! 다시 던져 보세요.";}
      }
      if (state==="fight") {
        c.fillStyle="#254353";c.fillRect(w*.2,h*.7,w*.6,18);
        c.fillStyle="#42d5aa";c.fillRect(w*.35,h*.7,w*.3,18);
        circle(w*(.2+.6*tension),h*.7+9,8,"#ffbf52");
        feedback=" · 장력 "+Math.round(tension*100)+"% · "+progress.toFixed(1)+" / 3초";
      }
      const bob=state==="cast"?p.y:state==="bite"?h*.62:h*(.45+.025*Math.sin(4*age));
      c.beginPath();c.moveTo(p.x,p.y);c.lineTo(x,bob);c.strokeStyle="#266370";c.stroke();
      circle(x,bob,state==="bite"?20:12,state==="bite"?"#ff727c":"#ffc865");
    }
    last=p;
    const text=points+"점"+feedback;
    if(score.textContent!==text) score.textContent=text;
  }
  return {input,update};
}
