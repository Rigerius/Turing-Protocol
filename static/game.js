const canvas = document.getElementById("field");
const ctx = canvas.getContext("2d");
const statusEl = document.getElementById("status");

const VIEW_W = canvas.width;
const VIEW_H = canvas.height;

let world = { width: 5120, height: 3840, radius: 20 };
let myId = null;
let players = [];
const view = new Map();
let socket = null;
let gameFull = false;

let camX = 0, camY = 0;
let camInit = false;

// ---------- Размер поля на экране ----------
function fit() {
    const wrap = canvas.parentElement;
    const maxW = Math.max(400, Math.min(wrap.clientWidth, 1000));
    const maxH = Math.max(300, window.innerHeight - 240);
    const aspect = VIEW_W / VIEW_H;
    let w = maxW;
    let h = w / aspect;
    if (h > maxH) { h = maxH; w = h * aspect; }
    canvas.style.width = w + "px";
    canvas.style.height = h + "px";
}
window.addEventListener("resize", fit);

// ---------- Соединение ----------
function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(`${proto}://${location.host}/ws`);

    socket.onopen = () => { statusEl.textContent = ""; };

    socket.onmessage = (event) => {
        const msg = JSON.parse(event.data);

        if (msg.type === "hello") {
            myId = msg.id;
            world = msg.world;
            camInit = false;
            fit();
        } else if (msg.type === "state") {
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

// ---------- Ввод: мышь / палец (в мировых координатах) ----------
let pointer = null;
function toWorld(e) {
    const rect = canvas.getBoundingClientRect();
    const sx = (e.clientX - rect.left) * canvas.width / rect.width;
    const sy = (e.clientY - rect.top) * canvas.height / rect.height;
    return { x: sx + camX, y: sy + camY };
}
canvas.addEventListener("pointerdown", (e) => { pointer = toWorld(e); });
canvas.addEventListener("pointermove", (e) => { if (pointer) pointer = toWorld(e); });
window.addEventListener("pointerup", () => { pointer = null; });
window.addEventListener("pointercancel", () => { pointer = null; });

// ---------- Ввод на сервер ----------
let lastSent = "";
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
    if (!socket || socket.readyState !== WebSocket.OPEN) return;
    const text = JSON.stringify(computeInput());
    if (text !== lastSent) {
        socket.send(text);
        lastSent = text;
    }
}

// ---------- Камера ----------
function updateCamera() {
    const me = players.find(p => p.id === myId);
    if (!me) return;
    const targetX = me.x - VIEW_W / 2;
    const targetY = me.y - VIEW_H / 2;
    // плавное следование
    camX += (targetX - camX) * 0.15;
    camY += (targetY - camY) * 0.15;
    // не показываем то, что за пределами мира
    camX = Math.max(0, Math.min(world.width  - VIEW_W, camX));
    camY = Math.max(0, Math.min(world.height - VIEW_H, camY));
}

// ---------- Отрисовка ----------
function drawGrid() {
    const gs = 80;
    ctx.strokeStyle = "#d1d5db";     // чуть темнее фона
    ctx.lineWidth = 1;

    const startX = Math.floor(camX / gs) * gs;
    for (let wx = startX; wx <= camX + VIEW_W; wx += gs) {
        const sx = Math.round(wx - camX) + 0.5;
        ctx.beginPath();
        ctx.moveTo(sx, 0);
        ctx.lineTo(sx, VIEW_H);
        ctx.stroke();
    }
    const startY = Math.floor(camY / gs) * gs;
    for (let wy = startY; wy <= camY + VIEW_H; wy += gs) {
        const sy = Math.round(wy - camY) + 0.5;
        ctx.beginPath();
        ctx.moveTo(0, sy);
        ctx.lineTo(VIEW_W, sy);
        ctx.stroke();
    }
}

function drawWorldBorder() {
    // рисуем только те стороны, что видны
    ctx.strokeStyle = "#9ca3af";
    ctx.lineWidth = 3;
    if (camX <= 0.5) {
        ctx.beginPath(); ctx.moveTo(0.5, 0); ctx.lineTo(0.5, VIEW_H); ctx.stroke();
    }
    if (camX + VIEW_W >= world.width - 0.5) {
        ctx.beginPath(); ctx.moveTo(VIEW_W - 0.5, 0); ctx.lineTo(VIEW_W - 0.5, VIEW_H); ctx.stroke();
    }
    if (camY <= 0.5) {
        ctx.beginPath(); ctx.moveTo(0, 0.5); ctx.lineTo(VIEW_W, 0.5); ctx.stroke();
    }
    if (camY + VIEW_H >= world.height - 0.5) {
        ctx.beginPath(); ctx.moveTo(0, VIEW_H - 0.5); ctx.lineTo(VIEW_W, VIEW_H - 0.5); ctx.stroke();
    }
}

function draw() {
    sendInput();
    updateCamera();

    // светло-серый фон
    ctx.fillStyle = "#e5e7eb";
    ctx.fillRect(0, 0, VIEW_W, VIEW_H);

    // сетка помогает ощутить движение
    drawGrid();

    // игроки
    for (const p of players) {
        let v = view.get(p.id);
        if (!v) { v = { x: p.x, y: p.y }; view.set(p.id, v); }
        v.x += (p.x - v.x) * 0.35;
        v.y += (p.y - v.y) * 0.35;

        const sx = v.x - camX;
        const sy = v.y - camY;

        // не рисуем то, что за пределами окна
        if (sx < -world.radius - 5 || sx > VIEW_W + world.radius + 5) continue;
        if (sy < -world.radius - 5 || sy > VIEW_H + world.radius + 5) continue;

        ctx.beginPath();
        ctx.arc(sx, sy, world.radius, 0, Math.PI * 2);
        ctx.fillStyle = "#e63946";
        ctx.fill();

        if (p.id === myId) {
            ctx.lineWidth = 3;
            ctx.strokeStyle = "#222";
            ctx.stroke();
        }
    }

    drawWorldBorder();
    requestAnimationFrame(draw);
}

// ---------- Старт ----------
connect();
fit();
requestAnimationFrame(draw);