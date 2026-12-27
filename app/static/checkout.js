"use strict";

(() => {
  const form = document.getElementById("pay-form");
  const button = document.getElementById("pay-button");
  const errorBox = document.getElementById("pay-error");

  // Browsers inside Instagram, Facebook and similar apps cannot open the UPI
  // window properly, so there Razorpay takes over the whole page instead.
  const insideAnotherApp = /Instagram|FBAN|FBAV|FB_IAB|Line\/|Twitter|Snapchat|; wv\)/i.test(navigator.userAgent);

  function showError(message, field) {
    errorBox.textContent = message;
    errorBox.hidden = false;
    if (field) form.elements[field].focus();
  }

  function setBusy(busy) {
    button.disabled = busy;
  }

  function sendResult(url, result) {
    const target = document.createElement("form");
    target.method = "post";
    target.action = url;
    for (const [name, value] of Object.entries(result)) {
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = name;
      input.value = value;
      target.append(input);
    }
    document.body.append(target);
    target.submit();
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    errorBox.hidden = true;
    setBusy(true);
    try {
      const response = await fetch("/api/order", { method: "POST", body: new FormData(form) });
      const order = await response.json();
      if (!response.ok) {
        showError(order.error, order.field);
        setBusy(false);
        return;
      }
      const { callback_url: callbackUrl, ...options } = order;
      if (insideAnotherApp) {
        options.callback_url = callbackUrl;
        options.redirect = true;
      } else {
        options.handler = (result) => sendResult("/payment/callback", result);
        options.modal = { ondismiss: () => setBusy(false), confirm_close: true };
      }
      new window.Razorpay(options).open();
    } catch (error) {
      console.error(error);
      showError("Could not open the payment window. Check your internet and try again.");
      setBusy(false);
    }
  });

  // The Back button can bring this page back with the button still disabled.
  window.addEventListener("pageshow", () => setBusy(false));
})();
