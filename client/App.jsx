import React, { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import { createGame, itemSprite } from "./game";
import "./style.css";
const labels = {
  medkit: "Аптечка",
  food: "Консервы", water: "Вода", bandage: "Бинты", keycard: "Ключ-карта",
  armor: "Бронежилет",
  knife: "Нож",
  key: "Ключ",
};
async function api(path, data) {
  const r = await fetch(
    "/api/" + path,
    data
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(data),
        }
      : {},
  );
  const result = await r.json();
  if (!r.ok) throw Error(result.detail || "Ошибка сервера");
  return result;
}
function App() {
  const [user, setUser] = useState(null),
    [profile, setProfile] = useState({}),
    [playing, setPlaying] = useState(false),
    [register, setRegister] = useState(false),
    [error, setError] = useState(""),
    [loading, setLoading] = useState(true);
  async function refresh() {
    try {
      let r = await api("me");
      setUser(r.user);
      setProfile(r.profile || {});
    } catch (e) {
      setError(e.message);
    }
    setLoading(false);
  }
  useEffect(() => {
    refresh();
  }, []);
  async function submit(e) {
    e.preventDefault();
    setError("");
    const data = Object.fromEntries(new FormData(e.target));
    try {
      await api(register ? "register" : "login", data);
      if (register) {
        setRegister(false);
        setError("Аккаунт создан. Теперь войдите.");
      } else await refresh();
    } catch (e) {
      setError(e.message);
    }
  }
  if (playing)
    return (
      <Game
        user={user}
        back={() => {
          setPlaying(false);
          refresh();
        }}
      />
    );
  return (
    <main className="landing">
      <header>
        <b className="brand">T / P</b>
        <span>Turing Protocol</span>
        <small>ЗАБРОШЕННАЯ · ЛАБОРАТОРИЯ</small>
      </header>
      <div className="landing-grid">
        <section>
          <div className="eyebrow">СЕКТОР 404 / СЕКРЕТНЫЙ ПРОЕКТ ПРАВИТЕЛЬСТВА</div>
          <h1>
            Не каждый
            <br />
            здесь человек.
          </h1>
          <p className="intro">
            Исследуйте заброшенный комплекс. Собирайте оружие и еду. Выживите среди
            других игроков, чьи намерения не всегда совпадают с вашими. Отыщите четыре
            ключа и сбегите наружу.
          </p>
          <div className="suit">
            <span role="img" aria-label="Персонаж в защитном костюме" style={{display:"block",width:120,height:120,flexShrink:0,background:"url(/static/characters_idle.png) 0 0 / 400% 200%",imageRendering:"pixelated"}} />
            <div>
              <b>
                Среди живых игроков затесались агенты.
                <br />
                И их цель отличается от вашей.
              </b>
              <p>
                Днем все усиленно ищут ресурсы для выживания.
                <br />
                Ночью агенты начинают нападать на остальных.
              </p>
            </div>
          </div>
          <div className="facts">
            <span>01 / ИССЛЕДУЙТЕ ЗАБРОШЕННЫЙ КОМПЛЕКС</span>
            <span>02 / БОРИТЕСЬ ЗА ВЫЖИВАНИЕ</span>
            <span>03 / СОБЕРИТЕ КЛЮЧИ И СБЕГИТЕ</span>
          </div>
        </section>
        <section className="card">
          <div className="eyebrow">ПРОПУСК В КОМПЛЕКС</div>
          {loading ? (
            <p>Загрузка…</p>
          ) : user ? (
            <>
              <h2>{user.username}</h2>
              <p>
                {user.admin
                  ? "Создает отдельную комнату для себя."
                  : "Данные об игроке"}
              </p>
              <div className="stats">
                <span>
                  <b>{profile.wins || 0}</b>Победы
                </span>
                <span>
                  <b>{profile.losses || 0}</b>Поражения
                </span>
                <span>
                  <b>{profile.elo || 1000}</b>ELO
                </span>
              </div>
              <button className="primary" onClick={() => setPlaying(true)}>
                {user.admin ? "ОТКРЫТЬ DEBUG" : "ИГРАТЬ"} →
              </button>
              <button
                className="text"
                onClick={async () => {
                  await api("logout", {});
                  setUser(null);
                }}
              >
                Выйти из аккаунта
              </button>
            </>
          ) : (
            <form onSubmit={submit}>
              <h2>{register ? "Регистрация" : "Авторизация"}</h2>
              <label>
                Имя
                <input
                  name="username"
                  autoComplete="username"
                  required
                  maxLength="32"
                />
              </label>
              {register && (
                <label>
                  Почта
                  <input name="email" type="email" required />
                </label>
              )}
              <label>
                Пароль
                <input
                  name="password"
                  type="password"
                  autoComplete={register ? "new-password" : "current-password"}
                  required
                  maxLength="128"
                />
              </label>
              <button className="primary">
                {register ? "Создать аккаунт" : "Войти"} →
              </button>
              <button
                type="button"
                className="text"
                onClick={() => {
                  setRegister(!register);
                  setError("");
                }}
              >
                {register ? "У меня есть аккаунт" : "Создать аккаунт"}
              </button>
            </form>
          )}
          {error && (
            <p role="alert" className="notice">
              {error}
            </p>
          )}
        </section>
      </div>
      <footer>
        WASD / стрелки / удержание мыши — движение · E — взаимодействие · 1–6 —
        выбрать предмет · F / пробел — удар ножом · H — спрятаться
      </footer>
    </main>
  );
}
const LOBBY_TEXT = "Сейчас недостаточно игроков онлайн. Попробуйте позже.";
const SLOTS = 4;
function Lobby({ match, back }) {
  const anchor = useRef({ w: match.waited, t: performance.now() });
  const [, redraw] = useState(0);
  useEffect(() => { anchor.current = { w: match.waited, t: performance.now() }; }, [match.waited]);
  useEffect(() => { const id = setInterval(() => redraw((n) => n + 1), 100); return () => clearInterval(id); }, []);
  const limit = match.limit || 120;
  const waited = Math.min(limit, anchor.current.w + (performance.now() - anchor.current.t) / 1000);
  const m = Math.floor(waited / 60),
    s = String(Math.floor(waited % 60)).padStart(2, "0");
  const count = Math.min(SLOTS, match.lobby_count || 0);
  const C = 2 * Math.PI * 120;
  return (
    <div className="lobby">
      <div className="lobby-card">
        <div className="eyebrow">СЕКТОР 04 / ОЖИДАНИЕ ГРУППЫ</div>
        <div className="lobby-ring">
          <i className="pulse" />
          <svg viewBox="0 0 280 280">
            <circle className="track" cx="140" cy="140" r="120" />
            <circle className="bar" cx="140" cy="140" r="120" strokeDasharray={C} strokeDashoffset={C * (1 - waited / limit)} />
          </svg>
          <div className="lobby-time">{m}:{s}</div>
        </div>
        <h2>Игроков: {count} из {SLOTS}</h2>
        <div className="lobby-slots">
          {Array.from({ length: SLOTS }, (_, i) => (
            <span key={i} className={i < count ? "on" : ""} />
          ))}
        </div>
        <p className="muted">Партия начнётся, когда соберётся вся группа. Если этого не случится за {Math.round(limit / 60)} мин, лобби закроется.</p>
        <button onClick={back}>Выйти из лобби</button>
      </div>
    </div>
  );
}
function Game({ user, back }) {
  const canvas = useRef(),
    game = useRef();
  const [state, setState] = useState(null),
    [selected, setSelected] = useState(0),
    [notice, setNotice] = useState(""),
    [hello, setHello] = useState(null),
    [text, setText] = useState(""),
    [humans, setHumans] = useState(1),
    [bots, setBots] = useState(2),
    [settings, setSettings] = useState({day_seconds:180,night_seconds:60,day_vision:400,night_vision:200,knife_damage:25,monster_damage:25,knife_cooldown:1.2,monster_cooldown:2.5});
  const [kicked, setKicked] = useState("");
  useEffect(() => {
    if (notice === LOBBY_TEXT) setKicked(notice);
  }, [notice]);
  useEffect(() => {
    game.current = createGame(canvas.current, setState, setNotice, setHello, setSelected);
    return () => game.current.destroy();
  }, []);
  const phase = state?.match.phase;
  const send = (data) => game.current?.send(data);
  let minute = Math.floor((state?.match.remaining || 0) / 60),
    seconds = String((state?.match.remaining || 0) % 60).padStart(2, "0");
  return (
    <main className="game-layout">
      <header>
        <button className="brand" onClick={back}>
          T / P
        </button>
        <span>
          {user.admin
            ? "DEBUG / ИЗОЛИРОВАННАЯ ПАРТИЯ"
            : "Turing Protocol / GAME"}
        </span>
        <b className={"clock " + phase}>
          {{
            lobby: "ЛОББИ",
            loading: "ПОДГОТОВКА",
            night: "НОЧЬ",
            finished: "ФИНИШ",
            day: "ДЕНЬ",
          }[phase] || "СВЯЗЬ"}
          {(phase === "day" || phase === "night") && state?.match.day
            ? " " + state.match.day
            : ""}
          {"  ·  "}
          {minute}:{seconds}
        </b>
        <button onClick={back}>Меню</button>
      </header>
      <div className="play-grid">
        <section className="field">
          <canvas ref={canvas} tabIndex="0" />
          {phase==="lobby" && !kicked && state && <Lobby match={state.match} back={back} />}
          {kicked && <div className="lobby"><div className="lobby-card"><h2>Лобби закрыто</h2><p>{kicked}</p><button onClick={back}>В меню</button></div></div>}
          {phase==="loading" && <div className="outcome" style={{background:"#101b22",zIndex:20}}><h2>{state.match.remaining?`Начало через ${state.match.remaining}`:"Подключение участников…"}</h2><p>Персонажи появятся одновременно. Модель может подключиться позже.</p></div>}
          <div className="field-top">
            <span className="badge">
              {state?.self.name || "Сигнал активен"}
            </span>
            <span className="badge">{state?.match.count || 0} участников</span>
          </div>
          <div className="field-bottom">
            <span>WASD / мышь</span>
            <button onClick={() => game.current.interact()}>
              E · Взаимодействовать
            </button>
            <button disabled={phase!=="night" || state?.self.attack_remaining>0} onClick={()=>game.current.attack()}>F · Удар {state?.self.attack_remaining>0?state.self.attack_remaining.toFixed(1)+" с":""}</button>
            <button onClick={()=>send({type:"hide"})}>H · {state?.self.hidden?"Выйти":"Спрятаться"}</button>
          </div>
          {state?.self.escaped && phase!=="finished" && <div className="spectator badge">Вы спаслись. Наблюдаете за воротами — ждём остальных.</div>}
          {state?.self.hidden && <div className="spectator badge">Вы в укрытии · H — выйти</div>}
          {(state?.self.health <= 0 || phase === "finished") && (
            <div className="outcome">
              <h2>
                {state.match.won
                  ? "Победа"
                  : state.self.health <= 0
                    ? "Вы погибли"
                    : "Партия завершена"}
              </h2>
              <p>{state.match.message}</p>
              <button onClick={back}>Вернуться в меню</button>
            </div>
          )}
        </section>
        <aside>
          <section>
            <div className="eyebrow">СОСТОЯНИЕ</div>
            <div className="health">
              <b>
                {state?.self.health || 0}
                <small> / 100</small>
              </b>
              <span>Броня {state?.self.armor || 0}</span>
            </div>
            <progress value={state?.self.health || 0} max="100" />
            <div className="health"><span>Выносливость</span><b>{Math.ceil(state?.self.stamina??100)} / 100</b></div>
            <progress className="stamina" value={state?.self.stamina??100} max="100" />
          </section>
          <section>
            <div className="eyebrow">ИНВЕНТАРЬ</div>
            <div className="inventory">
              {Array.from({length:6},(_,i)=>{
                const item=state?.self.inventory[i];
                return <div key={i} className={selected===i?"selected":""}>
                  <button onClick={()=>setSelected(i)} title={item?.door||labels[item?.kind]||"Пусто"}>
                    <small>{i+1}</small>
                    {item?<><img src={itemSprite(item.kind).toDataURL()} width="32" height="32" alt=""/><span>{labels[item.kind]}{item.door?` ${item.door}`:""}</span><b>×{item.count||1}</b></>:"—"}
                  </button>
                </div>;
              })}
            </div>
            <div className="inventory-actions">
              <button disabled={!state?.self.inventory[selected]} onClick={()=>send({type:"use",id:state.self.inventory[selected].id})}>Использовать</button>
              <button disabled={!state?.self.inventory[selected]} onClick={()=>send({type:"drop",id:state.self.inventory[selected].id})}>Выбросить</button>
            </div>
          </section>
          <section>
            <div className="eyebrow">СТАТУС ИГРЫ</div>
            <h3>Найдите четыре ключа</h3>
            <div className="keys">
              {[1, 2, 3, 4].map((i) => (
                <span
                  key={i}
                  className={state?.match.keys.includes(i) ? "found" : ""}
                >
                  {i}
                </span>
              ))}
            </div>
            <p className="notice">{notice || state?.match.message}</p>
          </section>
          {user.admin && (
            <section className="debug">
              <div className="eyebrow">ПЕСОЧНИЦА</div>
              <label>
                Людей
                <input
                  type="number"
                  min="1"
                  max="12"
                  value={humans}
                  onChange={(e) => setHumans(+e.target.value)}
                />
              </label>
              <label>
                Агентов
                <input
                  type="number"
                  min="0"
                  max="12"
                  value={bots}
                  onChange={(e) => setBots(+e.target.value)}
                />
              </label>
              <button onClick={() => send({ type: "debug", humans, bots })}>
                Пересоздать партию
              </button>
              {Object.entries({day_seconds:"День, секунд",night_seconds:"Ночь, секунд",day_vision:"Видимость днём",night_vision:"Видимость ночью",knife_cooldown:"Откат ножа, с",monster_cooldown:"Откат монстра, с"}).map(([key,label])=><label key={key}>{label}<input type="number" step={key.includes("cooldown")?0.1:1} value={settings[key]} onChange={e=>setSettings({...settings,[key]:Number(e.target.value)})}/></label>)}
              <button onClick={()=>send({type:"settings",values:settings})}>Применить настройки</button>
              <button onClick={()=>send({type:"phase",phase:"day"})}>Начать день</button>
              <button onClick={()=>send({type:"phase",phase:"night"})}>Начать ночь</button>
              <button onClick={()=>send({type:"collect_keys"})}>Собрать все ключи</button>
              <button onClick={()=>send({type:"supply"})}>Здоровье + нож</button>
              <div>
                {state?.debug?.map((p) => (
                  <div key={p.id} className="debug-row">
                    <button
                      disabled={p.kind !== "human"}
                      onClick={() => send({ type: "switch", id: p.id })}
                    >
                      {p.name} · {p.health}
                    </button>
                    {p.ai && <small>{p.ai}</small>}
                  </div>
                ))}
              </div>
            </section>
          )}
          <section>
            <div className="eyebrow">ОБЩЕНИЕ</div>
            <form className="chat" onSubmit={e=>{e.preventDefault(); if(text.trim())send({type:"say",text});setText("");}}>
              <input placeholder="Текст" maxLength="100" value={text} onChange={e=>setText(e.target.value)} disabled={!state || state.self.health<=0 || state.self.escaped || state.self.hidden || phase==="finished"}/>
              <button>↑</button>
            </form>
          </section>
        </aside>
      </div>
    </main>
  );
}
createRoot(document.getElementById("root")).render(<App />);