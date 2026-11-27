// Tiny pixel sprites are shared by ground loot and the inventory.
const itemSprites = new Map();
export function itemSprite(kind) {
  if(itemSprites.has(kind))return itemSprites.get(kind);
  const patterns={
    key:["............","..yyyy......","..y..y......","..y..yyyyyy.","..yyyy..y.y.","........y.y.","............"],
    medkit:["....wwww....",".wwwwwwwwww.",".wwwwrrwwww.",".wwwrrrrwww.",".wwwwrrwwww.",".wwwwwwwwww."],
    food:["...wwwwww...","..wy yyyyw..","..wyyyyyyw..","..wyyyyyyw..","..wyyrryyw..","..wyyyyyyw..","...wwwwww..."],
    armor:["..bb....bb..","..bbb..bbb..","..bbbbbbbb..","..bbwwwwbb..","..bbbbbbbb..","..bbwwwwbb..","..bbbbbbbb..","...bbbbbb..."],
    knife:[".........ww.","........www.",".......www..","......www...",".....www....","....yyy.....","...yy.......","..yy........"]
  };
  const rows=patterns[kind]||patterns.knife,palette={w:"#ece8d4",r:"#bd4141",y:"#d4ad59",b:"#5e9095"};
  const c=document.createElement("canvas");c.width=c.height=32;const g=c.getContext("2d");
  const pixels=[];rows.forEach((row,y)=>[...row].forEach((v,x)=>{if(palette[v])pixels.push([x*2+4,y*2+6,palette[v]]);}));
  g.fillStyle="#f6e8bc";for(const [x,y]of pixels)g.fillRect(x-2,y-2,6,6);
  g.fillStyle="#172124";for(const [x,y]of pixels)g.fillRect(x-1,y-1,4,4);
  for(const [x,y,col]of pixels){g.fillStyle=col;g.fillRect(x,y,2,2);}
  itemSprites.set(kind,c);return c;
}
// Canvas рисует только видимую часть карты. Движение подтверждает сервер.
export function createGame(canvas, onState, onNotice, onHello) {
  const ctx = canvas.getContext("2d");
  let ws,
    map,
    world,
    state,
    running = true,
    keys = new Set(),
    mouse = null;
  let camera = { x: 0, y: 0 },
    actors = new Map(),
    chunks = new Map(),
    lastTime = 0,
    nextLight = 0;
  const zoom = 1.55;
  let mini = null;
  let connectionMessage = "Подключение к игре…";
  const props = new Image();
  props.src = "/static/props.png";
  const propNames = ["tree","bush","fire","tent","table","chair","locker","console","branches","crate","bed","button","radio","generator","barrel","rubble"];
  let wallBuckets = new Map();
  const scientist = new Image();
  scientist.src = "/static/characters.png";
  const idle = new Image();idle.src="/static/characters_idle.png";
  let hurtUntil=0, hitUntil=0, hitLabel="", lastHit=0, lastAttack=0, lastSelf=null;
  const wallTexture=new Image();wallTexture.src="/static/lab_wall.png";
  let wallPattern=null;
  const terrain = new Image();terrain.src="/static/terrain.png";
  terrain.onload=()=>chunks.clear();
  const explored = new Map();
  const groundColor = ["#34473c", "#686953", "#777f79"];
  const send = (data) => {
    if (ws?.readyState === 1) ws.send(JSON.stringify(data));
  };
  function connect() {
    ws = new WebSocket(
      `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`,
    );
    ws.onmessage = (e) => {
      const data = JSON.parse(e.data);
      if (data.type === "hello") {
        world = data.world;
        map = world.map;
        wallBuckets = new Map();
        for (const poly of world.polygons) {
          const key = `${Math.floor(poly[0][0]/512)},${Math.floor(poly[0][1]/512)}`;
          if (!wallBuckets.has(key)) wallBuckets.set(key, []);
          wallBuckets.get(key).push(poly);
        }
        onHello(data);
      }
      if (data.type === "notice") { connectionMessage = data.message; onNotice(data.message); }
      if (data.type === "state") {
        if(lastSelf===data.self.id) {
          if(data.self.hit_seq!==lastHit)hurtUntil=performance.now()+1000;
          if(data.self.attack_seq!==lastAttack){hitUntil=performance.now()+750;hitLabel=data.self.hit_result==="hit"?`ПОПАДАНИЕ · ${data.self.hit_damage ?? 0} урона${data.self.hit_absorbed ? ` · броня ${data.self.hit_absorbed}` : ""}`:"ПРОМАХ";}
        }
        lastHit=data.self.hit_seq;lastAttack=data.self.attack_seq;lastSelf=data.self.id;
        state = data;
        onState(data);
        const ids = new Set();
        for (const p of data.players) {
          ids.add(p.id);
          let a = actors.get(p.id);
          if (!a) {
            a = { ...p, sx: p.x, sy: p.y };
            actors.set(p.id, a);
          }
          Object.assign(a, p);
        }
        for (const id of actors.keys()) if (!ids.has(id)) actors.delete(id);
      }
    };
    ws.onclose = () => {
      if (running) {
        if (connectionMessage === "Подключение к игре…")
          connectionMessage = "Соединение закрыто. Вернитесь в меню и войдите снова.";
        onNotice(connectionMessage);
      }
    };
    ws.onerror = () => onNotice("Сервер пока недоступен. Проверьте Docker.");
  }
  function keyDown(e) {
    if (["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
    const k = e.code;
    keys.add(k);
    if (
      ["Space", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(k)
    )
      e.preventDefault();
    if (k === "KeyH" && !e.repeat) send({type:"hide"});
    if (k === "KeyE" && !e.repeat) interact();
    if ((k === "Space" || k === "KeyF") && !e.repeat) attack();
    if (/^Digit[1-6]$/.test(k) && state) {
      const item = state.self.inventory[Number(k.slice(-1)) - 1];
      if (item) send({ type: "use", id: item.id });
    }
  }
  function keyUp(e) {
    keys.delete(e.code);
  }
  function blur() {
    keys.clear();
    mouse = null;
    send({ type: "input", dx: 0, dy: 0 });
  }
  function pointer(e) {
    const rect = canvas.getBoundingClientRect();
    mouse = {
      x: ((e.clientX - rect.left) * canvas.width) / rect.width,
      y: ((e.clientY - rect.top) * canvas.height) / rect.height,
    };
  }
  function pointerDown(e) {
    if (e.button === 0 || e.button === 2) {
      canvas.focus();
      pointer(e);
      canvas.setPointerCapture(e.pointerId);
    }
  }
  function pointerMove(e) {
    if (mouse) pointer(e);
  }
  function pointerUp() {
    mouse = null;
  }
  function context(e) {
    e.preventDefault();
  }
  function interact() {
    if (!state) return;
    const p = state.self;
    const item = state.items
      .filter((i) => Math.hypot(i.x - p.x, i.y - p.y) <= (p.pickup_radius||96))
      .sort(
        (a, b) =>
          Math.hypot(a.x - p.x, a.y - p.y) - Math.hypot(b.x - p.x, b.y - p.y),
      )[0];
    send(item ? { type: "pickup", id: item.id } : { type: "interact" });
  }
  addEventListener("keydown", keyDown);
  addEventListener("keyup", keyUp);
  addEventListener("blur", blur);
  canvas.addEventListener("pointerdown", pointerDown);
  canvas.addEventListener("pointermove", pointerMove);
  canvas.addEventListener("pointerup", pointerUp);
  canvas.addEventListener("pointercancel", pointerUp);
  canvas.addEventListener("contextmenu", context);
  const input = setInterval(() => {
    if (!state) return;
    let dx =
      (keys.has("KeyD") || keys.has("ArrowRight") ? 1 : 0) -
      (keys.has("KeyA") || keys.has("ArrowLeft") ? 1 : 0);
    let dy =
      (keys.has("KeyS") || keys.has("ArrowDown") ? 1 : 0) -
      (keys.has("KeyW") || keys.has("ArrowUp") ? 1 : 0);
    if (!dx && !dy && mouse) {
      dx = mouse.x / zoom - (state.self.x - camera.x);
      dy = mouse.y / zoom - (state.self.y - camera.y);
      if (Math.hypot(dx, dy) < 8) dx = dy = 0;
    }
    let l = Math.max(1, Math.hypot(dx, dy));
    send({ type: "input", dx: dx / l, dy: dy / l });
  }, 50);
  function chunk(cx, cy) {
    const id = `${cx},${cy}`;
    if (chunks.has(id)) return chunks.get(id);
    const c = document.createElement("canvas");
    c.width = c.height = 512;
    const g = c.getContext("2d");
    const layer = map.layers.find((l) => l.name === "ground").data;
    for (let y = 0; y < 16; y++)
      for (let x = 0; x < 16; x++) {
        const col = cx * 16 + x,
          row = cy * 16 + y;
        if (col >= map.width || row >= map.height) continue;
        const type = layer[row * map.width + col] || 0;
        g.fillStyle = groundColor[type];
        g.fillRect(x * 32, y * 32, 32, 32);
        if (terrain.complete && terrain.naturalWidth) {
          const sx=type===1?terrain.naturalWidth/2:0,sy=type===2?terrain.naturalHeight/2:0;
          g.imageSmoothingEnabled=false;
          g.drawImage(terrain,sx,sy,terrain.naturalWidth/2,terrain.naturalHeight/2,x*32,y*32,32,32);
        }
        // Small cached pixels soften the boundary of dirt and grass.
        if(type===1) {
          g.fillStyle=groundColor[0];
          for(const [dx,dy] of [[-1,0],[1,0],[0,-1],[0,1]]) {
            if(layer[(row+dy)*map.width+col+dx]!==0)continue;
            for(let n=0;n<8;n++) {
              const depth=2+((col*13+row*7+n*11)%6);
              const xx=dx<0?0:dx>0?32-depth:n*4;
              const yy=dy<0?0:dy>0?32-depth:n*4;
              g.fillRect(x*32+xx,y*32+yy,dx?depth:3,dy?depth:3);
            }
          }
        }
      }
    chunks.set(id, c);
    return c;
  }
  function attack() {
    if (!state || state.self.attack_remaining > 0) return;
    if(state.match.phase!=="night"){onNotice("Оружие доступно только ночью");return;}
    const p=state.self;
    const target=state.players.filter(q=>q.id!==p.id && q.health>0 && !q.escaped && Math.hypot(q.x-p.x,q.y-p.y)<=60)
      .sort((a,b)=>Math.hypot(a.x-p.x,a.y-p.y)-Math.hypot(b.x-p.x,b.y-p.y))[0];
    if (target) send({type:"attack",target:target.id});
    else {hitUntil=performance.now()+600;hitLabel="НЕТ ЦЕЛИ РЯДОМ";}
  }
  function light(p,t) {
    if (t<nextLight) return;
    nextLight=t+250;
    if (!explored.has(p.id)) {
      const c=document.createElement("canvas");c.width=map.width;c.height=map.height;
      explored.set(p.id,c);
    }
    mini=explored.get(p.id);
    const g=mini.getContext("2d"), radius=p.vision/32, cx=p.x/32,cy=p.y/32;
    for(let y=Math.max(0,Math.floor(cy-radius));y<Math.min(map.height,cy+radius);y++)
      for(let x=Math.max(0,Math.floor(cx-radius));x<Math.min(map.width,cx+radius);x++)
        if((x-cx)**2+(y-cy)**2<=radius**2) {
          g.fillStyle=map.layers[0].data[y*map.width+x]?"#94a59a":"#344b47";
          g.fillRect(x,y,1,1);
        }
  }
  function coversActor(left,top,right,bottom,depth) {
    for(const a of actors.values()) {
      if(a.escaped || a.hidden || a.health<=0)continue;
      if(a.sy<depth && a.sx+23>left && a.sx-23<right && a.sy+5>top && a.sy-61<bottom)return true;
    }
    return false;
  }
  function prop(obj) {
    if (!props.complete || !props.naturalWidth) return;
    const n=propNames.indexOf(obj.sprite);if(n<0)return;
    // Sheet rows have transparent padding; crop each complete object, not its neighbour.
    const [sx,sy,sw,sh]=map.sprite_regions[obj.sprite];
    const [maxW,maxH]=obj.size||[72,72];
    const scale=Math.min(maxW/sw,maxH/sh),w=sw*scale,h=sh*scale;
    ctx.save();
    if(coversActor(obj.x-w/2,obj.y-h+8,obj.x+w/2,obj.y+8,obj.y))ctx.globalAlpha=.68;
    ctx.drawImage(props,sx,sy,sw,sh,Math.round(obj.x-w/2),Math.round(obj.y-h+8),Math.round(w),Math.round(h));
    if(obj.sprite==="locker" && state.shelters?.some(o=>o.id===obj.id&&o.open)) {
      ctx.fillStyle="#131d20";ctx.fillRect(obj.x-w*.3,obj.y-h*.68,w*.48,h*.63);
      ctx.fillStyle="#7f8b78";ctx.fillRect(obj.x+w*.2,obj.y-h*.72,8,h*.68);
      ctx.fillStyle="#e9d497";ctx.fillRect(obj.x+w*.21,obj.y-h*.34,3,5);
    }
    ctx.restore();
  }
  function item(i) {
    ctx.drawImage(itemSprite(i.kind),Math.round(i.x)-16,Math.round(i.y)-22,32,32);
  }
  function actor(p, t) {
    const moving = Math.hypot(p.x - p.sx, p.y - p.sy) > 1,
      bob = moving ? Math.sin(t / 90) * 1.2 : 0;
    ctx.save();
    ctx.translate(p.sx, p.sy);
    ctx.fillStyle = "#0007";
    ctx.beginPath();
    ctx.ellipse(0, 1, 15, 6, 0, 0, Math.PI * 2);
    ctx.fill();
    if(p.escaped){ctx.restore();return;}
    if(p.health<=0) {
      ctx.fillStyle="#561d23";ctx.fillRect(-27,-8,50,16);ctx.fillRect(-18,-14,25,26);
      ctx.fillStyle="#8c2b2b";for(let i=0;i<6;i++)ctx.fillRect(-28+i*11,8+(i%3)*3,4,3);
      ctx.rotate(Math.PI/2);ctx.translate(-18,0);
    }
    if(p.hidden)ctx.globalAlpha=.35;
    const animated=moving && p.health>0;
    const im=animated?scientist:idle;
    const angle=p.drawAngle??p.angle??0;
    const facing=Math.abs(Math.sin(angle))>Math.abs(Math.cos(angle))?(Math.sin(angle)>0?0:3):(Math.cos(angle)>0?2:1);
    if(im.complete&&im.naturalWidth){
      const sw=im.naturalWidth/4,sh=im.naturalHeight/(animated?4:2);
      const step=moving&&p.health>0?Math.floor(t/180)%2:0;
      ctx.drawImage(im,facing*sw,((p.monster?(animated?2:1):0)+step)*sh,sw,sh,-34,-62+bob,68,68);
    }
    if (p.id === state.self.id) {
      ctx.strokeStyle = "#b7e5d4";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.ellipse(0, 3, 18, 8, 0, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();
    if (p.name) {
      ctx.font = "12px system-ui";
      ctx.textAlign = "center";
      ctx.fillStyle = "#080e11b0";
      ctx.fillRect(p.sx - 38, p.sy - 76, 76, 18);
      ctx.fillStyle = p.id === state.self.id ? "#b7e5d4" : "#f1eadb";
      ctx.fillText(p.name, p.sx, p.sy - 63);
    }
  }
  function speech(p) {
    if(!p.speech || p.health<=0 || p.escaped)return;
    const lines=p.speech.match(/.{1,24}(?:\s|$)|.{1,24}/g)||[p.speech];
    ctx.font="11px system-ui";ctx.textAlign="center";
    const width=Math.min(170,Math.max(...lines.map(x=>ctx.measureText(x).width))+16), height=lines.length*14+10;
    ctx.fillStyle="#eee8d8";ctx.fillRect(p.sx-width/2,p.sy-84-height,width,height);
    ctx.fillRect(p.sx-3,p.sy-84,6,5);ctx.fillStyle="#1d292a";
    lines.forEach((line,i)=>ctx.fillText(line.trim(),p.sx,p.sy-84-height+16+i*14));
  }
  function wall(poly) {
    const c=Math.floor(poly[0][0]/32),r=Math.floor(poly[0][1]/32);
    const lab=map.layers[1].data[r*map.width+c]===2;
    if(!wallPattern && wallTexture.complete && wallTexture.naturalWidth){
      const tile=document.createElement("canvas");tile.width=tile.height=128;
      const g=tile.getContext("2d");g.imageSmoothingEnabled=false;g.drawImage(wallTexture,0,0,128,128);
      wallPattern=ctx.createPattern(tile,"repeat");
    }
    ctx.fillStyle = "#192b2b";
    ctx.beginPath();
    poly.forEach(([x, y], i) =>
      i ? ctx.lineTo(x + 6, y + 8) : ctx.moveTo(x + 6, y + 8),
    );
    ctx.closePath();
    ctx.fill();
    for (let i = 0; i < poly.length; i++) {
      const a = poly[i],
        b = poly[(i + 1) % poly.length];
      ctx.fillStyle = lab?(wallPattern||"#b6a181"):(b[0] < a[0] ? "#505c58" : "#424f4d");
      ctx.beginPath();
      ctx.moveTo(a[0], a[1]);
      ctx.lineTo(b[0], b[1]);
      ctx.lineTo(b[0], b[1] - 24);
      ctx.lineTo(a[0], a[1] - 24);
      ctx.closePath();
      ctx.fill();
      if(lab){ctx.fillStyle="#39281538";ctx.fill();}
    }
    ctx.fillStyle = lab?(wallPattern||"#ccb795"):"#87908a";
    ctx.strokeStyle = "#b0b3a0";
    ctx.lineWidth = 1;
    ctx.beginPath();
    poly.forEach(([x, y], i) =>
      i ? ctx.lineTo(x, y - 24) : ctx.moveTo(x, y - 24),
    );
    ctx.closePath();
    ctx.fill();
    if(!lab)ctx.stroke();
    if(lab){ctx.fillStyle="#efdfbc38";ctx.fill();return;}
    const x=poly[0][0], y=poly[0][1];
    const seed=(x*13+y*7)%19;
    ctx.fillStyle="#364744";ctx.fillRect(x+2,y-8,28,3);
    ctx.fillStyle="#64736b";ctx.fillRect(x+3,y-19,10,6);ctx.fillRect(x+16,y-11,12,6);
    ctx.fillStyle="#302f2a";ctx.fillRect(x+seed,y-19,3,7);ctx.fillRect(x+seed+3,y-13,5,3);
    ctx.fillStyle="#b1ad91";ctx.fillRect(x+4,y-23,11,3);
    ctx.fillStyle="#727b6e";ctx.fillRect(x+4,y-25,8,3);
  }
  function frame(t) {
    if (!running) return;
    requestAnimationFrame(frame);
    const dt = Math.min(0.1, (t - lastTime) / 1000 || 0);
    lastTime = t;
    const w = Math.max(640, Math.round(canvas.clientWidth)),
      h = Math.max(480, Math.round(canvas.clientHeight));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    ctx.imageSmoothingEnabled = false;
    ctx.fillStyle = "#0b1418";
    ctx.fillRect(0, 0, w, h);
    if (!state || !world) {
      ctx.fillStyle = "#c7d7d1";
      ctx.font = "18px system-ui";
      ctx.fillText(connectionMessage, 30, 50);
      return;
    }
    for (const p of actors.values()) {
      const k = 1 - Math.exp(-dt * 18);
      const delta=Math.atan2(Math.sin(p.angle-(p.drawAngle??p.angle)),Math.cos(p.angle-(p.drawAngle??p.angle)));
      p.drawAngle=(p.drawAngle??p.angle)+delta*(1-Math.exp(-dt*9));
      if (Math.hypot(p.x - p.sx, p.y - p.sy) > 500) {
        p.sx = p.x;
        p.sy = p.y;
      } else {
        p.sx += (p.x - p.sx) * k;
        p.sy += (p.y - p.sy) * k;
      }
    }
    const p = state.self.escaped?{x:map.exit.x+100,y:map.exit.y}:(actors.get(state.self.id) || state.self);
    const vw=w/zoom,vh=h/zoom;
    camera.x = Math.max(0, Math.min(world.width - vw, (p.sx ?? p.x) - vw / 2));
    camera.y = Math.max(0, Math.min(world.height - vh, (p.sy ?? p.y) - vh / 2));
    light({ ...state.self, x: p.sx ?? p.x, y: p.sy ?? p.y }, t);
    ctx.save();
    ctx.scale(zoom,zoom);
    ctx.translate(-camera.x, -camera.y);
    ctx.beginPath();
    ctx.arc(p.sx??p.x,p.sy??p.y,state.self.vision,0,Math.PI*2);
    ctx.clip();
    for (
      let cy = Math.floor(camera.y / 512);
      cy <= Math.floor((camera.y + vh) / 512);
      cy++
    )
      for (
        let cx = Math.floor(camera.x / 512);
        cx <= Math.floor((camera.x + vw) / 512);
        cx++
      )
        ctx.drawImage(chunk(cx, cy), cx * 512, cy * 512);
    const gate = map.exit;
    ctx.fillStyle="#646e60";ctx.fillRect(gate.x-8,gate.y-110,20,20);ctx.fillRect(gate.x-8,gate.y+90,20,20);
    ctx.fillStyle=state.match.gate_open?"#80b591":"#b47954";
    if(!state.match.gate_open)for(let gy=-85;gy<90;gy+=12)ctx.fillRect(gate.x-4,gate.y+gy,8,8);
    ctx.font="12px system-ui";ctx.textAlign="left";ctx.fillText("← ВЫХОД",gate.x+24,gate.y-94);
    for(const door of map.doors||[]) {
      ctx.fillStyle="#5c4c36";ctx.fillRect(door.x+6,door.y+8,18,5);ctx.fillRect(door.x+20,door.y+18,22,4);
      ctx.fillStyle="#a49979";ctx.fillRect(door.x+6,door.y+8,6,3);
    }
    for (const task of map.tasks) {
      ctx.fillStyle = state.match.tasks[task.id] >= 1 ? "#78bda8" : "#536a71";
      ctx.fillRect(task.x - 20, task.y - 25, 40, 30);
      ctx.fillStyle = "#182e32";
      ctx.fillRect(task.x - 12, task.y - 19, 24, 10);
    }
    const objects=[];
    for(let cy=Math.floor((camera.y-64)/512);cy<=Math.floor((camera.y+vh+64)/512);cy++)
      for(let cx=Math.floor((camera.x-64)/512);cx<=Math.floor((camera.x+vw+64)/512);cx++)
        for(const poly of wallBuckets.get(`${cx},${cy}`)||[]) {
          if(poly[0][0]<camera.x-64||poly[0][0]>camera.x+vw+64||poly[0][1]<camera.y-64||poly[0][1]>camera.y+vh+64)continue;
          objects.push({y:Math.max(...poly.map(p=>p[1])),draw:()=>{
            const xs=poly.map(p=>p[0]),ys=poly.map(p=>p[1]);
            ctx.save();
            if(coversActor(Math.min(...xs),Math.min(...ys)-24,Math.max(...xs),Math.max(...ys),Math.max(...ys)))ctx.globalAlpha=.7;
            wall(poly);ctx.restore();
          }});
        }
    for(const obj of map.props||[]) if(obj.x>camera.x-150&&obj.x<camera.x+vw+150&&obj.y>camera.y-30&&obj.y<camera.y+vh+160)
      objects.push({y:obj.y,draw:()=>prop(obj)});

    for(const a of actors.values())objects.push({y:a.sy,draw:()=>actor(a,t)});
    objects.sort((a, b) => a.y - b.y);
    for (const o of objects) o.draw();
    // Loot stays readable. Foreground scenery fades slightly over actors.
    for(const i of state.items)item(i);
    for(const a of actors.values())speech(a);
    ctx.restore();
    const px = ((p.sx ?? p.x) - camera.x)*zoom,
      py = ((p.sy ?? p.y) - camera.y)*zoom,
      vision = state.self.vision*zoom;
    const fog = ctx.createRadialGradient(px, py, vision * 0.65, px, py, vision);
    fog.addColorStop(0, "#08111700");
    fog.addColorStop(1, "#081117f2");
    ctx.fillStyle = fog;
    ctx.fillRect(0, 0, w, h);
    if (state.match.phase === "night") {
      ctx.fillStyle = "#071c3b35";
      ctx.fillRect(0, 0, w, h);
    }
    if(t<hurtUntil){ctx.fillStyle=`rgba(190,20,27,${.28*(hurtUntil-t)/1000})`;ctx.fillRect(0,0,w,h);}
    if(t<hitUntil){ctx.fillStyle="#f7e6b6";ctx.font="bold 18px system-ui";ctx.textAlign="center";ctx.fillText(hitLabel,w/2,h/2-60);}
    // One cached canvas: no ray casting or thousands of draw calls each frame.
    ctx.fillStyle="#111e25dd";ctx.fillRect(w-172,12,160,120);
    if(mini)ctx.drawImage(mini,w-172,12,160,120);
    ctx.fillStyle = "#e5bf64";
    ctx.fillRect(
      w - 172 + state.self.x / 32 - 2,
      12 + state.self.y / 32 - 2,
      4,
      4,
    );
    ctx.fillStyle = "#94aaab";
    ctx.font = "11px system-ui";
    ctx.textAlign = "left";
    ctx.fillText("5120 × 3840", w - 168, 147);
  }
  connect();
  requestAnimationFrame(frame);
  return {
    send,
    interact,
    attack,
    destroy() {
      running = false;
      clearInterval(input);
      ws?.close();
      removeEventListener("keydown", keyDown);
      removeEventListener("keyup", keyUp);
      removeEventListener("blur", blur);
      canvas.removeEventListener("pointerdown", pointerDown);
      canvas.removeEventListener("pointermove", pointerMove);
      canvas.removeEventListener("pointerup", pointerUp);
      canvas.removeEventListener("pointercancel", pointerUp);
      canvas.removeEventListener("contextmenu", context);
    },
  };
}
