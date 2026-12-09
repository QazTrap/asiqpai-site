"use strict";
const $=id=>document.getElementById(id);
let register=false;const params=new URLSearchParams(location.search),returnLive=params.get("next")==="live";
async function api(path,method="GET",data){const r=await fetch(path,{method,headers:data!==undefined?{"Content-Type":"application/json"}:{},body:data!==undefined?JSON.stringify(data):undefined,credentials:"same-origin"});const j=await r.json();if(!r.ok)throw Error(j.error||"Не удалось выполнить запрос.");return j}
function message(t){$("status").textContent=t}
function mode(v){register=v;$("name-wrap").hidden=!v;$("hint").hidden=!v;$("auth").elements.name.required=v;$("auth").elements.password.minLength=v?8:1;$("confirm-wrap").hidden=!v;$("auth").elements.password_confirm.required=v;$("auth").elements.password_confirm.disabled=!v;$("auth").elements.password_confirm.minLength=v?8:0;$("auth").elements.password.autocomplete=v?"new-password":"current-password";$("submit").textContent=v?"Создать аккаунт":"Войти";message("")}
$("tab-login").onclick=()=>mode(false);$("tab-register").onclick=()=>mode(true);
async function refresh(){const {user}=await api("/api/me");$("guest").hidden=!!user;$("profile").hidden=!user;if(user){$("user-label").textContent=user.login;$("edit").elements.name.value=user.display_name;$("edit").elements.city.value=user.city}}
async function run(f,action){const b=f.querySelector("button[type=submit],button:not([type])");b.disabled=true;try{await action()}catch(e){message(e.message)}finally{b.disabled=false}}
$("auth").onsubmit=e=>{e.preventDefault();run(e.currentTarget,async()=>{const form=$("auth"),d=Object.fromEntries(new FormData(form));d.remember=form.elements.remember.checked;if(register&&d.password!==d.password_confirm)throw Error("Пароли не совпадают.");await api(register?"/api/register":"/api/login","POST",d);$("auth").reset();setPasswordVisible(false);if(returnLive){location.replace("/live");return}await refresh();message("Вы вошли в личный кабинет.")})};
$("edit").onsubmit=e=>{e.preventDefault();run(e.currentTarget,async()=>{await api("/api/profile","PUT",Object.fromEntries(new FormData($("edit"))));await refresh();message("Профиль сохранён.")})};
$("logout").onclick=async()=>{try{await api("/api/logout","POST",{});await refresh();message("Вы вышли из аккаунта.")}catch(e){message(e.message)}};
mode(params.get("mode")==="register");refresh().catch(e=>message("Сервер недоступен. "+e.message));
function setPasswordVisible(show){$("password").type=show?"text":"password";$("auth").elements.password_confirm.type=show?"text":"password";$("show-password").setAttribute("aria-pressed",String(show));$("show-password").setAttribute("aria-label",show?"Скрыть пароль":"Показать пароль")}
$("show-password").onclick=()=>setPasswordVisible($("password").type==="password");
