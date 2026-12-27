"use strict";

// The login token is after "#" in the address, so it never reaches server logs.
const loginForm = document.getElementById("login-form");
if (loginForm && location.hash.length > 1) {
  loginForm.elements.token.value = location.hash.slice(1);
  loginForm.hidden = false;
  document.getElementById("login-help").hidden = true;
  history.replaceState(null, "", location.pathname);
}

for (const form of document.querySelectorAll("form[data-confirm]")) {
  form.addEventListener("submit", (event) => {
    if (!confirm(form.dataset.confirm)) event.preventDefault();
  });
}
