// src/utils/plotInteraction.js
//
// When a zoomable plot may react to the keyboard and the mouse wheel.
// A plot only takes over once the user has focused it (click or Tab), and it
// never takes combinations that belong to the browser, such as Ctrl + "+".

/** True for a key press without Ctrl, Cmd or Alt. Shift is allowed: "+" needs it. */
export function isPlainKey(event) {
  return !event.ctrlKey && !event.metaKey && !event.altKey;
}

/** True when a wheel turn over `element` should zoom it rather than scroll the page. */
export function isWheelZoom(event, element) {
  return isPlainKey(event) && document.activeElement === element;
}
