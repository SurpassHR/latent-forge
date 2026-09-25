/* In-page dialogs.
 *
 * The app used window.confirm/alert/prompt, which a browser may silently
 * suppress (Firefox/Zen show "prevent this page from creating additional
 * dialogs" after a couple of dialogs, and then every confirm() returns false
 * without ever being shown). Destructive actions then did nothing at all with
 * no feedback. These helpers render the question inside the page instead, so
 * they can never be suppressed, and they can carry a checkbox or a text input
 * (one dialog instead of two stacked confirms).
 *
 * Usage (all return a promise):
 *   await LDS.alert("message", {title, ok})
 *   const r = await LDS.confirm("message", {title, ok, cancel, danger, checkbox: {label, checked}})
 *     -> false when cancelled, else {checked, action}
 *   const text = await LDS.prompt("message", {title, value, placeholder, ok})
 *     -> null when cancelled, else the string
 */
(function () {
  const $ = (id) => document.getElementById(id);
  let resolveFn = null;
  let lastFocus = null;

  function dialogEl() {
    return $("dlg");
  }

  function close(value) {
    const el = dialogEl();
    if (el) el.classList.add("hidden");
    const fn = resolveFn;
    resolveFn = null;
    if (lastFocus && lastFocus.focus) { try { lastFocus.focus(); } catch (e) { /* ignore */ } }
    if (fn) fn(value);
  }

  function open(opts) {
    const el = dialogEl();
    // no dialog markup (very old cached page): fall back to the native ones so
    // the action still happens instead of being skipped
    if (!el) {
      if (opts.mode === "prompt") return Promise.resolve(window.prompt(opts.message, opts.value || ""));
      if (opts.mode === "alert") { window.alert(opts.message); return Promise.resolve(true); }
      const ok = window.confirm(opts.message);
      return Promise.resolve(ok ? { checked: opts.checkbox ? window.confirm(opts.checkbox.label) : true, action: "ok" } : false);
    }
    if (resolveFn) close(false);  // never stack dialogs
    lastFocus = document.activeElement;
    $("dlg-title").textContent = opts.title || "";
    $("dlg-title").classList.toggle("hidden", !opts.title);
    $("dlg-msg").textContent = opts.message || "";
    $("dlg-msg").classList.toggle("hidden", !opts.message);

    const checkWrap = $("dlg-check-wrap");
    if (opts.checkbox) {
      $("dlg-check-label").textContent = opts.checkbox.label || "";
      $("dlg-check").checked = opts.checkbox.checked !== false;
      checkWrap.classList.remove("hidden");
    } else {
      checkWrap.classList.add("hidden");
    }

    const input = $("dlg-input");
    if (opts.mode === "prompt") {
      input.classList.remove("hidden");
      input.value = opts.value || "";
      input.placeholder = opts.placeholder || "";
    } else {
      input.classList.add("hidden");
      input.value = "";
    }

    const ok = $("dlg-ok");
    ok.textContent = opts.ok || "确定";
    ok.classList.toggle("btn-ghost", false);
    ok.classList.toggle("danger-solid", !!opts.danger);
    const cancel = $("dlg-cancel");
    cancel.textContent = opts.cancel === null ? "关闭" : (opts.cancel || "取消");
    cancel.classList.toggle("hidden", false);
    el.classList.remove("hidden");
    setTimeout(() => {
      if (opts.mode === "prompt") { input.focus(); input.select(); }
      else ok.focus();
    }, 0);

    return new Promise((resolve) => { resolveFn = resolve; });
  }

  function wire() {
    const el = dialogEl();
    if (!el || el.dataset.wired) return;
    el.dataset.wired = "1";
    $("dlg-ok").onclick = () => {
      const input = $("dlg-input");
      const checkWrap = $("dlg-check-wrap");
      const hasCheck = !checkWrap.classList.contains("hidden");
      if (!input.classList.contains("hidden")) close(input.value);
      else close({ checked: hasCheck ? $("dlg-check").checked : true, action: "ok" });
    };
    $("dlg-cancel").onclick = () => close(false);
    el.onclick = (e) => { if (e.target === el) close(false); };
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wire);
  else wire();

  window.LDS = {
    alert: (message, o) => open({ ...(o || {}), message, mode: "alert", cancel: (o && o.cancel) || "关闭" }),
    confirm: (message, o) => open({ ...(o || {}), message, mode: "confirm" }),
    prompt: (message, o) => open({ ...(o || {}), message, mode: "prompt" }),
  };
})();
