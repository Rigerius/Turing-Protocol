import React, { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import { createGame, itemSprite } from "./game";
import "./style.css";
const labels = {
  medkit: "Аптечка",
  food: "Консервы",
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
        <span>ПРОТОКОЛ ТЬЮРИНГА</span>
        <small>МНОГОПОЛЬЗОВАТЕЛЬСКАЯ ИГРА</small>
      </header>
      <div className="landing-grid">
        <section>
          <div className="eyebrow">ЛЮДИ И ИСКУССТВЕННЫЙ ИНТЕЛЛЕКТ</div>
          <h1>
            Не каждый
            <br />
            здесь человек.
          </h1>
          <p className="intro">
            Исследуйте карту, находите снаряжение и соберите четыре ключа.
            Днём готовьтесь к опасности, ночью выбирайте, кому доверять.
          </p>
          <div className="suit">
            <span role="img" aria-label="Персонаж в защитном костюме" style={{display:"block",width:120,height:120,flexShrink:0,background:"url(/static/characters_idle.png) 0 0 / 400% 200%",imageRendering:"pixelated"}} />
            <div>
              <b>
                Одинаковые костюмы.
                <br />
                Разные намерения.
              </b>
              <p>
                Днём агенты скрываются среди людей.
                <br />
                Ночью доверие становится риском.
              </p>
            </div>
          </div>
          <div className="facts">
            <span>01 / ИССЛЕДУЙТЕ</span>
            <span>02 / СОБЕРИТЕ КЛЮЧИ</span>
            <span>03 / СБЕГИТЕ</span>
          </div>
        </section>
        <section className="card">
          <div className="eyebrow">ВАШ АККАУНТ</div>
          {loading ? (
            <p>Загрузка…</p>
          ) : user ? (
            <>
              <h2>{user.username}</h2>
              <p>
                {user.admin
                  ? "Отдельная тестовая партия с настройками."
                  : "До четырёх игроков в партии. Подбор происходит автоматически. До завершения партии вы возвращаетесь в неё."}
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
                Играть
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
              <h2>{register ? "Регистрация" : "Вход в аккаунт"}</h2>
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
        WASD или удержание мыши — движение · E — взаимодействие · 1–6 —
        использовать предмет · F / пробел — удар ножом
      </footer>
    </main>
  );
}
function Game({ user, back }) {
  const canvas = useRef(),
    game = useRef();
  const [state, setState] = useState(null),
    [notice, setNotice] = useState(""),
    [hello, setHello] = useState(null),
    [text, setText] = useState(""),
    [humans, setHumans] = useState(1),
    [bots, setBots] = useState(2),
    [settings, setSettings] = useState({day_seconds:180,night_seconds:180,day_vision:640,night_vision:200,knife_damage:25,monster_damage:25,knife_cooldown:1.2,monster_cooldown:25});
  useEffect(() => {
    game.current = createGame(canvas.current, setState, setNotice, setHello);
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
            ? "ТЕСТОВЫЙ РЕЖИМ"
            : "ПРОТОКОЛ ТЬЮРИНГА"}
        </span>
        <b className={"clock " + phase}>
          {{
            loading: "ПОДГОТОВКА",
            night: "НОЧЬ",
            finished: "ФИНИШ",
            day: "ДЕНЬ",
          }[phase] || "СВЯЗЬ"}{" "}
          {minute}:{seconds}
        </b>
        <button onClick={back}>Меню</button>
      </header>
      <div className="play-grid">
        <section className="field">
          <canvas ref={canvas} tabIndex="0" />
          {phase==="loading" && <div className="outcome" style={{background:"#101b22",zIndex:20}}><h2>{state.match.remaining?`Начало через ${state.match.remaining}`:"Подготовка игры…"}</h2><p>Подготовка партии. Ожидать других игроков не нужно.</p></div>}
          <div className="field-top">
            <span className="badge">
              {state?.self.name || "Сигнал активен"}
            </span>
            
          </div>
          <div className="field-bottom">
            <span>WASD / мышь</span>
            <button onClick={() => game.current?.interact()}>
              E · Взаимодействовать
            </button>
            <button disabled={phase!=="night" || state?.self.attack_remaining>0} onClick={()=>game.current?.attack()}>F · Удар {state?.self.attack_remaining>0?state.self.attack_remaining.toFixed(1)+" с":""}</button>
          </div>
          {state?.self.escaped && phase!=="finished" && <div className="spectator badge">Вы спаслись. Следующая партия станет доступна после завершения текущей.</div>}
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
              <p>{phase === "finished" ? "Можно присоединиться к следующей партии." : "Вы остаётесь в этой партии до её завершения. Выход в меню не освобождает место."}</p>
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
            <p className="muted">Консервы: +45 выносливости. Отдых её не восстанавливает. При усталости скорость и обзор уменьшаются.</p>
          </section>
          <section>
            <div className="eyebrow">ЦЕЛЬ ПАРТИИ</div>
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
            <p className="muted">
              Ключи общие для команды. Ворота находятся на западе, по центру карты.
            </p>
            <p className="notice">{notice || state?.match.message}</p>
          </section>
          <section>
            <div className="eyebrow">ИНВЕНТАРЬ · 6 СЛОТОВ</div>
            <div className="inventory">
              {Array.from({ length: 6 }, (_, i) => {
                const item = state?.self.inventory[i];
                return (
                  <div key={i}>
                    <small>{i + 1}</small>
                    {item ? (
                      <>
                        <button
                          onClick={() => send({ type: "use", id: item.id })}
                        >
                          <img src={itemSprite(item.kind).toDataURL()} width="32" height="32" style={{imageRendering:"pixelated",verticalAlign:"middle"}} alt="" />{labels[item.kind]}
                        </button>
                        <button
                          className="drop"
                          title="Выбросить"
                          onClick={() => send({ type: "drop", id: item.id })}
                        >
                          ↓
                        </button>
                      </>
                    ) : (
                      <span>—</span>
                    )}
                  </div>
                );
              })}
            </div>
          </section>
          {user.admin && (
            <section className="debug">
              <div className="eyebrow">НАСТРОЙКИ ТЕСТОВОЙ ПАРТИИ</div>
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
            <div className="eyebrow">СКАЗАТЬ РЯДОМ</div>
            <form className="chat" onSubmit={e=>{e.preventDefault(); if(text.trim())send({type:"say",text});setText("");}}>
              <input placeholder="Короткая реплика над головой" maxLength="100" value={text} onChange={e=>setText(e.target.value)} disabled={!state || state.self.health<=0 || state.self.escaped || state.self.hidden || phase==="finished"}/>
              <button>↑</button>
            </form>
            <p className="muted">Реплика видна рядом 6 секунд. Новая — раз в 5 секунд.</p>
          </section>
          <section>
            <div className="eyebrow">УКРЫТИЯ</div>
            <p className="muted">E — открыть / закрыть шкаф или взять предмет. H — спрятаться в открытом шкафу или выйти из него. При входе шкаф закрывается. Если его откроют — вас обнаружат.</p>
            {state?.shelters?.filter(o=>o.sprite==="locker" && Math.hypot(o.x-state.self.x,o.y-state.self.y)<85).map(o=><button key={o.id} onClick={()=>send({type:"interact",id:o.id})}>{o.open?"Закрыть шкаф":"Открыть шкаф"}</button>)}
            <button onClick={()=>send({type:"hide"})}>H · {state?.self.hidden?"Выйти":"Спрятаться"}</button>
            <p className="muted">Бой доступен ночью. Броня поглощает урон и расходуется. Для победы нужно выйти за западные ворота.</p>
          </section>
        </aside>
      </div>
    </main>
  );
}
createRoot(document.getElementById("root")).render(<App />);
