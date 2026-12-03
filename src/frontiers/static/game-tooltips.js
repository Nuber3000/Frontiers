"use strict";
(() => {
  const tip = document.createElement("div");
  tip.id = "game-tooltip"; tip.className = "game-tooltip"; tip.setAttribute("role", "tooltip"); tip.hidden = true;
  document.body.append(tip);
  const delay = 600;
  let anchor = null, timer = null, pointerX = null, pointerY = null;
  function hide() {
    clearTimeout(timer); timer = null;
    if (anchor?.getAttribute("aria-describedby") === tip.id) anchor.removeAttribute("aria-describedby");
    anchor = null; tip.hidden = true;
  }
  function show(target, restart = false) {
    const element = target.closest?.("[data-tooltip]");
    if (!element?.dataset.tooltip) return hide();
    if (element === anchor && !restart) return;
    hide(); anchor = element;
    timer = setTimeout(() => {
      timer = null;
      if (anchor !== element || !element.isConnected || element.closest("dialog:not([open])")) return hide();
      reveal(element);
    }, delay);
  }
  function reveal(element) {
    tip.textContent = element.dataset.tooltip;
    (element.closest("dialog[open]") || document.body).append(tip);
    if (!element.hasAttribute("aria-describedby")) element.setAttribute("aria-describedby", tip.id);
    tip.hidden = false;
    const box = element.getBoundingClientRect(), width = tip.offsetWidth, height = tip.offsetHeight;
    tip.style.left = `${Math.max(8, Math.min(box.left + box.width / 2 - width / 2, innerWidth - width - 8))}px`;
    const below = box.bottom + 10;
    tip.style.top = `${Math.max(8, below + height <= innerHeight - 8 ? below : box.top - height - 10)}px`;
  }
  document.addEventListener("pointerover", event => {
    if (event.pointerType !== "touch") show(event.target);
  });
  document.addEventListener("pointermove", event => {
    if (event.pointerType === "touch") return;
    if (event.clientX === pointerX && event.clientY === pointerY) return;
    pointerX = event.clientX; pointerY = event.clientY;
    if (event.buttons) return hide();
    // Отсчитываем задержку от последнего движения, а не от входа на объект.
    show(event.target, true);
  });
  document.addEventListener("pointerout", event => { if (anchor && !anchor.contains(event.relatedTarget)) hide(); });
  document.addEventListener("focusin", event => show(event.target));
  document.addEventListener("focusout", hide);
  document.addEventListener("pointerdown", hide, true);
  document.addEventListener("keydown", event => { if (event.key === "Escape") hide(); });
  document.addEventListener("scroll", hide, true);
  window.addEventListener("resize", hide);
  new MutationObserver(() => { if (anchor && (!anchor.isConnected || anchor.closest("dialog:not([open])"))) hide(); })
    .observe(document.body, {subtree:true, childList:true, attributes:true, attributeFilter:["open"]});
})();
