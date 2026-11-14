const canvas = document.getElementById("field");
const ctx = canvas.getContext("2d");
const statusEl = document.getElementById("status");

// --- Загрузка спрайта игрока ---
const playerImg = new Image();
playerImg.onerror = () => { throw new Error("Не удалось загрузить персонажа"); };
playerImg.src = "/static/scientist.png";

// --- Загрузка карты и сборка атласа ---
let mapData = null;
let tilesetReady = false;
const tilesetImg = document.createElement("canvas");

async function loadMap() {
    const response = await fetch("/static/map_2.json");
    if (!response.ok) throw new Error("Не удалось загрузить карту");

    const data = await response.json();
    const tileset = data.tilesets[0];
    const columns = 6;
    const count = Math.max(...tileset.tiles.map(tile => tile.id)) + 1;

    tilesetImg.width = columns * tileset.tilewidth;
    tilesetImg.height = Math.ceil(count / columns) * tileset.tileheight;

    const atlasCtx = tilesetImg.getContext("2d");

    await Promise.all(tileset.tiles.map(async tile => {
        const img = new Image();
        const filename = tile.image.split("/").pop();

        img.src = "/static/tiles/" + encodeURIComponent(filename);
        await img.decode();

        atlasCtx.drawImage(img,
            (tile.id % columns) * tileset.tilewidth,
            Math.floor(tile.id / columns) * tileset.tileheight
        );
    }));

    tileset.columns = columns;
    mapData = data;
    tilesetReady = true;
}

loadMap().catch(console.error);

const VIEW_W = canvas.width;
const VIEW_H = canvas.height;

let world = { width: 1280, height: 1280, hitbox: { width: 20, height: 8 } };
let selfState = null;
let matchState = null;
let myId = null;
let players = [];
const view = new Map();
let socket = null;
let gameFull = false;

let camX = 0, camY = 0;
let camInit = false;
const ZOOM = 1.5;

// ---------- Размер поля на экране ----------
function fit() {
    const wrap = canvas.parentElement;
    const padding = 80;
    const maxW = wrap.clientWidth - padding;
    const maxH = window.innerHeight - 200;
    const aspect = VIEW_W / VIEW_H;
    let w = maxW;
    let h = w / aspect;
    if (h > maxH) {
        h = maxH;
        w = h * aspect;
    }
    canvas.style.width = w + "px";
    canvas.style.height = h + "px";
}
window.addEventListener("resize", fit);

// ---------- Фаза, таймер и характеристики ----------
const gameHud = document.createElement("div");
gameHud.id = "game-hud";
gameHud.style.cssText = "display:flex;flex-wrap:wrap;gap:8px 20px;align-items:center;padding:10px 0;";
const phaseEl = document.createElement("span");
const timerEl = document.createElement("span");
const vitalsEl = document.createElement("span");
const startGameButton = document.createElement("button");
startGameButton.type = "button";
startGameButton.className = "btn";
startGameButton.textContent = "Начать партию";
startGameButton.hidden = true;
startGameButton.addEventListener("click", () => {
    if (socket?.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: "start" }));
    }
});
gameHud.append(phaseEl, timerEl, vitalsEl, startGameButton);
canvas.before(gameHud);

function updateGameHud() {
    const m = matchState;
    phaseEl.textContent = !m ? "" : m.status === "lobby"
        ? "Лобби" : `${m.phase === "day" ? "День" : "Ночь"} ${m.day}`;
    const remaining = Math.max(0, m?.remaining ?? 0);
    timerEl.textContent = !m || m.status === "lobby" ? "--:--"
        : `${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, "0")}`;
    vitalsEl.textContent = selfState
        ? `Здоровье: ${selfState.health} · Выносливость: ${selfState.stamina} · Скорость: ${Math.round(selfState.speed)} · Обзор: ${Math.round(selfState.vision)}`
        : "";
    startGameButton.hidden = !m || m.status !== "lobby" || m.host_id !== myId;
}

// ---------- Соединение ----------
function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(`${proto}://${location.host}/ws`);

    socket.onopen = () => { statusEl.textContent = ""; };

    socket.onmessage = (event) => {
        const msg = JSON.parse(event.data);

        if (msg.type === "hello") {
            myId = msg.id;
      selfState = msg.self ?? null;
      matchState = msg.match ?? null;
      updateGameHud();

            if (msg.world) {
                world = msg.world;
            }

            const visibleW = VIEW_W / ZOOM;
            const visibleH = VIEW_H / ZOOM;
            camX = Math.max(0, Math.min(Math.max(0, world.width - visibleW), msg.x - visibleW / 2));
            camY = Math.max(0, Math.min(Math.max(0, world.height - visibleH), msg.y - visibleH / 2));

            camInit = true;
            lastSent = "";
            lastInputSentAt = 0;
            view.clear();
        } else if (msg.type === "state") {
      selfState = msg.self ?? null;
      matchState = msg.match ?? null;
      updateGameHud();
            players = msg.players;
            const alive = new Set(players.map(p => p.id));
            for (const id of view.keys()) if (!alive.has(id)) view.delete(id);

            if (!camInit) {
                const me = players.find(p => p.id === myId);
                if (me) {
                    camX = me.x - VIEW_W / 2;
                    camY = me.y - VIEW_H / 2;
                    camInit = true;
                }
            }
        }
    };

    socket.onclose = () => {
    selfState = null;
    matchState = null;
    updateGameHud();
        players = [];
        view.clear();
        if (!gameFull) {
            statusEl.textContent = "Соединение потеряно, переподключаюсь…";
            setTimeout(connect, 1000);
        }
    };
}

// ---------- Ввод: клавиатура ----------
const keys = new Set();
window.addEventListener("keydown", (e) => {
    keys.add(e.code);
    if (e.code.startsWith("Arrow")) e.preventDefault();
});
window.addEventListener("keyup", (e) => keys.delete(e.code));
window.addEventListener("blur", () => keys.clear());

window.addEventListener("beforeunload", () => {
    if (socket && socket.readyState === WebSocket.OPEN) {
        socket.close(1000, "leaving page");
    }
});

// ---------- Ввод: мышь / палец ----------
let pointer = null;
function toWorld(e) {
    const rect = canvas.getBoundingClientRect();
    const sx = (e.clientX - rect.left) * canvas.width / rect.width;
    const sy = (e.clientY - rect.top) * canvas.height / rect.height;
    return { x: (sx / ZOOM) + camX, y: (sy / ZOOM) + camY };
}
canvas.addEventListener("pointerdown", (e) => { pointer = toWorld(e); });
canvas.addEventListener("pointermove", (e) => { if (pointer) pointer = toWorld(e); });
window.addEventListener("pointerup", () => { pointer = null; });
window.addEventListener("pointercancel", () => { pointer = null; });

// ---------- Ввод на сервер ----------
let lastSent = "";
let lastInputSentAt = 0;
function computeInput() {
    let dx = 0, dy = 0;
    if (keys.has("ArrowLeft")  || keys.has("KeyA")) dx -= 1;
    if (keys.has("ArrowRight") || keys.has("KeyD")) dx += 1;
    if (keys.has("ArrowUp")    || keys.has("KeyW")) dy -= 1;
    if (keys.has("ArrowDown")  || keys.has("KeyS")) dy += 1;

    if (!dx && !dy && pointer) {
        const me = players.find(p => p.id === myId);
        if (me) {
            const vx = pointer.x - me.x, vy = pointer.y - me.y;
            const d = Math.hypot(vx, vy);
            if (d > 8) { dx = vx / d; dy = vy / d; }
        }
    }
    return { dx: Math.round(dx * 100) / 100, dy: Math.round(dy * 100) / 100 };
}

function sendInput() {
    if (!socket || socket.readyState !== WebSocket.OPEN) {
        return;
    }

    const now = performance.now();
    const text = JSON.stringify(computeInput());

    if (text !== lastSent || now - lastInputSentAt >= 1000) {
        socket.send(text);
        lastSent = text;
        lastInputSentAt = now;
    }
}

// ---------- Камера ----------
function updateCamera() {
    const me = view.get(myId);
    if (!me) return;
    const visibleW = VIEW_W / ZOOM;
    const visibleH = VIEW_H / ZOOM;
    const maxCamX = Math.max(0, world.width - visibleW);
    const maxCamY = Math.max(0, world.height - visibleH);
    const targetX = Math.max(0, Math.min(maxCamX, me.x - visibleW / 2));
    const targetY = Math.max(0, Math.min(maxCamY, me.y - visibleH / 2));
    camX += (targetX - camX) * 0.15;
    camY += (targetY - camY) * 0.15;
    camX = Math.max(0, Math.min(maxCamX, camX));
    camY = Math.max(0, Math.min(maxCamY, camY));
}

// ---------- Отрисовка ----------
const MINIMAP_WIDTH = 200;
const MINIMAP_MARGIN = 16;
let minimapCache = null;
let minimapSource = null;

function buildMinimap() {
    if (!mapData) return false;
    const walls = mapData.layers.find(layer => layer.type === "tilelayer" && layer.name === "walls");
    if (!walls) return false;

    const mapWidth = mapData.width * mapData.tilewidth;
    const mapHeight = mapData.height * mapData.tileheight;
    const width = MINIMAP_WIDTH;
    const height = Math.max(1, Math.round(width * mapHeight / mapWidth));
    const buffer = document.createElement("canvas");
    buffer.width = width;
    buffer.height = height;
    const miniCtx = buffer.getContext("2d");
    miniCtx.fillStyle = "#20252b";
    miniCtx.fillRect(0, 0, width, height);
    miniCtx.fillStyle = "#939aa3";

    for (let row = 0; row < mapData.height; row++) {
        for (let col = 0; col < mapData.width; col++) {
            const index = row * mapData.width + col;
            if (!walls.data[index]) continue;
            const left = Math.floor(col * width / mapData.width);
            const right = Math.ceil((col + 1) * width / mapData.width);
            const top = Math.floor(row * height / mapData.height);
            const bottom = Math.ceil((row + 1) * height / mapData.height);
            miniCtx.fillRect(left, top, right - left, bottom - top);
        }
    }

    buffer.explored = document.createElement("canvas");
    buffer.explored.width = width;
    buffer.explored.height = height;
    buffer.visible = document.createElement("canvas");
    buffer.visible.width = width;
    buffer.visible.height = height;
    minimapCache = buffer;
    minimapSource = mapData;
    return true;
}

function drawMinimap() {
    if (!mapData) return;
    if (!minimapCache || minimapSource !== mapData) {
        if (!buildMinimap()) return;
    }

    const width = minimapCache.width;
    const height = minimapCache.height;
    const x = canvas.width - width - MINIMAP_MARGIN;
    const y = canvas.height - height - MINIMAP_MARGIN;
    const mapWidth = mapData.width * mapData.tilewidth;
    const mapHeight = mapData.height * mapData.tileheight;
    const scaleX = width / mapWidth;
    const scaleY = height / mapHeight;
    const me = view.get(myId) ?? players.find(p => p.id === myId);
    const exploredCtx = minimapCache.explored.getContext("2d");

    if (me) {
        exploredCtx.fillStyle = "#fff";
        exploredCtx.fillRect(camX * scaleX, camY * scaleY,
        (VIEW_W / ZOOM) * scaleX, (VIEW_H / ZOOM) * scaleY);
    }

    const visibleCtx = minimapCache.visible.getContext("2d");
    visibleCtx.clearRect(0, 0, width, height);
    visibleCtx.drawImage(minimapCache, 0, 0);
    visibleCtx.globalCompositeOperation = "destination-in";
    visibleCtx.drawImage(minimapCache.explored, 0, 0);
    visibleCtx.globalCompositeOperation = "source-over";

    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = "source-over";
    ctx.fillStyle = "rgba(0, 0, 0, 0.85)";
    ctx.fillRect(x - 5, y - 5, width + 10, height + 10);
    ctx.fillStyle = "#101215";
    ctx.fillRect(x, y, width, height);
    ctx.drawImage(minimapCache.visible, x, y);
    ctx.save();
    ctx.beginPath();
    ctx.rect(x, y, width, height);
    ctx.clip();

    if (me) {
        const playerX = x + me.x * scaleX;
        const playerY = y + me.y * scaleY;

        ctx.beginPath();
        ctx.arc(playerX, playerY, 3.5, 0, Math.PI * 2);
        ctx.fillStyle = "#4ade80";
        ctx.fill();
        ctx.strokeStyle = "#101510";
        ctx.lineWidth = 1;
        ctx.stroke();
    }

    ctx.restore();
    ctx.strokeStyle = "#c1c7d0";
    ctx.lineWidth = 2;
    ctx.strokeRect(x, y, width, height);
    ctx.restore();
}

function drawMap() {
    if (!mapData || !tilesetReady) return;

    const t = mapData.tilewidth;
    const margin = 0;
    const spacing = 0;
    const columns = mapData.tilesets[0].columns || Math.floor((tilesetImg.width - 2 * margin + spacing) / (t + spacing));
    const tileCols = columns;
    const visibleW = VIEW_W / ZOOM;
    const visibleH = VIEW_H / ZOOM;
    const startCol = Math.max(0, Math.floor(camX / t));
    const startRow = Math.max(0, Math.floor(camY / t));
    const endCol = Math.min(mapData.width, Math.ceil((camX + visibleW) / t));
    const endRow = Math.min(mapData.height, Math.ceil((camY + visibleH) / t));

    for (const layer of mapData.layers) {
        if (layer.type !== "tilelayer" || !layer.visible) continue;

        for (let r = startRow; r < endRow; r++) {
            for (let c = startCol; c < endCol; c++) {
                if (r < 0 || r >= mapData.height || c < 0 || c >= mapData.width) continue;

                const index = r * mapData.width + c;
                const rawGid = layer.data[index] >>> 0;
                const gid = rawGid & 0x0fffffff;
                if (!gid) continue;

                const tileIndex = gid - mapData.tilesets[0].firstgid;
                const colInTileset = tileIndex % tileCols;
                const rowInTileset = Math.floor(tileIndex / tileCols);
                const sx = margin + colInTileset * (t + spacing);
                const sy = margin + rowInTileset * (t + spacing);
                const dx = c * t - camX;
                const dy = r * t - camY;
                const flipH = (rawGid & 0x80000000) !== 0;
                const flipV = (rawGid & 0x40000000) !== 0;
                const flipD = (rawGid & 0x20000000) !== 0;
                ctx.save();
                ctx.translate(dx, dy);
                ctx.scale(t, t);
                ctx.transform(flipH ? -1 : 1, 0, 0, flipV ? -1 : 1, flipH ? 1 : 0, flipV ? 1 : 0);

                if (flipD) {
                    ctx.transform(0, 1, 1, 0, 0, 0);
                }

                ctx.drawImage(tilesetImg, sx, sy, t, t, 0, 0, 1, 1);
                ctx.restore();
            }
        }
    }
}

function drawWorldBorder() {
    ctx.strokeStyle = "#9ca3af";
    ctx.lineWidth = 3;
    if (camX <= 0.5) { ctx.beginPath(); ctx.moveTo(0.5, 0); ctx.lineTo(0.5, VIEW_H); ctx.stroke(); }
    if (camX + VIEW_W >= world.width - 0.5) { ctx.beginPath(); ctx.moveTo(VIEW_W - 0.5, 0); ctx.lineTo(VIEW_W - 0.5, VIEW_H); ctx.stroke(); }
    if (camY <= 0.5) { ctx.beginPath(); ctx.moveTo(0, 0.5); ctx.lineTo(VIEW_W, 0.5); ctx.stroke(); }
    if (camY + VIEW_H >= world.height - 0.5) { ctx.beginPath(); ctx.moveTo(0, VIEW_H - 0.5); ctx.lineTo(VIEW_W, VIEW_H - 0.5); ctx.stroke(); }
}

const VISION_RADIUS = 240;
const FOG_COLOR = "rgba(65, 65, 65, 0.9)";
function getVisionCircle() {
    const me = view.get(myId);
    if (!me) return null;
    return {
        x: (me.x - camX) * ZOOM,
        y: (me.y - camY) * ZOOM,
        radius: (selfState?.vision ?? VISION_RADIUS) * ZOOM,
    };
}

function drawFog(circle) {
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = FOG_COLOR;

    if (!circle) {
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.restore();
        return;
    }

    ctx.beginPath();
    ctx.rect(0, 0, canvas.width, canvas.height);
    ctx.moveTo(circle.x + circle.radius, circle.y);
    ctx.arc(circle.x, circle.y, circle.radius, 0, Math.PI * 2);
    ctx.fill("evenodd");

    ctx.restore();
}

function updateRenderedPlayers() {
    for (const p of players) {
        let v = view.get(p.id);

        if (!v) {
            v = {x: p.x, y: p.y, angle: 0};
            view.set(p.id, v);
        }
        const oldX = v.x;
        const oldY = v.y;
        v.x += (p.x - v.x) * 0.35;
        v.y += (p.y - v.y) * 0.35;
        v.moving = Math.hypot(v.x - oldX, v.y - oldY) > 0.05;
        if (Math.abs(p.x - v.x) > 0.1 || Math.abs(p.y - v.y) > 0.1) {
            v.angle = Math.atan2(p.y - v.y, p.x - v.x);
        }
    }
}

function drawCharacter(p, v, timestamp) {
    if (!playerImg.complete || playerImg.naturalWidth === 0) return;

    ctx.save();
    ctx.translate(v.x - camX, v.y - camY);

    ctx.fillStyle = "rgba(0,0,0,.32)";
    ctx.beginPath();
    ctx.ellipse(0, -2, 14, 6, 0, 0, Math.PI * 2);
    ctx.fill();

    if (p.id === myId) {
        ctx.strokeStyle = "#63ffbb";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.ellipse(0, -2, 17, 8, 0, 0, Math.PI * 2);
        ctx.stroke();
    }

    const frame = v.moving
        ? Math.floor(timestamp / 160) % 2
        : 0;

    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(
        playerImg,
        0, frame * 64, 64, 64,
        -32, -61, 64, 64
    );

    ctx.textAlign = "center";
    ctx.font = "11px sans-serif";
    ctx.fillStyle = "#fff";
    ctx.fillText(
        p.id === myId ? "Вы" : (p.name || "").slice(0, 12),
        0, -65
    );

    ctx.restore();
}

function draw() {
    sendInput();
    updateRenderedPlayers();
    updateCamera();

    // 1. Очищаем экран
    const vision = getVisionCircle();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = "#e5e7eb";
    ctx.fillRect(0, 0, canvas.width, canvas.height);

    // 2. Рисуем карту без сохранения исследования основного поля
    ctx.setTransform(ZOOM, 0, 0, ZOOM, 0, 0);
    drawMap();
    drawFog(vision);

    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.beginPath();

    if (vision) {
        ctx.arc(vision.x, vision.y, vision.radius, 0, Math.PI * 2);
    } else {
        ctx.rect(0, 0, 0, 0);
    }

    ctx.clip();
    ctx.setTransform(ZOOM, 0, 0, ZOOM, 0, 0);

    // 3. Рисуем игроков
    for (const p of players) {
        const timestamp = performance.now();

        const actors = players
            .map(p => ({ p, v: view.get(p.id) }))
            .filter(({ v }) => v)
            .sort((a, b) =>
                a.v.y - b.v.y || a.p.id - b.p.id
            );

        for (const { p, v } of actors) {
            const sx = v.x - camX;
            const sy = v.y - camY;

            if (
                sx < -64 ||
                sx > VIEW_W / ZOOM + 64 ||
                sy < -64 ||
                sy > VIEW_H / ZOOM + 64
            ) {
                continue;
            }

            drawCharacter(p, v, timestamp);
        }
    }

    ctx.restore();
    ctx.setTransform(1, 0, 0, 1, 0, 0);

    drawWorldBorder();
    drawMinimap();
    requestAnimationFrame(draw);
}

// ---------- Старт ----------
connect();
fit();
requestAnimationFrame(draw);