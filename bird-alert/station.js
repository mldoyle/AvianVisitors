"use strict";

window.BirdAlert = (() => {
  const $ = id => document.getElementById(id);
  const birds = $("birds"), calls = $("calls"), player = $("player");
  const audio = player.querySelector("audio");
  const stamp = new Intl.DateTimeFormat(undefined, {dateStyle:"medium", timeStyle:"medium"});
  let recent = [], getHours, draw;
  let currentRefresh = 0, selection = 0;

  function play(id) {
    audio.src = "calls/" + id + ".wav";
    $("play-status").textContent = "";
    audio.play().catch(error => {
      if (error.name === "NotAllowedError") $("play-status").textContent = "Press play to hear this recording.";
    });
  }
  audio.addEventListener("error", () => {
    if (player.open && audio.hasAttribute("src")) $("play-status").textContent = "This recording could not be loaded.";
  });
  const option = row => new Option(stamp.format(row.heard * 1000) + " · " + Math.round(row.score * 100) + "% model score", String(row.id));

  async function listen(sci) {
    const bird = recent.find(row => row.sci === sci);
    if (!bird) return;
    const request = ++selection;
    $("bird-name").textContent = bird.com;
    $("scientific").textContent = bird.sci;
    const image = $("portrait");
    image.hidden = !bird.art;
    if (bird.art) image.src = "illustrations/" + bird.sci.toLowerCase().replace(/[^a-z0-9]+/g,"-").replace(/^-|-$/g,"") + ".png";
    else image.removeAttribute("src");
    calls.replaceChildren(option(bird));
    if (!player.open) player.showModal();
    play(bird.id); // Start in the click event, including on mobile browsers.
    try {
      const query = new URLSearchParams({sci, hours:getHours()});
      const response = await fetch("api/history?" + query, {cache:"no-store"});
      if (!response.ok) throw new Error();
      const rows = await response.json();
      if (request !== selection || !player.open) return;
      const selected = calls.value;
      const options = rows.map(option);
      if (!options.some(o => o.value === selected)) options.push(option(bird));
      calls.replaceChildren(...options);
      calls.value = selected;
    } catch {
      if (request === selection) $("play-status").textContent = "Could not load earlier recordings.";
    }
  }
  player.querySelector(".close-player").onclick = () => player.close();
  player.addEventListener("close", () => {
    ++selection;
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    birds.value = "";
  });
  calls.onchange = () => play(calls.value);
  birds.onchange = () => listen(birds.value);

  async function refresh(animate) {
    const version = ++currentRefresh;
    try {
      const response = await fetch("api/recent?hours=" + getHours(), {cache:"no-store"});
      if (!response.ok) throw new Error();
      const rows = await response.json();
      if (version !== currentRefresh) return;
      const changed = JSON.stringify(rows) !== JSON.stringify(recent);
      recent = rows;
      if (changed || animate) {
        birds.replaceChildren(new Option("Choose a bird",""), ...rows.map(bird =>
          new Option(bird.com + (bird.art ? "" : " · artwork pending"), bird.sci)));
        birds.disabled = !rows.length;
        draw(rows,animate);
      }
      const missing = rows.filter(row => !row.art).length;
      const count = rows.length + " suggested species";
      $("status").textContent = count + (missing ? " · " + missing + " awaiting artwork" : "");
    } catch {
      if (version === currentRefresh) $("status").textContent = "Station unavailable · retrying";
    }
  }
  function start(hours, renderer) {
    getHours = hours;
    draw = renderer;
    for (const button of $("winPick").querySelectorAll("button")) button.addEventListener("click", () => refresh(true));
    document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(false); });
    setInterval(() => { if (!document.hidden) refresh(false); },30000);
    refresh(true);
  }
  return {start, listen};
})();
