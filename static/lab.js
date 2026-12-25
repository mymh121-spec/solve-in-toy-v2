const $ = id => document.getElementById(id);
const labels = {swing:"휘두르기", twist:"비틀기", thrust:"찌르기", shake:"흔들기", circle:"원 그리기", idle:"정지",unknown:"미분류"};
const pairing = {parallel:"같은 방향",opposite:"반대 방향",mixed:"다른 축",idle:"대기"};
const colors = ["#63e6d3","#ffc674","#a9abff","#ff8299"];
const storeKey = "nu.gestures.v1";
let frames = [], templates = [], report = null, selection = [], tracks = new Map();
let recording = false, playing = false, version = 0, last = 0, socket;
const note = message => $("note").textContent = message;
const wrap = fn => async (...args) => {
  try { await fn(...args); } catch (e) { note(e.message); }
};
function card(id,title,lines,color) {
  const box = document.createElement("div");
  box.className = "data";
  if (color) box.style.setProperty("--tint",color);
  const b = document.createElement("b");
  b.textContent = title;
  box.append(b, document.createTextNode("\n"+lines.join("\n")));
  $(id).append(box);
  return box;
}
async function post(path, body) {
  const r = await fetch("/api/lab/"+path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  const data = await r.json();
  if (!r.ok) throw new Error(data.detail || "데이터를 확인하세요.");
  return data;
}
function connect() {
  socket = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://")+location.host+"/ws");
  socket.onopen = () => $("connection").textContent = "연결됨";
  socket.onclose = () => {
    $("connection").textContent = "재연결 중";
    if (recording) finish();
    setTimeout(connect,1500);
  };
  socket.onmessage = event => {
    if (!recording) return;
    const p = JSON.parse(event.data);
    if (p.type !== "sensor") return;
    const {board,seq,timestamp_ms,received_at,accel,gyro,board_stationary,calibrated_on_board,source,numbered} = p;
    frames.push({board,seq,timestamp_ms,received_at,accel,gyro,board_stationary,calibrated_on_board,source,numbered});
    if (frames.length % 10 === 1) note("녹화 중 · "+frames.length.toLocaleString()+"개");
    if (frames.length >= 12000) finish();
  };
}
async function poll() {
  try {
    const status = await (await fetch("/api/status")).json();
    const pair = status.pair;
    $("link").textContent = "불량 "+status.bad_lines+" · WS 누락 "+status.ws_dropped+" · UDP "+(status.motion_udp?.port ?? "꺼짐");
    $("pair").textContent = pair ? "양손 "+pair.skew_ms+" ms · "+pairing[pair.relation] : "양손 대기";
    $("boards").replaceChildren();
    for (const [name,b] of Object.entries(status.boards)) {
      const {timing:t,link:l,calibration_quality:q} = b;
      card("boards",name+" · "+(b.online ? "연결됨" : "오프라인"), [
        (t.hz ?? "—")+" Hz · 수신 지터 "+(t.jitter_ms ?? "—")+" ms · 손실 "+l.lost+" / 수신 "+l.received,
        "역순 "+t.reordered+" · 중복 "+t.duplicates+" · 재시작 "+l.restarts,
        "보정 "+q.score+"점 · "+(q.reasons.join(" ") || "정지 상태 양호"),
        "진동 "+(q.vibration ?? "—")+" m/s² · 최근 동작 "+(labels[b.gesture?.label] || "—")
      ]);
    }
    if (!$("boards").childElementCount) $("boards").textContent = "센서 대기 중 · 장비 없이도 합성 실험을 할 수 있습니다.";
  } catch { $("pair").textContent = "진단 대기"; }
  finally { setTimeout(poll,1000); }
}
let animation;
function pause() { playing = false; cancelAnimationFrame(animation); $("play").textContent = "재생"; }
function invalidate() {
  version++; pause(); report = null; selection = []; tracks.clear();
  $("cursor").value=0;
  $("cursor").max=1;
  note("새 구간을 분석하세요.");
  $("hand").replaceChildren(); $("results").textContent = "구간을 분석하세요.";
  $("poses").replaceChildren(); $("alignment").textContent = "";
  paint();
}
function range() {
  const start = Math.round($("from").valueAsNumber*1000), end = Math.round($("to").valueAsNumber*1000);
  if (!frames.length || !(start >= 0 && end >= start)) throw new Error("먼저 입력과 구간을 확인하세요.");
  const part = frames.filter(f=>f.received_at-frames[0].received_at >= start && f.received_at-frames[0].received_at <= end);
  if (!part.length) throw new Error("선택한 구간이 비어 있습니다.");
  return part;
}
function renderReport() {
  $("results").replaceChildren();
  $("alignment").textContent = "양손 "+report.pairs+"쌍 · 시간차 중앙값 "+(report.median_skew_ms ?? "—")+" ms";
  for (const run of Object.values(report.filters)) {
    card("results",run.backend,["중앙값 "+run.median_us+" µs · 95백분위 "+run.p95_us+" µs · 처리 합계 "+run.processing_ms+" ms"]);
  }
  for (const [name,b] of Object.entries(report.boards)) {
    const g = b.gesture;
    const match = g.distance == null ? "" : " · "+(g.match || "일치 없음")+" (거리 "+g.distance+")";
    card("results",name+" · "+labels[g.label]+match,[
      b.samples+"개 · 최대 각속도 "+b.peak_rad_s+" rad/s · 끝 구간 정지 품질 "+b.quality.score+"점",
      "평균 각도 차이 (롤 / 피치 / 요)  "+b.angle_mae.join("° / ")+"°",
      "순번 누락 "+b.gaps+"개 · 기준 초기화 "+b.resets+"회",
      "상대 요 변화량  보완 "+b.yaw_change.complementary+"° · Madgwick "+b.yaw_change.madgwick+"°"
    ],colors[tracks.get(name).color]);
  }
}
async function analyze() {
  invalidate();
  const id = version, part = range();
  note("선택 구간을 분석하고 있습니다.");
  const result = await post("analyze",{frames:part,templates});
  if (version !== id) return;
  report = result; selection = part;
  const start = part[0].received_at;
  $("cursor").max = Math.max(1,part.at(-1).received_at-start);
  $("cursor").value = 0;
  part.forEach((f,i)=>{
    if (!tracks.has(f.board)) {
      const color = tracks.size % colors.length;
      const box = card("poses",f.board+" · rad/s",[],colors[color]);
      const preview = document.createElement("canvas");
      preview.width=220;preview.height=138;
      box.prepend(preview);
      tracks.set(f.board,{points:[],color,box,preview});
      $("hand").add(new Option(f.board,f.board));
    }
    const {x,y,z} = f.gyro;
    tracks.get(f.board).points.push({i,t:f.received_at-start,v:Math.hypot(x,y,z)});
  });
  renderReport(); paint(); note("분석 완료 · "+part.length.toLocaleString()+"개 표본");
}
async function load(data) {
  if (data.schema !== "nu-motion/1" || !Array.isArray(data.frames) || !data.frames.length || data.frames.length>12000)
    throw new Error("nu-motion/1 형식의 1~12,000개 표본이 필요합니다.");
  if (data.frames.some(f=>!Number.isSafeInteger(f?.received_at) || f.received_at < 0 ||
      typeof f.board !== "string" || !f.board.trim())) throw new Error("수신 시각과 보드 이름을 확인하세요.");
  frames = data.frames.map(f=>({...f,board:f.board.trim().toUpperCase()}));
  $("from").value = 0;
  $("to").value = (frames.at(-1).received_at - frames[0].received_at)/1000;
  $("count").textContent = frames.length.toLocaleString()+"개";
  await analyze();
}
function drawPose(canvas, angles, tint) {
  const c=canvas.getContext("2d");
  c.clearRect(0,0,220,138);
  if (!angles) return;
  const [a,b,z]=angles.map(deg=>deg*Math.PI/180);
  const rotate=(x,y,rad)=>[x*Math.cos(rad)-y*Math.sin(rad),y*Math.cos(rad)+x*Math.sin(rad)];
  const project=([x,y,h])=>{
    [y,h]=rotate(y,h,a);
    [h,x]=rotate(h,x,b);
    [x,y]=rotate(x,y,z);
    [y,h]=rotate(y,h,.85);
    return [110+x,69-h,y];
  };
  const points=[-5,5].flatMap(h=>[[-50,-29],[50,-29],[50,29],[-50,29]].map(([x,y])=>project([x,y,h])));
  const faces=[[0,1,2,3],[4,5,6,7],[0,4,5,1],[1,5,6,2],[2,6,7,3],[3,7,4,0]];
  const depth=face=>face.reduce((sum,i)=>sum+points[i][2],0);
  for (const face of faces.sort((l,r)=>depth(r)-depth(l))) {
    c.beginPath();
    for (const i of face) c.lineTo(points[i][0],points[i][1]);
    c.closePath();c.fillStyle=face[0]===4?tint:"#1c4157";c.fill();
    c.lineWidth=2;c.strokeStyle="#071018";c.stroke();
    if(face[0]===4){
      c.beginPath();
      for(const v of [[30,0,5],[-15,15,5],[-15,-15,5]]) c.lineTo(...project(v).slice(0,2));
      c.fillStyle="#152638";c.fill();
    }
  }
}
function paint() {
  const c = $("plot"), ctx=c.getContext("2d"), w=c.clientWidth, h=c.clientHeight;
  if (!w) return;
  c.width=w*devicePixelRatio; c.height=h*devicePixelRatio; ctx.scale(devicePixelRatio,devicePixelRatio);
  const duration=Number($("cursor").max), t=Number($("cursor").value);
  $("position").textContent=(t/1000).toFixed(2)+" / "+(duration/1000).toFixed(2)+" s";
  ctx.strokeStyle="#20343f";
  for(let x=0;x<w;x+=w/10) ctx.strokeRect(x,0,w/10,h);
  if (!report) return;
  const max = Math.max(1,...Object.values(report.boards).map(b=>b.peak_rad_s));
  let lane=0;
  for(const {points,color,box,preview} of tracks.values()) {
    const bottom=h*(++lane)/tracks.size-9;
    ctx.strokeStyle=colors[color]; ctx.lineWidth=1.6;ctx.beginPath();
    let i=null;
    for (const p of points) {
      ctx.lineTo(p.t/duration*w,bottom-p.v/max*(h/tracks.size-18));
      if(p.t<=t) i=p.i;
    }
    ctx.stroke();
    drawPose(preview,i===null?null:report.filters.complementary.poses[i],colors[color]);
    box.lastChild.textContent = i===null ? "\n대기" : "\n"+["complementary","madgwick"].map((k,n)=>
      (n?"Madgwick  ":"보완  ")+report.filters[k].poses[i].map(v=>v.toFixed(1)+"°").join(" / ")).join("\n");
  }
  ctx.fillStyle="#fff";ctx.fillRect(Math.min(w-2,t/duration*w),0,2,h);
}
function step(now) {
  if (!playing) return;
  const cursor=$("cursor");
  let t=Number(cursor.value)+(now-last)*Number($("speed").value);
  last=now;
  if (t >= Number(cursor.max)) {
    if ($("loop").checked) t %= Number(cursor.max);
    else { t=Number(cursor.max); pause(); }
  }
  cursor.value=t;paint();if(playing) animation=requestAnimationFrame(step);
}
$("play").onclick=()=>{
  if (!report || playing) return pause();
  if ($("cursor").value===$("cursor").max) $("cursor").value=0;
  playing=true;last=performance.now();$("play").textContent="일시정지";animation=requestAnimationFrame(step);
};
$("cursor").oninput=paint;
window.addEventListener("resize",paint);
$("from").oninput=$("to").oninput=invalidate;
$("analyze").onclick=wrap(analyze);
function lock(value) {
  for(const el of document.querySelectorAll("button, input, select")) if(el.id!=="record") el.disabled=value;
}
const finish=wrap(async ()=>{
  recording=false; lock(false); $("record").textContent="녹화 시작";$("record").classList.remove("active");
  if(!frames.length) return note("수신한 표본이 없습니다.");
  // Independent serial readers can publish the two hands out of arrival order.
  frames.sort((a,b)=>a.received_at-b.received_at);
  await load({schema:"nu-motion/1",frames});
});
$("record").onclick=()=>{
  if(recording) return finish();
  if(socket.readyState!==1) return note("서버 연결을 기다리세요.");
  invalidate();frames=[];recording=true;lock(true);
  $("count").textContent="0개";
  $("record").textContent="녹화 종료";$("record").classList.add("active");note("센서 수신 대기 중");
};
$("generator").onsubmit=wrap(async e=>{
  e.preventDefault();
  const options=Object.fromEntries(new FormData(e.target));
  for(const k in options) if(k!=="pattern") options[k]=Number(options[k]);
  invalidate();
  note("합성 데이터를 만드는 중입니다.");
  const id=version;
  const data=await post("simulate",options);
  if(id===version) await load(data);
});
$("open").onclick=()=>$("input").click();
$("input").onchange=wrap(async e=>{
  const file=e.target.files[0];e.target.value="";
  if(!file) return;
  if(file.size>12000000) throw new Error("파일은 12MB까지 열 수 있습니다.");
  note("파일 읽는 중");
  const id=version,data=JSON.parse(await file.text());
  if(id===version) await load(data);
});
function download(name,body,type="application/json") {
  const a=document.createElement("a");
  a.href=URL.createObjectURL(new Blob([body],{type}));a.download=name;a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}
$("json").onclick=wrap(()=>download("motion.json",JSON.stringify({schema:"nu-motion/1",frames:range()})));
$("report").onclick=wrap(()=>{
  if(!report) throw new Error("먼저 구간을 분석하세요.");
  download("analysis.json",JSON.stringify({...report,filters:Object.fromEntries(Object.entries(report.filters).map(([k,{poses,...r}])=>[k,r]))},null,2));
});
$("csv").onclick=wrap(()=>{
  if(!report) throw new Error("먼저 구간을 분석하세요.");
  const csv=["board,seq,timestamp_ms,received_at,aligned_ms,ax,ay,az,gx,gy,gz,roll,pitch,yaw,mad_roll,mad_pitch,mad_yaw"];
  selection.forEach((f,i)=>{
    const name=String(f.board).replace(/[^a-zA-Z0-9가-힣_-]/g,"_").replace(/^-/,"_");
    const numbers=[f.seq,f.timestamp_ms,f.received_at,report.aligned_ms[i],...["x","y","z"].map(k=>f.accel[k]),...["x","y","z"].map(k=>f.gyro[k]),...report.filters.complementary.poses[i],...report.filters.madgwick.poses[i]];
    csv.push([name,...numbers.map(Number)].join(","));
  });
  download("motion.csv","\ufeff"+csv.join("\r\n"),"text/csv;charset=utf-8");
});
function listTemplates(){
  $("templates").replaceChildren();
  for(const t of templates) {
    const b=document.createElement("button");
    b.textContent=t.name+" ×";b.title="이 동작 삭제";
    b.onclick=wrap(()=>saveTemplates(templates.filter(v=>v!==t)));
    $("templates").append(b);
  }
}
function saveTemplates(next) {
  localStorage.setItem(storeKey,JSON.stringify(next)); templates=next;listTemplates();
  if(selection.length) return analyze();
}
$("learn").onclick=wrap(()=>{
  const name=$("name").value.trim(), values=report?.boards[$("hand").value]?.gesture.signature;
  if(!name || !values) throw new Error("동작이 담긴 구간을 분석하고 이름을 입력하세요.");
  if(templates.length>=16) throw new Error("최대 16개까지 등록합니다.");
  if(templates.some(t=>t.name===name)) throw new Error("다른 이름을 사용하세요.");
  return saveTemplates([...templates,{name,values}]);
});
try { templates=JSON.parse(localStorage.getItem(storeKey)||"[]");listTemplates(); } catch { templates=[]; }
connect();poll();paint();
