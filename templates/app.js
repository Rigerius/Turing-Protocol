// Общий скрипт для всех страниц.
//
// ВРЕМЕННО: пользователь не авторизован (гость).
// Когда будет готова регистрация, нужно получать текущего пользователя
// с сервера (или из токена), например: { name: "Alex", rating: 1000 }.
const currentUser = null;
// const currentUser = { name: "Тестовый игрок" }; // раскомментируйте, чтобы посмотреть вид для пользователя

// Элементы с data-auth="guest" видны только гостям,
// с data-auth="user" — только зарегистрированным пользователям.
document.querySelectorAll("[data-auth]").forEach((el) => {
  el.hidden = el.dataset.auth === "user" ? !currentUser : !!currentUser;
});

document.querySelectorAll("[data-username]").forEach((el) => {
  el.textContent = currentUser ? currentUser.name : "Гость";
});
